"""CHG-0788 (A, shadow): per-rule coverage on real committed requests.

Reads git history (CI checks out with fetch-depth 0). Never writes under the
request folder and never changes T7's result.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import rule_coverage, t7_entry

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """CHG-0972: the whole repository as on main at 7e5c611. req-286 is still
    LOTS_PLANNED there (a plan refresh rewrites its lots.json legitimately);
    the coverage reads the request, its git history and the owner registries."""
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main",
                                pinned_repo.MAIN_7E5C611, paths=None)
OPEN = "SIN_COBERTURA:REUSO_CON_HALLAZGO_ABIERTO"
UNVERIFIED = "SIN_COBERTURA:REUSO_SIN_VERIFICACION"
EXCEPTION = "C_EXCEPCION_APROBADA"


def _by_rule(report):
    return {row["rule_code"]: row for row in report["rules"]}


def test_req_1005_shows_the_31_rules_without_lot(pinned):
    report = rule_coverage.check(pinned, "req-1005")
    assert report["cutoff_commit"].startswith("0cc9d0fa")
    assert report["summary"] == {"A_LOTE": 7, EXCEPTION: 3, OPEN: 6, UNVERIFIED: 22}
    assert len(report["without_lot"]) == 31
    rows = _by_rule(report)
    # No false positive: every rule reported without lot is in no implementing lot.
    lots = json.loads((pinned / "pilot/runs/req-1005/lots.json").read_text("utf-8"))["lots"]
    lotted = {rid for lot in lots for rid in lot["requirement_ids"]}
    for code in report["without_lot"]:
        assert not any(rid == "REQ-" + code or rid.startswith("REQ-" + code + "-") for rid in lotted)
    assert {c for c, r in rows.items() if r["status"] == OPEN} == {
        "SBX-B2B-R-AUTH-GENERIC", "SBX-B2B-R-AUTH-OUTCOMES", "SBX-B2B-R-DESIGN-NO-HARDCODE",
        "SBX-B2B-R-ERROR-SAFE-MESSAGE", "SBX-B2B-R-ERROR-TRACE", "SBX-B2B-R-UX-SINGLE-FLIGHT"}
    assert {c for c, r in rows.items() if r["status"] == EXCEPTION} == {
        "SBX-B2B-R-RATE-LIMIT", "SBX-B2B-R-SESSION-CONCURRENCY", "SBX-B2B-R-SESSION-IDLE"}
    # Characterization is listed but never counts as verification.
    assert any(r["characterization_not_counted"] and r["status"] == UNVERIFIED
               for r in rows.values())
    assert rows["SBX-B2B-R-DATA-ATTEMPTS"]["notes"] == [
        "REQUISITO_HERMANO_REUTILIZADO:REQ-SBX-B2B-R-DATA-ATTEMPTS"]


def test_req_286_only_the_declared_dependencies_lack_a_lot(pinned):
    report = rule_coverage.check(pinned, "req-286")
    assert report["without_lot"] == [
        "SBX-B2B-R-AUTH-GENERIC", "SBX-B2B-R-RATE-LIMIT",
        "SBX-B2B-R-SESSION-CONCURRENCY", "SBX-B2B-R-SESSION-IDLE"]
    assert _by_rule(report)["SBX-B2B-R-AUTH-GENERIC"]["status"] == UNVERIFIED


def test_exceptions_registry_holds_exactly_the_three_owner_exceptions():
    rows = rule_coverage.exceptions(ROOT)
    assert sorted(rows) == ["SBX-B2B-R-RATE-LIMIT", "SBX-B2B-R-SESSION-CONCURRENCY",
                            "SBX-B2B-R-SESSION-IDLE"]
    assert {r["reason"] for r in rows.values()} == {
        "dependencia declarada del login existente; no verificada"}
    assert "SBX-B2B-R-AUTH-GENERIC" not in rows


def test_closures_registry_holds_only_owner_approved_closures():
    # CHG-0885: the registry started empty; each row is an owner decision
    # with the exact keys T7 accepts (reuse_assessment._closures_at).
    # CHG-0888: V2 adds owner-accepted risks (ACCEPTED_RISK, no correction).
    # CHG-0918: V3 adds the owner's FICHA_BRECHA closures (CHG-0917).
    # CHG-1243: V4 adds the owner's RECORDED_IN closures.
    from pilot.orchestrator.reuse_assessment import (
        ACCEPTED_RISK_KEYS, CLOSURE_KEYS, FICHA_BRECHA_KEYS, FINDING_ID, RECORDED_IN_KEYS, _closures_at)
    data = json.loads((ROOT / "pilot/registry/finding_closures.json").read_text("utf-8"))
    assert set(data) == {"schema_version", "closures"}
    assert data["schema_version"] == "T7_FINDING_CLOSURES_V4"
    findings = [row["finding"] for row in data["closures"]]
    assert len(findings) == len(set(findings))
    for row in data["closures"]:
        assert row["approved_by"] == "owner" and FINDING_ID.fullmatch(row["finding"])
        if row.get("resolution") == "ACCEPTED_RISK":
            assert set(row) == ACCEPTED_RISK_KEYS
            continue
        if row.get("resolution") == "FICHA_BRECHA":
            assert set(row) == FICHA_BRECHA_KEYS
            continue
        if row.get("resolution") == "RECORDED_IN":
            assert set(row) == RECORDED_IN_KEYS
            continue
        assert set(row) == CLOSURE_KEYS
        assert set(row["verification"]) == {"kind", "ref"}
        assert row["verification"]["kind"] in ("AUDIT", "EXAM")
    assert findings == ["req-1095:F-DATA-ROLLBACK-FLYWAY-HISTORY",
                        "req-1201:F-DATA-REAPPLY-ORPHAN-ACCOUNT",
                        "req-1005:F-ERROR-CTA-NOT-ACTIONABLE",
                        "req-286:F-ERROR-CTA-NOT-ACTIONABLE",
                        # CHG-1132: corrections verified by the audits of req-1426 and req-1226.
                        "req-1364:F-BE-DB-DOWN-500",
                        "req-1364:F-FE-NO-BLUR-VALIDATION",
                        "req-1364:F-FE-NO-CLIENT-TIMEOUT",
                        "req-1364:F-SEC-LOCKOUT-RELEASED-EARLY",
                        "req-1364:F-SEC-USER-ENUM-TIMING-COST",
                        "req-1005:F-LOCK-WINDOW-SHORTER-THAN-POLICY",
                        "req-1005:F-PENDING-NO-PROCESSING-LABEL",
                        "req-286:F-AUTH-TIMING-LOCKED",
                        "req-286:F-RATE-LIMITED-UNREACHABLE",
                        "req-286:F-SINGLE-FLIGHT-NO-PROCESSING-LABEL",
                        # CHG-1243: one corrected, four recorded in the findings of req-1673.
                        "req-1571:F-BE-NUL-QUERY-500",
                        "req-1571:F-FE-EXPIRED-NO-REFERENCE-CODE",
                        "req-1571:F-FE-FOLLOWUP-TEXT-MISSING-MOBILE",
                        "req-1571:F-FE-GATEWAY-AS-UNEXPECTED",
                        "req-1571:F-FE-HARDCODED-MEASURES"]
    assert sorted(_closures_at(ROOT, "HEAD")) == sorted(findings)  # T7 accepts it as is


def test_data_sibling_note_and_finding_lot_note(monkeypatch, tmp_path):
    folder = tmp_path / "pilot/runs/req-9"
    folder.mkdir(parents=True)
    (folder / "analysis.json").write_text(json.dumps({"applicable_rules": [
        {"rule_code": "SBX-X-R-ATTEMPTS"}, {"rule_code": "SBX-X-R-SAFE"}]}), encoding="utf-8")
    (folder / "reuse_assessment.json").write_text(json.dumps({"obligations": [
        {"requirement_id": "REQ-SBX-X-R-ATTEMPTS", "decision": "REUSE_AS_IS",
         "path": "apps/time-service/src/main/resources/db/migration/V1__x.sql",
         "reason": "HALLAZGO_ABIERTO_DATA_SOLO_LECTURA",
         "evidence": {"kind": "registered_rule", "open_findings": ["req-1:F-LOCK"]}},
        {"requirement_id": "REQ-SBX-X-R-ATTEMPTS-BACKEND", "decision": "EXTEND",
         "evidence": {"kind": "open_audit_finding", "findings": ["req-1:F-LOCK"]}},
        {"requirement_id": "REQ-SBX-X-R-SAFE", "decision": "REUSE_AS_IS",
         "evidence": {"kind": "registered_rule"}}],
        "finding_policy": {"cutoff_commit": "HEAD"}}), encoding="utf-8")
    (folder / "lots.json").write_text(json.dumps({"lots": [
        {"id": "SOL-1", "area": "BACKEND", "requirement_ids": ["REQ-SBX-X-R-ATTEMPTS-BACKEND"]}]}),
        encoding="utf-8")
    monkeypatch.setattr("pilot.orchestrator.reuse_assessment.collect_findings",
                        lambda root, commit, slug: {
                            "cutoff_commit": "c" * 40, "invalid_reports": [], "closed": [],
                            "defects": [{"finding": "req-1:F-LOCK", "rule_code": "SBX-X-R-ATTEMPTS"}],
                            "informed": [{"finding": "req-1:F-GAP", "rule_code": "SBX-X-R-SAFE",
                                          "kind": "GOVERNANCE_GAP"}]})
    monkeypatch.setattr(rule_coverage, "exceptions", lambda root: {})
    before = sorted(p.name for p in folder.iterdir())
    rows = _by_rule(rule_coverage.check(tmp_path, "req-9"))
    assert sorted(p.name for p in folder.iterdir()) == before
    assert rows["SBX-X-R-ATTEMPTS"]["status"] == "A_LOTE"
    assert rows["SBX-X-R-ATTEMPTS"]["notes"] == [
        "EN_LOTE_POR_HALLAZGO:req-1:F-LOCK",
        "REQ-SBX-X-R-ATTEMPTS: hermano reutilizado con hallazgo abierto (F-LOCK); V1 de solo "
        "lectura; un cambio de esquema, si hiciera falta, queda para un pedido posterior"]
    assert rows["SBX-X-R-SAFE"]["status"] == UNVERIFIED
    assert rows["SBX-X-R-SAFE"]["informed_findings_do_not_reopen"] == ["req-1:F-GAP:GOVERNANCE_GAP"]


def test_shadow_report_goes_to_log_and_step_summary_only(monkeypatch, tmp_path, capsys, pinned):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    report = rule_coverage.shadow_report(pinned, "req-286")
    assert "RULE_COVERAGE_SHADOW:req-286:SBX-B2B-R-RATE-LIMIT:" + EXCEPTION in capsys.readouterr().err
    text = summary.read_text("utf-8")
    assert text.startswith("### Cobertura de reglas (sombra) — req-286")
    assert text.count("\n| SBX-B2B-R-") == report["applicable_rules"]


def test_shadow_error_never_changes_t7(monkeypatch, capsys):
    def boom(root, slug):
        raise RuntimeError("x")
    monkeypatch.setattr(rule_coverage, "shadow_report", boom)
    assert t7_entry._shadow_rule_coverage(ROOT, "req-286") is None
    assert capsys.readouterr().err.strip() == "::warning::RULE_COVERAGE_SHADOW_ERROR"


def test_invalid_exceptions_registry_is_reported(monkeypatch, tmp_path):
    (tmp_path / "pilot/registry").mkdir(parents=True)
    (tmp_path / rule_coverage.EXCEPTIONS).write_text(json.dumps(
        {"schema_version": "T7_RULE_COVERAGE_EXCEPTIONS_V1", "exceptions": [{"rule_code": "X"}]}),
        encoding="utf-8")
    with pytest.raises(ValueError, match="RULE_COVERAGE_EXCEPTIONS_INVALID"):
        rule_coverage.exceptions(tmp_path)
