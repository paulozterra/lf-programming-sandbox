"""CHG-1250 (P2 del plan del Harness): el adaptador traduce los reportes
actuales de la ruta a lf-validation-report/v1 sin tocar a los validadores.

Las entradas salen de los validadores reales (validate_report.route_checks,
ficha_checks, validate y closure_policy), no de cadenas escritas a mano, salvo
los códigos que necesitan git o la skill fijada. Sin red, sin token.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/audit"))
from pilot.harness import validation_adapter as va  # noqa: E402
from pilot import closure_policy  # noqa: E402
import validate_report  # noqa: E402

UNTOUCHED = {  # sección 4b: no se editan hasta E4
    "pilot/closure_policy.py", "pilot/policy_c_handoff.py", "pilot/audit/validate_report.py"}


def audit_input():
    return {"base_commit": "a" * 40,
            "acceptance_criteria": ["RULE:SBX-1 :: uno", "RULE:SBX-2 :: dos"]}


def good_report():
    return {"audit_context": {"source_revision": "a" * 40, "promotion_authorized": False},
            "audit_tasks": [{"id": "RULE:SBX-1", "status": "PASS"},
                            {"id": "RULE:SBX-2", "status": "PASS"}],
            "checklist": [{"ekb_code": "LF-ROUTE-X"}], "findings": []}


def test_every_route_failure_kept_with_domain_and_shape():
    report = good_report()
    report["audit_context"] = {"source_revision": "b" * 40, "promotion_authorized": True}
    report["audit_tasks"] = [{"id": "RULE:SBX-1", "status": "BLOCKED"}]
    report["checklist"] = [{"ekb_code": "LF-NOPE"}]
    report["findings"] = [{"id": "F-FICHA-x", "kind": "DEFECT", "defect": "x"}]
    errors = validate_report.route_checks(report, audit_input(), ["LF-ROUTE-X"])
    errors += validate_report.ficha_checks(report, [])
    out = va.audit_report(errors, request=None, ekb_checked=True)
    assert va.shape_errors(out) == []
    assert out["verdict"] == "FAIL" and out["failure_count"] == len(errors) == 6
    got = [(f["domain"], f["code"]) for f in out["failures"]]
    assert got == [
        ("route", "AUDIT_REPORT_INVALID:SOURCE_REVISION_NOT_REQUEST_CLOSE"),
        ("route", "AUDIT_REPORT_INVALID:PROMOTION_NOT_ALLOWED"),
        ("route", "AUDIT_CRITERIA_UNJUSTIFIED"),
        ("route", "AUDIT_CRITERIA_UNCOVERED"),
        ("ekb", "AUDIT_EKB_CODE_UNKNOWN"),
        ("ficha", "AUDIT_FINDING_FICHA_BRECHA_INVALID"),
    ]
    assert out["failures"][3]["detail"] == "RULE:SBX-2"
    assert out["domains"] == {"destination": "PASS", "input": "PASS", "route": "FAIL", "ekb": "FAIL",
                              "ficha": "FAIL", "provenance": "PASS", "skill": "PASS"}
    assert out["domains_not_run"] == []
    assert all("action" not in f for f in out["failures"])      # no se inventa
    assert out["destination"] == {"id": "sandbox", "repo": "paulozterra/lf-programming-sandbox",
                                  "mode": "in_repo"}


def test_clean_run_passes():
    errors = validate_report.route_checks(good_report(), audit_input(), ["LF-ROUTE-X"])
    out = va.audit_report(errors, request=None, ekb_checked=True)
    assert errors == [] and out["verdict"] == "PASS" and va.shape_errors(out) == []
    assert set(out["domains"].values()) == {"PASS"}


def test_unreadable_input_leaves_other_domains_not_run(tmp_path):
    errors = validate_report.validate(tmp_path / "missing.json", tmp_path)
    assert errors == ["AUDIT_REPORT_INVALID:UNREADABLE"]
    out = va.audit_report(errors, request=None, ekb_checked=True)
    assert out["domains_not_run"] == ["route", "ekb", "ficha", "provenance", "skill"]
    assert out["verdict"] == "FAIL" and va.shape_errors(out) == []


def test_provenance_failure_means_skill_not_run():
    out = va.audit_report(["AUDIT_PROVENANCE:UNRESOLVED"], request=None, ekb_checked=False)
    assert "ekb" not in out["domains"]                 # sin --ekb no se declara
    assert out["domains_not_run"] == ["skill"]
    assert out["failures"] == [{"domain": "provenance", "code": "AUDIT_PROVENANCE",
                                "detail": "UNRESOLVED"}]


def test_skill_and_unknown_errors_fail_closed():
    out = va.audit_report(["SKILL:checklist vacío", "ALGO_NUEVO:x", "texto sin código"],
                          request=None, ekb_checked=True)
    codes = [(f["domain"], f["code"]) for f in out["failures"]]
    assert codes == [("skill", "AUDIT_SKILL_FINDING"), ("unclassified", "ALGO_NUEVO"),
                     ("unclassified", "AUDIT_ERROR_UNCLASSIFIED")]
    assert out["verdict"] == "FAIL" and va.shape_errors(out) == []


def test_every_code_emitted_by_validate_report_is_classified():
    """Todo literal de código en validate_report.py tiene dominio propio."""
    import re
    text = (ROOT / "pilot/audit/validate_report.py").read_text("utf-8")
    literals = set(re.findall(r'"((?:AUDIT|SKILL)[A-Z_]*(?::[A-Z_]+)?)', text))
    status = {"AUDIT_REPORT_VALID", "AUDIT_REPORT_INVALID"}    # estados de la línea, no errores
    assert status < literals
    for literal in literals - status:
        domains = {va._classify(literal)[0], va._classify(literal + ":x")[0]}
        assert domains != {va.UNCLASSIFIED}, literal


def test_cli_line_truncation_and_status_parity(tmp_path):
    errors = ["AUDIT_CRITERIA_UNCOVERED:RULE:%d" % i for i in range(50)]
    line = {"report": "pilot/runs/req-9/audit/report.json", "status": "AUDIT_REPORT_INVALID",
            "errors": errors, "error_count": 70}
    out = va.audit_report_from_line(line, ekb_checked=True)
    assert out["failures"][-1]["code"] == "ADAPTER_ERRORS_TRUNCATED"
    assert out["failure_count"] == 51 and va.shape_errors(out) == []
    lie = {"report": "pilot/runs/req-9/audit/report.json", "status": "AUDIT_REPORT_VALID",
           "errors": errors[:1], "error_count": 1}
    out = va.audit_report_from_line(lie, ekb_checked=True)
    assert [f["code"] for f in out["failures"]][-1] == "ADAPTER_STATUS_MISMATCH"
    ok = {"report": "pilot/runs/req-9/audit/report.json", "status": "AUDIT_REPORT_VALID",
          "errors": [], "error_count": 0}
    assert va.audit_report_from_line(ok, ekb_checked=True)["verdict"] == "PASS"


def test_cli_writes_reports(tmp_path):
    lines = tmp_path / "audit.jsonl"
    lines.write_text("\n".join([
        json.dumps({"report": "pilot/runs/req-9/audit/report.json", "status": "AUDIT_REPORT_VALID",
                    "errors": [], "error_count": 0}),
        json.dumps({"status": "NO_AUDIT_REPORTS"})]) + "\n", "utf-8")
    out = tmp_path / "out"
    assert va.main([str(lines), "--ekb", "--out", str(out)]) == 0
    files = list(out.glob("audit_report-*.json"))
    assert len(files) == 1
    assert va.shape_errors(json.loads(files[0].read_text("utf-8"))) == []


def test_subject_hash_when_file_exists(tmp_path):
    shutil.copytree(ROOT / "pilot/config", tmp_path / "pilot/config", dirs_exist_ok=True)
    path = tmp_path / "pilot/runs/req-9/audit/report.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{}")
    out = va.audit_report_from_line({"report": "pilot/runs/req-9/audit/report.json",
                                     "status": "AUDIT_REPORT_VALID", "errors": [], "error_count": 0},
                                    ekb_checked=True, root=tmp_path)
    assert out["subject"] == {"path": "pilot/runs/req-9/audit/report.json",
                              "sha256": hashlib.sha256(b"{}").hexdigest()}
    assert out["destination"]["id"] == "sandbox"


def test_incoherent_destination_fails_instead_of_assuming_sandbox(tmp_path):
    shutil.copytree(ROOT / "pilot/config", tmp_path / "pilot/config", dirs_exist_ok=True)
    (tmp_path / "pilot/runs/req-9").mkdir(parents=True)
    (tmp_path / "pilot/runs/req-9/destination.json").write_text("{}", "utf-8")
    out = va.audit_report([], request="req-9", ekb_checked=True, root=tmp_path)
    assert out["destination"] is None
    assert out["failures"] == [{"domain": "destination", "code": "REGISTRO_DESTINO_INCOHERENTE"}]
    assert out["verdict"] == "FAIL" and va.shape_errors(out) == []


def test_foreign_destination_returns_only_hashes():
    rep = va._Report("x", ["skill"], {"id": "saly", "repo": "o/privado", "mode": "remote"})
    assert rep.text("fragmento de código") == {
        "sha256": hashlib.sha256("fragmento de código".encode()).hexdigest()}
    rep = va._Report("x", ["skill"], None)
    assert isinstance(rep.text("x"), dict)            # sin destino resuelto, tampoco texto


def test_closure_gate_block_and_pass():
    try:
        closure_policy.identity("lf/evidence/no-valida")
    except closure_policy.ClosureBlocked as exc:
        blocked = exc
    out = va.closure_gate("evidence", blocked, request=None)
    assert out["failures"] == [{"domain": "evidence", "code": "CLOSURE_PATH_NOT_ALLOWED",
                                "detail": {"waiting": False, "detail": "branch"}}]
    assert va.shape_errors(out) == []
    wait = va.closure_gate("chain-complete", closure_policy.ClosureBlocked("CLOSURE_LOTS_PENDING"),
                           request=None)
    assert wait["failures"][0]["detail"] == {"waiting": True}
    ok = va.closure_gate("evidence", {"kind": "evidence", "request": "req-9", "lots": 2}, request=None)
    assert ok["verdict"] == "PASS" and va.shape_errors(ok) == []
    bad = va.closure_gate("evidence", {"kind": "deploy-package"}, request=None)
    assert bad["failures"][0]["code"] == "CLOSURE_OUTCOME_INVALID"
    assert va.closure_gate("otro", {}, request=None)["verdict"] == "FAIL"


def test_wait_codes_parity_with_closure_policy():
    assert va._closure_wait(ROOT) == closure_policy.WAIT


@pytest.mark.parametrize("mutate,code", [
    (lambda r: r.update(verdict="PASS"), "SHAPE_VERDICT_INCOHERENT"),
    (lambda r: r.update(failure_count=0), "SHAPE_FAILURE_COUNT"),
    (lambda r: r.update(domains_not_run=[]), "SHAPE_DOMAINS_NOT_RUN"),
    (lambda r: r["domains"].update(route="PASS"), "SHAPE_FAILURE_DOMAIN_NOT_FAIL"),
    (lambda r: r.update(schema_version="v0"), "SHAPE_SCHEMA_VERSION"),
])
def test_shape_check_catches_incoherence(mutate, code):
    out = va.audit_report(["AUDIT_CRITERIA_UNCOVERED:R", "AUDIT_PROVENANCE:X"],
                          request=None, ekb_checked=True)
    assert va.shape_errors(out) == []
    mutate(out)
    assert code in va.shape_errors(out)


def test_adapter_does_not_import_or_change_the_validators():
    text = (ROOT / "pilot/harness/validation_adapter.py").read_text("utf-8")
    assert "import closure_policy" not in text and "import validate_report" not in text
    assert "supabase" not in text.lower() and "requests" not in text
    for path in UNTOUCHED:
        assert (ROOT / path).is_file()


# CHG-1251: ensayo con la skill fijada y el EKB. Si validate_report.py no pudo
# leer el EKB o la configuración, imprime BLOCKED y sale con 1; el adaptador no
# puede callar esa línea ni salir con 0.
def _blocked_reasons(monkeypatch):
    import audit_config
    import ekb_reader
    monkeypatch.delenv("LF_EKB_READONLY_URL", raising=False)
    reasons = []
    with pytest.raises(ekb_reader.EkbError) as exc:
        ekb_reader.read_codes(audit_config.load("lf"))
    reasons.append(str(exc.value))
    with pytest.raises(audit_config.AuditConfigError) as exc:
        audit_config.load("no-existe")
    reasons.append(str(exc.value))
    return reasons


def test_blocked_line_is_a_fail_not_silence(tmp_path, monkeypatch, capsys):
    ekb_reason, config_reason = _blocked_reasons(monkeypatch)
    assert ekb_reason.startswith("AUDIT_EKB_UNAVAILABLE:")
    lines = tmp_path / "lines.jsonl"
    lines.write_text(json.dumps({"status": "BLOCKED", "reason": ekb_reason}) + "\n"
                     + json.dumps({"status": "BLOCKED", "reason": config_reason}) + "\n", "utf-8")
    out = tmp_path / "out"
    assert va.main([str(lines), "--ekb", "--out", str(out)]) == 1
    reports = sorted((json.loads(p.read_text("utf-8")) for p in out.glob("*.json")),
                     key=lambda r: r["failures"][0]["domain"])
    assert [r["verdict"] for r in reports] == ["FAIL", "FAIL"]
    ekb, cfg = reports
    assert ekb["failures"] == [{"domain": "ekb", "code": "AUDIT_EKB_UNAVAILABLE",
                                "detail": {"reason": ekb_reason.split(":", 1)[1]}}]
    assert "skill" in ekb["domains_not_run"] and "route" in ekb["domains_not_run"]
    assert cfg["failures"][0]["domain"] == "input" and cfg["failures"][0]["code"] == config_reason.split(":")[0]
    assert all(va.shape_errors(r) == [] and r["destination"] is None for r in reports)


def test_blocked_without_ekb_flag_and_free_text_reason():
    rep = va.blocked_report({"status": "BLOCKED", "reason": "AUDIT_EKB_UNAVAILABLE:x y@z"}, ekb_checked=False)
    assert "ekb" not in rep["domains"]
    assert rep["failures"] == [{"domain": "input", "code": "AUDIT_EKB_UNAVAILABLE"}]   # el texto libre no se copia
    rep = va.blocked_report({"status": "BLOCKED"}, ekb_checked=True)
    assert rep["failures"] == [{"domain": "input", "code": va.BLOCKED_CODE}] and rep["verdict"] == "FAIL"
    assert va.shape_errors(rep) == []


def test_no_audit_reports_stays_silent(tmp_path):
    lines = tmp_path / "lines.jsonl"
    lines.write_text(json.dumps({"status": "NO_AUDIT_REPORTS"}) + "\n", "utf-8")
    assert va.main([str(lines), "--ekb"]) == 0          # igual que validate_report.py: sale con 0
