"""CHG-1051 (owner decision 16/12/2026): 502 and 504 are a network error.

A 502 or 504 reaching the client comes from a proxy or gateway, not from the
backend: its body does not follow the contract and carries no trace_code. The
technical profile v1.2 extends P3.5 (the ficha's network error, with no
reference code, whatever the body); the ficha sbx_saly_login v6.4 states it in
the config of its FRONTEND-only rule for the client's network failure
(SBX-SALY-LOGIN-R-AUTH-TIMEOUT), so its content fingerprint (CHG-0978) changes
and only the FRONTEND reprograms it. The backend, the login service rule and
the contract do not change.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from analysis.host import technical_profile as tp

ROOT = Path(__file__).resolve().parents[2]
SALY = ROOT / "analysis/fixtures/sbx_saly_login"
TIMEOUT = "SBX-SALY-LOGIN-R-AUTH-TIMEOUT"
LOGIN_API = "SBX-SALY-LOGIN-R-INT-LOGIN-API"
NETWORK = "SBX-SALY-LOGIN-E-NETWORK"
V1_2 = "analysis/profile/sandbox_technical_profile_v1_2.json"
# The prototype references CHG-1050 added: v6.4 leaves them as they are.
PROTOTYPE = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age",
             "content_sha256": "e14ab59b650a2fc583c5b816f326f0981559ead017f465c92789f41085aac71b",
             "ciphertext_sha256": "7ca6e1506dbeab4782264c717bcfd27a20471734bee70e1129717c3061fbce79",
             "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}


def _json(path: Path):
    return json.loads(path.read_text("utf-8"))


def _configs() -> dict:
    direct = {r["code"]: r["valor_config"] for r in _json(SALY / "direct_rules.json")["valor_config"]}
    effective = {r["code"]: r["config"] for r in _json(SALY / "effective_rules.json")["rules"]}
    assert direct == effective
    return effective


def _find(node, key, found):
    if isinstance(node, dict):
        if key in node:
            found.append(node[key])
        for value in node.values():
            _find(value, key, found)
    elif isinstance(node, list):
        for value in node:
            _find(value, key, found)
    return found


def test_new_requests_pin_the_profile_v1_2_and_its_p35_names_502_and_504():
    """CHG-1058: new requests now pin v1.3 (the last version), which keeps
    P3.5 as v1.2 wrote it; v1.2 stays an approved, verifiable version."""
    pin, reason = tp.check(ROOT, path=V1_2)
    assert reason is None and pin["path"] == V1_2 and pin["version"] == "1.2" and V1_2 in tp.VERSIONS
    current = {p["id"]: p for p in _json(ROOT / tp.PATH)["points"]}["P3.5"]
    assert current == {p["id"]: p for p in _json(ROOT / V1_2)["points"]}["P3.5"]
    p35 = {p["id"]: p for p in _json(ROOT / V1_2)["points"]}["P3.5"]
    assert "502 o 504" in p35["text"] and "sin código de referencia" in p35["text"]


def test_the_gateway_error_is_in_the_config_of_a_frontend_only_rule():
    config = _configs()[TIMEOUT]
    assert config["obligation_areas"] == ["FRONTEND"]
    gateway = config["gateway_error"]
    assert gateway["http_status"] == [502, 504]
    assert gateway["shows"] == NETWORK
    assert gateway["profile"] == "P3.5 (perfil técnico del sandbox v1.2)"
    assert "ninguno" in gateway["reference_code"] and "trace_code" in gateway["body"]


def test_backend_login_rule_and_contract_do_not_change():
    """The backend never answers 502 or 504: the login service rule keeps its
    v6.3 config (no BACKEND or CONTRATO reprogramming) and the contract
    declares neither status."""
    config = _configs()[LOGIN_API]
    assert config["client_timeout_or_network_failure"] == "se muestra " + NETWORK
    assert "client_gateway_error" not in config and "gateway_error" not in config
    statuses = {r["http_status"] for r in config["responses"]}
    assert not statuses & {502, 504}
    contract = (ROOT / "contracts/sbx-saly-login.openapi.yaml").read_text("utf-8")
    assert "'503':" in contract
    assert not re.search(r"^\s*['\"]?50[24]['\"]?\s*:", contract, re.MULTILINE)


def test_screen_contract_states_it_and_keeps_the_prototype_reference():
    contract = _json(SALY / "screen_contract.json")
    network = _find(contract, "client_network_error", [])
    assert len(network) == 1 and "502 o 504" in network[0] and "P3.5" in network[0]
    derived = _find(contract, "derived_from", [])
    assert len(derived) == 1
    # CHG-1078: v6.5 appends its own note after this one.
    assert "; v6.4 (16/12/2026): 502 y 504 de un proxy o gateway → E-NETWORK sin referencia" in derived[0]
    assert _find(contract, "prototype", []) == [PROTOTYPE]
    # The E-NETWORK error entry is unchanged: it still names the backend's 503 (P2.11).
    entries = [e for e in _find(contract, "errors", []) for e in (e if isinstance(e, list) else [])
               if isinstance(e, dict) and e.get("error_code") == NETWORK]
    assert entries and all(e.get("http_status") == 503 for e in entries)


def test_source_pin_matches_the_files():
    pin = _json(SALY / "SOURCE_PIN.json")
    for entry in pin["files"]:
        assert hashlib.sha256((SALY / entry["file"]).read_bytes()).hexdigest() == entry["sha256"], entry["file"]
