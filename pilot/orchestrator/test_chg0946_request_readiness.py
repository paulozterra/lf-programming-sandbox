"""Request readiness: additive warnings on pinned rule configs, never exams."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.host.ficha_request_readiness import fixture_rules, fixture_rules_from_folder, service_gaps

SCREEN = "SBX-TEST"
RULE = "SBX-TEST-R-API"
ROOT = Path(__file__).resolve().parents[2]


def rows(config):
    return service_gaps(SCREEN, [{"rule_code": RULE, "valor_config": config}])


def kinds(config):
    return {row["missing"] for row in rows(config)}


@pytest.mark.parametrize("config", [
    {"method": "POST", "route": "/api/test", "request": {"body": {"x": "string"},
        "schema_required": ["x"], "invalid_request_handling": {"server_response": "401"}}},
    {"method": "GET", "route": "/api/test", "query": {"x": "string"}, "query_required": [],
        "invalid_request_handling": {"server_response": {"http_status": 403}}},
    {"operation": "POST /api/test", "request": {"body": None, "query": None}},
    {"nested": {"operation": "GET /api/test", "request": {"body": None, "query": None}}},
    {"method": "POST", "route": "/api/test", "request": {"body": {}, "schema_required": [],
        "invalid_request_handling": {"server_response": "400"}}},
    {"method": "GET", "route": "/test", "required_contract_operations": ["GET /api/test"]},
])
def test_declared_requests_are_complete(config):
    assert rows(config) == []


def test_malformed_with_no_required_is_ambiguous():
    config = {"method": "POST", "route": "/api/test", "request": {"body": {"email": "string"}},
              "malformed_request": "INVALID_CREDENTIALS"}
    assert kinds(config) == {"peticion_ambigua", "peticion_sin_obligatorios", "peticion_invalida_sin_respuesta"}
    for row in rows(config):
        assert row["code"].startswith(f"FICHA_INCOMPLETA:{SCREEN}:{RULE}#root:")
        assert row["areas"] == ["BACKEND", "CONTRATO", "FRONTEND"]
        assert row["rule_refs"] == [RULE]
    config["request"].update(schema_required=["email"], invalid_request_handling={"server_response": "401"})
    assert rows(config) == []


def test_nested_services_and_legacy_declarations():
    config = {"first_endpoint": "GET /api/test", "second_endpoint": {"operation": "POST /api/test"},
              "third_endpoint": {"method": "GET", "path": "/api/test"}, "text": "POST /api/other"}
    assert {g["element"] for g in rows(config)} == {f"{RULE}#{x}" for x in ("first_endpoint", "second_endpoint", "third_endpoint")}
    assert all(g["missing"] == "peticion_sin_obligatorios" for g in rows(config))


def test_missing_none_must_be_explicit_and_response_nonempty():
    assert kinds({"operation": "GET /api/test", "request": {"body": None}}) == {"peticion_sin_obligatorios"}
    assert kinds({"operation": "GET /api/test", "query": {}, "query_required": [],
                  "invalid_request_handling": {"server_response": ""}}) == {"peticion_invalida_sin_respuesta"}
    assert kinds({"operation": "GET /api/test", "request": {"body": None, "query": None},
                  "malformed_request": "ERROR"}) == {"peticion_ambigua"}


def test_effective_and_direct_configs_and_no_payload_false_positive():
    direct = {"valor_config": [{"code": RULE, "valor_config": {"method": "GET", "route": "/api/a"}}]}
    effective = {"rules": [{"code": RULE, "config": {"method": "GET", "route": "/api/a",
                            "request": {"body": None, "query": None},
                            "response": {"body": {"method": "POST", "route": "/api/not-a-service"}}}}]}
    assert len(service_gaps(SCREEN, fixture_rules(json.dumps(direct)))) == 1
    assert service_gaps(SCREEN, fixture_rules(json.dumps(direct), json.dumps(effective))) == []


def test_actual_v4_fixtures():
    fixtures = ROOT / "analysis/fixtures"
    login = fixture_rules_from_folder(fixtures / "sbx_saly_login")
    home = fixture_rules_from_folder(fixtures / "sbx_saly_home")
    assert service_gaps("SBX-SALY-LOGIN", login) == []
    # v4 intentionally imported unmodified: the Home rule separately declares
    # logout without request, even though Login's canonical logout is explicit.
    assert [g["code"] for g in service_gaps("SBX-SALY-HOME", home)] == [
        "FICHA_INCOMPLETA:SBX-SALY-HOME:SBX-SALY-HOME-R-LOGOUT#root:peticion_sin_obligatorios"]
