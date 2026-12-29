"""CHG-1125: a later audit that verifies an inherited finding as corrected
closes it in T7, without an owner row; anything doubtful leaves it open."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pilot.orchestrator import finding_verifications as fv
from pilot.orchestrator.reuse_assessment import collect_findings, finding_policy

BACKEND = "apps/time-service/src/main/java/lf/sandbox/time/x/XController.java"
RULE = "SBX-X-R-TRACE"
RULES = {RULE, "SBX-X-R-SAFE"}
FINDING = "req-1:F-TRACE"


def _write(root: Path, rel: str, data):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _commit(root: Path) -> str:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "c"], cwd=root, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _task(reason="CUMPLE: medido", status="VERIFIED", refs=("EV-1",)):
    return {"id": "RULE:" + RULE, "status": status, "reason": reason, "evidence_refs": list(refs)}


def _verifier(root: Path, request="req-2", verdict=fv.CORRECTED, task=None, inherited=True,
              row=None):
    _write(root, f"pilot/runs/{request}/audit/report.json",
           {"findings": [], "audit_tasks": [task or _task()]})
    _write(root, f"pilot/runs/{request}/reuse_assessment.json", {"finding_policy": {
        "open_defects": [{"finding": FINDING, "rule_code": RULE, "file": BACKEND,
                          "area": "BACKEND"}] if inherited else []}})
    _write(root, f"pilot/runs/{request}/audit/{fv.FILE}", {
        "schema_version": fv.SCHEMA, "request": request,
        "verifications": [row or {"finding": FINDING, "rule_code": RULE, "verdict": verdict,
                                  "task": "RULE:" + RULE, "evidence_refs": ["EV-1"]}]})


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    _write(tmp_path, BACKEND, "class XController {}\n")
    _write(tmp_path, "pilot/registry/finding_closures.json",
           {"schema_version": "T7_FINDING_CLOSURES_V1", "closures": []})
    _write(tmp_path, "pilot/runs/req-1/audit/report.json", {"findings": [
        {"id": "F-TRACE", "kind": "DEFECT", "status": "CONFIRMED", "code": "RULE:" + RULE,
         "location": {"file": BACKEND, "start_line": 1}}]})
    return tmp_path


def _policy(repo):
    return finding_policy(collect_findings(repo, _commit(repo), "req-9"), RULES)


def test_without_verification_the_finding_stays_open_as_before(repo):
    policy, _ = _policy(repo)
    assert [d["finding"] for d in policy["open_defects"]] == [FINDING]
    assert policy["closed"] == []


def test_later_audit_verified_correction_closes_the_finding(repo):
    _verifier(repo)
    collected = collect_findings(repo, _commit(repo), "req-9")
    policy, notes = finding_policy(collected, RULES)
    assert policy["open_defects"] == [] and policy["closed"] == [FINDING]
    assert "HALLAZGO_CERRADO_POR_AUDITORIA:req-1:F-TRACE:req-2" in notes
    assert collected["verified_closures"][0]["verified_by"] == "req-2"


def test_old_cutoff_replays_the_policy_of_before(repo):
    cutoff = _commit(repo)
    before = finding_policy(collect_findings(repo, cutoff, "req-9"), RULES)[0]
    _verifier(repo)
    _commit(repo)
    assert finding_policy(collect_findings(repo, cutoff, "req-9"), RULES)[0] == before


@pytest.mark.parametrize("kwargs", [
    {"verdict": fv.STILL_OPEN},
    {"task": _task(reason="CUMPLE parcial: falta el log")},
    {"task": _task(reason="INCUMPLE: ver F-X")},
    {"task": _task(status="NOT_EXECUTED")},
    {"task": _task(refs=("EV-OTHER",))},
    {"inherited": False},
    {"request": "req-0"},
    {"row": {"finding": FINDING, "rule_code": RULE, "verdict": fv.CORRECTED,
             "task": "RULE:SBX-X-R-SAFE", "evidence_refs": ["EV-1"]}},
    {"row": {"finding": FINDING, "rule_code": RULE, "verdict": fv.CORRECTED,
             "task": "RULE:" + RULE, "evidence_refs": []}},
])
def test_doubtful_verification_leaves_the_finding_open(repo, kwargs):
    _verifier(repo, **kwargs)
    policy, _ = _policy(repo)
    assert [d["finding"] for d in policy["open_defects"]] == [FINDING]


def test_unreadable_file_closes_nothing_and_does_not_stop(repo):
    _verifier(repo)
    _write(repo, f"pilot/runs/req-2/audit/{fv.FILE}", "{")
    policy, _ = _policy(repo)
    assert [d["finding"] for d in policy["open_defects"]] == [FINDING]


def test_newest_verdict_wins(repo):
    _verifier(repo, request="req-2")
    _verifier(repo, request="req-3", verdict=fv.STILL_OPEN)
    policy, _ = _policy(repo)
    assert [d["finding"] for d in policy["open_defects"]] == [FINDING]
    _verifier(repo, request="req-4")
    policy, _ = _policy(repo)
    assert policy["open_defects"] == [] and policy["closed"] == [FINDING]


def test_owner_closure_keeps_precedence(repo):
    _verifier(repo, verdict=fv.STILL_OPEN)
    _write(repo, "pilot/registry/finding_closures.json", {
        "schema_version": "T7_FINDING_CLOSURES_V1", "closures": [{
            "finding": FINDING, "rule_code": RULE, "correction_ref": "PR #12",
            "verification": {"kind": "AUDIT", "ref": "pilot/runs/req-2/audit/report.json"},
            "approved_by": "owner", "approved_on": "2026-12-10"}]})
    policy, notes = _policy(repo)
    assert policy["closed"] == [FINDING]
    assert not any(n.startswith("HALLAZGO_CERRADO_POR_AUDITORIA") for n in notes)


def test_own_request_verification_is_ignored(repo):
    _verifier(repo, request="req-9")
    policy, _ = finding_policy(collect_findings(repo, _commit(repo), "req-9"), RULES)
    assert [d["finding"] for d in policy["open_defects"]] == [FINDING]


def test_check_reports_each_problem_and_missing_answers():
    report = {"audit_tasks": [_task()]}
    reuse = {"finding_policy": {"open_defects": [
        {"finding": FINDING, "rule_code": RULE}, {"finding": "req-1:F-SAFE", "rule_code": "SBX-X-R-SAFE"}]}}
    good = {"finding": FINDING, "rule_code": RULE, "verdict": fv.CORRECTED,
            "task": "RULE:" + RULE, "evidence_refs": ["EV-1"]}
    data = {"schema_version": fv.SCHEMA, "request": "req-2",
            "verifications": [good, good, {"finding": "nope"}]}
    rows, errors = fv.check(data, "req-2", report, reuse)
    assert rows == [{**{k: good[k] for k in ("finding", "rule_code", "verdict")}, "verified_by": "req-2"}]
    assert errors == ["AUDIT_FINDING_VERIFICATION_INVALID:DUPLICATE:" + FINDING,
                      "AUDIT_FINDING_VERIFICATION_INVALID:ROW:?"]
    assert fv.missing(data, reuse) == ["req-1:F-SAFE"]
    assert fv.check({**data, "request": "req-3"}, "req-2", report, reuse)[1] == [
        "AUDIT_FINDING_VERIFICATION_INVALID:FORMAT"]
