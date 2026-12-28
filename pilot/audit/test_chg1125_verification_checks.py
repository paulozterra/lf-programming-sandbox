"""CHG-1125: validate_report checks finding_verifications.json when present."""
from __future__ import annotations

import json
from pathlib import Path

from pilot.audit.validate_report import verification_checks
from pilot.orchestrator import finding_verifications as fv

RULE = "SBX-X-R-TRACE"
TASK = {"id": "RULE:" + RULE, "status": "VERIFIED", "reason": "CUMPLE: medido",
        "evidence_refs": ["EV-1"]}


def _layout(tmp_path: Path, rows) -> tuple[dict, Path]:
    audit = tmp_path / "req-2" / "audit"
    audit.mkdir(parents=True)
    report = {"audit_tasks": [TASK]}
    (audit / "report.json").write_text(json.dumps(report))
    (tmp_path / "req-2" / "reuse_assessment.json").write_text(json.dumps({"finding_policy": {
        "open_defects": [{"finding": "req-1:F-TRACE", "rule_code": RULE}]}}))
    if rows is not None:
        (audit / fv.FILE).write_text(json.dumps(
            {"schema_version": fv.SCHEMA, "request": "req-2", "verifications": rows}))
    return report, audit / "report.json"


def test_no_file_means_no_check(tmp_path):
    assert verification_checks(*_layout(tmp_path, None)) == []


def test_backed_verification_passes(tmp_path):
    rows = [{"finding": "req-1:F-TRACE", "rule_code": RULE, "verdict": fv.CORRECTED,
             "task": "RULE:" + RULE, "evidence_refs": ["EV-1"]}]
    assert verification_checks(*_layout(tmp_path, rows)) == []


def test_finding_not_inherited_is_rejected(tmp_path):
    rows = [{"finding": "req-1:F-OTHER", "rule_code": RULE, "verdict": fv.CORRECTED,
             "task": "RULE:" + RULE, "evidence_refs": ["EV-1"]}]
    assert verification_checks(*_layout(tmp_path, rows)) == [
        "AUDIT_FINDING_VERIFICATION_INVALID:NOT_INHERITED:req-1:F-OTHER"]
