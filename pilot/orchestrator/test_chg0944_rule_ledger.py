"""CHG-0944 (owner decision 16/12/2026): the rule compliance ledger.

Every real input is read at the fixed main commit that holds it (CHG-0972),
never from the live tree.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot import pinned_repo  # noqa: E402
from pilot.orchestrator import decision_packet, rule_ledger, t7_entry  # noqa: E402

# main once #1394, #1395, #1396 and #1397 were integrated (CHG-0971/0975/0978)
MAIN_CF8AF23 = "cf8af23c2fb99fc42ed1914536f6f27ae6acd54e"
REQUESTS = pinned_repo.storage_roots()[0]
FICHA = "analysis/fixtures/sbx_saly_login/"
SCREEN = "SBX-DEMO"
POLICY = {"version": "SBX_RULE_CONTENT_V1"}


def _rule(code, **extra):
    return {"rule_code": code, "requirement_id": "REQ-" + code, "valor_config": {}, **extra}


def _req(code, area, suffix=""):
    return {"requirement_id": "REQ-" + code + suffix, "source_requirement_id": code,
            "scope_id": "SBX-DEMO-" + area}


def _package(rules, requirements, deferred=()):
    return {"applicable_rules": [_rule(c) for c in rules], "requirements": requirements,
            "deferred_items": list(deferred), "material_fronts": []}


def _reuse(rows, policy=True):
    return {"obligations": rows, **({"rule_content": dict(POLICY)} if policy else {})}


def _row(rid, decision, kind="registered_rule"):
    return {"requirement_id": rid, "decision": decision, "evidence": {"kind": kind}}


def _lots(*lots):
    return {"lots": [dict(lot) for lot in lots]}


def _state(ledger, code):
    return next(r for r in ledger["rules"] if r["rule_code"] == code)["state"]


def test_each_covered_state():
    package = _package(["R-LOT", "R-REUSE", "R-BOTH"],
                       [_req("R-LOT", "BACKEND"), _req("R-REUSE", "BACKEND"),
                        _req("R-BOTH", "BACKEND"), _req("R-BOTH", "DATA", "-DATA")],
                       deferred=[{"code": "DIFERIDO:SBX-DEMO:X", "owner_decision_date": "2026-12-14",
                                  "leaves_out": {"rules": ["R-LATER"]}}])
    reuse = _reuse([_row("REQ-R-LOT", "BUILD_NEW"), _row("REQ-R-REUSE", "REUSE_AS_IS"),
                    _row("REQ-R-BOTH", "BUILD_NEW"), _row("REQ-R-BOTH-DATA", "REUSE_AS_IS")])
    lots = _lots({"id": "SOL-001", "area": "BACKEND", "requirement_ids": ["REQ-R-LOT", "REQ-R-BOTH"]})
    ledger = rule_ledger.plan(package, lots, reuse, {"R-LOT": ["DIRECT"], "R-REUSE": ["DIRECT"],
                                                     "R-BOTH": ["DIRECT"], "R-LATER": ["DIRECT"]})
    assert _state(ledger, "R-LOT") == rule_ledger.LOTE
    assert _state(ledger, "R-REUSE") == rule_ledger.REUSO
    assert _state(ledger, "R-BOTH") == rule_ledger.LOTE_Y_REUSO
    assert _state(ledger, "R-LATER") == rule_ledger.DIFERIDA
    assert ledger["pending"] == []
    assert rule_ledger.decisions(SCREEN, ledger) == []


def test_each_pending_state_is_a_bloquea_decision():
    package = _package(["R-NOLOT", "R-CONTRACT", "R-AREA", "R-OLD", "R-OTHER-KIND"],
                       [_req("R-NOLOT", "BACKEND"), _req("R-CONTRACT", "BACKEND"),
                        _req("R-AREA", "FRONTEND"), _req("R-OLD", "BACKEND"),
                        _req("R-OTHER-KIND", "BACKEND")],
                       # a deferral without the owner's decision date does not count
                       deferred=[{"code": "DIFERIDO:SBX-DEMO:Y", "leaves_out": {"rules": ["R-UNDATED"]}}])
    reuse = _reuse([_row("REQ-R-NOLOT", "BUILD_NEW"), _row("REQ-R-CONTRACT", "BUILD_NEW"),
                    _row("REQ-R-AREA", "BUILD_NEW"), _row("REQ-R-OLD", "REUSE_AS_IS"),
                    _row("REQ-R-OTHER-KIND", "REUSE_AS_IS", kind="schema_module")])
    lots = _lots({"id": "SOL-C1", "area": "CONTRATO", "requirement_ids": ["REQ-R-CONTRACT"]},
                 {"id": "SOL-K1", "area": "BACKEND", "lot_kind": "CHARACTERIZATION",
                  "requirement_ids": ["REQ-R-NOLOT"]},
                 {"id": "SOL-002", "area": "BACKEND", "requirement_ids": ["REQ-R-AREA"]})
    ficha = {c: ["DIRECT"] for c in ("R-NOLOT", "R-CONTRACT", "R-AREA", "R-OLD", "R-OTHER-KIND",
                                     "R-DROPPED", "R-UNDATED")}
    ledger = rule_ledger.plan(package, lots, reuse, ficha)
    assert _state(ledger, "R-NOLOT") == rule_ledger.SIN_LOTE        # a characterization does not count
    assert _state(ledger, "R-CONTRACT") == rule_ledger.SIN_LOTE     # a contract lot implements nothing
    assert _state(ledger, "R-AREA") == rule_ledger.AREA
    assert _state(ledger, "R-OLD") == rule_ledger.REUSO             # same fingerprint
    assert _state(ledger, "R-OTHER-KIND") == rule_ledger.SIN_HUELLA
    assert _state(ledger, "R-DROPPED") == rule_ledger.FUERA
    assert _state(ledger, "R-UNDATED") == rule_ledger.FUERA
    found = rule_ledger.decisions(SCREEN, ledger)
    assert [d["code"] for d in found] == [
        f"REQUIRES_DECISION:{SCREEN}:{c}#LIBRO_DE_REGLAS"
        for c in ("R-AREA", "R-CONTRACT", "R-DROPPED", "R-NOLOT", "R-OTHER-KIND", "R-UNDATED")]
    assert {d["classification"] for d in found} == {decision_packet.LEDGER_CLASS}
    assert all(d["options"] == ["CORREGIR_LA_FICHA", "CORREGIR_EL_PLAN", "DIFERIR_POR_DECISION_DEL_OWNER"]
               for d in found)


def test_a_legacy_receipt_reuses_without_fingerprint():
    package = _package(["R-OLD"], [_req("R-OLD", "BACKEND")])
    ledger = rule_ledger.plan(package, None, _reuse([_row("REQ-R-OLD", "REUSE_AS_IS")], policy=False),
                              {"R-OLD": ["DIRECT"]})
    assert _state(ledger, "R-OLD") == rule_ledger.SIN_HUELLA


def test_a_screen_rule_outside_the_frontend_is_listed_not_decided_twice():
    """CHG-0971 already turns it into a decision; the ledger shows it only."""
    package = _package(["R-SCREEN"], [_req("R-SCREEN", "BACKEND")])
    package["applicable_rules"][0]["valor_config"] = {"obligation_areas": ["FRONTEND"]}
    package["material_fronts"] = [{"execution_area": "BACKEND", "requirement_ids": ["REQ-R-SCREEN"]}]
    lots = _lots({"id": "SOL-002", "area": "BACKEND", "requirement_ids": ["REQ-R-SCREEN"]})
    ledger = rule_ledger.plan(package, lots, _reuse([_row("REQ-R-SCREEN", "BUILD_NEW")]),
                              {"R-SCREEN": ["DIRECT"]})
    assert _state(ledger, "R-SCREEN") == rule_ledger.PANTALLA
    assert rule_ledger.decisions(SCREEN, ledger) == []


def test_packet_names_the_ledger_and_resumes_on_its_own_pin(tmp_path):
    fixture = tmp_path / "ficha"
    fixture.mkdir()
    (fixture / "SOURCE_PIN.json").write_text("{}\n")
    ledger_pin = decision_packet.resume_pin(fixture, ledger=True)
    assert ledger_pin not in {decision_packet.resume_pin(fixture),
                              decision_packet.resume_pin(fixture, route=True),
                              decision_packet.resume_pin(fixture, route=True, contract=True)}
    decision = {"code": "REQUIRES_DECISION:SBX-DEMO:R#LIBRO_DE_REGLAS",
                "classification": decision_packet.LEDGER_CLASS, "question": "?", "options": [],
                "origin": {"ficha_path": "effective_rules.json#R", "source_refs": []}, "file": ""}
    doc = decision_packet.packet("req-1", "a" * 40, {}, [decision], fixture, tmp_path)
    assert doc["resume_pin"] == ledger_pin
    assert doc["decisions"][0]["risk"] == decision_packet.RISK[decision_packet.LEDGER_CLASS]
    assert "rule_ledger.py" in doc["decisions"][0]["resume_condition"]
    assert "CHG-0944" in decision_packet.body(doc)


def test_t7_without_a_receipt_is_indeterminate(tmp_path):
    with pytest.raises(t7_entry.EntryBlocked, match="LIBRO_DE_REGLAS_INDETERMINADO"):
        t7_entry._ledger_decisions(tmp_path, SCREEN, _package([], []), None, tmp_path)


def test_ficha_rules_of_the_real_fixture(tmp_path):
    """Saly login v6.2 at main cf8af23: 32 rules, each direct and effective."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_CF8AF23, paths=(FICHA,))
    rules = rule_ledger.ficha_rules(root / FICHA)
    assert len(rules) == 32
    assert all(v == ["DIRECT", "EFFECTIVE"] for v in rules.values())
    (root / FICHA / "effective_rules.json").write_text(json.dumps({"rules": [{"title": "x"}]}))
    with pytest.raises(rule_ledger.LedgerError, match="LIBRO_FICHA_ILEGIBLE:effective_rules.json"):
        rule_ledger.ficha_rules(root / FICHA)


