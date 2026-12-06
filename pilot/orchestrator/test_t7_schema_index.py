"""CHG-0795: schema index for DATA reuse, the T3_DATA_OBJECT_RECREATED gate
and the chained DATA visible commands. Offline: no database, no network.

Legacy receipts (no `schema_index`) keep their decisions and their chains
byte for byte; only new receipts get the schema-module EXTEND and the
chained visible commands.

CHG-0813: hermetic. Every test that reads the product (migrations, rollbacks,
code index, implemented registry, request packages) reads the tree of a fixed
main commit (fixture `pinned_product`, pilot/conftest.py), never the live
checkout: a legitimate request that adds V2 (req-1095, PR #1118) or any other
product file must not change these results. ROOT is only for importing code
and for the route's own catalogues.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))

from pilot.orchestrator import atomize, generate_chain, infra_validate, schema_index  # noqa: E402
from pilot.orchestrator import reuse_assessment as ra  # noqa: E402
from pilot.orchestrator.infra_lot import DependencyBlocked  # noqa: E402

MIGRATIONS = atomize._migrations_root()
V1 = MIGRATIONS + "/V1__sbx_b2b_login.sql"
U1 = str(Path(MIGRATIONS).parent.as_posix()) + "/rollback/U1__sbx_b2b_login.sql"
V2 = MIGRATIONS + "/V2__sbx_b2b_login.sql"
U2 = str(Path(MIGRATIONS).parent.as_posix()) + "/rollback/U2__sbx_b2b_login.sql"


def package(run, root):
    return json.loads((root / "pilot/runs" / run / "analysis.json").read_text("utf-8"))


def registry(root):
    return json.loads((root / "pilot/registry/implemented.json").read_text("utf-8"))


@pytest.fixture
def P(pinned_product):
    """The product tree at the pin (pilot/conftest.py PRODUCT_PIN): only V1."""
    return pinned_product[0]


def test_the_pin_holds_only_the_first_migration(P):
    """Precondition of every assertion below that names V1, U1, V2 or U2."""
    assert [m[2] for m in schema_index.migration_files(P, MIGRATIONS)] == [V1]
    assert (P / U1).is_file() and not (P / V2).exists() and not (P / U2).exists()


def data_rows(rows):
    return [r for r in rows if r["requirement_id"].startswith("REQ-") and "-DATA-" in r["requirement_id"]
            and not r["requirement_id"].endswith("-BACKEND")]


# ------------------------------------------------------------------ the index

def test_index_reads_the_objects_of_the_integrated_migration(P):
    found = schema_index.objects((P / V1).read_text("utf-8"))
    for item in ("table:sbx_b2b_accounts", "table:sbx_b2b_login_attempts", "table:sbx_b2b_sessions",
                 "index:sbx_b2b_login_attempts_email_normalized_created_at_idx",
                 "column:sbx_b2b_accounts.email", "function:sbx_b2b_touch_updated_at"):
        assert item in found


def test_index_ignores_comments_literals_and_function_bodies():
    sql = ("-- CREATE TABLE commented (id int);\n/* CREATE TABLE blocked (id int); */\n"
           "CREATE FUNCTION f() RETURNS void AS $body$ BEGIN CREATE TABLE inner_t (id int); END $body$"
           " LANGUAGE plpgsql;\nINSERT INTO x VALUES ('CREATE TABLE quoted (id int);');\n"
           "CREATE TABLE real_t (id int, CONSTRAINT real_t_pk PRIMARY KEY (id));")
    assert schema_index.objects(sql) == ["column:real_t.id", "constraint:real_t.real_t_pk",
                                         "function:f", "table:real_t"]


def test_recreated_objects_are_tables_and_undropped_indexes_only(P):
    prior = [(P / V1).read_text("utf-8")]
    assert schema_index.recreated(prior, "CREATE TABLE IF NOT EXISTS sbx_b2b_accounts (id int);") == [
        "table:sbx_b2b_accounts"]
    assert schema_index.recreated(prior, "CREATE INDEX IF NOT EXISTS sbx_b2b_accounts_lower_idx "
                                         "ON sbx_b2b_accounts (email);") == ["index:sbx_b2b_accounts_lower_idx"]
    extend = ("ALTER TABLE sbx_b2b_accounts ADD COLUMN locked_until timestamptz;\n"
              "DROP INDEX IF EXISTS sbx_b2b_accounts_lower_idx;\n"
              "CREATE UNIQUE INDEX sbx_b2b_accounts_lower_idx ON sbx_b2b_accounts (lower(email));\n"
              "CREATE OR REPLACE FUNCTION sbx_b2b_touch_updated_at() RETURNS trigger AS $$ BEGIN "
              "RETURN NEW; END $$ LANGUAGE plpgsql;\nCREATE TABLE sbx_b2b_lockouts (id bigint);")
    assert schema_index.recreated(prior, extend) == []


def test_module_files_are_the_migration_and_its_rollback_with_sha(P):
    files = schema_index.module_files(P, MIGRATIONS, "sbx-b2b-login")
    assert [f["path"] for f in files] == [V1, U1]
    assert schema_index.module_files(P, MIGRATIONS, "otro-modulo") == []


# ------------------------------------------------------------------ T7 reuse

BASE = "b" * 40
SCHEMA = {"version": ra.SCHEMA_INDEX_VERSION, "base_commit": BASE}


def test_without_the_version_reuse_is_byte_identical_and_has_no_schema_key(P):
    reqs = data_rows(package("req-619", P)["requirements"])
    legacy = ra.assess(ra.index(P), reqs, registry=registry(P), root=P)
    assert "schema_index" not in legacy
    schema = ra.assess(ra.index(P), reqs, registry=registry(P), root=P, schema_index=SCHEMA)
    assert schema.pop("schema_index") == SCHEMA
    # Registered DATA rules stay REUSE_AS_IS: the index only replaces BUILD_NEW.
    assert schema == legacy


def test_new_data_rule_of_an_existing_module_is_extend_not_build_new(P):
    reqs = data_rows(package("req-619", P)["requirements"])
    new = dict(reqs[0], requirement_id="REQ-SBX-B2B-R-DATA-LOCKOUT",
               source_requirement_id="SBX-B2B-R-DATA-LOCKOUT")
    other = dict(new, requirement_id="REQ-SBX-B2B-X-DATA-AUDIT",
                 source_requirement_id="SBX-B2B-X-DATA-AUDIT", scope_id="SBX-AUDIT-TRAIL-DATA")
    legacy = ra.assess(ra.index(P), [new, other], registry=registry(P), root=P)
    assert [r["decision"] for r in legacy["obligations"]] == ["BUILD_NEW", "BUILD_NEW"]
    rows = ra.assess(ra.index(P), [new, other], registry=registry(P), root=P,
                     schema_index=SCHEMA)["obligations"]
    assert rows[0]["decision"] == "EXTEND" and rows[0]["write_paths"] == []
    assert rows[0]["evidence"]["kind"] == "schema_module"
    assert rows[0]["evidence"]["key"] == "sbx-b2b-login"
    assert rows[0]["evidence"]["migrations"] == [V1]
    assert "table:sbx_b2b_accounts" in rows[0]["evidence"]["objects"]
    assert [c["path"] for c in rows[0]["reuse_context"]] == [V1, U1]
    assert rows[1]["decision"] == "BUILD_NEW"          # a module without migration


@pytest.mark.parametrize("value", [
    {"version": "T7_SCHEMA_INDEX_V9", "base_commit": BASE},
    {"version": ra.SCHEMA_INDEX_VERSION},
    {"version": ra.SCHEMA_INDEX_VERSION, "base_commit": "main"},
    "T7_SCHEMA_INDEX_V1",
])
def test_unknown_or_incomplete_schema_index_blocks(value, P):
    with pytest.raises(ra.ReuseBlocked, match="ESQUEMA_VERSION"):
        ra.assess(ra.index(P), [], registry=registry(P), root=P, schema_index=value)


def test_legacy_receipts_have_no_schema_index(P):
    for run in ("req-391", "req-619"):
        assert ra.stored_schema_index(P, run) == (True, None)
    assert ra.stored_schema_index(P, "req-no-existe-0795") == (False, None)


def test_pending_registry_notice_is_informative(P):
    reg = registry(P)
    assert ra.pending_data_registry(P, reg) == []
    early = {**reg, "entries": [e for e in reg["entries"]
                                if not any(f.get("path") == V1 for f in e.get("files", []))]}
    assert ra.pending_data_registry(P, early) == [V1]


def test_chg0788_open_finding_still_annotates_a_data_row_of_an_existing_module(P):
    """Combined case: the schema step runs before the open-finding policy. A
    BACKEND defect of the same rule leaves the DATA row as the schema EXTEND
    (a new migration; the integrated one read-only) annotated as before."""
    reqs = data_rows(package("req-619", P)["requirements"])
    new = dict(reqs[0], requirement_id="REQ-SBX-B2B-R-DATA-LOCKOUT",
               source_requirement_id="SBX-B2B-R-DATA-LOCKOUT")
    backend = "apps/time-service/src/main/java/lf/sandbox/time/x/XController.java"
    policy = {"version": ra.FINDING_POLICY_VERSION, "cutoff_commit": "a" * 40, "reports": {},
              "closed": [], "informed": [],
              "open_defects": [{"finding": "req-1:F-LOCK", "rule_code": "SBX-B2B-R-DATA-LOCKOUT",
                                "file": backend, "area": "BACKEND"},
                               {"finding": "req-1:F-USER", "rule_code": reqs[0]["source_requirement_id"],
                                "file": backend, "area": "BACKEND"}]}
    out = ra.assess(ra.index(P), [new, reqs[0]], registry=registry(P), root=P,
                    finding_policy=policy, schema_index=SCHEMA)
    extend, reused = out["obligations"]
    assert extend["decision"] == "EXTEND" and extend["evidence"]["kind"] == "schema_module"
    assert extend["reason"] == "HALLAZGO_ABIERTO_DATA_SOLO_LECTURA"
    assert extend["evidence"]["open_findings"] == ["req-1:F-LOCK"]
    assert reused["decision"] == "REUSE_AS_IS" and reused["write_paths"] == []
    assert reused["reason"] == "HALLAZGO_ABIERTO_DATA_SOLO_LECTURA"
    assert out["schema_index"] == SCHEMA and out["finding_policy"] == policy


# ------------------------------------------------------------------ atomize and planning

def test_schema_module_extend_routes_a_new_migration_like_build_new(P, tmp_path, monkeypatch):
    pkg = package("req-619", P)
    receipt = json.loads((P / "pilot/runs/req-619/reuse_assessment.json").read_text("utf-8"))
    # atomize._next_version also counts the migrations of the code checkout
    # (atomize.HERE.parents[1]), not only of `root`: point that checkout at
    # an empty tree so only the pinned migrations (V1) count. sys.path is
    # restored because _migrations_root() prepends HERE.parents[1].
    monkeypatch.setattr(atomize, "HERE", tmp_path / "no-checkout/pilot/orchestrator")
    monkeypatch.setattr(sys, "path", list(sys.path))
    by_id = {r["requirement_id"]: r for r in pkg["requirements"]}
    schema = copy.deepcopy(receipt)
    schema["obligations"] = [ra._apply_schema_index(copy.deepcopy(o), by_id[o["requirement_id"]], P)
                             for o in schema["obligations"]]
    schema["schema_index"] = SCHEMA
    assert [o["evidence"]["kind"] for o in data_rows(schema["obligations"])] == ["schema_module"] * 3

    def data_atom(reuse):
        atoms = atomize.atomize(copy.deepcopy(pkg), P, "0" * 40, run="req-619", reuse_assessment=reuse)
        return next(a for a in atoms["atoms"] if a["area"] == "DATA")
    assert data_atom(schema)["paths"] == data_atom(receipt)["paths"] == [V2, U2]


V3 = MIGRATIONS + "/V3__sbx_b2b_audit.sql"
U3 = str(Path(MIGRATIONS).parent.as_posix()) + "/rollback/U3__sbx_b2b_audit.sql"


def test_planning_fixes_the_prior_migrations_only_for_indexed_receipts(tmp_path, P):
    from pilot.orchestrator import plan_lots
    lots = [{"id": "S-B", "area": "BACKEND", "write_paths": ["x.java"]},
            {"id": "S-D2", "area": "DATA", "write_paths": [V2, U2]},
            {"id": "S-D3", "area": "DATA", "write_paths": [V3, U3]}]
    assert plan_lots._data_visible_lots(tmp_path, lots, P) is lots          # no receipt
    (tmp_path / "reuse_assessment.json").write_text(json.dumps(
        {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": []}), "utf-8")
    assert plan_lots._data_visible_lots(tmp_path, lots, P) is lots          # legacy receipt
    (tmp_path / "reuse_assessment.json").write_text(json.dumps(
        {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": [], "schema_index": SCHEMA}), "utf-8")
    out = plan_lots._data_visible_lots(tmp_path, lots, P)
    assert out[0] == lots[0]
    assert out[1] == {**lots[1], "data_visible": "V2", "data_prior_migrations": [V1]}
    assert out[2] == {**lots[2], "data_visible": "V2", "data_prior_migrations": [V1, V2]}
    assert "data_visible" not in lots[1]                                    # input untouched


# ------------------------------------------------------------------ visible commands

def test_legacy_data_acceptance_is_unchanged():
    assert generate_chain.acceptance("DATA", [V2, U2]) == [
        {"name": "data-classpath-migrations",
         "argv": ["lf-python", "pilot/orchestrator/infra_validate.py", "--check-data", V2, U2],
         "timeout_seconds": 600, "max_output_bytes": 32000},
        {"name": "data-migration-visible", "argv": ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-f", V2],
         "timeout_seconds": 180, "max_output_bytes": 32000}]


def test_published_data_templates_are_the_legacy_commands(P):
    for run, task, paths in (("req-391", "req391data2", [V1, U1]), ("req-619", "req619data1", [V2, U2])):
        template = json.loads((P / "pilot/runs" / run / "templates" / (task + ".task.json"))
                              .read_text("utf-8"))
        assert template["task_spec"]["acceptance_commands"] == generate_chain.acceptance("DATA", paths)
        lots = json.loads((P / "pilot/runs" / run / "lots.json").read_text("utf-8"))["lots"]
        assert not any("data_visible" in lot for lot in lots)


PREFIX = ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-1",
          "-c", generate_chain.DATA_VISIBLE_GUARD,
          "-c", "DROP SCHEMA IF EXISTS public CASCADE", "-c", "CREATE SCHEMA public"]


def test_v2_data_acceptance_is_the_owner_argv():
    commands = generate_chain.acceptance("DATA", [V2, U2], data_chain=[V1])
    assert [c["name"] for c in commands] == ["data-classpath-migrations", "data-migration-visible",
                                             "data-rollback-visible"]
    assert commands[0]["argv"] == ["lf-python", "pilot/orchestrator/infra_validate.py",
                                   "--objects", "--check-data", V2, U2]
    assert commands[1]["argv"] == [*PREFIX, "-f", V1, "-f", V2]
    assert commands[2]["argv"] == [*PREFIX, "-f", V1, "-f", V2, "-f", U2, "-f", V2]
    assert commands[1]["timeout_seconds"] == commands[2]["timeout_seconds"] == 180
    # The first migration of a module: no prior chain.
    assert generate_chain.acceptance("DATA", [V1, U1], data_chain=[])[1]["argv"] == [*PREFIX, "-f", V1]
    # The vendored Worker schema accepts the commands (argv bounds, secret scan).
    sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
    from programming_agent_runner.worker_spec import _acceptance_commands
    assert [c.name for c in _acceptance_commands(commands)] == [c["name"] for c in commands]


@pytest.mark.parametrize("paths,chain", [
    ([V2], [V1]),                                  # no rollback
    ([V2, U2], [V2]),                              # its own migration in the chain
    ([V2, U2], [V3]),                              # a later version
    ([V3, U3], [V2, V1]),                          # not in version order
    ([V2, U2], ["db/migration/V1__x.sql"]),        # outside the migrations root
    ([V2, U2], None),
])
def test_v2_chain_is_validated(paths, chain):
    with pytest.raises(ValueError, match="T3_DATA_"):
        generate_chain.data_chain_paths(paths, chain)


def test_lot_data_chain_is_strict():
    assert generate_chain.lot_data_chain({"data_visible": "V2", "data_prior_migrations": [V1]}) == [V1]
    for lot in ({"data_visible": "V3", "data_prior_migrations": [V1]}, {"data_visible": "V2"}):
        with pytest.raises(ValueError, match="T3_DATA_CHAIN_INVALID"):
            generate_chain.lot_data_chain(lot)


def test_v2_visible_never_targets_another_database(monkeypatch):
    """Owner condition 2: the reset prefix only runs on the job's disposable
    database. The argv carries no connection option (libpq takes them from
    the PG* that worker_db_env derives from the validated DB_URL only), and
    the guard is the first statement: before any DROP, it aborts the whole
    transaction outside pilot/lf_ci, role pilot, or over a Unix socket."""
    for command in generate_chain.acceptance("DATA", [V2, U2], data_chain=[V1])[1:]:
        argv = command["argv"]
        for token in argv:
            assert not token.startswith(("-h", "-p", "-U", "-d", "--host", "--port", "--username",
                                         "--dbname"))
            assert "host=" not in token and "postgres://" not in token and "postgresql://" not in token
        assert argv[4:7] == ["-1", "-c", generate_chain.DATA_VISIBLE_GUARD]
        assert argv.index(generate_chain.DATA_VISIBLE_GUARD) < argv.index("DROP SCHEMA IF EXISTS public CASCADE")
    guard = generate_chain.DATA_VISIBLE_GUARD
    assert "current_database() NOT IN ('pilot','lf_ci')" in guard
    assert "current_user <> 'pilot'" in guard and "inet_server_addr() IS NULL" in guard
    assert "RAISE EXCEPTION" in guard
    from pilot.worker_v08 import worker_db_env
    monkeypatch.setenv("DB_USERNAME", "pilot")
    monkeypatch.setenv("DB_PASSWORD", "job-only")
    for url in ("jdbc:postgresql://10.0.0.5:5432/pilot", "jdbc:postgresql://db.example.test:5432/pilot",
                "jdbc:postgresql://127.0.0.1:5433/pilot"):
        monkeypatch.setenv("DB_URL", url)
        with pytest.raises(ValueError, match="WORKER_DB_URL_UNTRUSTED"):
            worker_db_env._approved_environment()
    monkeypatch.setenv("DB_URL", "jdbc:postgresql://127.0.0.1:5432/pilot")
    _, pg = worker_db_env._approved_environment()
    assert (pg["PGHOST"], pg["PGPORT"], pg["PGDATABASE"]) == ("127.0.0.1", "5432", "pilot")


def lot_root(tmp_path, v2_sql, pinned):
    for rel in (V1, U1):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pinned / rel, tmp_path / rel)
    (tmp_path / V2).write_text(v2_sql, "utf-8")
    (tmp_path / U2).write_text("ALTER TABLE sbx_b2b_accounts DROP COLUMN IF EXISTS locked_until;\n", "utf-8")
    return tmp_path


def test_gate_in_check_data_denies_recreating_an_integrated_table(tmp_path, P):
    root = lot_root(tmp_path, "CREATE TABLE IF NOT EXISTS sbx_b2b_accounts (id bigint);\n", P)
    with pytest.raises(DependencyBlocked, match="T3_DATA_OBJECT_RECREATED:table:sbx_b2b_accounts"):
        infra_validate.check_data(root, [V2, U2], objects=True)
    # Without --objects (every lot planned before CHG-0795) check_data is as before.
    assert infra_validate.check_data(root, [V2, U2]) is True


def test_gate_accepts_an_extension_of_the_schema(tmp_path, P):
    root = lot_root(tmp_path, "ALTER TABLE sbx_b2b_accounts ADD COLUMN locked_until timestamptz;\n", P)
    assert infra_validate.check_data(root, [V2, U2], objects=True) is True
    # The first migration of a module has nothing earlier to recreate.
    assert infra_validate.check_data(root, [V1, U1], objects=True) is True


def test_gate_cli_flag(tmp_path, monkeypatch, capsys, P):
    root = lot_root(tmp_path, "CREATE TABLE sbx_b2b_sessions (id bigint);\n", P)
    monkeypatch.setattr(sys, "argv", ["infra_validate.py", "--root", str(root), "--objects",
                                      "--check-data", V2, U2])
    assert infra_validate.main() == 2
    assert "T3_DATA_OBJECT_RECREATED:table:sbx_b2b_sessions" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["infra_validate.py", "--root", str(root), "--check-data", V2, U2])
    assert infra_validate.main() == 0


# ------------------------------------------------------------------ registration (E5)

def test_registration_classifies_the_configured_migration_and_rollback_as_data():
    from pilot.worker_v08 import register_task_context as rtc
    assert rtc.classify_path(V2) == "DATA"
    assert rtc.classify_path(U2) == "DATA"
    bad = MIGRATIONS + "/U2__sbx_b2b_login.sql"
    try:
        assert rtc.classify_path(bad) != "DATA"
    except rtc.ContextBlocked:
        pass


# ------------------------------------------------------------------ EKB catalogue (E4)

def test_catalogue_entries_are_route_only():
    sys.path.insert(0, str(ROOT / "pilot/ekb"))
    import route_ekb as r
    catalog = json.loads((ROOT / "pilot/ekb/route_error_catalog.json").read_text("utf-8"))["entries"]
    for code in ("T3_DATA_OBJECT_RECREATED", "REUTILIZACION_HALLAZGO_DATA_SIN_LOTE"):
        assert r._valid_tags(catalog[code]["aplicabilidad"])
        assert catalog[code]["aplicabilidad"]["role"] == ["Route"]
        assert r.route_code(code) not in r.select_codes(catalog, r.lot_profile("DATA", []))


# CHG-0813: main at Merge PR #560 (24/11/2026): V1 and U1 already on main,
# the implemented registry does not list them yet (CP3.6 registered them in
# PR #644). The real lagging-registry case, frozen.
LAGGING_REGISTRY_PIN = "1c6d8cca14b3cf0e20be32f2c56672d8884eeefc"


@pytest.mark.parametrize("pin", ["product", "lagging-registry"])
def test_pg06_source_view_materializes_the_data_migrations(tmp_path, monkeypatch, pinned_product, pin):
    """CHG-0795: PG-06 replays a sealed receipt with schema_index over its
    historical source view, which must hold the migrations and rollbacks even
    when the CP3.6 registry does not list them yet (the lagging-registry case).
    CHG-0813: over two fixed commits, never HEAD (whose migrations change with
    every legitimate DATA request)."""
    import subprocess
    from pilot.orchestrator import pg06_baseline
    root = Path(__file__).resolve().parents[2]
    sha = pinned_product[1] if pin == "product" else LAGGING_REGISTRY_PIN
    ledger = subprocess.run(["git", "show", f"{sha}:pilot/registry/implemented.json"], cwd=root,
                            capture_output=True, text=True, check=True).stdout
    assert ("V1__sbx_b2b_login.sql" in ledger) is (pin == "product")      # the case is real
    real_run = pg06_baseline.subprocess.run

    def run(argv, *args, **kwargs):
        # Only the view's own git metadata (git init, alternates refs) is
        # skipped: this test checks the materialized files.
        if str(tmp_path) in [str(a) for a in argv]:
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(pg06_baseline.subprocess, "run", run)
    pg06_baseline._historical_source_view(root, sha, tmp_path)
    monkeypatch.setattr(pg06_baseline.subprocess, "run", real_run)
    migration = "apps/time-service/src/main/resources/db/migration/V1__sbx_b2b_login.sql"
    rollback = "apps/time-service/src/main/resources/db/rollback/U1__sbx_b2b_login.sql"
    for rel in (migration, rollback):
        assert (tmp_path / rel).read_bytes() == subprocess.run(
            ["git", "show", f"{sha}:{rel}"], cwd=root, capture_output=True, check=True).stdout
    assert [m[2] for m in schema_index.migration_files(tmp_path, str(Path(migration).parent.as_posix()))] \
        == [migration]
