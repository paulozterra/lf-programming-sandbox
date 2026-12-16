"""CHG-0971 (owner decision 15/12/2026, audit of req-1364
``F-LOTS-BROWSER-RULES-IN-BACKEND``): a rule whose behaviour runs on the
screen must be owned by the FRONTEND in the analysis, and one the ficha
declares FRONTEND-only must not reach a DATA or BACKEND lot. Otherwise T7
stops a NEW request with the PG-10 packet (``REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND``)
before any template, exam or attempt exists.

Every real input is read at the fixed main commit that holds it (CHG-0972),
never from the live tree.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import decision_packet, write_scope

ROOT = Path(__file__).resolve().parents[2]
REQUESTS = pinned_repo.storage_roots()[0]
# main when the audit of req-1364 (#1393) was opened
MAIN_45F7BE2 = "45f7be2832d3a3b9f4858055cc4504a53ff9a0c5"
SALY = "SBX-SALY-LOGIN-R-"
SALY_FIELD_RULES = [SALY + c for c in ("AUTH-CAPS-LOCK", "AUTH-FIELD-VALIDATION",
                                       "AUTH-PASSWORD-MANAGERS", "AUTH-PASSWORD-RUNTIME-ONLY")]


def _read(request: str, name: str):
    return pinned_repo.read_json(f"{REQUESTS}/{request}/{name}", MAIN_45F7BE2)


def _plan(request: str):
    return _read(request, "analysis.json"), _read(request, "lots.json")


def _bad(rows):
    return sorted(r["rule"] for r in rows if not r["ok"])


def test_req1364_plan_on_main_stops():
    """The plan the audit found: the screen's field rules only in SOL-002 BACKEND."""
    package, lots = _plan("req-1364")
    rows = write_scope.screen_rules(package, lots)
    assert _bad(rows) == SALY_FIELD_RULES
    for row in rows:
        if row["rule"] in SALY_FIELD_RULES:
            assert row["basis"] == "FIELD" and row["areas"] == ["BACKEND"]
    decisions = write_scope.screen_rule_decisions("SBX-SALY-LOGIN", rows)
    assert [d["code"] for d in decisions] == [
        f"REQUIRES_DECISION:SBX-SALY-LOGIN:{r}#REGLA_DE_PANTALLA" for r in SALY_FIELD_RULES]
    assert {d["classification"] for d in decisions} == {"REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND"}
    assert all("no la asigna al FRONTEND (BACKEND)" in d["question"] for d in decisions)


@pytest.mark.parametrize("request_id", ["req-186", "req-1095", "req-1201"])
def test_plans_that_keep_their_screen_rules_in_the_frontend_pass(request_id):
    """req-186: PRIORITY-FILTER is named by a field and owned by the FRONTEND."""
    package, lots = _plan(request_id)
    assert _bad(write_scope.screen_rules(package, lots)) == []


def test_req186_field_rule_is_owned_by_the_frontend():
    package, lots = _plan("req-186")
    [row] = write_scope.screen_rules(package, lots)
    assert row["rule"] == "SBX-R-PRIORITY-FILTER" and row["basis"] == "FIELD"
    assert row["areas"] == ["BACKEND", "FRONTEND"] and row["ok"]


# --- synthetic packets: one screen, one rule --------------------------------

def _package(config: dict | None, *, field: bool, front_areas: dict) -> dict:
    rule = {"rule_code": "SBX-X-R-ONE", "source_ref": "fixture://x/1"}
    if config is not None:
        rule["valor_config"] = config
    reqs = [{"requirement_id": rid, "source_requirement_id": "SBX-X-R-ONE"}
            for rids in front_areas.values() for rid in rids]
    sections = {"fields": [{"rule_refs": ["fixture://x/1"]}] if field else []}
    return {"applicable_rules": [rule], "requirements": reqs,
            "material_fronts": [{"execution_area": a, "requirement_ids": r}
                                for a, r in front_areas.items()],
            "programming_context_snapshot": {"decision_context": {"material_ledger": {
                "source_detail": {"a3_material_contract": {"contract_sections": sections}}}}}}


