"""CHG-1127: reglas cumplidas y no cumplidas por regla, desde el informe de auditoría."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import rule_verdicts as rv  # noqa: E402
import auditor_job as aj  # noqa: E402

SUMMARY = {"rules": 3, "security": 10, "findings": 1, "confirmed": 1}


def task(code, reason, status="VERIFIED", refs=("EV-READ", "EV-RUN")):
    return {"id": "RULE:" + code, "status": status, "reason": reason, "evidence_refs": list(refs)}


def report(tasks, findings=()):
    return {"audit_context": {"source_revision": "a" * 40},
            "audit_tasks": list(tasks),
            "evidence_catalog": [
                {"id": "EV-READ", "kind": "CODE_READ_ONLY", "capture_ref": "frontend/src/app/x/page.tsx"},
                {"id": "EV-RUN", "kind": "MEASURED_THIS_AUDIT", "capture_ref": "pilot/runs/req-9/audit/evidence/fe_repro.json"}],
            "findings": list(findings)}


def finding(fid, code, kind="DEFECT"):
    return {"id": fid, "code": "RULE:" + code, "kind": kind}


@pytest.mark.parametrize("reason,verdict,formatted", [
    ("CUMPLE: todo medido", rv.CUMPLE, True),
    ("CUMPLE parcial: falta el tiempo", rv.PARCIAL, True),
    ("INCUMPLE: ver F-X", rv.INCUMPLE, True),
    ("DIFERIDA: el owner la difirió", rv.DIFERIDA, True),
    ("NO_EVALUADA: requiere navegador real", rv.NO_EVALUADA, True),
    ("CUMPLE en Inicio: selectores", rv.CUMPLE, False),
    ("INCUMPLE (mitigado): falta", rv.INCUMPLE, False),
    ("CUMPLE por ausencia", rv.CUMPLE, False),
    ("Revisado", rv.SIN_FORMATO, False),
])
def test_verdict_comes_from_the_start_of_the_reason(reason, verdict, formatted):
    assert rv.parse_verdict({"status": "VERIFIED", "reason": reason}) == (verdict, formatted)


def test_unexecuted_task_without_verdict_is_not_evaluated():
    assert rv.parse_verdict({"status": "NOT_EXECUTED", "reason": "sin navegador"}) == (rv.NO_EVALUADA, True)


def test_rows_cover_the_ledger_and_say_where_each_finding_goes_back():
    ledger = {"rules": [
        {"rule_code": "SBX-T-R-A", "state": "CUBIERTA:LOTE_Y_CASO_DEL_EXAMEN", "exams": {"SOL-001": "req9frontend1"}},
        {"rule_code": "SBX-T-R-B", "state": "CUBIERTA:LOTE_Y_CASO_DEL_EXAMEN", "exams": {}},
        {"rule_code": "SBX-T-R-C", "state": "CUBIERTA:LOTE_Y_CASO_DEL_EXAMEN", "exams": {}},
        {"rule_code": "SBX-T-R-D", "state": "CUBIERTA:DIFERIDA_POR_EL_OWNER", "exams": {}}]}
    doc = report([task("SBX-T-R-A", "INCUMPLE: ver F-FE-A"),
                  task("SBX-T-R-B", "CUMPLE: medido"),
                  task("SBX-T-R-C", "CUMPLE parcial: ver F-FE-A")],
                 [finding("F-FE-A", "SBX-T-R-A"), finding("F-FICHA-B", "SBX-T-R-B", "GOVERNANCE_GAP")])
    result = rv.build(doc, ledger, {"SBX-T-R-A": "SALY-T-01 v2", "SBX-T-R-B": rv.NO_OFFICIAL})
    rows = {r["rule_code"]: r for r in result["rows"]}
    assert [r["rule_code"] for r in result["rows"]][0] == "SBX-T-R-A"  # lo incumplido primero
    assert rows["SBX-T-R-A"]["verdict"] == rv.INCUMPLE and rows["SBX-T-R-A"]["returns_to"] == ["Programación"]
    assert rows["SBX-T-R-A"]["exams"] == ["req9frontend1"] and rows["SBX-T-R-A"]["official"] == "SALY-T-01 v2"
    assert rows["SBX-T-R-A"]["code_read"] == ["page.tsx"] and rows["SBX-T-R-A"]["measured"] == ["fe_repro"]
    assert rows["SBX-T-R-B"]["returns_to"] == ["Análisis / equipo funcional"]
    assert rows["SBX-T-R-C"]["findings"] == ["F-FE-A"]  # cita un hallazgo de otra regla
    assert rows["SBX-T-R-D"]["verdict"] == rv.DIFERIDA and rows["SBX-T-R-D"]["returns_to"] == ["owner"]
    assert result["counts"][rv.CUMPLE] == 1 and result["counts"][rv.DIFERIDA] == 1
    assert result["warnings"] == []
    text = rv.table(result)
    assert text.startswith("Reglas cumplidas (4): 1 cumplen, 1 cumplen en parte, 1 no cumplen, 1 diferidas.")
    assert "| SBX-T-R-B | sin regla oficial | Cumple |" in text and "| SBX-T-R-D | sin vincular | Diferida |" in text


def test_warnings_for_what_would_not_go_back_to_correction():
    ledger = {"rules": [{"rule_code": c, "state": "CUBIERTA:LOTE_Y_CASO_DEL_EXAMEN"}
                        for c in ("SBX-T-R-A", "SBX-T-R-B", "SBX-T-R-C", "SBX-T-R-E")]}
    doc = report([task("SBX-T-R-A", "CUMPLE parcial: falta el tiempo máximo"),
                  task("SBX-T-R-B", "CUMPLE: medido"),
                  task("SBX-T-R-C", "CUMPLE en Inicio: selectores")],
                 [finding("F-BE-B", "SBX-T-R-B")])
    assert rv.build(doc, ledger)["warnings"] == [
        "RULE_VERDICT_WITHOUT_FINDING:SBX-T-R-A", "RULE_VERDICT_CONTRADICTS_FINDING:SBX-T-R-B",
        "RULE_VERDICT_UNFORMATTED:SBX-T-R-C", "RULE_VERDICT_NO_TASK:SBX-T-R-E"]
    assert rv.build(doc, ledger, accepted={"SBX-T-R-A"})["warnings"][0] != "RULE_VERDICT_WITHOUT_FINDING:SBX-T-R-A"


@pytest.mark.parametrize("row,error", [
    ({"rule_code": "SBX-T-R-A", "official": {"rule": "SALY-T-01", "version": 0}}, "OFFICIAL"),
    ({"rule_code": "SBX-T-R-A", "official": {"rule": "SALY-T-01", "version": 1, "titulo": "x"}}, "OFFICIAL"),
    ({"rule_code": "SBX-T-R-A", "official": None}, "STATUS"),
    ({"rule_code": "SBX-T-R-A", "official": None, "status": "SIN_REGLA_OFICIAL", "texto": "x"}, "KEYS"),
    ({"rule_code": "lf_ops.reglas/1", "official": None, "status": "SIN_REGLA_OFICIAL"}, "RULE_CODE"),
])
def test_official_refs_keep_only_code_and_version(row, error):
    doc = {"schema_version": rv.REFS_SCHEMA, "fixture": "sbx_t", "rules": [row]}
    assert any(e.startswith("OFFICIAL_RULE_REFS_INVALID:" + error) for e in rv.validate_refs(doc))


def test_official_refs_in_the_repository_are_valid():
    files = sorted((ROOT / rv.REFS_DIR).glob("sbx_*.json"))
    assert files
    for file in files:
        doc = json.loads(file.read_text("utf-8"))
        assert rv.validate_refs(doc) == [], file.name
        assert file.stem == doc["fixture"] and (ROOT / "analysis" / "fixtures" / doc["fixture"]).is_dir()


def test_saly_home_audit_shows_its_rules_not_met():
    """req-1571: el H_REPORT dice "pendientes: ninguna"; la auditoría encontró 2 y 4 a medias."""
    result = rv.load(ROOT / "pilot" / "runs" / "req-1571")
    assert len(result["rows"]) == 23
    assert {k: v for k, v in result["counts"].items() if v} == {
        rv.INCUMPLE: 2, rv.PARCIAL: 4, rv.DIFERIDA: 2, rv.CUMPLE: 15}
    assert result["warnings"] == ["RULE_VERDICT_UNFORMATTED:SBX-SALY-HOME-R-THEME-RESOLUTION"]
    assert all(r["official"] == rv.NO_OFFICIAL for r in result["rows"])


def test_pr_body_keeps_its_prefix_and_appends_the_table():
    plain = aj.pr_body("req-9", 901, SUMMARY)
    with_table = aj.pr_body("req-9", 901, {**SUMMARY, "verdict_table": "Reglas cumplidas (3): …"})
    assert with_table == plain + "\n\nReglas cumplidas (3): …"
    assert aj.pr_body("req-9", 901, {**SUMMARY, "verdict_table": "T"}, True).endswith(aj.REHEARSAL_LINE)


def test_verdict_summary_never_blocks_the_publication(tmp_path):
    assert aj.rule_verdict_summary(tmp_path / "req-9", tmp_path) == {}


def test_cli_rejects_a_bad_request_name(capsys):
    assert rv.main(["--request", "../x"]) == 2


def test_validate_report_shows_the_warnings_apart_from_its_errors(tmp_path):
    import validate_report as vr
    file = ROOT / "pilot" / "runs" / "req-1571" / "audit" / "report.json"
    assert vr.rule_verdict_warnings(file) == ["RULE_VERDICT_UNFORMATTED:SBX-SALY-HOME-R-THEME-RESOLUTION"]
    assert vr.rule_verdict_warnings(tmp_path / "req-9" / "audit" / "report.json") == ["RULE_VERDICT_UNREADABLE"]