AUDIT_RULES = {"AUTH-CAPS-LOCK", "AUTH-FIELD-VALIDATION", "AUTH-PASSWORD-MANAGERS",
               "AUTH-PASSWORD-RUNTIME-ONLY", "AUTH-TIMEOUT", "ERROR-SAFE-MESSAGE"}
P = "SBX-SALY-LOGIN-R-"


def test_req_1364_ledger_flags_the_audit_rules(tmp_path):
    """The ledger of req-1364 rebuilt at main cf8af23. Cut 1: the four screen
    rules CHG-0971 sees (declared or named by a field) sit only in SOL-002.
    Closure report: the confirmed defects of its own audit stay pending.
    ERROR-SAFE-MESSAGE is linked only to errors in v6.2 and undeclared: no
    control can place it (the proposal of CHG-0971), so the ledger cannot."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_CF8AF23)
    plan = rule_ledger.stored(root, "req-1364")
    screen = {r["rule_code"][len(P):] for r in plan["rules"] if r["state"] == rule_ledger.PANTALLA}
    assert screen == {"AUTH-CAPS-LOCK", "AUTH-FIELD-VALIDATION", "AUTH-PASSWORD-MANAGERS",
                      "AUTH-PASSWORD-RUNTIME-ONLY"}
    assert _state(plan, P + "AUTH-MFA-BEFORE-SESSION") == rule_ledger.DIFERIDA
    closing = rule_ledger.closure(root, "req-1364")
    defects = {r["rule_code"][len(P):] for r in closing["rules"]
               if any(p["state"] == rule_ledger.HALLAZGO for p in r["closure_pending"])}
    assert defects == {"AUTH-FIELD-VALIDATION", "AUTH-TIMEOUT", "SECURITY-LOCKOUT",
                       "AUTH-GENERIC-FAILURE", "AUTH-SERVER-BOUNDARY"}
    assert AUDIT_RULES - screen - defects == {"ERROR-SAFE-MESSAGE"}
    assert all(r["case"] == "NO_DECLARADO" for r in closing["rules"])


def test_stored_plans_have_no_new_pending_state(tmp_path):
    """Rule 8: rebuilt at main cf8af23, no stored plan has a rule without a
    lot, in another area's lot or dropped by its analysis. Legacy receipts
    reuse without fingerprint and the screen rules are CHG-0971's, as before."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_CF8AF23)
    checked = 0
    for analysis in sorted((root / REQUESTS).glob("*/analysis.json")):
        ledger = rule_ledger.stored(root, analysis.parent.name)
        states = {p["state"] for r in ledger["rules"] for p in r["pending"]}
        assert states <= {rule_ledger.SIN_HUELLA, rule_ledger.PANTALLA}, analysis.parent.name
        assert not ledger["fingerprint_policy"]
        checked += 1
    assert checked >= 18
