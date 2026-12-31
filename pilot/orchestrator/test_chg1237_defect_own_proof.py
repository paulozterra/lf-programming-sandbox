"""CHG-1237: an inherited defect closes on its own proof while its rule is
still partly unmet, and what the rule lacks stays in another open finding."""
from __future__ import annotations

import copy
import json
import subprocess

import pytest

from pilot.audit.validate_report import verification_checks
from pilot.orchestrator import finding_verifications as fv
from pilot.orchestrator.reuse_assessment import collect_findings, finding_policy

RULE = "SBX-X-R-API"
TASK = "RULE:" + RULE
NUL, GATEWAY = "req-1:F-NUL", "req-1:F-GATEWAY"
FILE = "pilot/runs/req-2/audit/evidence/run.json"
SOURCE = "apps/time-service/src/main/java/lf/sandbox/time/x/XController.java"


def _finding(fid, kind="DEFECT", status="CONFIRMED", code=TASK):
    return {"id": fid, "kind": kind, "status": status, "code": code,
            "location": {"file": SOURCE, "start_line": 1}}


def _case():
    report = {
        "findings": [_finding("F-NEW")],
        "evidence_catalog": [{"id": "EV-RUN", "capture_ref": FILE},
                             {"id": "EV-SRC", "capture_ref": SOURCE}],
        "audit_tasks": [{"id": TASK, "status": "VERIFIED", "evidence_refs": ["EV-RUN", "EV-SRC"],
                         "reason": "CUMPLE parcial: F-NUL ya no se reproduce; falta F-NEW."}]}
    reuse = {"finding_policy": {"open_defects": [
        {"finding": f, "rule_code": RULE, "file": SOURCE, "area": "BACKEND"} for f in (NUL, GATEWAY)]}}
    row = {"finding": NUL, "rule_code": RULE, "verdict": fv.CORRECTED, "task": TASK,
           "evidence_refs": ["EV-RUN"],
           "defect_check": {"executed": True, "reproduced": False,
                            "evidence_ref": FILE + "#/results/0", "control_ref": FILE + "#/results/1"},
           "rest_in": ["F-NEW"]}
    other = {"finding": GATEWAY, "rule_code": RULE, "verdict": fv.STILL_OPEN, "task": TASK,
             "evidence_refs": ["EV-RUN"]}
    return {"schema_version": fv.SCHEMA_V2, "request": "req-2", "verifications": [row, other]}, report, reuse


def _run(data, report, reuse):
    rows, errors = fv.check(data, "req-2", report, reuse)
    return {r["finding"]: r["verdict"] for r in rows}, errors


def test_the_defect_closes_and_the_other_one_stays_open():
    assert _run(*_case()) == ({NUL: fv.CORRECTED, GATEWAY: fv.STILL_OPEN}, [])


def test_an_inherited_open_finding_can_hold_the_rest_in_any_order():
    data, report, reuse = _case()
    report["findings"] = []
    data["verifications"][0]["rest_in"] = [GATEWAY]
    assert _run(data, report, reuse)[1] == []
    data["verifications"].reverse()
    assert _run(data, report, reuse)[0][NUL] == fv.CORRECTED


def _row(data):
    return data["verifications"][0]


BAD = {
    "nothing holds the rest": (lambda d, r: _row(d).update(rest_in=[]), "REST_MISSING"),
    "rest not in the report": (lambda d, r: _row(d).update(rest_in=["F-NONE"]), "REST_NOT_OPEN"),
    "rest is the same finding": (lambda d, r: _row(d).update(rest_in=[NUL]), "REST_NOT_OPEN"),
    "rest only a hypothesis": (lambda d, r: r["findings"][0].update(status="HYPOTHESIS"), "REST_NOT_OPEN"),
    "rest of another rule": (lambda d, r: r["findings"][0].update(code="RULE:SBX-X-R-B"), "REST_NOT_OPEN"),
    "rest answered as corrected": (lambda d, r: (
        d["verifications"].pop(), _row(d).update(rest_in=["F-NEW", GATEWAY])), "REST_NOT_OPEN"),
    "a finding the reason names is left out": (lambda d, r: (
        r["findings"].append(_finding("F-MORE")),
        r["audit_tasks"][0].update(reason="CUMPLE parcial: faltan F-NEW y F-MORE.")), "REST_INCOMPLETE"),
    "unmet rule with only a ficha gap": (lambda d, r: (
        r["findings"][0].update(kind="GOVERNANCE_GAP"),
        r["audit_tasks"][0].update(reason="INCUMPLE: ver F-NEW")), "REST_WITHOUT_DEFECT"),
    "still reproduced": (lambda d, r: _row(d)["defect_check"].update(reproduced=True), "DEFECT_CHECK_INVALID"),
    "not executed": (lambda d, r: _row(d)["defect_check"].update(executed=False), "DEFECT_CHECK_INVALID"),
    "evidence of another file": (lambda d, r: _row(d)["defect_check"].update(
        control_ref=FILE.replace("run", "other") + "#/results/1"), "DEFECT_CHECK_EVIDENCE"),
    "evidence without pointer": (lambda d, r: _row(d)["defect_check"].update(evidence_ref=FILE),
                                 "DEFECT_CHECK_EVIDENCE"),
    "source file as evidence": (lambda d, r: (
        _row(d).update(evidence_refs=["EV-SRC"]),
        _row(d)["defect_check"].update(evidence_ref=SOURCE + "#/a")), "DEFECT_CHECK_EVIDENCE"),
    "rule not evaluated": (lambda d, r: r["audit_tasks"][0].update(reason="NO_EVALUADA: sin entorno"),
                           "OWN_PROOF_TASK_NOT_PARTIAL"),
}


