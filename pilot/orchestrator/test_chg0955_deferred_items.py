"""Owner decision 14/12/2026 (CHG-0955): deferred ficha items downstream.

What the ficha defers is listed, never built or examined: the "ficha lista"
gap list and notice, the PG-10 decision packet, the lot material of the
builder (diferido.json: "no implementar en este pedido"), the examiner brief
("fuera de alcance (diferido): no se examina") and the derivation control of
publish_exam (EXAM_CASE_UNDERIVABLE:<case>:DIFERIDO). A package without
deferred items gives exactly what it gave before.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "pilot/worker_v08")]

import business_context as bc  # noqa: E402
import exam_derivation as ed  # noqa: E402
from analysis.host import deferred_items as di  # noqa: E402
from analysis.host import ficha_readiness as fr  # noqa: E402
from pilot import pinned_repo
from pilot.orchestrator import decision_packet as dp  # noqa: E402
from pilot.orchestrator import examiner_brief as eb  # noqa: E402
from pilot.orchestrator import ficha_gaps_notice as notice  # noqa: E402
from pilot.orchestrator import t7_entry  # noqa: E402

RULE, STATE, OUTCOME = "SBX-X-R-MFA", "SBX-X-ST-MFA", "MFA_REQUIRED"
ITEM = {"code": "DIFERIDO:SBX-X:MFA", "topic": "Segundo factor", "defined_by": "ANALISIS",
        "owner_decision_date": "2026-12-14", "reason": "Lo define Análisis después.",
        "leaves_out": {"rules": [RULE], "states": [STATE],
                       "responses": [{"operation": "POST /api/x/login", "http_status": 200,
                                      "outcome": OUTCOME}]},
        "covers": [{"code": "FICHA_INCOMPLETA:SBX-X:SBX-X-R-MFA#policy:valor_pendiente",
                    "severity_without_deferral": "BLOQUEA"}]}
# CHG-0972: the last real package as it was on main at 7e5c611 (req-973, the
# one the live glob picked then), never the live tree.
RUN = "pilot/runs/req-973/analysis.json"


def _package(deferred: bool) -> dict:
    package = pinned_repo.read_json(RUN, pinned_repo.MAIN_7E5C611)
    package.pop("deferred_items", None)
    if deferred:
        package["deferred_items"] = [copy.deepcopy(ITEM)]
    return package


def test_the_incoherence_class_stops_t7_and_has_its_risk():
    assert di.CLASSIFICATION in t7_entry.FICHA_DECISION_CLASSES
    assert di.CLASSIFICATION in dp.RISK


def test_the_gap_list_carries_deferred_items_only_when_there_are_some():
    assert "deferred" not in fr.document("req-1", _package(False))
    assert "deferred" not in fr.document("req-1", _package(False), with_checklist=True)
    [row] = fr.document("req-1", _package(True))["deferred"]
    assert row["code"] == ITEM["code"] and row["covers"] == [ITEM["covers"][0]["code"]]
    assert f"rule:{RULE}" in row["leaves_out"]


def test_the_notice_lists_them_as_diferido_not_bloquea():
    report = {"request": "req-1", "base_sha": "0" * 40, "status": "OK", "gaps": []}
    assert "DIFERIDO" not in notice.body(report)
    assert di.summary(di.summary([ITEM])) == di.summary([ITEM])   # the report carries a summary
    text = notice.body({**report, "deferred": di.summary([ITEM])})
    assert "**DIFERIDO** (no bloquea)" in text and ITEM["code"] in text and f"rule:{RULE}" in text


def test_the_decision_packet_lists_them_apart_from_the_decisions(tmp_path):
    fixture = tmp_path / "analysis/fixtures/sbx_x"
    fixture.mkdir(parents=True)
    (fixture / "SOURCE_PIN.json").write_text("{}", "utf-8")
    decision = {"code": "REQUIRES_DECISION:SBX-X:P#k", "classification": "FICHA_PENDING_VALUE",
                "question": "¿?", "options": [], "origin": {"ficha_path": "ficha:p", "source_refs": []}}
    plain = dp.packet("req-1", "0" * 40, _package(False), [decision], fixture, tmp_path)
    assert "deferred" not in plain and "DIFERIDO" not in dp.body(plain)
    doc = dp.packet("req-1", "0" * 40, _package(True), [decision], fixture, tmp_path)
    assert [d["code"] for d in doc["deferred"]] == [ITEM["code"]]
    assert [d["code"] for d in doc["decisions"]] == [decision["code"]]
    assert "**DIFERIDO** (no bloquea)" in dp.body(doc)


def test_the_builder_gets_no_implementar_en_este_pedido():
    assert bc.deferred_material(_package(False), "req-1", "BACKEND") is None
    made = bc.deferred_material(_package(True), "req-1", "FRONTEND")
    assert made["schema_version"] == "LF_LOT_DEFERRED_V1" and "No implementar en este pedido" in made["note"]
    [row] = made["no_implementar_en_este_pedido"]
    assert row["code"] == ITEM["code"] and f"ficha:states/{STATE}" in row["leaves_out"]
    with pytest.raises(bc.BusinessContextBlocked):
        bc.deferred_material({"deferred_items": "x"}, "req-1", "BACKEND")


def test_the_examiner_brief_says_fuera_de_alcance(tmp_path):
    assert eb.deferred_for(tmp_path) == []
    (tmp_path / "analysis.json").write_text(json.dumps(_package(False)), "utf-8")
    assert eb.deferred_for(tmp_path) == []
    (tmp_path / "analysis.json").write_text(json.dumps(_package(True)), "utf-8")
    deferred = eb.deferred_for(tmp_path)
    brief = {"task": "t", "area": "BACKEND", "request": "req-1", "lot": "L1", "base_head_sha": "main actual",
             "issue": None, "depends_on": [], "write_paths": [], "objective": "", "rules": {},
             "undefined": {"status": "OK", "gaps": []}, "visible_acceptance_commands": [],
             "context_files": {}, "existing_write_path_content": {},
             "publish": {"command": [], "branch": "", "paths": []}}
    assert "diferido" not in eb.render_md(brief)
    text = eb.render_md({**brief, "deferred": deferred})
    assert "## Fuera de alcance (diferido): no se examina" in text and ITEM["code"] in text


CONTEXT = {"contract": {"errors": []}, "resolve": fr.resolve, "rule_codes": {"SBX-X-R-OK"}, "gaps": [],
           "lot_rules": set(), "request": "req-1", "public_path": lambda p: False}


@pytest.mark.parametrize("case", [
    {"trace": f"rule:{RULE}", "derived_from": [f"rule:{RULE}"]},
    {"trace": "rule:SBX-X-R-OK", "derived_from": ["rule:SBX-X-R-OK", f"ficha:states/{STATE}"]},
    {"trace": "rule:SBX-X-R-OK", "derived_from": ["rule:SBX-X-R-OK"],
     "expects": {f"ficha:errors/{OUTCOME}/message": "x"}},
])
def test_a_case_that_cites_something_deferred_is_blocked(case):
    tokens = di.tokens([ITEM])
    assert ed.check_case(case, trace_kind="rule", deferred=tokens, **CONTEXT) == (ed.UNDERIVABLE, ed.DIFERIDO)
    failures = ed.validate({"C": case}, {"C": "rule"}, deferred=tokens, **CONTEXT)
    assert failures == ["EXAM_CASE_UNDERIVABLE:C:DIFERIDO"]


def test_without_deferred_items_the_derivation_is_unchanged():
    case = {"trace": "rule:SBX-X-R-OK", "derived_from": ["rule:SBX-X-R-OK"]}
    assert ed.check_case(case, trace_kind="rule", **CONTEXT) is None
    assert ed.check_case(case, trace_kind="rule", deferred=di.tokens([ITEM]), **CONTEXT) is None


def test_request_context_reads_the_deferred_items_of_the_package(tmp_path):
    folder = tmp_path / "pilot/runs/req-1"
    folder.mkdir(parents=True)
    (folder / "analysis.json").write_text(json.dumps(_package(False)), "utf-8")
    assert "deferred" not in ed.request_context(tmp_path, "req-1", None, code_root=ROOT)
    (folder / "analysis.json").write_text(json.dumps(_package(True)), "utf-8")
    assert ed.request_context(tmp_path, "req-1", None, code_root=ROOT)["deferred"] == sorted([RULE, STATE, OUTCOME])


def test_the_lot_plan_lists_them_in_ascii_so_cp36_sees_no_drift():
    """lots.json is hashed by generate_chain (UTF-8) and by CP3.6 (ASCII): the
    deferred list there carries identifiers only (the rehearsal's
    CP36_CHAIN_PLAN_DRIFT with the reason's accents)."""
    sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
    import chain_contract
    import generate_chain
    import plan_lots
    rows = plan_lots.lots_deferred([copy.deepcopy(ITEM)])
    assert [r["code"] for r in rows] == [ITEM["code"]]
    assert "reason" not in rows[0] and "topic" not in rows[0]
    assert set(rows[0]["leaves_out"]) == set(di.excluded_refs([ITEM]))
    assert rows[0]["covers"] == [ITEM["covers"][0]["code"]]
    lots = {"lots": [], "deferred": rows}
    assert generate_chain.canonical(lots).isascii()
    # The digest CP3.6 checks (chain_contract.validate_plan) is the one generate_chain wrote.
    assert chain_contract.canonical(lots) == generate_chain.canonical(lots)
    accented = dict(copy.deepcopy(ITEM), code="DIFERIDO:SBX-X:AUTENTICACIÓN")
    assert plan_lots.lots_deferred([accented]) == []
