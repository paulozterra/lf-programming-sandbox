"""CHG-0950 (owner decision 13/12/2026, point 3): the "ficha lista" checklist
gives every gap a severity; BLOQUEA gaps enter decisions_pending.

Real cases (rule 8): SBX-SALY-LOGIN (req-1323's ficha) and SBX-B2B-LOGIN have
BLOQUEA gaps; SBX-COLAB-LIST has none and stays READY_CANDIDATE. Without the
checklist (historical requests) the gap rows are byte for byte as before.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.host import ficha_readiness as fr
from analysis.host import ficha_request_readiness as rr
from analysis.host import req1323_ficha
from analysis.host.run_a1_a9_fixture import run_f4

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "analysis/fixtures"
SPEC = fr.checklist()


def _real(name):
    """The real case of each ficha: sbx_saly_login is the ficha req-1323 pinned
    (rule 8, CHG-0956: the live ficha is v6, without pending values)."""
    return req1323_ficha.fixtures() / name if name == "sbx_saly_login" else FIX / name


def _gaps(name, folder=None):
    folder = folder or _real(name)
    contract, rules, general = fr.from_fixture(folder)
    return fr.gaps(contract, rules, error_rule_codes=general,
                   service_rules=rr.fixture_rules_from_folder(folder),
                   checklist_spec=SPEC, pending=fr.fixture_pending(folder))


def _blocking(name):
    return sorted(g["code"] for g in _gaps(name) if g["severity"] == "BLOQUEA")


def test_every_gap_has_a_known_severity():
    for folder in sorted(FIX.glob("sbx_*")):
        for gap in _gaps(folder.name, folder):
            assert gap["severity"] in SPEC["severities"], gap


def test_saly_login_blocks_on_pending_values_and_the_inactive_account():
    assert _blocking("sbx_saly_login") == [
        "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#lock_seconds:valor_pendiente",
        "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#max_failed_attempts:valor_pendiente",
        "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-R-AUTH-MFA-BEFORE-SESSION#sandbox_policy:valor_pendiente",
        "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-R-DATA-ACCOUNTS#seed.3:cuenta_sin_contrasena",
    ]
    # Unclassified roles stay a warning.
    avisa = [g for g in _gaps("sbx_saly_login") if g["severity"] == "AVISA"]
    assert [g["missing"] for g in avisa] == ["rol_no_clasificado"]


def test_colab_list_has_no_blocking_gap():
    assert _blocking("sbx_colab_list") == []


def test_b2b_login_buttons_and_services_block():
    codes = _blocking("sbx_b2b_login")
    assert "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-EL-SUBMIT:interaccion" in codes
    assert "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-R-DATA-SESSIONS#session_endpoint:servicio_sin_respuesta" in codes
    # Links without behavior are a warning, not a button.
    links = [g for g in _gaps("sbx_b2b_login") if g["element"] == "SBX-B2B-EL-TERMS"]
    assert links and all(g["severity"] == "AVISA" for g in links)


def test_without_checklist_rows_are_unchanged():
    folder = FIX / "sbx_saly_login"
    contract, rules, general = fr.from_fixture(folder)
    rows = fr.gaps(contract, rules, error_rule_codes=general,
                   service_rules=rr.fixture_rules_from_folder(folder))
    assert all("severity" not in g for g in rows)
    assert [g["code"] for g in rows] == [
        "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-EL-THEME-SELECTOR:rol_no_clasificado"]
    stored = json.loads((ROOT / "pilot/runs/req-1323/ficha_gaps.json").read_text("utf-8"))
    # The CHG-0915 vocabulary is untouched: historical documents keep their pin.
    assert stored["vocabulary_sha256"] == fr.vocabulary_sha256()


def _svc(**node):
    return [{"code": "R-S", "valor_config": {"method": "POST", "route": "/api/x",
                                             "request": {"body": None, "query": None}, **node}}]


@pytest.mark.parametrize("rules,missing", [
    (_svc(), "servicio_sin_respuesta"),
    (_svc(responses=[{"outcome": "OK"}]), "respuesta_sin_http"),
    (_svc(response={"body": {}}), "respuesta_sin_http"),
    (_svc(response={"http_status": 200}, errors={"x": "y"}), "respuesta_sin_http"),
    (_svc(response={"http_status": 200}, auth="Authorization: Bearer"), "operacion_protegida_sin_seguridad"),
    ([{"code": "R-I", "valor_config": {"consumers": ["S-2"], "transport": {
        "protected_operations": ["GET /api/missing"]}}}], "integracion_sin_servicio"),
    ([{"code": "R-D", "valor_config": {"schema": {"columns": {"password_hash": "text"},
                                                   "seed": [{"email": "a@x.test"}]}}}],
     "cuenta_sin_contrasena"),
])
def test_mechanical_checks(rules, missing):
    rows = rr.checklist_gaps("S", rules, SPEC)
    assert [r["missing"] for r in rows] == [missing]


@pytest.mark.parametrize("rules", [
    _svc(response={"http_status": 200}),
    _svc(response={"http_status": 200}, auth="Authorization: Bearer", errors={"401": "rechazo"}),
    [{"code": "R-D", "valor_config": {"schema": {"columns": {"password_hash": "text"},
                                                  "seed": [{"email": "a@x.test", "password_hash_source": "k"}]}}}],
    [{"code": "R-D", "valor_config": {"schema": {"columns": {"name": "text"}, "seed": [{"name": "x"}]}}}],
])
def test_mechanical_checks_pass_when_declared(rules):
    assert rr.checklist_gaps("S", rules, SPEC) == []


def test_protected_operation_covered_by_a_session_transport():
    rules = _svc(response={"http_status": 204}, auth="Authorization: Bearer") + [
        {"code": "R-T", "valor_config": {"consumers": ["S-2"], "transport": {
            "request_header": "Authorization: Bearer <t>", "protected_operations": ["POST /api/x"],
            "rejection": {"http_status": 401}}}}]
    assert rr.checklist_gaps("S", rules, SPEC) == []


@pytest.mark.parametrize("screen,ready", [("SBX-SALY-LOGIN", False), ("SBX-B2B-LOGIN", False),
                                          ("SBX-COLAB-LIST", True)])
def test_analysis_decisions_equal_the_document_blocking_gaps(tmp_path, screen, ready):
    folder = tmp_path / "pilot/runs/req-990050"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(f"modifica {screen}\n", "utf-8")
    if screen == "SBX-SALY-LOGIN":   # the ficha req-1323 pinned (rule 8, CHG-0956)
        req1323_ficha.pin_into(tmp_path)
    package = run_f4(tmp_path, slug="req-990050", decision_gate=True)["package"]
    doc = fr.document("req-990050", package, with_checklist=True)
    blocking = [g for g in doc["gaps"] if g["severity"] == "BLOQUEA"]
    assert doc["blocking"] == sorted(g["code"] for g in blocking)
    assert sorted(d["code"] for d in package["decisions_pending"]) == sorted(
        fr.decision_code(g) for g in blocking)
    assert (package["package_readiness_candidate"] == "READY_CANDIDATE") is ready
    # The gate is not written into the package: replays without it (PG-06,
    # auto-integration) must regenerate the same bytes.
    assert "ficha_decision_gate" not in package
    for d in package["decisions_pending"]:
        assert d["classification"] in ("FICHA_PENDING_VALUE", "FICHA_CHECKLIST_BLOQUEA")
        assert d["code"].startswith(f"REQUIRES_DECISION:{screen}:") and d["question"]