@pytest.mark.parametrize("name", BAD)
def test_anything_doubtful_leaves_the_defect_open(name):
    data, report, reuse = copy.deepcopy(_case())
    change, code = BAD[name]
    change(data, report)
    verdicts, errors = _run(data, report, reuse)
    assert NUL not in verdicts
    assert errors == [f"AUDIT_FINDING_VERIFICATION_INVALID:{code}:{NUL}"]


@pytest.mark.parametrize("change", [
    lambda d: d.update(schema_version=fv.SCHEMA),          # V1 has no own proof
    lambda d: _row(d).pop("rest_in"),                      # both fields or none
    lambda d: _row(d).update(verdict=fv.STILL_OPEN),       # only for CORREGIDO
])
def test_the_new_fields_only_fit_a_v2_correction(change):
    data, report, reuse = _case()
    change(data)
    assert _run(data, report, reuse)[1] == ["AUDIT_FINDING_VERIFICATION_INVALID:ROW:" + NUL]


def test_v2_without_own_proof_keeps_the_rule_of_before():
    data, report, reuse = _case()
    for key in fv.OWN_PROOF_KEYS:
        _row(data).pop(key)
    assert _run(data, report, reuse)[1] == [
        "AUDIT_FINDING_VERIFICATION_INVALID:TASK_NOT_FULLY_COMPLIANT:" + NUL]


def _write(root, rel, data):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_t7_closes_only_that_defect_and_keeps_the_rest_of_the_rule_open(tmp_path):
    data, report, reuse = _case()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    _write(tmp_path, SOURCE, "class XController {}\n")
    _write(tmp_path, "pilot/registry/finding_closures.json",
           {"schema_version": "T7_FINDING_CLOSURES_V1", "closures": []})
    _write(tmp_path, "pilot/runs/req-1/audit/report.json",
           {"findings": [_finding("F-NUL"), _finding("F-GATEWAY")]})
    _write(tmp_path, "pilot/runs/req-2/audit/report.json", report)
    _write(tmp_path, "pilot/runs/req-2/reuse_assessment.json", reuse)
    _write(tmp_path, f"pilot/runs/req-2/audit/{fv.FILE}", data)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "c"],
                   cwd=tmp_path, check=True)
    policy, notes = finding_policy(collect_findings(tmp_path, "HEAD", "req-9"), {RULE})
    assert policy["closed"] == [NUL]
    assert [d["finding"] for d in policy["open_defects"]] == [GATEWAY, "req-2:F-NEW"]
    assert "HALLAZGO_CERRADO_POR_AUDITORIA:req-1:F-NUL:req-2" in notes


def test_publication_checks_that_the_measured_result_exists(tmp_path):
    data, report, reuse = _case()
    base = "req-2"
    _write(tmp_path, base + "/reuse_assessment.json", reuse)
    _write(tmp_path, base + "/audit/" + fv.FILE, data)
    _write(tmp_path, base + "/audit/evidence/run.json", {"results": [{}, {}]})
    target = tmp_path / base / "audit" / "report.json"
    assert verification_checks(report, target) == []
    _write(tmp_path, base + "/audit/evidence/run.json", {"results": [{}]})
    assert verification_checks(report, target) == [
        "AUDIT_FINDING_VERIFICATION_INVALID:DEFECT_CHECK_EVIDENCE:" + NUL]
