"""CHG-0975 (owner request 15/12/2026): the API contract may not differ from
what the ficha declares. T7 stops a NEW request with the PG-10 packet
(``CONTRATO_DIFIERE_DE_LA_FICHA``) when a contract the plan reuses as is
differs; the CONTRATO lot acceptance rejects a generated contract that
differs (``contract_validate.validate`` with the skeleton's ``ficha_api``).

Every real input is read at the fixed main commit that holds it (CHG-0972),
never from the live tree.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
import yaml

from pilot import pinned_repo

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "pilot/orchestrator") not in sys.path:
    sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
import contract_ficha  # noqa: E402
import contract_validate  # noqa: E402
from pilot.orchestrator import decision_packet  # noqa: E402

REQUESTS = pinned_repo.storage_roots()[0]
# main once #1393 and #1394 (CHG-0971) were integrated
MAIN_D4046F7 = "d4046f76a20b3dfbd0f5312ae310afd7aa0a3a77"
SALY_CONTRACT = "contracts/sbx-saly-login.openapi.yaml"
B2B_CONTRACT = "contracts/sbx-b2b-login.openapi.yaml"
LOGIN = "POST /api/saly/auth/login"


def _sha():
    return MAIN_D4046F7


def _package(request: str) -> dict:
    return pinned_repo.read_json(f"{REQUESTS}/{request}/analysis.json", _sha())


def _contract(path: str) -> dict:
    return yaml.safe_load(pinned_repo.show(path, _sha()).decode("utf-8"))


def _codes(diffs):
    return sorted((d["code"], d["operation"], d["status"]) for d in diffs)


def test_saly_ficha_declarations_are_read_structurally():
    decl = contract_ficha.declared(_package("req-1364"))
    ops = decl["operations"]
    assert sorted(ops) == ["GET /api/saly/auth/session", LOGIN, "POST /api/saly/auth/logout"]
    # MFA_REQUIRED (200) is deferred: it is neither required nor in the 200 body.
    assert ops[LOGIN]["statuses"] == [200, 401, 429, 500, 503] and ops[LOGIN]["exhaustive"]
    assert ops[LOGIN]["error_codes"]["503"] == ["SBX-SALY-LOGIN-E-NETWORK"]
    assert ops[LOGIN]["bodies"]["200"]["keys"] == ["correlation_id", "expires_at", "outcome",
                                                   "session_token"]
    assert ops[LOGIN]["request"] == {"required": ["email", "password"],
                                     "properties": ["email", "password"]}
    assert ops["GET /api/saly/auth/session"]["statuses"] == [200, 401]
    assert ops["POST /api/saly/auth/logout"]["statuses"] == [204]
    assert [(e["error_code"], e["http_status"]) for e in decl["errors"]] == [
        ("SBX-SALY-LOGIN-E-CREDENTIALS", 401), ("SBX-SALY-LOGIN-E-LOCKED", 429),
        ("SBX-SALY-LOGIN-E-NETWORK", 503), ("SBX-SALY-LOGIN-E-UNEXPECTED", 500)]


def test_real_saly_contract_matches_the_ficha():
    decl = contract_ficha.declared(_package("req-1364"))
    assert contract_ficha.compare({SALY_CONTRACT: _contract(SALY_CONTRACT)}, decl) == []


def test_real_b2b_ficha_declares_no_service_responses_only_screen_errors():
    # The B2B ficha names its services by endpoint string only: the checklist
    # (CHG-0915) stops a new B2B request with servicio_sin_respuesta; here only
    # the screen errors (code and HTTP status) are comparable, and they match.
    decl = contract_ficha.declared(_package("req-1226"))
    assert decl["operations"] == {}
    assert len(decl["errors"]) == 4
    assert contract_ficha.compare({B2B_CONTRACT: _contract(B2B_CONTRACT)}, decl) == []


def _mutated(change):
    spec = copy.deepcopy(_contract(SALY_CONTRACT))
    change(spec)
    return contract_ficha.compare({SALY_CONTRACT: spec}, contract_ficha.declared(_package("req-1364")))


def test_missing_and_extra_statuses_are_differences_on_their_side():
    def change(spec):
        responses = spec["paths"]["/api/saly/auth/login"]["post"]["responses"]
        del responses["503"]
        responses["400"] = {"description": "esquema"}
    diffs = _mutated(change)
    assert ("ESTADO_AUSENTE", LOGIN, 503) in _codes(diffs)
    assert ("ESTADO_NO_DECLARADO", LOGIN, 400) in _codes(diffs)
    sides = {(d["code"], d["side"]) for d in diffs}
    assert ("ESTADO_AUSENTE", "FALTA_EN_CONTRATO") in sides
    assert ("ESTADO_NO_DECLARADO", "SOBRA_EN_CONTRATO") in sides


def test_error_code_under_another_status_is_a_difference():
    def change(spec):
        responses = spec["paths"]["/api/saly/auth/login"]["post"]["responses"]
        responses["500"]["x-error-codes"] = ["SBX-SALY-LOGIN-E-UNEXPECTED", "SBX-SALY-LOGIN-E-NETWORK"]
        responses["503"]["x-error-codes"] = []
    codes = _codes(_mutated(change))
    assert ("CODIGO_DE_ERROR_AUSENTE", LOGIN, 503) in codes
    assert ("CODIGO_DE_ERROR_EN_OTRO_ESTADO", LOGIN, 500) in codes


def _login_schema(spec, status):
    ref = spec["paths"]["/api/saly/auth/login"]["post"]["responses"][status]
    ref = contract_ficha._resolve(spec, ref)
    return contract_ficha._resolve(spec, ref["content"]["application/json"]["schema"])


def test_body_fields_and_literals_are_compared():
    def change(spec):
        schema = _login_schema(spec, "200")
        schema["properties"]["refresh_token"] = {"type": "string"}
        schema["properties"].pop("expires_at")
        schema["properties"]["outcome"]["enum"] = ["OK"]
    codes = _codes(_mutated(change))
    assert ("CAMPO_NO_DECLARADO", LOGIN, 200) in codes
    assert ("CAMPO_AUSENTE", LOGIN, 200) in codes
    assert ("VALOR_NO_PERMITIDO", LOGIN, 200) in codes


def test_request_and_operations_are_compared():
    def change(spec):
        body = spec["paths"]["/api/saly/auth/login"]["post"]["requestBody"]
        schema = contract_ficha._resolve(spec, contract_ficha._resolve(spec, body)
                                         ["content"]["application/json"]["schema"])
        schema["required"] = ["email"]
        del spec["paths"]["/api/saly/auth/logout"]
    codes = _codes(_mutated(change))
    assert ("PETICION_OBLIGATORIOS_DISTINTOS", LOGIN, None) in codes
    assert ("OPERACION_AUSENTE", "POST /api/saly/auth/logout", None) in codes


def test_an_operation_no_contract_has_is_not_required_for_a_generated_contract():
    decl = contract_ficha.declared(_package("req-1364"))
    assert contract_ficha.compare({}, decl, operations_required=False) == []


def _plan_root(tmp_path, spec):
    (tmp_path / "contracts").mkdir()
    (tmp_path / SALY_CONTRACT).write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True),
                                          "utf-8")
    return tmp_path


def test_plan_contracts_compares_the_reused_contract_and_skips_a_written_one(tmp_path):
    root = _plan_root(tmp_path, _contract(SALY_CONTRACT))
    package = _package("req-1364")
    reuse = {"path": SALY_CONTRACT, "sha256": "0" * 64, "validated_with": "contract_validate"}
    lots = {"lots": [{"id": "SOL-001", "area": "FRONTEND", "contract_reuse": reuse},
                     {"id": "SOL-002", "area": "BACKEND", "contract_reuse": reuse}]}
    specs, required = contract_ficha.plan_contracts(root, package, lots)
    assert sorted(specs) == [SALY_CONTRACT] and required
    written = {"lots": [{"id": "SOL-C1", "area": "CONTRATO", "write_paths": [SALY_CONTRACT]},
                        {"id": "SOL-001", "area": "FRONTEND", "contract_reuse": reuse}]}
    assert contract_ficha.plan_contracts(root, package, written) == ({}, False)
    # No lot at all (every obligation reused): the contract serving the ficha's operations.
    specs, required = contract_ficha.plan_contracts(root, package, None)
    assert sorted(specs) == [SALY_CONTRACT] and required


def test_decisions_are_bloquea_with_both_options():
    def change(spec):
        del spec["paths"]["/api/saly/auth/login"]["post"]["responses"]["503"]
    rows = contract_ficha.decisions("SBX-SALY-LOGIN", _mutated(change))
    assert len(rows) == 1
    row = rows[0]
    assert row["classification"] == decision_packet.CONTRACT_CLASS == contract_ficha.CLASSIFICATION
    assert row["code"] == f"REQUIRES_DECISION:SBX-SALY-LOGIN:{SALY_CONTRACT}#CONTRATO_DIFIERE"
    assert row["options"] == ["CORREGIR_LA_FICHA", "CORREGIR_EL_CONTRATO"]
    assert "ESTADO_AUSENTE" in row["question"]
    assert decision_packet.RISK[decision_packet.CONTRACT_CLASS]
    assert "contract_ficha.py" in decision_packet._resume("analysis/fixtures/x", SALY_CONTRACT,
                                                          decision_packet.CONTRACT_CLASS)


def test_contract_resume_pin_follows_the_contracts(tmp_path, monkeypatch):
    fixture = tmp_path / "ficha"
    fixture.mkdir()
    (fixture / "SOURCE_PIN.json").write_text("{}", "utf-8")
    monkeypatch.setattr(decision_packet, "_resume_pin", lambda fixture, scope=False: "base")
    from pilot.orchestrator import contract_ficha as packaged   # the module decision_packet imports
    monkeypatch.setattr(packaged, "contracts_sha256", lambda root: "A")
    first = decision_packet.resume_pin(fixture, contract=True)
    monkeypatch.setattr(packaged, "contracts_sha256", lambda root: "B")
    assert decision_packet.resume_pin(fixture, contract=True) != first
    assert decision_packet.resume_pin(fixture) == "base"


def _skeleton(decl):
    return {"schema_version": "T2_CONTRACT_SKELETON_V1", "functional_module": "sbx-saly-login",
            "fields": [], "errors": [], "requirement_ids": [], "rules": [],
            "production_authority": False, "ficha_api": decl}


def test_generated_contract_acceptance_rejects_a_difference(tmp_path):
    decl = contract_ficha.declared(_package("req-1364"))
    good = _contract(SALY_CONTRACT)
    path = _plan_root(tmp_path, good) / SALY_CONTRACT
    contract_validate._ficha(path, good, decl)        # matches: no exception
    bad = copy.deepcopy(good)
    del bad["paths"]["/api/saly/auth/login"]["post"]["responses"]["429"]
    with pytest.raises(contract_validate.ContractBlocked) as exc:
        contract_validate._ficha(path, bad, decl)
    message = str(exc.value)
    assert message.startswith("CONTRACT_FICHA_DIFFERS:")
    assert "ESTADO_AUSENTE:FALTA_EN_CONTRATO:" in message and ":429:" in message
    with pytest.raises(contract_validate.ContractBlocked):
        contract_validate._ficha(path, good, {"schema_version": "OTRO"})


def test_skeleton_carries_the_ficha_api_and_reuse_strips_it():
    source = (ROOT / "pilot/orchestrator/contract_generate.py").read_text("utf-8")
    assert '"ficha_api": ficha_api' in source
    plan = (ROOT / "pilot/orchestrator/plan_lots.py").read_text("utf-8")
    assert 'skeleton.pop("ficha_api",None)' in plan


def test_t7_wires_the_contract_stop_for_new_requests_only():
    source = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    assert "contract = _contract_decisions(screen, package, lots, root)" in source
    reuse_branch = source.split('if all(row["decision"] == "REUSE_AS_IS" for row in decisions):')[1]
    assert reuse_branch.lstrip().startswith("if decision_gate:\n")
    reconcile = (ROOT / "pilot/orchestrator/t7_pending_reconcile.py").read_text("utf-8")
    assert "contract=True" in reconcile


def test_declared_is_a_pure_projection():
    package = _package("req-1364")
    before = json.dumps(package, sort_keys=True)
    assert contract_ficha.declared(package) == contract_ficha.declared(copy.deepcopy(package))
    assert json.dumps(package, sort_keys=True) == before
