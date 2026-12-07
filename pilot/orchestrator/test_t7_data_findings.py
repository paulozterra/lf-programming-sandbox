"""CHG-0873: a DATA finding on an integrated rollback reopens its rule as a DATA lot.

Hermetic: a fixed git tree in tmp_path (no network, no gh, no database).
- A DEFECT on a rollback U<n> of the configured rollback folder, whose
  migration V<n> is integrated, reopens the rule: DATA EXTEND writing only
  that U, with the V read-only context.
- A DEFECT on an integrated migration V<n> stops with its own code.
- Planning, the generated visible commands and the classpath lint accept a
  lot that only rewrites an integrated rollback.
- Parity: the BACKEND and FRONTEND findings of req-186, req-286 and req-1005
  give exactly the decisions of main before this change (golden).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot.orchestrator import generate_chain, infra_validate, plan_lots  # noqa: E402
from pilot.orchestrator.reuse_assessment import (  # noqa: E402
    FINDING_POLICY_VERSION, ReuseBlocked, _apply_open_findings, collect_findings,
    finding_areas, finding_policy)

MIGRATIONS = "apps/time-service/src/main/resources/db/migration"
ROLLBACKS = "apps/time-service/src/main/resources/db/rollback"
V1, U1 = f"{MIGRATIONS}/V1__sbx_x.sql", f"{ROLLBACKS}/U1__sbx_x.sql"
V2, U2 = f"{MIGRATIONS}/V2__sbx_y.sql", f"{ROLLBACKS}/U2__sbx_y.sql"
ORPHAN = f"{ROLLBACKS}/U7__sbx_gone.sql"           # no integrated V7
OTHER_DATA = "apps/time-service/src/main/resources/db/notes.sql"
RULES = {"SBX-Y-R-DATA", "SBX-Y-R-OTHER"}
PARITY = ROOT / "pilot/orchestrator/fixtures/t7_findings_parity"


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _commit(root: Path) -> str:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "c"], cwd=root, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _finding(fid, rule, file, kind="DEFECT"):
    return {"id": fid, "kind": kind, "status": "CONFIRMED", "code": "RULE:" + rule,
            "location": {"file": file, "start_line": 1}}


def _report(root: Path, request: str, findings):
    _write(root, f"pilot/runs/{request}/audit/report.json",
           json.dumps({"schema_version": "X", "findings": findings}))


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    for rel in (V1, U1, V2, U2, ORPHAN, OTHER_DATA):
        _write(tmp_path, rel, "-- " + rel + "\n")
    _write(tmp_path, "pilot/registry/finding_closures.json",
           json.dumps({"schema_version": "T7_FINDING_CLOSURES_V1", "closures": []}))
    return tmp_path


def _sha(root, rel):
    return hashlib.sha256((root / rel).read_bytes()).hexdigest()


# ------------------------------------------------------------------ T7 policy

def test_finding_on_an_integrated_rollback_reopens_its_rule(repo):
    _report(repo, "req-1", [_finding("F-U", "SBX-Y-R-DATA", U2)])
    collected = collect_findings(repo, _commit(repo), "req-9")
    assert [(d["area"], d["problem"]) for d in collected["defects"]] == [("DATA", None)]
    assert finding_areas(collected) == [{"rule_code": "SBX-Y-R-DATA", "area": "DATA"}]
    policy, notes = finding_policy(collected, RULES)
    assert notes == []
    assert policy["open_defects"] == [{"finding": "req-1:F-U", "rule_code": "SBX-Y-R-DATA",
                                       "file": U2, "area": "DATA"}]


@pytest.mark.parametrize("file,code", [
    (V2, "REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE"),   # Flyway validates its checksum
    (ORPHAN, "REUTILIZACION_HALLAZGO_DATA_SIN_LOTE"),           # no integrated migration
    (OTHER_DATA, "REUTILIZACION_HALLAZGO_DATA_SIN_LOTE"),       # neither a V nor a U
])
def test_other_data_findings_stop_with_a_typed_code(repo, file, code):
    _report(repo, "req-1", [_finding("F-X", "SBX-Y-R-DATA", file)])
    collected = collect_findings(repo, _commit(repo), "req-9")
    with pytest.raises(ReuseBlocked, match="^" + code + ":req-1:F-X$"):
        finding_policy(collected, RULES)
    assert finding_areas(collected) == []


def test_data_finding_of_another_rule_is_only_a_note(repo):
    _report(repo, "req-1", [_finding("F-U", "SBX-Y-R-DATA", U2),
                            _finding("F-V", "SBX-Y-R-DATA", V2)])
    collected = collect_findings(repo, _commit(repo), "req-9")
    policy, notes = finding_policy(collected, {"SBX-OTHER-R-X"})
    assert policy["open_defects"] == []
    assert notes == ["HALLAZGO_FUERA_DEL_PEDIDO:req-1:F-U:SBX-Y-R-DATA",
                     "HALLAZGO_FUERA_DEL_PEDIDO:req-1:F-V:SBX-Y-R-DATA:"
                     "REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE"]


def _policy(*defects):
    return {"version": FINDING_POLICY_VERSION, "cutoff_commit": "a" * 40, "reports": {},
            "closed": [], "informed": [],
            "open_defects": [{"finding": f, "rule_code": r, "file": p, "area": a}
                             for f, r, p, a in defects]}


def _row(rid, decision, path=None, context=()):
    return {"requirement_id": rid, "decision": decision, "path": path,
            "sha256": None if path is None else "0" * 64, "write_paths": [],
            "evidence": {"kind": "registered_rule", "key": rid[4:]},
            "reuse_context": [{"path": p, "sha256": "0" * 64} for p in context]}


def test_reused_data_row_extends_only_the_rollback_and_keeps_its_migration_read_only(repo):
    row = _row("REQ-SBX-Y-R-DATA", "REUSE_AS_IS", V2, [V2, U2])
    out = _apply_open_findings(row, {"source_requirement_id": "SBX-Y-R-DATA",
                                     "execution_area": "DATA"},
                               _policy(("req-1:F-U", "SBX-Y-R-DATA", U2, "DATA")), repo)
    assert out["decision"] == "EXTEND" and out["write_paths"] == [U2]
    assert out["path"] == U2 and out["sha256"] == _sha(repo, U2)
    assert out["reuse_context"] == [{"path": V2, "sha256": _sha(repo, V2)}]
    assert out["evidence"]["kind"] == "open_audit_finding"
    assert out["evidence"]["findings"] == ["req-1:F-U"]
    # Never a new migration, never another rollback.
    assert not any(p.startswith(MIGRATIONS) for p in out["write_paths"])
    assert U1 not in out["write_paths"]


def test_data_row_with_findings_only_elsewhere_stays_read_only(repo):
    backend = "apps/time-service/src/main/java/lf/sandbox/time/y/YService.java"
    _write(repo, backend, "class YService {}\n")
    row = _row("REQ-SBX-Y-R-DATA", "REUSE_AS_IS", V2, [V2, U2])
    out = _apply_open_findings(row, {"source_requirement_id": "SBX-Y-R-DATA",
                                     "execution_area": "DATA"},
                               _policy(("req-1:F-B", "SBX-Y-R-DATA", backend, "BACKEND")), repo)
    assert out["decision"] == "REUSE_AS_IS" and out["write_paths"] == []
    assert out["reason"] == "HALLAZGO_ABIERTO_DATA_SOLO_LECTURA"


def test_a9_accepts_a_data_finding_area_and_is_identical_for_other_rules(tmp_path):
    from analysis.host.run_a1_a9_fixture import run_f4
    base = run_f4(tmp_path / "a")["package"]
    assert run_f4(tmp_path / "b", finding_areas=[
        {"rule_code": "SBX-NOT-IN-REQUEST", "area": "DATA"}])["package"] == base


# ------------------------------------------------------------------ planning and chain

def _plan_root(tmp_path):
    for rel in (V1, U1, V2, U2):
        _write(tmp_path, rel, "-- " + rel + "\n")
    folder = tmp_path / "pilot/runs/req-9"
    folder.mkdir(parents=True)
    (folder / "reuse_assessment.json").write_text(json.dumps(
        {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": [],
         "schema_index": {"version": "x", "base_commit": "a" * 40}}), "utf-8")
    return folder


def test_plan_gives_a_rollback_only_lot_its_integrated_migration(tmp_path):
    folder = _plan_root(tmp_path)
    lots = [{"id": "SOL-1", "area": "DATA", "write_paths": [U2]},
            {"id": "SOL-2", "area": "BACKEND", "write_paths": ["x.java"]}]
    out = plan_lots._data_visible_lots(folder, lots, tmp_path)
    assert out[0] == {"id": "SOL-1", "area": "DATA", "write_paths": [U2], "data_visible": "V3",
                      "data_prior_migrations": [V1], "data_lot_migration": V2}
    assert out[1] == lots[1]


def test_plan_of_a_new_migration_is_unchanged(tmp_path):
    folder = _plan_root(tmp_path)
    v3, u3 = f"{MIGRATIONS}/V3__sbx_z.sql", f"{ROLLBACKS}/U3__sbx_z.sql"
    out = plan_lots._data_visible_lots(folder, [{"id": "SOL-1", "area": "DATA",
                                                 "write_paths": [v3, u3]}], tmp_path)
    assert out[0]["data_prior_migrations"] == [V1, V2] and "data_lot_migration" not in out[0]


@pytest.mark.parametrize("paths", [
    [U2, U1],                                  # two rollbacks
    [U2, "apps/time-service/src/main/java/X.java"],
    [f"{ROLLBACKS}/U8__sbx_none.sql"],         # no integrated V8
])
def test_plan_rejects_other_rollback_lots(tmp_path, paths):
    folder = _plan_root(tmp_path)
    with pytest.raises(plan_lots.PlanningBlocked, match="T3_DATA_CHAIN_INVALID"):
        plan_lots._data_visible_lots(folder, [{"id": "SOL-1", "area": "DATA",
                                               "write_paths": paths}], tmp_path)


def test_visible_commands_of_a_rollback_only_lot():
    cmds = generate_chain.acceptance("DATA", [U2], data_chain=[V1], data_flyway=True,
                                     data_migration=V2)
    assert [c["name"] for c in cmds] == ["data-classpath-migrations", "data-migration-visible",
                                         "data-rollback-visible", "data-flyway-restart-visible"]
    assert cmds[0]["argv"][-3:] == [V2, "--check-data", U2] and "--flyway-history" in cmds[0]["argv"]
    assert cmds[0]["argv"][-4] == "--lot-migration"
    files = lambda argv: [argv[i + 1] for i, a in enumerate(argv) if a == "-f"]
    assert files(cmds[1]["argv"]) == [V1, V2]
    assert files(cmds[2]["argv"]) == [V1, V2, U2, V2]
    assert cmds[3]["argv"][-2:] == ["--undo", U2]
    # Without data_migration the generated commands are those of before.
    plain = generate_chain.acceptance("DATA", [f"{MIGRATIONS}/V3__sbx_z.sql",
                                               f"{ROLLBACKS}/U3__sbx_z.sql"],
                                      data_chain=[V1, V2], data_flyway=True)
    assert files(plain[1]["argv"]) == [V1, V2, f"{MIGRATIONS}/V3__sbx_z.sql"]
    assert "--lot-migration" not in plain[0]["argv"]


@pytest.mark.parametrize("paths,migration", [
    ([U2], V1),                                       # another version
    ([U2, f"{MIGRATIONS}/V3__sbx_z.sql"], V2),        # the lot also writes a migration
    ([U2], "db/V2__sbx_y.sql"),                       # outside the migrations root
])
def test_visible_commands_reject_a_mismatched_integrated_migration(paths, migration):
    with pytest.raises(ValueError, match="T3_DATA_MIGRATIONS_MISSING"):
        generate_chain.data_chain_paths(paths, [V1], migration)


def test_generated_template_passes_data_migration_only_when_planned():
    lot = {"data_visible": "V3", "data_prior_migrations": [V1], "data_lot_migration": V2}
    assert generate_chain.lot_data_migration(lot) == V2
    assert generate_chain.lot_data_migration({"data_visible": "V3"}) is None


def test_lint_accepts_a_rollback_paired_with_its_integrated_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(infra_validate, "policy",
                        lambda: {"database": {"migration_directory": MIGRATIONS + "/"}})
    for rel in (V1, V2, U2):
        _write(tmp_path, rel, "x")
    assert infra_validate.check_data(tmp_path, [U2], lot_migration=V2) is True
    # Without the named integrated migration a lone rollback stays unpaired (as before).
    with pytest.raises(Exception, match="T3_DATA_ROLLBACK_UNPAIRED"):
        infra_validate.check_data(tmp_path, [U2])
    for paths, migration in (([U2], V1),                      # another version
                             ([V2, U2], V2),                  # the lot also writes a migration
                             ([U2], "db/V2__sbx_y.sql")):      # outside the migrations root
        with pytest.raises(Exception, match="T3_DATA_ROLLBACK_UNPAIRED"):
            infra_validate.check_data(tmp_path, paths, lot_migration=migration)
    (tmp_path / V2).unlink()
    with pytest.raises(Exception, match="T3_DATA_ROLLBACK_UNPAIRED"):
        infra_validate.check_data(tmp_path, [U2], lot_migration=V2)


# ------------------------------------------------------------------ parity (golden on main)

def parity_outputs(root: Path) -> dict:
    """Decisions of every real BACKEND/FRONTEND finding of req-186, req-286 and
    req-1005 on a fixed tree: collection, policy and the reopened row."""
    data = json.loads((PARITY / "findings.json").read_text("utf-8"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    _write(root, "pilot/registry/finding_closures.json",
           json.dumps({"schema_version": "T7_FINDING_CLOSURES_V1", "closures": []}))
    by_request = {}
    for f in data["findings"]:
        if f["kind"] == "DEFECT":
            _write(root, f["file"], "// " + f["file"] + "\n")
        by_request.setdefault(f["request"], []).append(
            {"id": f["id"], "kind": f["kind"], "status": "CONFIRMED", "code": f["code"],
             "location": {"file": f["file"], "start_line": 1}})
    for request, findings in by_request.items():
        _report(root, request, findings)
    collected = collect_findings(root, _commit(root), "req-9")
    rules = sorted({f["code"][5:] for f in data["findings"]})
    policy, notes = finding_policy(collected, rules)
    rows = {}
    for d in policy["open_defects"]:
        for decision, path in (("REUSE_AS_IS", d["file"]), ("BUILD_NEW", None)):
            row = _row("REQ-" + d["rule_code"], decision, path, [d["file"]] if path else [])
            out = _apply_open_findings(row, {"source_requirement_id": d["rule_code"],
                                             "execution_area": d["area"]}, policy, root)
            rows[d["finding"] + "|" + decision] = out
    strip = lambda c: {k: v for k, v in c.items() if k != "cutoff_commit"}
    return {"defects": collected["defects"], "informed": collected["informed"],
            "policy": strip(policy), "notes": notes, "rows": rows}


def test_backend_and_frontend_findings_keep_their_decisions(tmp_path):
    golden = json.loads((PARITY / "golden.json").read_text("utf-8"))
    assert parity_outputs(tmp_path) == golden


# ------------------------------------------------------------------ "modifica" with only the reopened DATA rule

def _modify_package():
    scopes = {"S-DATA": "DATA", "S-BACKEND": "BACKEND", "S-FRONTEND": "FRONTEND"}
    reqs = [("REQ-SBX-Y-R-DATA", "S-DATA"), ("REQ-SBX-Y-R-OTHER", "S-DATA"),
            ("REQ-SBX-Y-R-API", "S-BACKEND"), ("REQ-SBX-Y-R-UI", "S-FRONTEND")]
    return {
        "classification": {"implementation_state": "EXISTING"},
        "request_context": {"target_ref": "SBX-Y"},
        "non_atomized_fronts": [{"obligation_mode": "MODIFY_SCOPE", "candidate_ref": "repo://y@1"}],
        "requirements": [{"requirement_id": r, "scope_id": s} for r, s in reqs],
        "scope_proposals": [{"scope_id": s, "material_front_refs": ["F-" + a]}
                            for s, a in scopes.items()],
        "material_fronts": [{"front_id": "F-" + a, "scope_ids": [s],
                             "requirement_ids": [r for r, rs in reqs if rs == s]}
                            for s, a in scopes.items()],
        "applicable_rules": [{"requirement_id": r} for r, _ in reqs],
    }


def test_modify_with_only_the_reopened_data_rule_keeps_only_the_data_scope(tmp_path):
    """Point 4: the other rules REUSE_AS_IS, so only the DATA scope stays
    active; the open finding lands in that lot and no modify evidence gap."""
    from intake import canonical
    package = _modify_package()
    decisions = {"REQ-SBX-Y-R-DATA": "EXTEND", "REQ-SBX-Y-R-OTHER": "REUSE_AS_IS",
                 "REQ-SBX-Y-R-API": "REUSE_AS_IS", "REQ-SBX-Y-R-UI": "REUSE_AS_IS"}
    ledger = {"schema_version": "T7_REUSE_ASSESSMENT_V1",
              "obligations": [{"requirement_id": r, "decision": d} for r, d in decisions.items()],
              "finding_policy": _policy(("req-1:F-U", "SBX-Y-R-DATA", U2, "DATA"))}
    (tmp_path / "reuse_assessment.json").write_text(json.dumps(ledger), "utf-8")
    fixture = {"reuse_assessment_sha256": hashlib.sha256(canonical(ledger)).hexdigest(),
               "reused_scopes": [
                   {"scope_id": "S-BACKEND", "requirement_ids": ["REQ-SBX-Y-R-API"]},
                   {"scope_id": "S-FRONTEND", "requirement_ids": ["REQ-SBX-Y-R-UI"]}]}
    active = plan_lots._active_after_reuse(package, fixture, tmp_path)
    assert [s["scope_id"] for s in active["scope_proposals"]] == ["S-DATA"]
    assert [r["requirement_id"] for r in active["requirements"]] == ["REQ-SBX-Y-R-DATA"]
    assert [f["front_id"] for f in active["material_fronts"]] == ["F-DATA"]
    assert plan_lots._state_evidence(package, fixture, {"atom_id": "ATOM-1"})["as_is_ref"] == "impl://SBX-Y"
    plan_lots._check_open_findings(tmp_path, [
        {"id": "SOL-1", "area": "DATA", "requirement_ids": ["REQ-SBX-Y-R-DATA"], "write_paths": [U2]}])
    with pytest.raises(plan_lots.PlanningBlocked):
        plan_lots._check_open_findings(tmp_path, [
            {"id": "SOL-1", "area": "DATA", "requirement_ids": ["REQ-SBX-Y-R-DATA"], "write_paths": [U1]}])
