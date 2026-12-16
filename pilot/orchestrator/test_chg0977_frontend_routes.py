"""CHG-0977 (owner decision 15/12/2026): the pages a FRONTEND lot may write
come from the routes the ficha declares, not from the screen code.

req-1364 (``sbx_saly_login`` v6.2) planned its FRONTEND lot with
``frontend/src/app/sbx-saly-login/page.tsx``, which the static export publishes
as ``/sbx-saly-login``; the ficha requires ``/saly-login``, the provisional
``/saly-inicio`` (P3.4) and ``/saly-recuperar``. Every real input is read at
the fixed commit that sealed it (CHG-0972), never from the live tree.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import decision_packet, frontend_routes, pg06_baseline, write_scope

ROOT = Path(__file__).resolve().parents[2]
REQUESTS = pinned_repo.storage_roots()[0]
# main once req-1364's FRONTEND lot was registered (#1375)
MAIN_24A180C = "24a180cd232deccf2867bb4e87f3faa3ffa1c27b"
# request -> first-parent main commit that sealed its atoms (as PG-06 replays)
SEALS = {
    "req-1364": "576f30333b05266b656bef0174ebb5164a5fe40d",
    "req-1226": "0be3d7a5c9ff1c35c0cd92536486e03613e87555",
    "req-1095": "8d386b543780b749102bcb570158741114e28d1c",
    "req-1005": "626d000788179719b65fd66325d2f32da50c30e6",
}
SALY_PAGES = ["frontend/src/app/saly-inicio/page.tsx", "frontend/src/app/saly-login/page.tsx",
              "frontend/src/app/saly-recuperar/page.tsx", "frontend/src/lib/sbx-saly-login.ts"]


def _read(request: str, name: str, sha: str = MAIN_24A180C):
    return pinned_repo.read_json(f"{REQUESTS}/{request}/{name}", sha)


def _fe_ids(lots: dict) -> list[str]:
    return [rid for lot in lots["lots"] if lot["area"] == "FRONTEND" for rid in lot["requirement_ids"]]


def _replay(request: str, tmp_path: Path) -> tuple[dict, dict]:
    seal = SEALS[request]
    fixture = _read(request, "atomized_inputs.json", seal)
    package = _read(request, "analysis.json", seal)
    try:
        ledger = _read(request, "reuse_assessment.json", seal)
    except pinned_repo.PinnedRepoError:
        ledger = None
    source = fixture["target_binding"]["base_head_sha"]
    view = tmp_path / "view"
    pg06_baseline._historical_source_view(ROOT, source, view)
    return fixture, pg06_baseline.replay_atomize(ROOT, source, view, package, request, ledger)


def _fe(atoms: dict) -> list[str]:
    return sorted(p for a in atoms["atoms"] if a["area"] == "FRONTEND" for p in a["paths"])


# ---------------------------------------------------------------- derivation

def test_the_saly_ficha_declares_the_screen_route_the_entry_and_the_provisional_destination():
    package = _read("req-1364", "analysis.json")
    rows = frontend_routes.declared(package, _fe_ids(_read("req-1364", "lots.json")))
    assert [(r["kind"], r["route"], r["path"]) for r in rows] == [
        ("PROVISIONAL", "/saly-inicio", "frontend/src/app/saly-inicio/page.tsx"),
        ("SCREEN", "/saly-login", "frontend/src/app/saly-login/page.tsx"),
        ("ENTRY", "/saly-recuperar", "frontend/src/app/saly-recuperar/page.tsx"),
    ]
    assert {r["reference"] for r in rows} == {
        "ficha:contract/context/route",
        "ficha:rules/SBX-SALY-LOGIN-R-INT-POST-LOGIN-ROUTE/config/default_route",
        "ficha:rules/SBX-SALY-LOGIN-R-RECOVERY-ENTRY/config/route"}


def test_a_provisional_page_is_not_required_once_the_destination_exists(tmp_path):
    page = tmp_path / "frontend/src/app/saly-inicio/page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Page() { return null; }\n", encoding="utf-8")
    package = _read("req-1364", "analysis.json")
    rows = frontend_routes.declared(package, _fe_ids(_read("req-1364", "lots.json")), root=tmp_path)
    assert "/saly-inicio" not in {r["route"] for r in rows}


def test_the_screen_page_replaces_the_page_named_after_the_screen_code():
    package = _read("req-1364", "analysis.json")
    lots = _read("req-1364", "lots.json")
    before = next(lot["write_paths"] for lot in lots["lots"] if lot["area"] == "FRONTEND")
    assert "frontend/src/app/sbx-saly-login/page.tsx" in before   # the defect is real
    after = frontend_routes.lot_pages(package, _fe_ids(lots), "frontend/src/app/sbx-saly-login/page.tsx",
                                      before)
    assert after == SALY_PAGES


def test_a_lot_without_a_declared_screen_route_keeps_its_template_page():
    package = {"applicable_rules": []}
    paths = ["frontend/src/app/notes/page.tsx", "frontend/src/lib/notes.ts"]
    assert frontend_routes.lot_pages(package, [], paths[0], paths) == paths


def test_two_screen_routes_for_one_lot_stop_the_planning():
    package = {"applicable_rules": [
        {"requirement_id": "R1", "rule_code": "A", "valor_config": {"page_route": "/uno"}},
        {"requirement_id": "R1", "rule_code": "B", "valor_config": {"page_route": "/dos"}}]}
    with pytest.raises(frontend_routes.RouteBlocked, match="FRONTEND_SCREEN_ROUTE_AMBIGUOUS"):
        frontend_routes.declared(package, ["R1"])


def test_an_invalid_screen_route_stops_and_non_page_routes_are_ignored():
    bad = {"programming_context_snapshot": {"decision_context": {"material_ledger": {"source_detail": {
        "a3_material_contract": {"contract_sections": {"context": {"route": "saly-login"}}}}}}}}
    with pytest.raises(frontend_routes.RouteBlocked, match="FRONTEND_SCREEN_ROUTE_INVALID"):
        frontend_routes.declared(bad, [])
    api = {"applicable_rules": [{"requirement_id": "R1", "rule_code": "A",
                                 "valor_config": {"route": "/api/saly/auth/login"}}]}
    assert frontend_routes.declared(api, ["R1"]) == []


def test_a_default_route_without_missing_destination_is_not_a_page():
    package = {"applicable_rules": [{"requirement_id": "R1", "rule_code": "A",
                                     "valor_config": {"default_route": "/home"}}]}
    assert frontend_routes.declared(package, ["R1"]) == []


# ------------------------------------------------------------ real requests

def test_req_1364_replays_with_the_pages_of_its_ficha_and_nothing_else_changes(tmp_path):
    fixture, replay = _replay("req-1364", tmp_path)
    assert _fe(fixture) == ["frontend/src/app/saly-recuperar/page.tsx",
                            "frontend/src/app/sbx-saly-login/page.tsx", "frontend/src/lib/sbx-saly-login.ts"]
    assert _fe(replay) == SALY_PAGES
    others = lambda d: [a for a in d["atoms"] if a["area"] != "FRONTEND"]
    assert others(replay) == others(fixture)


@pytest.mark.parametrize("request_id", ["req-1226", "req-1095", "req-1005"])
def test_earlier_frontend_lots_replay_identically(tmp_path, request_id):
    """Regla 8: the B2B login (req-1226 frontend5, req-1005) and the
    collaborators list (req-1095 frontend4) keep their scope."""
    fixture, replay = _replay(request_id, tmp_path)
    assert replay == fixture


# ------------------------------------------------------------------ control

def test_the_route_control_would_have_stopped_req_1364_as_it_is_on_main(tmp_path):
    package, lots = _read("req-1364", "analysis.json"), _read("req-1364", "lots.json")
    rows = write_scope.routes(package, lots, root=tmp_path)
    assert [(r["kind"], r["route"], r["lots"]) for r in rows] == [
        ("PROVISIONAL", "/saly-inicio", []), ("SCREEN", "/saly-login", []),
        ("ENTRY", "/saly-recuperar", ["SOL-001"])]
    decisions = write_scope.route_decisions("SBX-SALY-LOGIN", rows)
    assert [d["code"] for d in decisions] == ["REQUIRES_DECISION:SBX-SALY-LOGIN:RUTA#/saly-inicio",
                                              "REQUIRES_DECISION:SBX-SALY-LOGIN:RUTA#/saly-login"]
    assert {d["classification"] for d in decisions} == {write_scope.ROUTE_CLASSIFICATION}


def test_the_route_control_passes_with_the_pages_of_the_ficha(tmp_path):
    package, lots = _read("req-1364", "analysis.json"), _read("req-1364", "lots.json")
    fixed = {**lots, "lots": [dict(lot, write_paths=SALY_PAGES) if lot["area"] == "FRONTEND" else lot
                              for lot in lots["lots"]]}
    rows = write_scope.routes(package, fixed, root=tmp_path)
    assert all(r["lots"] == ["SOL-001"] for r in rows) and len(rows) == 3
    assert write_scope.route_decisions("SBX-SALY-LOGIN", rows) == []


def test_existing_pages_and_plans_without_frontend_lots_are_not_required(tmp_path):
    package, lots = _read("req-1364", "analysis.json"), _read("req-1364", "lots.json")
    for route in ("saly-login", "saly-inicio"):
        page = tmp_path / f"frontend/src/app/{route}/page.tsx"
        page.parent.mkdir(parents=True)
        page.write_text("", encoding="utf-8")
    assert write_scope.route_decisions("S", write_scope.routes(package, lots, root=tmp_path)) == []
    backend_only = {**lots, "lots": [lot for lot in lots["lots"] if lot["area"] != "FRONTEND"]}
    assert write_scope.routes(package, backend_only, root=tmp_path) == []


def test_the_b2b_plan_has_no_route_out_of_scope_at_its_base(tmp_path):
    """req-1226 at the commit that sealed it: every route of its ficha is
    published by its FRONTEND lot or already existed."""
    seal = SEALS["req-1226"]
    package, lots = _read("req-1226", "analysis.json", seal), _read("req-1226", "lots.json", seal)
    source = _read("req-1226", "atomized_inputs.json", seal)["target_binding"]["base_head_sha"]
    base = pinned_repo.checkout(tmp_path / "base", source, paths=["frontend/src/app"])
    assert write_scope.route_decisions("SBX-B2B", write_scope.routes(package, lots, root=base)) == []


# ------------------------------------------------------- packet and resume

def _route_decision():
    return {"code": "REQUIRES_DECISION:SBX-SALY-LOGIN:RUTA#/saly-login",
            "classification": write_scope.ROUTE_CLASSIFICATION, "question": "q",
            "options": ["CORREGIR_FICHA", "CORREGIR_ARMADO_DEL_LOTE"],
            "origin": {"ficha_path": "ficha:contract/context/route", "source_refs": []}}


def test_the_packet_of_a_route_stop_explains_and_pins_the_lot_planner(tmp_path):
    fixture = ROOT / "analysis/fixtures/sbx_saly_login"
    package = _read("req-1364", "analysis.json")
    doc = decision_packet.packet("req-990977", MAIN_24A180C, package, [_route_decision()], fixture, ROOT)
    block = doc["decisions"][0]
    assert block["risk"] == decision_packet.RISK[decision_packet.ROUTE_CLASS]
    assert "frontend_routes.py" in block["resume_condition"]
    assert doc["resume_pin"] == decision_packet.resume_pin(fixture, route=True)
    assert doc["resume_pin"] != decision_packet.resume_pin(fixture)
    assert "CHG-0977" in decision_packet.body(doc)


def test_a_change_of_the_lot_planner_changes_the_route_resume_pin(tmp_path, monkeypatch):
    fixture = ROOT / "analysis/fixtures/sbx_saly_login"
    before = decision_packet.resume_pin(fixture, route=True)
    assert before == decision_packet.resume_pin(fixture, route=True)
    copy = tmp_path / "pilot/orchestrator"
    copy.mkdir(parents=True)
    for rel in decision_packet.PLANNER_FILES:
        # CHG-0971: the planner also lists the A9 area files (analysis/a9/).
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes((ROOT / rel).read_bytes())
    (tmp_path / decision_packet.PLANNER_FILES[0]).write_bytes(
        (ROOT / decision_packet.PLANNER_FILES[0]).read_bytes() + b"\n")
    monkeypatch.setattr(decision_packet, "__file__", str(copy / "decision_packet.py"))
    assert decision_packet.resume_pin(fixture, route=True) != before
    assert decision_packet.resume_pin(fixture, scope=True) == decision_packet.resume_pin(fixture, scope=True)


def test_t7_reports_the_routes_and_stops_with_its_own_class(tmp_path, monkeypatch, capsys):
    from pilot.orchestrator import t7_entry
    package, lots = _read("req-1364", "analysis.json"), _read("req-1364", "lots.json")
    folder = tmp_path / "req-1364"
    folder.mkdir()
    monkeypatch.setattr(decision_packet, "write_report", lambda doc: None)
    # CHG-0975: this root holds no contract; the contract control has its own test.
    monkeypatch.setattr(t7_entry, "_contract_decisions", lambda *a: [])
    # CHG-0944: no reuse receipt here; the rule ledger has its own tests
    # (test_chg0944_rule_ledger); this test is about CHG-0977 only.
    monkeypatch.setattr(t7_entry, "_ledger_decisions", lambda *args: [])
    with pytest.raises(t7_entry.EntryBlocked):
        t7_entry._write_scope(folder, "req-1364", "SBX-SALY-LOGIN", package, lots,
                              source=ROOT / "analysis/fixtures/sbx_saly_login", root=tmp_path,
                              base_sha=MAIN_24A180C, entries_before=set())
    err = capsys.readouterr().err
    assert "T7_ROUTE:FUERA_DE_ALCANCE:SCREEN:/saly-login:frontend/src/app/saly-login/page.tsx" in err
    assert "T7_ROUTE:OK:ENTRY:/saly-recuperar:frontend/src/app/saly-recuperar/page.tsx:SOL-001" in err
    assert "T7_DECISION_BLOCKING:" + write_scope.ROUTE_CLASSIFICATION in err
