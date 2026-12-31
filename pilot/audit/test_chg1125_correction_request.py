"""CHG-1125: one correccion-auditoria issue per audit with open defects."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pilot.audit import correction_request as cr

BACKEND = "apps/time-service/src/main/java/lf/sandbox/time/x/XController.java"
RULE = "SBX-X-R-TRACE"
REPO = "owner/repo"


def _write(root: Path, rel: str, data):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _commit(root: Path):
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                    "commit", "-q", "-m", "c"], cwd=root, check=True)


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    _write(tmp_path, BACKEND, "class XController {}\n")
    _write(tmp_path, "pilot/registry/finding_closures.json",
           {"schema_version": "T7_FINDING_CLOSURES_V1", "closures": []})
    _write(tmp_path, "pilot/runs/req-1/request.md", "modifica SBX-X-LIST\n")
    _write(tmp_path, "pilot/runs/req-1/audit/report.json", {"findings": [
        {"id": "F-TRACE", "kind": "DEFECT", "status": "CONFIRMED", "code": "RULE:" + RULE,
         "severity": "HIGH", "defect": "No | hay trace_code",
         "location": {"file": BACKEND, "start_line": 1}},
        {"id": "F-LOTS", "kind": "GOVERNANCE_GAP", "status": "CONFIRMED", "code": "RULE:" + RULE,
         "defect": "regla sin lote", "location": {"file": "pilot/runs/req-1/lots.json"}},
        {"id": "F-GUESS", "kind": "DEFECT", "status": "HYPOTHESIS", "code": "RULE:" + RULE,
         "location": {"file": BACKEND}}]})
    _write(tmp_path, "pilot/runs/req-2/request.md", "implementa SBX-Y\n")
    _write(tmp_path, "pilot/runs/req-2/audit/report.json", {"findings": []})
    _commit(tmp_path)
    return tmp_path


def test_plan_lists_open_defects_and_governance_of_each_audit(repo):
    out = cr.plan(repo)["requests"]
    assert list(out) == ["req-1"]
    row = out["req-1"]
    assert row["ficha"] == "SBX-X-LIST"
    assert [d["finding"] for d in row["defects"]] == ["req-1:F-TRACE"]
    assert [g["finding"] for g in row["governance"]] == ["req-1:F-LOTS"]
    body = cr.issue_body("req-1", row, REPO)
    assert body.startswith("<!-- correccion-auditoria:req-1 -->")
    assert "No \\| hay trace_code" in body
    assert "template=nuevo-pedido.yml&pedido=modifica%20SBX-X-LIST" in body


def test_closed_finding_leaves_nothing_to_correct(repo):
    _write(repo, "pilot/registry/finding_closures.json", {
        "schema_version": "T7_FINDING_CLOSURES_V1", "closures": [{
            "finding": "req-1:F-TRACE", "rule_code": RULE, "correction_ref": "PR #3",
            "verification": {"kind": "AUDIT", "ref": "x"}, "approved_by": "owner",
            "approved_on": "2026-12-10"}]})
    _commit(repo)
    assert cr.plan(repo)["requests"] == {}


class FakeGitHub:
    def __init__(self, issues):
        self.issues, self.calls = issues, []

    def gh(self, *args, data=None):
        self.calls.append((args, data))
        if args[0].endswith("/issues") and data is not None:
            return json.dumps({"number": 77})
        return "{}"

    def paged(self, path):
        return self.issues


def _run(repo, monkeypatch, issues, dry_run=False):
    fake = FakeGitHub(issues)
    monkeypatch.setattr(cr, "gh", fake.gh)
    monkeypatch.setattr(cr, "_paged", fake.paged)
    return cr.run(REPO, dry_run, repo), fake


def test_opens_once_and_dry_run_writes_nothing(repo, monkeypatch):
    out, fake = _run(repo, monkeypatch, [], dry_run=True)
    assert out["opened"] == [{"request": "req-1", "defects": 1, "ficha": "SBX-X-LIST"}]
    assert fake.calls == []
    out, fake = _run(repo, monkeypatch, [])
    assert out["opened"] == [{"request": "req-1", "issue": 77}]
    assert fake.calls[0][1]["labels"] == [cr.LABEL]
    existing = [{"number": 77, "state": "open", "body": "<!-- correccion-auditoria:req-1 -->"}]
    out, fake = _run(repo, monkeypatch, existing)
    assert out["opened"] == [] and out["kept"] == [{"request": "req-1", "issue": 77}]
    assert fake.calls == []


def test_issue_closes_when_every_defect_is_closed(repo, monkeypatch):
    issues = [{"number": 5, "state": "open", "body": "<!-- correccion-auditoria:req-2 -->"},
              {"number": 6, "state": "closed", "body": "<!-- correccion-auditoria:req-3 -->"}]
    out, fake = _run(repo, monkeypatch, issues)
    assert out["closed"] == [{"request": "req-2", "issue": 5}]
    assert [c[0][0] for c in fake.calls[1:]] == ["repos/owner/repo/issues/5/comments",
                                                 "repos/owner/repo/issues/5"]
