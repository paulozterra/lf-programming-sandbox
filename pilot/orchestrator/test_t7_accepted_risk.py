"""CHG-0888: the owner accepts a known risk on an audit finding (ACCEPTED_RISK).

Hermetic: a fixed git tree in tmp_path (no network, no gh, no database).
- V1 closure rows (closure by correction) behave exactly as before, in a V1
  or a V2 registry.
- A current ACCEPTED_RISK closes its finding: no reopening, no stop (even on
  an integrated migration V<n>), and the policy records it (accepted_risks).
- Past its review_by, at the cutoff commit's date (never the wall clock), the
  finding is open again and T7 logs HALLAZGO_RIESGO_ACEPTADO_VENCIDO.
- A malformed, non-owner, duplicated or mis-keyed row stops with
  CIERRES_HALLAZGOS_INVALIDO.
- Parity: the golden of the real req-186/286/1005 findings is identical with
  a V2 registry that holds an unrelated accepted risk.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot.orchestrator import test_t7_data_findings as data_findings  # noqa: E402
from pilot.orchestrator.reuse_assessment import (  # noqa: E402
    ReuseBlocked, _apply_open_findings, accepted_risk_notes, collect_findings,
    finding_areas, finding_policy)

MIGRATIONS = "apps/time-service/src/main/resources/db/migration"
ROLLBACKS = "apps/time-service/src/main/resources/db/rollback"
V2, U2 = f"{MIGRATIONS}/V2__sbx_y.sql", f"{ROLLBACKS}/U2__sbx_y.sql"
BACKEND = "apps/time-service/src/main/java/lf/sandbox/time/y/YController.java"
RULE = "SBX-Y-R-COMPANIES"
RULES = {RULE, "SBX-Y-R-OTHER"}
CLOSURES = "pilot/registry/finding_closures.json"
CUTOFF = "2027-03-31T23:30:00+00:00"   # cutoff commit date (UTC day 2027-03-31)

CORRECTED = {"finding": "req-1:F-OLD", "rule_code": "SBX-Y-R-OTHER", "correction_ref": "PR #12",
             "verification": {"kind": "EXAM", "ref": "PR #11 examen oculto PASS"},
             "approved_by": "owner", "approved_on": "2026-12-07"}


def _accepted(**over):
    row = {"finding": "req-1:F-V", "rule_code": RULE, "resolution": "ACCEPTED_RISK",
           "justification": "Escenario no alcanzable en el sandbox; V2 integrada es inmutable.",
           "reopen_if": "Aparece un camino que guarda cuentas con company_code fuera de la semilla.",
           "review_by": "2027-03-31", "approved_by": "owner", "approved_on": "2026-12-08"}
    row.update(over)
    return {k: v for k, v in row.items() if v is not None}


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _registry(root: Path, rows, version="T7_FINDING_CLOSURES_V2"):
    _write(root, CLOSURES, json.dumps({"schema_version": version, "closures": rows}))


def _report(root: Path, request: str, findings):
    _write(root, f"pilot/runs/{request}/audit/report.json",
           json.dumps({"schema_version": "X", "findings": findings}))


def _finding(fid, rule, file, kind="DEFECT"):
    return {"id": fid, "kind": kind, "status": "CONFIRMED", "code": "RULE:" + rule,
            "location": {"file": file, "start_line": 10}}


def _commit(root: Path, date: str = CUTOFF) -> str:
    env = {**os.environ, "GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date}
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "c"], cwd=root, check=True, env=env)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    for rel in (V2, U2, BACKEND):
        _write(tmp_path, rel, "-- " + rel + "\n")
    _report(tmp_path, "req-1", [_finding("F-V", RULE, V2), _finding("F-OLD", "SBX-Y-R-OTHER", U2)])
    return tmp_path


# ------------------------------------------------------------------ V1 rows as before

@pytest.mark.parametrize("version", ["T7_FINDING_CLOSURES_V1", "T7_FINDING_CLOSURES_V2"])
def test_corrected_row_closes_as_before_and_policy_has_no_accepted_risks(repo, version):
    _registry(repo, [CORRECTED], version)
    collected = collect_findings(repo, _commit(repo), "req-9")
    policy, notes = finding_policy(collected, {"SBX-Y-R-OTHER"})
    assert policy["closed"] == ["req-1:F-OLD"] and policy["open_defects"] == []
    assert "accepted_risks" not in policy and collected["accepted_risks"] == []
    assert accepted_risk_notes(collected, {"SBX-Y-R-OTHER"}) == []
    assert notes == ["HALLAZGO_FUERA_DEL_PEDIDO:req-1:F-V:SBX-Y-R-COMPANIES:"
                     "REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE"]


def test_without_the_accepted_risk_a_migration_finding_still_stops(repo):
    _registry(repo, [CORRECTED])
    collected = collect_findings(repo, _commit(repo), "req-9")
    with pytest.raises(ReuseBlocked,
                       match="^REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE:req-1:F-V$"):
        finding_policy(collected, RULES)


# ------------------------------------------------------------------ current accepted risk

def test_current_accepted_risk_neither_reopens_nor_stops_and_is_recorded(repo):
    _registry(repo, [CORRECTED, _accepted()])
    collected = collect_findings(repo, _commit(repo), "req-9")   # cutoff day == review_by
    assert collected["defects"] == [] and finding_areas(collected) == []
    policy, notes = finding_policy(collected, RULES)
    assert policy["open_defects"] == [] and policy["closed"] == ["req-1:F-OLD"]
    assert policy["accepted_risks"] == [{
        "finding": "req-1:F-V", "rule_code": RULE, "status": "VIGENTE",
        "review_by": "2027-03-31", "reopen_if": _accepted()["reopen_if"],
        "justification": _accepted()["justification"], "approved_on": "2026-12-08"}]
    assert notes == []
    assert accepted_risk_notes(collected, RULES) == [
        "HALLAZGO_RIESGO_ACEPTADO_VIGENTE:req-1:F-V:2027-03-31"]
    # The reused DATA row stays REUSE_AS_IS: nothing to reopen.
    row = data_findings._row("REQ-" + RULE, "REUSE_AS_IS", V2, [V2])
    out = _apply_open_findings(dict(row), {"source_requirement_id": RULE,
                                           "execution_area": "DATA"}, policy, repo)
    assert out["decision"] == "REUSE_AS_IS" and out["path"] == V2


def test_accepted_risk_of_another_rule_is_not_in_the_policy(repo):
    _registry(repo, [_accepted()])
    collected = collect_findings(repo, _commit(repo), "req-9")
    policy, _ = finding_policy(collected, {"SBX-Y-R-OTHER"})
    assert "accepted_risks" not in policy
    assert accepted_risk_notes(collected, {"SBX-Y-R-OTHER"}) == []


def test_accepted_risk_with_another_rule_code_does_not_apply(repo):
    _registry(repo, [_accepted(rule_code="SBX-Y-R-OTHER")])
    collected = collect_findings(repo, _commit(repo), "req-9")
    assert collected["accepted_risks"] == []
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE:"):
        finding_policy(collected, RULES)


# ------------------------------------------------------------------ expired accepted risk

def test_expired_accepted_risk_is_open_again_with_a_typed_note(repo):
    _registry(repo, [_accepted(review_by="2027-03-30")])
    collected = collect_findings(repo, _commit(repo), "req-9")   # cutoff day 2027-03-31
    assert sorted(d["finding"] for d in collected["defects"]) == ["req-1:F-OLD", "req-1:F-V"]
    assert accepted_risk_notes(collected, RULES) == [
        "HALLAZGO_RIESGO_ACEPTADO_VENCIDO:req-1:F-V:2027-03-30"]
    with pytest.raises(ReuseBlocked,
                       match="^REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE:req-1:F-V$"):
        finding_policy(collected, RULES)


def test_expired_accepted_risk_on_a_reopenable_file_reopens_and_is_recorded(repo):
    _report(repo, "req-1", [_finding("F-B", RULE, BACKEND)])
    _registry(repo, [_accepted(finding="req-1:F-B", review_by="2027-03-30")])
    policy, _ = finding_policy(collect_findings(repo, _commit(repo), "req-9"), RULES)
    assert policy["open_defects"] == [{"finding": "req-1:F-B", "rule_code": RULE,
                                       "file": BACKEND, "area": "BACKEND"}]
    assert [(r["finding"], r["status"]) for r in policy["accepted_risks"]] == [
        ("req-1:F-B", "VENCIDO")]


def test_expiry_follows_the_cutoff_commit_not_the_wall_clock(repo):
    _registry(repo, [_accepted()])
    early = _commit(repo, "2026-12-09T10:00:00+00:00")
    late = _commit(repo, "2027-04-01T00:00:01+00:00")
    assert [d["status"] for d in collect_findings(repo, early, "req-9")["accepted_risks"]] == [
        "VIGENTE"]
    assert [d["status"] for d in collect_findings(repo, late, "req-9")["accepted_risks"]] == [
        "VENCIDO"]
    # The late cutoff expires the risk although the clock running this test
    # may be before review_by; a replay at the early cutoff stays current.


# ------------------------------------------------------------------ strict validation

@pytest.mark.parametrize("rows,version", [
    ([_accepted()], "T7_FINDING_CLOSURES_V1"),                       # V1 has no accepted risks
    ([_accepted()], "T7_FINDING_CLOSURES_V4"),                       # unknown version (V3: CHG-0917)
    ([_accepted(approved_by="coordinator")], None),                  # only the owner
    ([_accepted(approved_by=None)], None),                           # missing key
    ([_accepted(), _accepted()], None),                              # one row per finding
    ([CORRECTED, {**_accepted(), "finding": "req-1:F-OLD"}], None),  # duplicated with a V1 row
    ([{**_accepted(), "correction_ref": "PR #1"}], None),            # extra key
    ([{**_accepted(), "verification": {"kind": "EXAM", "ref": "x"}}], None),
    ([_accepted(justification=None)], None),
    ([_accepted(reopen_if="")], None),
    ([_accepted(resolution="WONT_FIX")], None),
    ([_accepted(review_by="31/03/2027")], None),
    ([_accepted(review_by="2027-02-30")], None),                     # not a date
    ([_accepted(review_by="2026-12-08")], None),                     # not after approved_on
    ([_accepted(approved_on="2026-12")], None),
    ([_accepted(justification="ver https://example.invalid/x")], None),
    ([_accepted(justification="contacto persona@example.invalid")], None),
    ([_accepted(reopen_if="dos\nlíneas")], None),
    ([_accepted(justification="x" * 401)], None),
    ([_accepted(finding="F-V")], None),                              # not <request>:F-<id>
    ([_accepted(rule_code="")], None),
])
def test_malformed_registry_stops(repo, rows, version):
    _registry(repo, rows, version or "T7_FINDING_CLOSURES_V2")
    with pytest.raises(ReuseBlocked, match="^CIERRES_HALLAZGOS_INVALIDO$"):
        collect_findings(repo, _commit(repo), "req-9")


def test_v2_registry_with_only_v1_rows_is_valid(repo):
    _registry(repo, [CORRECTED])
    assert collect_findings(repo, _commit(repo), "req-9")["closed"][0]["finding"] == "req-1:F-OLD"


# ------------------------------------------------------------------ parity (golden on main)

def test_parity_golden_is_identical_with_an_unrelated_accepted_risk(tmp_path, monkeypatch):
    golden = json.loads((data_findings.PARITY / "golden.json").read_text("utf-8"))
    real = data_findings._write

    def write(root, rel, text):
        if rel == CLOSURES:
            text = json.dumps({"schema_version": "T7_FINDING_CLOSURES_V2", "closures": [
                _accepted(finding="req-77:F-UNRELATED", rule_code="SBX-UNRELATED-R-X")]})
        real(root, rel, text)

    monkeypatch.setattr(data_findings, "_write", write)
    assert data_findings.parity_outputs(tmp_path) == golden
