"""CHG-1243: what a finding still lacks is recorded in a later finding (RECORDED_IN).

Hermetic: a fixed git tree in tmp_path (no network, no gh). The last test reads
the real registry and the real reports of this repository.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot.audit import correction_request  # noqa: E402
from pilot.orchestrator import finding_verifications as fv  # noqa: E402
from pilot.orchestrator import test_t7_accepted_risk as base  # noqa: E402
from pilot.orchestrator.reuse_assessment import (  # noqa: E402
    ReuseBlocked, collect_findings, finding_policy)

RULE = base.RULE
FRONT = "frontend/src/app/y/page.tsx"
V4 = "T7_FINDING_CLOSURES_V4"


def _row(**over):
    row = {"finding": "req-1:F-A", "rule_code": RULE, "resolution": "RECORDED_IN",
           "recorded_in": "req-2:F-B", "justification": "Lo que falta queda en el hallazgo nuevo.",
           "approved_by": "owner", "approved_on": "2026-12-30"}
    row.update(over)
    return {k: v for k, v in row.items() if v is not None}


@pytest.fixture
def repo(tmp_path):
    import subprocess
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    for rel in (base.BACKEND, FRONT):
        base._write(tmp_path, rel, "// " + rel + "\n")
    base._report(tmp_path, "req-1", [base._finding("F-A", RULE, base.BACKEND)])
    base._report(tmp_path, "req-2", [base._finding("F-B", RULE, base.BACKEND)])
    return tmp_path


def _open(root, rows, version=V4, slug="req-9"):
    base._registry(root, rows, version)
    collected = collect_findings(root, base._commit(root), slug)
    return collected, sorted(d["finding"] for d in collected["defects"])


def test_without_the_row_both_are_open_and_with_it_only_the_later_one(repo):
    assert _open(repo, [])[1] == ["req-1:F-A", "req-2:F-B"]
    collected, defects = _open(repo, [_row()])
    assert defects == ["req-2:F-B"]
    policy, notes = finding_policy(collected, {RULE})
    assert [d["finding"] for d in policy["open_defects"]] == ["req-2:F-B"]
    assert policy["closed"] == ["req-1:F-A"]
    assert "HALLAZGO_RECOGIDO_EN:req-1:F-A:req-2:F-B" in notes


@pytest.mark.parametrize("later", [
    None,                                                                   # no such finding
    base._finding("F-B", "SBX-Y-R-OTHER", base.BACKEND),                    # another rule
    base._finding("F-B", RULE, FRONT),                                      # another area
    base._finding("F-B", RULE, base.BACKEND, kind="GOVERNANCE_GAP"),        # not a defect
    {**base._finding("F-B", RULE, base.BACKEND), "status": "HYPOTHESIS"},   # not confirmed
])
def test_the_old_finding_stays_open_without_a_valid_later_one(repo, later):
    base._report(repo, "req-2", [later] if later else [])
    collected, defects = _open(repo, [_row()])
    assert "req-1:F-A" in defects
    assert "req-1:F-A" not in [d["finding"] for d in collected["closed"]]
    _, notes = finding_policy(collected, {RULE})
    assert "HALLAZGO_RECOGIDO_SIN_DESTINO_REABRE:req-1:F-A:req-2:F-B" in notes


def test_closing_the_later_one_is_its_own_decision(repo):
    corrected = {**base.CORRECTED, "finding": "req-2:F-B", "rule_code": RULE}
    assert _open(repo, [_row(), corrected])[1] == []
    # An expired accepted risk reopens the later one, never both.
    expired = base._accepted(finding="req-2:F-B", review_by="2027-01-01")
    assert _open(repo, [_row(), expired])[1] == ["req-2:F-B"]


def _audit(root, request, verdicts):
    """An audit of `request`, which inherited the findings it answers."""
    task = {"id": "RULE:" + RULE, "status": "VERIFIED", "reason": "CUMPLE: medido",
            "evidence_refs": ["EV-1"]}
    folder = f"pilot/runs/{request}"
    report = root / folder / "audit/report.json"
    findings = json.loads(report.read_text("utf-8"))["findings"] if report.exists() else []
    for rel, data in (
            ("audit/report.json", {"findings": findings, "audit_tasks": [task]}),
            ("reuse_assessment.json", {"finding_policy": {"open_defects": [
                {"finding": f, "rule_code": RULE} for f in verdicts]}}),
            ("audit/" + fv.FILE, {"schema_version": fv.SCHEMA, "request": request, "verifications": [
                {"finding": f, "rule_code": RULE, "verdict": v, "task": "RULE:" + RULE,
                 "evidence_refs": ["EV-1"]} for f, v in verdicts.items()]})):
        base._write(root, f"{folder}/{rel}", json.dumps(data))


def test_a_later_audit_that_still_sees_the_old_one_reopens_it(repo):
    # req-3 inherited both: it corrected the later one and still measures the old one.
    _audit(repo, "req-3", {"req-1:F-A": fv.STILL_OPEN, "req-2:F-B": fv.CORRECTED})
    collected, defects = _open(repo, [_row()])
    assert defects == ["req-1:F-A"]
    policy, notes = finding_policy(collected, {RULE})
    assert [d["finding"] for d in policy["open_defects"]] == ["req-1:F-A"]
    assert "HALLAZGO_RECOGIDO_SIGUE_ABIERTO_REABRE:req-1:F-A:req-2:F-B" in notes
    # A newer audit that measures it as corrected closes both.
    _audit(repo, "req-4", {"req-1:F-A": fv.CORRECTED})
    assert _open(repo, [_row()])[1] == []


def test_the_audit_that_recorded_it_does_not_reopen_it(repo):
    # req-2 is the audit that answered SIGUE_ABIERTO and wrote the later finding.
    _audit(repo, "req-2", {"req-1:F-A": fv.STILL_OPEN})
    assert _open(repo, [_row()])[1] == ["req-2:F-B"]


def test_a_chain_ends_in_the_newest(repo):
    base._report(repo, "req-3", [base._finding("F-C", RULE, base.BACKEND)])
    rows = [_row(), _row(finding="req-2:F-B", recorded_in="req-3:F-C")]
    assert _open(repo, rows)[1] == ["req-3:F-C"]


@pytest.mark.parametrize("row", [
    _row(recorded_in="req-1:F-A"), _row(finding="req-3:F-A"), _row(recorded_in="F-B"),
    _row(recorded_in=None), _row(justification=""), _row(justification="ver https://x.invalid"),
    _row(approved_by="agent"), _row(approved_on="hoy"), _row(extra="x")])
def test_a_malformed_row_stops(repo, row):
    with pytest.raises(ReuseBlocked, match="CIERRES_HALLAZGOS_INVALIDO"):
        _open(repo, [row])


@pytest.mark.parametrize("version", ["T7_FINDING_CLOSURES_V1", "T7_FINDING_CLOSURES_V2",
                                     "T7_FINDING_CLOSURES_V3"])
def test_only_v4_accepts_it(repo, version):
    with pytest.raises(ReuseBlocked, match="CIERRES_HALLAZGOS_INVALIDO"):
        _open(repo, [_row()], version)


def test_a_row_of_another_rule_closes_nothing(repo):
    assert _open(repo, [_row(rule_code="SBX-Y-R-OTHER")])[1] == ["req-1:F-A", "req-2:F-B"]


def test_the_correction_issue_says_where_the_rest_is(repo, monkeypatch):
    base._registry(repo, [_row()], V4)
    base._commit(repo)
    sent = []
    monkeypatch.setattr(correction_request, "existing", lambda _repo: {
        "req-1": {"number": 7, "state": "open"}, "req-2": {"number": 8, "state": "open"}})
    monkeypatch.setattr(correction_request, "gh", lambda *a, **k: sent.append((a, k)) or "{}")
    done = correction_request.run("o/r", False, repo)
    assert done["closed"] == [{"request": "req-1", "issue": 7}]
    assert "`req-1:F-A`: lo que falta queda en `req-2:F-B`, no está corregido." in sent[0][1]["data"]["body"]


def test_real_registry_every_recorded_row_has_its_later_finding():
    rows = json.loads((ROOT / base.CLOSURES).read_text("utf-8"))["closures"]
    for row in [r for r in rows if r.get("resolution") == "RECORDED_IN"]:
        found = []
        for finding in (row["finding"], row["recorded_in"]):
            request, fid = finding.split(":", 1)
            report = json.loads((ROOT / f"pilot/runs/{request}/audit/report.json").read_text("utf-8"))
            found.append([f for f in report["findings"] if f["id"] == fid and f["kind"] == "DEFECT"
                          and f["status"] == "CONFIRMED" and f["code"] == "RULE:" + row["rule_code"]])
        assert all(len(f) == 1 for f in found), row["finding"]