def _lots(*rows):
    return {"lots": [{"id": i, "area": a, "requirement_ids": r} for i, a, r in rows]}


def test_frontend_only_rule_in_a_backend_lot_stops():
    package = _package({"obligation_areas": ["FRONTEND"]}, field=False,
                       front_areas={"BACKEND": ["REQ-ONE-BACKEND"], "FRONTEND": ["REQ-ONE"]})
    rows = write_scope.screen_rules(package, _lots(("SOL-001", "FRONTEND", ["REQ-ONE"]),
                                                   ("SOL-002", "BACKEND", ["REQ-ONE-BACKEND"])))
    assert rows == [{"rule": "SBX-X-R-ONE", "basis": "DECLARED", "areas": ["BACKEND", "FRONTEND"],
                     "frontend_lots": ["SOL-001"], "frontend_owned": True,
                     "foreign_lots": ["SOL-002"], "ok": False}]
    [decision] = write_scope.screen_rule_decisions("SBX-X", rows)
    assert "lotes sin archivos de pantalla (SOL-002)" in decision["question"]


def test_frontend_only_rule_in_the_contract_lot_passes():
    package = _package({"obligation_areas": ["FRONTEND"]}, field=False,
                       front_areas={"FRONTEND": ["REQ-ONE"]})
    rows = write_scope.screen_rules(package, _lots(("SOL-001", "FRONTEND", ["REQ-ONE"]),
                                                   ("SOL-C1", "CONTRATO", ["REQ-ONE"])))
    assert [r["ok"] for r in rows] == [True]


def test_two_area_rule_may_be_in_the_backend_lot():
    package = _package({"obligation_areas": ["BACKEND", "FRONTEND"]}, field=True,
                       front_areas={"BACKEND": ["REQ-ONE-BACKEND"], "FRONTEND": ["REQ-ONE"]})
    rows = write_scope.screen_rules(package, _lots(("SOL-001", "FRONTEND", ["REQ-ONE"]),
                                                   ("SOL-002", "BACKEND", ["REQ-ONE-BACKEND"])))
    assert [(r["basis"], r["ok"]) for r in rows] == [("DECLARED", True)]


def test_declared_frontend_rule_owned_only_by_the_backend_stops():
    package = _package({"obligation_areas": ["BACKEND", "FRONTEND"]}, field=False,
                       front_areas={"BACKEND": ["REQ-ONE"]})
    rows = write_scope.screen_rules(package, _lots(("SOL-002", "BACKEND", ["REQ-ONE"])))
    assert [(r["frontend_owned"], r["ok"]) for r in rows] == [(False, False)]


def test_backend_declaration_exempts_a_field_rule():
    package = _package({"obligation_areas": ["BACKEND"]}, field=True,
                       front_areas={"BACKEND": ["REQ-ONE"]})
    assert write_scope.screen_rules(package, _lots(("SOL-002", "BACKEND", ["REQ-ONE"]))) == []


def test_undeclared_rule_outside_fields_is_not_inferred():
    package = _package(None, field=False, front_areas={"BACKEND": ["REQ-ONE"]})
    assert write_scope.screen_rules(package, _lots(("SOL-002", "BACKEND", ["REQ-ONE"]))) == []


def test_undeclared_field_rule_only_in_the_backend_stops():
    package = _package(None, field=True, front_areas={"BACKEND": ["REQ-ONE"]})
    rows = write_scope.screen_rules(package, _lots(("SOL-002", "BACKEND", ["REQ-ONE"])))
    assert [(r["basis"], r["ok"]) for r in rows] == [("FIELD", False)]


def test_reused_frontend_part_counts():
    """req-186's text as a new request today: the FRONTEND part of
    PRIORITY-FILTER is reused (no lot), only its BACKEND clone is planned."""
    package = _package(None, field=True, front_areas={"BACKEND": ["REQ-ONE-BACKEND"],
                                                      "FRONTEND": ["REQ-ONE"]})
    rows = write_scope.screen_rules(package, _lots(("SOL-001", "BACKEND", ["REQ-ONE-BACKEND"])))
    assert [(r["frontend_lots"], r["frontend_owned"], r["ok"]) for r in rows] == [([], True, True)]


