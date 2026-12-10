"""CHG-0917 (part C of "ficha lista para programar"): audit findings that need a
decision of the ficha are FICHA_BRECHA, never a reopened obligation for
Programming. Synthetic reports in a temporary git repository; the login
fixture is copied as is (derived content already in the repo)."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from pilot.orchestrator.reuse_assessment import (
    FINDING_POLICY_VERSION, ReuseBlocked, collect_findings, finding_policy)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pilot/audit"))
import validate_report as vr  # noqa: E402

FIXTURE = "analysis/fixtures/sbx_b2b_login"
FRONTEND = "frontend/src/app/sbx-b2b-login/page.tsx"
RULE = "SBX-B2B-R-ERROR-SAFE-MESSAGE"
GAP = "ficha:errors/SBX-B2B-E-RATE/action"


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(root: Path) -> str:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "c"], cwd=root, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _finding(fid, kind="DEFECT", behavior="", defect="x"):
    return {"id": fid, "kind": kind, "status": "CONFIRMED", "code": "RULE:" + RULE,
            "location": {"file": FRONTEND, "start_line": 1}, "defect": defect,
            "expected": {"behavior": behavior, "contract_refs": [FIXTURE + "/screen_contract.json"]},
            "correction": {"code": "c", "targets": [FRONTEND], "proposed_only": True}}


def _closures(rows, version="T7_FINDING_CLOSURES_V3"):
    return json.dumps({"schema_version": version, "closures": rows})


def _brecha(finding="req-1:F-CTA", path=GAP, **extra):
    return {"finding": finding, "rule_code": RULE, "resolution": "FICHA_BRECHA", "fixture": FIXTURE,
            "ficha_path": path, "justification": "Qué hace el botón no lo define la ficha.",
            "approved_by": "owner", "approved_on": "2026-12-10", **extra}


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    screen = json.loads((ROOT / FIXTURE / "screen_contract.json").read_text("utf-8"))
    for error in screen["contract"]["errors"]:
        error.pop("action", None)   # the gap stays open whatever the ficha defines later
    _write(tmp_path, f"{FIXTURE}/screen_contract.json", json.dumps(screen, ensure_ascii=False, indent=2))
    _write(tmp_path, f"{FIXTURE}/direct_rules.json", (ROOT / FIXTURE / "direct_rules.json").read_text("utf-8"))
    _write(tmp_path, FRONTEND, "export default function Page() { return null }\n")
    _write(tmp_path, "pilot/registry/finding_closures.json", _closures([], "T7_FINDING_CLOSURES_V1"))
    return tmp_path


def _report(root: Path, findings):
    _write(root, "pilot/runs/req-1/audit/report.json", json.dumps({"schema_version": "X", "findings": findings}))


# ------------------------------------------------------------------ T7 policy

def test_a_ficha_brecha_finding_is_informed_and_never_reopens(repo):
    _report(repo, [_finding("F-FICHA-CTA-BEHAVIOR", kind="GOVERNANCE_GAP",
                            defect="[FICHA_BRECHA] qué hace el botón", behavior=GAP)])
    policy, notes = finding_policy(collect_findings(repo, _commit(repo), "req-9"), {RULE})
    assert policy["open_defects"] == [] and policy["version"] == FINDING_POLICY_VERSION
    assert policy["informed"] == [{"finding": "req-1:F-FICHA-CTA-BEHAVIOR", "rule_code": RULE,
                                   "kind": "GOVERNANCE_GAP"}]
    assert notes == ["HALLAZGO_FICHA_BRECHA_NO_REABRE:req-1:F-FICHA-CTA-BEHAVIOR"]


def test_the_same_symptom_as_a_defect_still_reopens(repo):
    """CHG-0788 unchanged: a DEFECT with RULE: reopens as today."""
    _report(repo, [_finding("F-CTA")])
    policy, _ = finding_policy(collect_findings(repo, _commit(repo), "req-9"), {RULE})
    assert [d["finding"] for d in policy["open_defects"]] == ["req-1:F-CTA"]


def test_an_owner_ficha_brecha_closure_holds_while_the_gap_exists(repo):
    _report(repo, [_finding("F-CTA")])
    _write(repo, "pilot/registry/finding_closures.json", _closures([_brecha()]))
    policy, notes = finding_policy(collect_findings(repo, _commit(repo), "req-9"), {RULE})
    assert policy["open_defects"] == [] and policy["closed"] == ["req-1:F-CTA"]
    assert notes == ["HALLAZGO_FICHA_BRECHA_NO_REABRE:req-1:F-CTA:" + GAP]
    assert set(policy) == {"version", "cutoff_commit", "reports", "closed", "open_defects", "informed"}


def test_once_the_ficha_defines_it_the_finding_counts_again(repo):
    _report(repo, [_finding("F-CTA")])
    _write(repo, "pilot/registry/finding_closures.json", _closures([_brecha()]))
    screen = json.loads((repo / FIXTURE / "screen_contract.json").read_text("utf-8"))
    for error in screen["contract"]["errors"]:
        error["action"] = {"kind": "BUTTON", "behavior": "RETURN_TO_FORM_NO_RESUBMIT",
                           "decision_ref": "owner 10/12"}
    _write(repo, f"{FIXTURE}/screen_contract.json", json.dumps(screen, ensure_ascii=False, indent=2))
    policy, notes = finding_policy(collect_findings(repo, _commit(repo), "req-9"), {RULE})
    assert [d["finding"] for d in policy["open_defects"]] == ["req-1:F-CTA"]
    assert notes == ["HALLAZGO_FICHA_DEFINIDA_REABRE:req-1:F-CTA:" + GAP]


def test_the_cutoff_fixes_the_closure_for_replays(repo):
    _report(repo, [_finding("F-CTA")])
    before = _commit(repo)
    _write(repo, "pilot/registry/finding_closures.json", _closures([_brecha()]))
    _commit(repo)
    policy, _ = finding_policy(collect_findings(repo, before, "req-9"), {RULE})
    assert [d["finding"] for d in policy["open_defects"]] == ["req-1:F-CTA"]


@pytest.mark.parametrize("row", [
    _brecha(fixture="analysis/fixtures/../x"), _brecha(path="errors/x"), _brecha(justification=""),
    {**_brecha(), "extra": 1}])
def test_a_malformed_ficha_brecha_closure_stops(repo, row):
    _report(repo, [_finding("F-CTA")])
    _write(repo, "pilot/registry/finding_closures.json", _closures([row]))
    with pytest.raises(ReuseBlocked, match="CIERRES_HALLAZGOS_INVALIDO"):
        collect_findings(repo, _commit(repo), "req-9")


def test_ficha_brecha_rows_need_the_v3_registry(repo):
    _report(repo, [_finding("F-CTA")])
    _write(repo, "pilot/registry/finding_closures.json", _closures([_brecha()], "T7_FINDING_CLOSURES_V2"))
    with pytest.raises(ReuseBlocked, match="CIERRES_HALLAZGOS_INVALIDO"):
        collect_findings(repo, _commit(repo), "req-9")


def test_a_closure_whose_fixture_is_missing_stops(repo):
    _report(repo, [_finding("F-CTA")])
    _write(repo, "pilot/registry/finding_closures.json",
           _closures([_brecha(fixture="analysis/fixtures/sbx_nope")]))
    with pytest.raises(ReuseBlocked, match="CIERRES_HALLAZGOS_INVALIDO"):
        collect_findings(repo, _commit(repo), "req-9")


def test_the_repository_closures_registry_still_loads():
    from pilot.orchestrator.reuse_assessment import _closures_at
    sha = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    assert isinstance(_closures_at(ROOT, sha), dict)


# ------------------------------------------------------------------ report validator

def test_a_defect_resting_on_a_gap_must_be_reclassified():
    report = {"findings": [_finding("F-CTA", behavior="Debe hacer lo de " + GAP + "/behavior.")]}
    assert vr.ficha_checks(report, [GAP]) == ["AUDIT_FINDING_FICHA_BRECHA:F-CTA"]
    backed = {"findings": [_finding("F-CTA", behavior="ficha:errors/SBX-B2B-E-RATE/action_label")]}
    assert vr.ficha_checks(backed, [GAP]) == []


def test_a_ficha_brecha_finding_is_well_formed():
    good = _finding("F-FICHA-CTA", kind="GOVERNANCE_GAP", defect="[FICHA_BRECHA] falta", behavior=GAP)
    assert vr.ficha_checks({"findings": [good]}, [GAP]) == []
    for bad in (dict(good, kind="DEFECT"), dict(good, defect="falta"),
                dict(good, expected={"behavior": "sin cita"})):
        assert vr.ficha_checks({"findings": [bad]}, [GAP]) == ["AUDIT_FINDING_FICHA_BRECHA_INVALID:F-FICHA-CTA"]


def test_every_published_report_keeps_its_result():
    """Reports before CHG-0917 cite no ficha path: the check adds nothing."""
    reports = sorted(ROOT.glob("pilot/runs/*/audit/report.json"))
    assert reports
    for file in reports:
        report = json.loads(file.read_text("utf-8"))
        assert vr.ficha_checks(report, vr.request_gap_paths(file, ROOT)) == [], file


def test_the_req_1005_cta_finding_cites_no_ficha_path_yet():
    """The finding that reopened the obligation (CHG-0788) is a candidate for
    the owner's FICHA_BRECHA closure (separate PR); nothing changes here."""
    report = json.loads((ROOT / "pilot/runs/req-1005/audit/report.json").read_text("utf-8"))
    finding = next(f for f in report["findings"] if f["id"] == "F-ERROR-CTA-NOT-ACTIONABLE")
    assert finding["kind"] == "DEFECT" and vr._cited(copy.deepcopy(finding)) == []
