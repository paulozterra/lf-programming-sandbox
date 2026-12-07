"""CHG-0788 (B): an open audit DEFECT reopens its rule in T7.

Policy inputs come from git objects at a fixed cutoff commit; stops apply only
to rules of the current request; GOVERNANCE_GAP/OPTIMIZATION never reopen.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from pilot.orchestrator import plan_lots
from pilot.orchestrator.reuse_assessment import (
    FINDING_POLICY_VERSION, ReuseBlocked, _apply_open_findings, _release_finding_files, assess,
    collect_findings, finding_areas, finding_policy, stored_finding_policy)

BACKEND = "apps/time-service/src/main/java/lf/sandbox/time/x/XController.java"
FRONTEND = "frontend/src/app/x/page.tsx"
DATA = "apps/time-service/src/main/resources/db/migration/V1__x.sql"
RULES = {"SBX-X-R-TRACE", "SBX-X-R-SAFE", "SBX-X-R-ATTEMPTS"}


def _finding(fid, rule, file, kind="DEFECT", status="CONFIRMED"):
    return {"id": fid, "kind": kind, "status": status, "code": "RULE:" + rule,
            "location": {"file": file, "start_line": 1}}


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _report(root: Path, request: str, findings):
    _write(root, f"pilot/runs/{request}/audit/report.json",
           json.dumps({"schema_version": "X", "findings": findings}))


def _commit(root: Path, message="c") -> str:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", message], cwd=root, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    _write(tmp_path, BACKEND, "class XController {}\n")
    _write(tmp_path, FRONTEND, "export default function Page() { return null }\n")
    _write(tmp_path, DATA, "create table x (id int);\n")
    _write(tmp_path, "pilot/registry/finding_closures.json",
           json.dumps({"schema_version": "T7_FINDING_CLOSURES_V1", "closures": []}))
    return tmp_path


def test_defect_of_request_rule_is_open_with_area_of_its_file(repo):
    _report(repo, "req-1", [_finding("F-TRACE", "SBX-X-R-TRACE", BACKEND),
                            _finding("F-SAFE", "SBX-X-R-SAFE", FRONTEND)])
    sha = _commit(repo)
    policy, notes = finding_policy(collect_findings(repo, sha, "req-9"), RULES)
    assert policy["version"] == FINDING_POLICY_VERSION and policy["cutoff_commit"] == sha
    assert policy["open_defects"] == [
        {"finding": "req-1:F-SAFE", "rule_code": "SBX-X-R-SAFE", "file": FRONTEND, "area": "FRONTEND"},
        {"finding": "req-1:F-TRACE", "rule_code": "SBX-X-R-TRACE", "file": BACKEND, "area": "BACKEND"}]
    assert list(policy["reports"]) == ["pilot/runs/req-1/audit/report.json"]
    assert notes == []


def test_governance_gap_is_informed_and_never_reopens(repo):
    _report(repo, "req-1", [_finding("F-GAP", "SBX-X-R-TRACE", "pilot/runs/req-1/lots.json",
                                     kind="GOVERNANCE_GAP"),
                            _finding("F-OPT", "SBX-X-R-TRACE", BACKEND, kind="OPTIMIZATION")])
    policy, notes = finding_policy(collect_findings(repo, _commit(repo), "req-9"), RULES)
    assert policy["open_defects"] == []
    assert [x["kind"] for x in policy["informed"]] == ["GOVERNANCE_GAP", "OPTIMIZATION"]
    assert all(n.startswith("HALLAZGO_INFORMADO_NO_REABRE:") for n in notes)


def test_old_report_missing_file_of_rule_outside_request_does_not_stop(repo):
    _report(repo, "req-1", [_finding("F-GONE", "SBX-OTHER-R-X", "apps/time-service/src/main/java/Gone.java")])
    policy, notes = finding_policy(collect_findings(repo, _commit(repo), "req-9"), RULES)
    assert policy["open_defects"] == [] and policy["reports"] == {}
    assert notes == ["HALLAZGO_FUERA_DEL_PEDIDO:req-1:F-GONE:SBX-OTHER-R-X:HALLAZGO_ARCHIVO_INEXISTENTE"]


@pytest.mark.parametrize("file,code", [
    ("apps/time-service/src/main/java/Gone.java", "HALLAZGO_ARCHIVO_INEXISTENTE"),
    # CHG-0873: an integrated migration is immutable (its own code); other
    # DATA files keep the code of before (a rollback reopens its rule:
    # test_t7_data_findings).
    (DATA, "REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE"),
    ("pilot/registry/finding_closures.json", "REUTILIZACION_HALLAZGO_SIN_LOTE_POSIBLE"),
])
def test_stops_apply_to_rules_of_the_request(repo, file, code):
    _report(repo, "req-1", [_finding("F-X", "SBX-X-R-TRACE", file)])
    collected = collect_findings(repo, _commit(repo), "req-9")
    with pytest.raises(ReuseBlocked, match="^" + code + ":req-1:F-X$"):
        finding_policy(collected, RULES)
    finding_policy(collected, {"SBX-OTHER-R-X"})  # other request: informed only


def test_malformed_report_stops_only_when_it_touches_a_request_rule(repo):
    _write(repo, "pilot/runs/req-1/audit/report.json", '{"findings": "RULE:SBX-OTHER-R-X"')
    collected = collect_findings(repo, _commit(repo), "req-9")
    _, notes = finding_policy(collected, RULES)
    assert notes == ["HALLAZGOS_INFORME_INVALIDO_FUERA_DEL_PEDIDO:pilot/runs/req-1/audit/report.json"]
    with pytest.raises(ReuseBlocked, match="^HALLAZGOS_INFORME_INVALIDO:"):
        finding_policy(collected, {"SBX-OTHER-R-X"})


def test_own_report_and_unconfirmed_findings_are_ignored(repo):
    _report(repo, "req-9", [_finding("F-OWN", "SBX-X-R-TRACE", BACKEND)])
    _report(repo, "req-1", [_finding("F-NO", "SBX-X-R-TRACE", BACKEND, status="REJECTED")])
    policy, _ = finding_policy(collect_findings(repo, _commit(repo), "req-9"), RULES)
    assert policy["open_defects"] == []


def test_approved_closure_closes_the_finding(repo):
    _report(repo, "req-1", [_finding("F-TRACE", "SBX-X-R-TRACE", BACKEND)])
    _write(repo, "pilot/registry/finding_closures.json", json.dumps({
        "schema_version": "T7_FINDING_CLOSURES_V1", "closures": [{
            "finding": "req-1:F-TRACE", "rule_code": "SBX-X-R-TRACE", "correction_ref": "PR #12",
            "verification": {"kind": "AUDIT", "ref": "pilot/runs/req-2/audit/report.json"},
            "approved_by": "owner", "approved_on": "2026-12-10"}]}))
    policy, _ = finding_policy(collect_findings(repo, _commit(repo), "req-9"), RULES)
    assert policy["open_defects"] == [] and policy["closed"] == ["req-1:F-TRACE"]


@pytest.mark.parametrize("row", [
    {"finding": "req-1:F-TRACE", "rule_code": "SBX-X-R-TRACE"},
    {"finding": "req-1:F-TRACE", "rule_code": "SBX-X-R-TRACE", "correction_ref": "PR #1",
     "verification": {"kind": "GUESS", "ref": "x"}, "approved_by": "owner", "approved_on": "2026-12-10"},
    {"finding": "req-1:F-TRACE", "rule_code": "SBX-X-R-TRACE", "correction_ref": "PR #1",
     "verification": {"kind": "EXAM", "ref": "x"}, "approved_by": "coordinator",
     "approved_on": "2026-12-10"},
])
def test_malformed_closures_registry_stops(repo, row):
    _write(repo, "pilot/registry/finding_closures.json", json.dumps(
        {"schema_version": "T7_FINDING_CLOSURES_V1", "closures": [row]}))
    with pytest.raises(ReuseBlocked, match="^CIERRES_HALLAZGOS_INVALIDO$"):
        collect_findings(repo, _commit(repo), "req-9")


def test_cutoff_commit_fixes_the_policy_for_replays(repo):
    _report(repo, "req-1", [_finding("F-TRACE", "SBX-X-R-TRACE", BACKEND)])
    cutoff = _commit(repo)
    first, _ = finding_policy(collect_findings(repo, cutoff, "req-9"), RULES)
    _report(repo, "req-2", [_finding("F-SAFE", "SBX-X-R-SAFE", FRONTEND),
                            _finding("F-OTHER", "SBX-OTHER-R-X", "nowhere.txt")])
    later = _commit(repo)
    assert finding_policy(collect_findings(repo, cutoff, "req-9"), RULES)[0] == first
    assert len(finding_policy(collect_findings(repo, later, "req-9"), RULES)[0]["open_defects"]) == 2
    # A new report of another screen never changes this request's policy.
    assert finding_policy(collect_findings(repo, later, "req-9"),
                          {"SBX-X-R-TRACE"})[0]["open_defects"] == first["open_defects"]


def test_unknown_cutoff_is_explicit(repo):
    _commit(repo)
    with pytest.raises(ReuseBlocked, match="POLITICA_HALLAZGOS_CORTE_NO_DISPONIBLE"):
        collect_findings(repo, "f" * 40, "req-9")


def test_finding_areas_for_a9_skip_unusable_defects(repo):
    _report(repo, "req-1", [_finding("F-A", "SBX-X-R-TRACE", BACKEND),
                            _finding("F-B", "SBX-X-R-TRACE", BACKEND),
                            _finding("F-C", "SBX-X-R-ATTEMPTS", DATA)])
    collected = collect_findings(repo, _commit(repo), "req-9")
    assert finding_areas(collected) == [{"rule_code": "SBX-X-R-TRACE", "area": "BACKEND"}]
    assert finding_areas(None) is None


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


def test_reused_row_with_defect_in_its_area_extends_the_finding_file(repo):
    row = _row("REQ-SBX-X-R-TRACE", "REUSE_AS_IS", BACKEND, [BACKEND])
    out = _apply_open_findings(row, {"source_requirement_id": "SBX-X-R-TRACE",
                                     "execution_area": "BACKEND"},
                               _policy(("req-1:F-TRACE", "SBX-X-R-TRACE", BACKEND, "BACKEND")), repo)
    assert out["decision"] == "EXTEND" and out["write_paths"] == [BACKEND]
    assert out["path"] == BACKEND and out["reuse_context"] == []
    assert out["sha256"] == hashlib.sha256((repo / BACKEND).read_bytes()).hexdigest()
    assert out["evidence"] == {"kind": "open_audit_finding", "decision_before": "REUSE_AS_IS",
                               "findings": ["req-1:F-TRACE"],
                               "reused_evidence": {"kind": "registered_rule", "key": "SBX-X-R-TRACE"},
                               "previous_reuse_context": [{"path": BACKEND, "sha256": "0" * 64}]}


def test_extend_by_finding_keeps_only_other_area_dependencies(repo):
    other = "apps/time-service/src/main/java/lf/sandbox/time/x/XService.java"
    row = _row("REQ-SBX-X-R-TRACE", "REUSE_AS_IS", BACKEND, [BACKEND, other])
    row["reuse_context"].append({"path": DATA, "sha256": "0" * 64, "role": "DEPENDENCIA",
                                 "component_area": "DATA"})
    out = _apply_open_findings(row, {"source_requirement_id": "SBX-X-R-TRACE",
                                     "execution_area": "BACKEND"},
                               _policy(("req-1:F-TRACE", "SBX-X-R-TRACE", BACKEND, "BACKEND")), repo)
    assert out["reuse_context"] == [{"path": DATA, "sha256": "0" * 64, "role": "DEPENDENCIA",
                                     "component_area": "DATA"}]
    assert [x["path"] for x in out["evidence"]["previous_reuse_context"]] == [BACKEND, other]


def test_derived_row_of_other_area_extends_only_its_own_area_file(repo):
    policy = _policy(("req-1:F-SAFE", "SBX-X-R-SAFE", FRONTEND, "FRONTEND"),
                     ("req-1:F-SAFE2", "SBX-X-R-SAFE", BACKEND, "BACKEND"))
    front = _apply_open_findings(
        _row("REQ-SBX-X-R-SAFE-FRONTEND", "BUILD_NEW"),
        {"source_requirement_id": "SBX-X-R-SAFE", "execution_area": "FRONTEND"}, policy, repo)
    assert front["decision"] == "EXTEND" and front["write_paths"] == [FRONTEND]
    assert front["evidence"]["findings"] == ["req-1:F-SAFE"]
    back = _apply_open_findings(
        _row("REQ-SBX-X-R-SAFE", "REUSE_AS_IS", BACKEND, [BACKEND]),
        {"source_requirement_id": "SBX-X-R-SAFE", "execution_area": "BACKEND"}, policy, repo)
    assert back["write_paths"] == [BACKEND] and back["evidence"]["findings"] == ["req-1:F-SAFE2"]


def test_data_sibling_is_annotated_and_stays_read_only(repo):
    row = _row("REQ-SBX-X-R-ATTEMPTS", "REUSE_AS_IS", DATA, [DATA])
    out = _apply_open_findings(row, {"source_requirement_id": "SBX-X-R-ATTEMPTS",
                                     "execution_area": "DATA"},
                               _policy(("req-1:F-LOCK", "SBX-X-R-ATTEMPTS", BACKEND, "BACKEND")), repo)
    assert out["decision"] == "REUSE_AS_IS" and out["write_paths"] == []
    assert out["reason"] == "HALLAZGO_ABIERTO_DATA_SOLO_LECTURA"
    assert out["evidence"]["open_findings"] == ["req-1:F-LOCK"]


def test_rows_without_findings_and_legacy_assess_are_unchanged(repo):
    row = _row("REQ-SBX-X-R-OTHER", "REUSE_AS_IS", BACKEND, [BACKEND])
    before = json.loads(json.dumps(row))
    assert _apply_open_findings(row, {"source_requirement_id": "SBX-X-R-OTHER",
                                      "execution_area": "BACKEND"},
                                _policy(("req-1:F-TRACE", "SBX-X-R-TRACE", BACKEND, "BACKEND")),
                                repo) == before
    index = {"schema_version": "T7_CODE_INDEX_V1", "entries": []}
    registry = {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1", "entries": []}
    legacy = assess(index, [], registry=registry, root=repo)
    assert legacy == {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": []}
    with pytest.raises(ReuseBlocked, match="POLITICA_HALLAZGOS_VERSION"):
        assess(index, [], registry=registry, root=repo, finding_policy={"version": "OTHER"})


def test_missing_live_finding_file_stops(repo):
    with pytest.raises(ReuseBlocked, match="^HALLAZGO_ARCHIVO_INEXISTENTE:"):
        _apply_open_findings(_row("REQ-SBX-X-R-TRACE", "BUILD_NEW"),
                             {"source_requirement_id": "SBX-X-R-TRACE", "execution_area": "BACKEND"},
                             _policy(("req-1:F", "SBX-X-R-TRACE", "apps/time-service/src/main/java/G.java",
                                      "BACKEND")), repo)


def _receipt(folder: Path, policy):
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": []}
    if policy is not None:
        doc["finding_policy"] = policy
    (folder / "reuse_assessment.json").write_text(json.dumps(doc), encoding="utf-8")


def test_stored_policy_distinguishes_legacy_and_new_receipts(repo):
    assert stored_finding_policy(repo, "req-9") == (False, None)
    _receipt(repo / "pilot/runs/req-9", None)
    assert stored_finding_policy(repo, "req-9") == (True, None)
    policy = _policy()
    _receipt(repo / "pilot/runs/req-9", policy)
    assert stored_finding_policy(repo, "req-9") == (True, policy)


def _lot(area, rids, paths, kind=None):
    lot = {"id": "SOL-" + area, "area": area, "requirement_ids": rids, "write_paths": paths}
    if kind:
        lot["lot_kind"] = kind
    return lot


def test_plan_check_accepts_finding_file_in_lot_of_its_area(tmp_path):
    _receipt(tmp_path, _policy(("req-1:F-SAFE", "SBX-X-R-SAFE", FRONTEND, "FRONTEND")))
    plan_lots._check_open_findings(tmp_path, [
        _lot("FRONTEND", ["REQ-SBX-X-R-SAFE-FRONTEND"], [FRONTEND])])


@pytest.mark.parametrize("lots", [
    [_lot("FRONTEND", ["REQ-SBX-X-R-OTHER"], [FRONTEND])],
    [_lot("FRONTEND", ["REQ-SBX-X-R-SAFE-FRONTEND"], ["frontend/src/other.ts"])],
    [_lot("BACKEND", ["REQ-SBX-X-R-SAFE"], [FRONTEND])],
    [_lot("FRONTEND", ["REQ-SBX-X-R-SAFE"], [FRONTEND], kind="CHARACTERIZATION")],
])
def test_plan_check_stops_when_finding_has_no_possible_lot(tmp_path, lots):
    _receipt(tmp_path, _policy(("req-1:F-SAFE", "SBX-X-R-SAFE", FRONTEND, "FRONTEND")))
    with pytest.raises(plan_lots.PlanningBlocked,
                       match="REUTILIZACION_HALLAZGO_SIN_LOTE_POSIBLE:req-1:F-SAFE"):
        plan_lots._check_open_findings(tmp_path, lots)


def test_plan_check_is_a_no_op_for_legacy_receipts(tmp_path):
    _receipt(tmp_path, None)
    plan_lots._check_open_findings(tmp_path, [])


def test_a9_derives_area_obligation_from_finding_and_is_identical_without(tmp_path):
    from analysis.host.run_a1_a9_fixture import run_f4
    base = run_f4(tmp_path / "a")["package"]
    assert run_f4(tmp_path / "b", finding_areas=[])["package"] == base
    assert run_f4(tmp_path / "c", finding_areas=[
        {"rule_code": "SBX-NOT-IN-REQUEST", "area": "FRONTEND"}])["package"] == base
    derived = {r["derived_from_requirement_id"] for r in base["requirements"]
               if r.get("derived_from_requirement_id")}
    target = next(r for r in base["requirements"]
                  if not r.get("derived_from_requirement_id")
                  and r["requirement_id"] not in derived
                  and r.get("scope_id", "").endswith("-BACKEND"))
    package = run_f4(tmp_path / "d", finding_areas=[
        {"rule_code": target["source_requirement_id"], "area": "FRONTEND"}])["package"]
    rows = {r["requirement_id"]: r for r in package["requirements"]}
    clone = rows[target["requirement_id"] + "-FRONTEND"]
    assert clone["derived_from_requirement_id"] == target["requirement_id"]
    assert clone["execution_area"] == "FRONTEND"
    assert rows[target["requirement_id"]]["scope_id"] == target["scope_id"]
    assert len(rows) == len(base["requirements"]) + 1


def test_finding_file_is_released_from_other_extend_rows_context_only(repo):
    """A registered EXTEND of the same area loses the finding file as read-only
    context (the lot now writes it); REUSE_AS_IS rows and other areas keep it."""
    backend = {"source_requirement_id": "SBX-X-R-TRACE", "execution_area": "BACKEND"}
    finding = _apply_open_findings(_row("REQ-SBX-X-R-TRACE", "REUSE_AS_IS", BACKEND, [BACKEND]),
                                   backend, _policy(("req-1:F-TRACE", "SBX-X-R-TRACE", BACKEND,
                                                     "BACKEND")), repo)
    extend = _row("REQ-SBX-X-R-LOGIN", "EXTEND", "apps/time-service/src/main/java/Y.java", [BACKEND])
    reused = _row("REQ-SBX-X-R-SAFE", "REUSE_AS_IS", BACKEND, [BACKEND])
    other = _row("REQ-SBX-X-R-UI", "EXTEND", FRONTEND, [BACKEND])
    rows = _release_finding_files(
        [finding, extend, reused, other],
        [backend, {"source_requirement_id": "SBX-X-R-LOGIN", "execution_area": "BACKEND"},
         {"source_requirement_id": "SBX-X-R-SAFE", "execution_area": "BACKEND"},
         {"source_requirement_id": "SBX-X-R-UI", "execution_area": "FRONTEND"}])
    assert rows[1]["reuse_context"] == []
    assert rows[1]["evidence"]["context_writable_by_finding"] == [{"path": BACKEND, "sha256": "0" * 64}]
    assert rows[2]["reuse_context"] == [{"path": BACKEND, "sha256": "0" * 64}]
    assert rows[3]["reuse_context"] == [{"path": BACKEND, "sha256": "0" * 64}]
    assert "context_writable_by_finding" not in rows[2]["evidence"]
