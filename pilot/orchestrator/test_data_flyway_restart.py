"""CHG-0871 (STD-DB-08): a DATA rollback must survive a real Flyway restart.

Offline: the cycle with a database double (no psql, Maven or Java), the
known-debt handling of the CI mode, the Flyway history lint of the lot's
rollbacks, the "V3" visible commands and the DATA canary fixtures. The real
run is the backend job's step and the examiner canary (data-flyway-restart-
visible on the canary's lot).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot.orchestrator import data_flyway_restart as dfr  # noqa: E402
from pilot.orchestrator import infra_validate  # noqa: E402
import generate_chain  # noqa: E402

MIGRATIONS = "apps/time-service/src/main/resources/db/migration"
ROLLBACKS = "apps/time-service/src/main/resources/db/rollback"
V1, U1 = f"{MIGRATIONS}/V1__sbx_b2b_login.sql", f"{ROLLBACKS}/U1__sbx_b2b_login.sql"
V2, U2 = f"{MIGRATIONS}/V2__sbx_colab_list.sql", f"{ROLLBACKS}/U2__sbx_colab_list.sql"
STEP = ("DO $lf_flyway$ BEGIN\n  IF to_regclass('flyway_schema_history') IS NOT NULL THEN\n"
        "    DELETE FROM flyway_schema_history WHERE version = '{n}';\n  END IF;\nEND $lf_flyway$;\n")


class FakeDatabase:
    """Flyway, psql and the schema of one version; `undo` is what U<n> does."""

    def __init__(self, undo, *, fail_start=(), reapply_shape=None):
        self.history: list[tuple[str, str]] = []
        self.shape = ""
        self.undo = undo
        self.starts = 0
        self.fail_start = set(fail_start)
        self.reapply_shape = reapply_shape

    def install(self, monkeypatch):
        monkeypatch.setattr(dfr, "reset", self.reset)
        monkeypatch.setattr(dfr, "start", self.start)
        monkeypatch.setattr(dfr, "history", lambda: list(self.history))
        monkeypatch.setattr(dfr, "objects", lambda: self.shape)
        monkeypatch.setattr(dfr, "psql", self.psql)

    def reset(self):
        self.history, self.shape = [], ""

    def start(self, jar, version):
        self.starts += 1
        if self.starts in self.fail_start:
            raise dfr.Failed("DATA_FLYWAY_START_FAILED", "boom")
        for v in range(1, version + 1):
            if (str(v), "t") not in self.history:
                self.history.append((str(v), "t"))
        self.shape = (self.reapply_shape if self.starts > 1 and self.reapply_shape
                      else f"rel:t{version}:r")
        return "Started TimeServiceApplication in 1.0 seconds"

    def psql(self, *args, single=False):
        assert args[0] == "-f" and single
        self.undo(self)
        return ""


def undo_file(tmp_path, n=2, body="DROP TABLE t;\n"):
    path = tmp_path / f"U{n}__sbx_mod.sql"
    path.write_text(body, "utf-8")
    return path


def proper(db):
    db.shape = ""
    db.history = [row for row in db.history if row[0] != "2"]


def no_history(db):
    db.shape = ""


def wrong_version(db):
    db.shape = ""
    db.history = [row for row in db.history if row[0] not in ("1", "2")]


def test_guard_is_the_generator_guard():
    assert dfr.GUARD == generate_chain.DATA_VISIBLE_GUARD


def test_history_reads_success_as_t_or_f(monkeypatch):
    """First CI run: boolean || text gives 'true', never 't', and every cycle
    failed with DATA_FLYWAY_VERSION_NOT_APPLIED. The query maps it explicitly."""
    assert "CASE WHEN success THEN 't' ELSE 'f' END" in dfr.HISTORY_ROWS
    assert "|| success" not in dfr.HISTORY_ROWS.replace(" ", "")
    answers = iter(["f", "1:t,2:f"])
    monkeypatch.setattr(dfr, "query", lambda sql: next(answers))
    assert dfr.history() == [("1", "t"), ("2", "f")]


def test_queries_cast_catalog_columns_to_text():
    """Second CI run: text || relkind ("char") is ambiguous in PostgreSQL."""
    for column in ("c.relname", "c.relkind", "co.conname", "p.proname"):
        assert f"{column}::text" in dfr.OBJECTS
    assert "version::text" in dfr.HISTORY_ROWS


def test_a_rollback_with_the_history_step_passes(monkeypatch, tmp_path):
    db = FakeDatabase(proper)
    db.install(monkeypatch)
    assert dfr.cycle(Path("app.jar"), undo_file(tmp_path)) == {
        "undo": "U2__sbx_mod.sql", "version": 2, "status": "PASS"}
    assert db.starts == 2 and db.history == [("1", "t"), ("2", "t")]


@pytest.mark.parametrize("undo,code", [
    (no_history, "DATA_FLYWAY_U_HISTORY_NOT_REVERTED"),   # the req-1095 U2 (#1182)
    (wrong_version, "DATA_FLYWAY_U_HISTORY_CHANGED"),
])
def test_history_defects_are_named(monkeypatch, tmp_path, undo, code):
    FakeDatabase(undo).install(monkeypatch)
    with pytest.raises(dfr.Failed) as caught:
        dfr.cycle(Path("app.jar"), undo_file(tmp_path))
    assert caught.value.code == code


def test_start_and_reapply_failures_are_distinct(monkeypatch, tmp_path):
    FakeDatabase(proper, fail_start={1}).install(monkeypatch)
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_START_FAILED"):
        dfr.cycle(Path("app.jar"), undo_file(tmp_path))
    FakeDatabase(proper, fail_start={2}).install(monkeypatch)
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_REAPPLY_FAILED"):
        dfr.cycle(Path("app.jar"), undo_file(tmp_path))


def test_a_different_schema_after_the_restart_fails(monkeypatch, tmp_path):
    FakeDatabase(proper, reapply_shape="rel:other:r").install(monkeypatch)
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_OBJECTS_DIFFER"):
        dfr.cycle(Path("app.jar"), undo_file(tmp_path))


def test_only_rollback_files_are_cycled(monkeypatch, tmp_path):
    FakeDatabase(proper).install(monkeypatch)
    bad = tmp_path / "V2__sbx_mod.sql"
    bad.write_text("x", "utf-8")
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_UNDO_INVALID"):
        dfr.cycle(Path("app.jar"), bad)


# ------------------------------------------------------------------ CI mode and known debt

def debt_file(tmp_path, entries):
    path = tmp_path / "debt.json"
    path.write_text(json.dumps({"schema_version": dfr.DEBT_SCHEMA, "entries": entries}), "utf-8")
    return path


def run_all(monkeypatch, tmp_path, files, debt, outcome):
    """files: {name: body}; outcome(name) -> None (PASS) or a failure code."""
    folder = tmp_path / "repo" / ROLLBACKS
    folder.mkdir(parents=True)
    for name, body in files.items():
        (folder / name).write_text(body, "utf-8")
    monkeypatch.setattr(dfr, "ROOT", tmp_path / "repo")
    monkeypatch.setattr(dfr, "rollback_dir", lambda: folder)
    order = []

    def cycle(jar, undo):
        order.append(undo.name)
        code = outcome(undo.name)
        if code:
            raise dfr.Failed(code, "detail")
        return {"undo": undo.name, "version": 0, "status": "PASS"}
    monkeypatch.setattr(dfr, "cycle", cycle)
    return dfr.run_all(Path("app.jar"), dfr.load_debt(debt)), order


def entry(name, body, code="DATA_FLYWAY_U_HISTORY_NOT_REVERTED"):
    return {"path": f"{ROLLBACKS}/{name}", "sha256": hashlib.sha256(body.encode()).hexdigest(),
            "code": code, "plan": "por la ruta"}


def test_known_debt_warns_and_does_not_block(monkeypatch, tmp_path):
    files = {"U1__a.sql": "a", "U2__b.sql": "b", "U3__c.sql": "c"}
    debt = debt_file(tmp_path, [entry("U1__a.sql", "a"), entry("U2__b.sql", "b")])
    result, order = run_all(monkeypatch, tmp_path, files, debt,
                            lambda n: None if n == "U3__c.sql" else "DATA_FLYWAY_U_HISTORY_NOT_REVERTED")
    assert order == ["U3__c.sql", "U2__b.sql", "U1__a.sql"]          # newest first
    assert result["status"] == "DATA_FLYWAY_CYCLE_PASS"
    assert [r["status"] for r in result["results"]] == ["PASS", "KNOWN_DEBT", "KNOWN_DEBT"]


def test_new_or_changed_rollbacks_are_never_debt(monkeypatch, tmp_path):
    files = {"U1__a.sql": "a changed", "U2__b.sql": "b"}
    debt = debt_file(tmp_path, [entry("U1__a.sql", "a")])
    result, _ = run_all(monkeypatch, tmp_path, files, debt, lambda n: "DATA_FLYWAY_U_HISTORY_NOT_REVERTED")
    assert result["status"] == "DATA_FLYWAY_CYCLE_FAIL"
    assert [r["status"] for r in result["results"]] == ["FAIL", "FAIL"]


def test_debt_with_another_failure_blocks_and_a_fixed_one_is_reported(monkeypatch, tmp_path):
    files = {"U1__a.sql": "a", "U2__b.sql": "b"}
    debt = debt_file(tmp_path, [entry("U1__a.sql", "a"), entry("U2__b.sql", "b")])
    result, _ = run_all(monkeypatch, tmp_path, files, debt,
                        lambda n: "DATA_FLYWAY_REAPPLY_FAILED" if n == "U1__a.sql" else None)
    assert [r["status"] for r in result["results"]] == ["DEBT_RESOLVED", "FAIL"]
    assert result["status"] == "DATA_FLYWAY_CYCLE_FAIL"


@pytest.mark.parametrize("entries", [
    [{"path": "x", "sha256": "0" * 63 + "g", "code": "DATA_FLYWAY_X"}],
    [{"path": "x", "sha256": "0" * 64, "code": "OTHER"}],
    [{"path": "x", "sha256": "0" * 64, "code": "DATA_FLYWAY_X"}] * 2,
])
def test_invalid_debt_files_block(tmp_path, entries):
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_DEBT_INVALID"):
        dfr.load_debt(debt_file(tmp_path, entries))


def test_repository_debt_lists_existing_rollbacks_only():
    debt = dfr.load_debt(ROOT / "pilot/orchestrator/data_rollback_debt.json")
    assert set(debt) <= {U1, U2}
    for path in debt:
        assert (ROOT / path).is_file()


def test_undo_mode_exits_zero_on_a_passing_cycle(monkeypatch, capsys):
    """Canary run: the cycle's "status": "PASS" overrode the verdict and a
    passing visible exited 1 (EXAM_REFERENCE_FAILS_VISIBLE)."""
    monkeypatch.setattr(dfr, "package", lambda pom: Path("app.jar"))
    monkeypatch.setattr(dfr, "component", lambda: {"build_file": "pom.xml", "migrations_root": MIGRATIONS})
    monkeypatch.setattr(dfr, "cycle", lambda jar, undo: {"undo": undo.name, "version": 1, "status": "PASS"})
    assert dfr.main(["--undo", U1]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"status": "DATA_FLYWAY_RESTART_PASS", "undo": "U1__sbx_b2b_login.sql", "version": 1}

    def fails(jar, undo):
        raise dfr.Failed("DATA_FLYWAY_U_HISTORY_NOT_REVERTED", "x")
    monkeypatch.setattr(dfr, "cycle", fails)
    assert dfr.main(["--undo", U1]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "DATA_FLYWAY_U_HISTORY_NOT_REVERTED"
    assert dfr.main(["--undo", V1]) == 1                      # never a migration or another folder
    assert json.loads(capsys.readouterr().out)["code"] == "DATA_FLYWAY_UNDO_INVALID"


def test_arguments(capsys):
    assert dfr.main(["--all"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "DATA_FLYWAY_ARGUMENTS_INVALID"
    assert dfr.main(["--undo", U2, "--debt", "x.json"]) == 1


# ------------------------------------------------------------------ the lint of the lot's rollbacks

def lint(tmp_path, name, body):
    path = tmp_path / ROLLBACKS / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, "utf-8")
    infra_validate._check_flyway_history(tmp_path, [f"{ROLLBACKS}/{name}"])


def test_lint_accepts_the_guarded_step_for_its_own_version(tmp_path):
    lint(tmp_path, "U3__sbx_mod.sql", "DROP TABLE t;\n" + STEP.format(n=3))
    lint(tmp_path, "U3__sbx_mod.sql", "drop table t;\ndo $$ begin if TO_REGCLASS('public.flyway_schema_history')"
         " is not null then delete from public.flyway_schema_history where version='3'; end if; end $$;")


@pytest.mark.parametrize("body,code", [
    ("DROP TABLE t;\n", "MISSING"),                                         # the req-1095 U2
    ("DROP TABLE t;\n-- " + STEP.format(n=3).replace("\n", " "), "MISSING"),  # only in a comment
    ("DELETE FROM flyway_schema_history WHERE version = '3';\n", "MISSING"),  # no guard
    ("DROP TABLE t;\n" + STEP.format(n=2), "INVALID"),                        # another version
    ("DROP TABLE t;\n" + STEP.format(n=3) + STEP.format(n=2), "INVALID"),
    ("DROP TABLE t;\n" + STEP.format(n=3) + "TRUNCATE flyway_schema_history;\n", "INVALID"),
])
def test_lint_rejects_a_missing_or_foreign_history_step(tmp_path, body, code):
    with pytest.raises(Exception, match="T3_DATA_ROLLBACK_FLYWAY_HISTORY_" + code):
        lint(tmp_path, "U3__sbx_mod.sql", body)


def test_lint_reads_only_the_lots_rollbacks(tmp_path, monkeypatch):
    """Owner decision: the integrated U1/U2 (known debt) never fail a lot."""
    seen = []
    monkeypatch.setattr(infra_validate, "_check_flyway_history", lambda root, names: seen.extend(names))
    monkeypatch.setattr(infra_validate, "policy", lambda: {"database": {"migration_directory": MIGRATIONS + "/"}})
    for rel, body in ((V2, "x"), (U2, "x"), (f"{MIGRATIONS}/V3__sbx_mod.sql", "x"),
                      (f"{ROLLBACKS}/U3__sbx_mod.sql", "x")):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(body, "utf-8")
    lot = [f"{MIGRATIONS}/V3__sbx_mod.sql", f"{ROLLBACKS}/U3__sbx_mod.sql"]
    infra_validate.check_data(tmp_path, lot, flyway_history=True)
    assert seen == [f"{ROLLBACKS}/U3__sbx_mod.sql"]
    seen.clear()
    infra_validate.check_data(tmp_path, lot)                  # "V2" lots: no lint
    assert seen == []


# ------------------------------------------------------------------ "V3" visible commands

def test_v3_lots_add_the_lint_and_the_restart_visible():
    v2 = generate_chain.acceptance("DATA", [V2, U2], data_chain=[V1])
    v3 = generate_chain.acceptance("DATA", [V2, U2], data_chain=[V1], data_flyway=True)
    assert [c["name"] for c in v3] == [*(c["name"] for c in v2), "data-flyway-restart-visible"]
    assert v3[0]["argv"] == ["lf-python", "pilot/orchestrator/infra_validate.py",
                             "--objects", "--flyway-history", "--check-data", V2, U2]
    assert v3[1:3] == v2[1:3]
    assert v3[3]["argv"] == ["lf-python", "pilot/orchestrator/data_flyway_restart.py", "--undo", U2]
    assert v3[3]["timeout_seconds"] == 900
    sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
    from programming_agent_runner.worker_spec import _acceptance_commands
    assert [c.name for c in _acceptance_commands(v3)] == [c["name"] for c in v3]


def test_planned_lots_choose_the_commands():
    lot = {"data_visible": "V3", "data_prior_migrations": [V1]}
    assert generate_chain.lot_data_flyway(lot) is True
    assert generate_chain.lot_data_flyway({**lot, "data_visible": "V2"}) is False


# ------------------------------------------------------------------ DATA canary

CANARY = ROOT / "pilot/orchestrator/fixtures/exam_canary/data"
# CHG-0901: the canary is self-contained. Its mutant is a frozen copy of the
# U1 integrated before STD-DB-08 (the bytes CHG-0871 recorded as known debt),
# kept in the fixture; the reference is that copy plus the guarded history
# step. Neither reads the live U1, which the route may fix (req-1226, V3).
FROZEN_U1_SHA256 = "d921ec6633302d9a97824dcea0c7ba56562bd1bd6528d8a78f0cfdc89c6f2f2e"


def test_canary_reference_follows_the_convention_and_its_mutant_is_the_frozen_u1(tmp_path):
    fixed = CANARY / "ref" / U1
    mutant = CANARY / "mut/rollback-no-history" / U1
    infra_validate._check_flyway_history(CANARY / "ref", [U1])
    assert hashlib.sha256(mutant.read_bytes()).hexdigest() == FROZEN_U1_SHA256
    assert fixed.read_text("utf-8").startswith(mutant.read_text("utf-8"))
    assert fixed.read_bytes() != mutant.read_bytes()
    with pytest.raises(Exception, match="T3_DATA_ROLLBACK_FLYWAY_HISTORY_MISSING"):
        infra_validate._check_flyway_history(CANARY / "mut/rollback-no-history", [U1])
    trace = json.loads((CANARY / "trace.json").read_text("utf-8"))
    assert "CANARY_DATA_ROLLBACK_HISTORY" in trace
    assert "CANARY_DATA_ROLLBACK_HISTORY" in (CANARY / "exam.py").read_text("utf-8")


@pytest.mark.parametrize("live", ["frozen", "fixed"])
def test_canary_overlay_does_not_depend_on_the_live_u1(tmp_path, live):
    """The canary's reference and mutant replace U1 whatever main holds: with
    main's U1 still in debt or already fixed by the route, the reference is
    the same file and passes the lint, and the mutant still fails it."""
    import shutil
    main = tmp_path / "main"
    (main / U1).parent.mkdir(parents=True)
    body = (CANARY / "mut/rollback-no-history" / U1).read_bytes()
    if live == "fixed":
        body = (CANARY / "ref" / U1).read_bytes()
    (main / U1).write_bytes(body)
    for overlay, ok in (("ref", True), ("mut/rollback-no-history", False)):
        tree = tmp_path / overlay.replace("/", "_")
        shutil.copytree(main, tree)
        shutil.copytree(CANARY / overlay, tree, dirs_exist_ok=True)
        assert (tree / U1).read_bytes() == (CANARY / overlay / U1).read_bytes()
        if ok:
            infra_validate._check_flyway_history(tree, [U1])
        else:
            with pytest.raises(Exception, match="T3_DATA_ROLLBACK_FLYWAY_HISTORY_MISSING"):
                infra_validate._check_flyway_history(tree, [U1])


def test_canary_data_lot_gets_the_v3_commands(tmp_path, monkeypatch):
    from pilot.orchestrator import exam_canary
    exam_canary.write_request(tmp_path, exam_canary.CANARIES["DATA"])
    template = next(tmp_path.rglob("req990003data1.task.json"))
    names = [c["name"] for c in json.loads(template.read_text("utf-8"))["task_spec"]["acceptance_commands"]]
    assert names == ["data-classpath-migrations", "data-migration-visible", "data-rollback-visible",
                     "data-flyway-restart-visible"]
    assert exam_canary.in_scope(["pilot/orchestrator/data_flyway_restart.py"])