def test_rule_the_analysis_drops_is_not_checked():
    package = _package(None, field=True, front_areas={})
    assert write_scope.screen_rules(package, _lots()) == []


# --- the PG-10 packet ------------------------------------------------------

def test_packet_risk_resume_and_pin(tmp_path):
    fixture = tmp_path / "ficha"
    fixture.mkdir()
    (fixture / "SOURCE_PIN.json").write_text("{}")
    package, lots = _plan("req-1364")
    decisions = write_scope.screen_rule_decisions("SBX-SALY-LOGIN", write_scope.screen_rules(package, lots))
    doc = decision_packet.packet("req-9", "0" * 40, package, decisions, fixture, tmp_path)
    assert {d["risk"] for d in doc["decisions"]} == {decision_packet.RISK[decision_packet.SCREEN_RULE_CLASS]}
    assert all("obligation_areas" in d["resume_condition"] and "front_bindings.py" in d["resume_condition"]
               for d in doc["decisions"])
    # the planner (A9 area partition included) is part of the resume pin
    assert doc["resume_pin"] == decision_packet.resume_pin(fixture, route=True)
    assert {"analysis/a9/front_bindings.py", "analysis/a9/area_rules_v1.json",
            "analysis/a9/area_projection.py"} <= set(decision_packet.PLANNER_FILES)


def test_t7_wires_the_control_with_the_write_scope_brake():
    source = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    assert "write_scope.screen_rules(package, lots)" in source
    assert "write_scope.screen_rule_decisions(screen, rules)" in source
    assert decision_packet.SCREEN_RULE_CLASS == write_scope.SCREEN_RULE_CLASSIFICATION


def test_t7_stops_req1364_plan_with_the_packet(tmp_path, monkeypatch, capsys):
    """Through T7's brake: the stored plan of req-1364 (main 45f7be2) as if it
    were a NEW request's plan; the routes of CHG-0977 already exist in main."""
    from pilot.orchestrator import t7_entry
    package, lots = _plan("req-1364")
    folder = tmp_path / "pilot/runs/req-990091"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("modifica SBX-SALY-LOGIN\n", "utf-8")
    before = {p.name for p in folder.iterdir()}
    (folder / "lots.json").write_text("{}", "utf-8")
    packets = tmp_path / "packets"
    monkeypatch.setenv("LF_DECISION_PACKET_DIR", str(packets))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    # CHG-0944: no reuse receipt here; the rule ledger has its own tests
    # (test_chg0944_rule_ledger); this test is about CHG-0971 only.
    monkeypatch.setattr(t7_entry, "_ledger_decisions", lambda *args: [])
    fixture = ROOT / "analysis/fixtures/sbx_saly_login"
    with pytest.raises(t7_entry.EntryBlocked) as exc:
        t7_entry._write_scope(folder, "req-990091", "SBX-SALY-LOGIN", package, lots, source=fixture,
                              root=ROOT, base_sha="0" * 40, entries_before=before)
    assert str(exc.value) == t7_entry.DECISION_BLOCKED
    assert {p.name for p in folder.iterdir()} == before
    err = capsys.readouterr().err
    for rule in SALY_FIELD_RULES:
        assert f"T7_SCREEN_RULE:FUERA_DEL_FRONTEND:FIELD:{rule}:BACKEND:-" in err
    assert "T7_DECISION_BLOCKING:REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND" in err
    doc = json.loads((packets / "req-990091.json").read_text("utf-8"))
    screen = [d for d in doc["decisions"] if d["classification"] == decision_packet.SCREEN_RULE_CLASS]
    assert [d["code"].split(":")[2] for d in screen] == [r + "#REGLA_DE_PANTALLA" for r in SALY_FIELD_RULES]
    assert doc["lots_planned"] == 0 and doc["attempts_spent"] == 0
