"""CHG-0921 (part F of "ficha lista para programar"): the login ficha carries
the owner's decisions of 10/12/2026 and, structured with the rule they come
from, what its rules already say in prose. What the prose leaves open stays a
gap (coordinator's condition)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from analysis.host import ficha_readiness as fr

ROOT = Path(__file__).resolve().parents[2]
LOGIN = ROOT / "analysis/fixtures/sbx_b2b_login"


def _contract():
    return json.loads((LOGIN / "screen_contract.json").read_text("utf-8"))["contract"]


def _rules():
    data = json.loads((LOGIN / "direct_rules.json").read_text("utf-8"))
    found = {}

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("code"), str) and ("descripcion" in x or "valor_config" in x):
                found.setdefault(x["code"], {}).update(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    return found


def test_only_what_nobody_decided_is_still_a_gap():
    contract, rules, general = fr.from_fixture(LOGIN)
    codes = sorted(g["code"].split(":", 2)[2] for g in fr.gaps(contract, rules, error_rule_codes=general))
    assert codes == ["SBX-B2B-EL-PASSWORD-VISIBILITY:interaccion.tipo"] + [
        f"estados_visibles:{k}" for k in ("EMPTY", "FIELD_ERROR", "GENERAL_ERROR", "LOCKED",
                                          "PROCESSING", "SUCCESS")]


def test_the_owner_decisions_of_10_12():
    contract = _contract()
    actions = {e["error_code"]: e["action"] for e in contract["errors"]}
    assert {k: (v["kind"], v["behavior"], v.get("target")) for k, v in actions.items()} == {
        "SBX-B2B-E-CREDENTIALS": ("BUTTON", "FOCUS_FIELD", "SBX-B2B-F-EMAIL"),
        "SBX-B2B-E-RATE": ("BUTTON", "RETURN_TO_FORM_NO_RESUBMIT", None),
        "SBX-B2B-E-NETWORK": ("BUTTON", "RESUBMIT_ONCE", None),
        "SBX-B2B-E-UNEXPECTED": ("LINK", "NO_FUNCTIONAL_DESTINATION", "SBX-B2B-EL-SUPPORT")}
    labels = {e["error_code"]: e["action_label"] for e in contract["errors"]}
    assert labels == {"SBX-B2B-E-CREDENTIALS": "Revisar datos", "SBX-B2B-E-RATE": "Reintentar después",
                      "SBX-B2B-E-NETWORK": "Reintentar", "SBX-B2B-E-UNEXPECTED": "Contactar soporte"}
    presentation = contract["context"]["error_presentation"]
    assert {k: v for k, v in presentation.items() if k != "decision_ref"} == {
        "reference_source": "CORRELATION_ID", "unknown_code_error": "SBX-B2B-E-UNEXPECTED",
        "grouping": "SINGLE_BLOCK", "announce": "ALERT_ONCE", "focus": "KEEP",
        "persistence": "UNTIL_USER_ACTION"}
    for value in list(actions.values()) + [presentation]:
        assert value["decision_ref"].startswith("Decisión del owner del 10/12/2026")
        assert "rule_refs" not in value


def test_prose_values_cite_the_rule_they_come_from():
    rules = _rules()
    actions = rules["SBX-B2B-R-UX-ACTIONS"]
    visual_only = set(actions["valor_config"]["visual_only_actions"])
    expected = {"SBX-B2B-EL-RECOVERY-LINK": "START_PASSWORD_RECOVERY", "SBX-B2B-EL-TERMS": "OPEN_TERMS",
                "SBX-B2B-EL-PRIVACY": "OPEN_PRIVACY", "SBX-B2B-EL-SUPPORT": "CONTACT_SUPPORT"}
    elements = {e["code"]: e for e in _contract()["context"]["elements"]}
    for code, action in expected.items():
        interaction = elements[code]["interaction"]
        assert action in visual_only and "enlaces sin destino funcional" in actions["descripcion"]
        assert (interaction["kind"], interaction["behavior"]) == ("LINK", "NO_FUNCTIONAL_DESTINATION")
        assert "SBX-B2B-R-UX-ACTIONS" in interaction["rule_refs"] and "decision_ref" not in interaction
    submit = elements["SBX-B2B-EL-SUBMIT"]["interaction"]
    assert (submit["kind"], submit["behavior"]) == ("BUTTON", "SUBMIT_FORM")
    assert rules["SBX-B2B-R-UX-SINGLE-FLIGHT"]["valor_config"]["submit_button_state"] == "PROCESSING_DISABLED"
    toggle = elements["SBX-B2B-EL-PASSWORD-VISIBILITY"]["interaction"]
    # The prose says what it does, not whether it is a button or a link: no kind.
    assert "kind" not in toggle and toggle["behavior"] == "TOGGLE_PASSWORD_MASK"
    assert toggle["target"] == "SBX-B2B-F-PASSWORD"
    assert rules["SBX-B2B-R-UX-PASSWORD-VISIBILITY"]["valor_config"]["control"] == "TOGGLE_VISIBILITY"
    for element in elements.values():
        for ref in (element.get("interaction") or {}).get("rule_refs", []):
            assert ref in rules, ref


def test_no_visible_state_was_invented():
    assert "visible_states" not in _contract()["context"]


def test_the_source_pin_matches_the_files():
    pin = json.loads((LOGIN / "SOURCE_PIN.json").read_text("utf-8"))
    for row in pin["files"]:
        assert hashlib.sha256((LOGIN / row["file"]).read_bytes()).hexdigest() == row["sha256"], row["file"]
