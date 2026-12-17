"""CHG-1024: provisional destinations in a list inside one rule, and page
routes of several segments (``/saly-colaboradores/carga``).

The ficha of the Saly Inicio screen (``sbx_saly_home``) declares eight
destinations that do not exist yet; each one shows the "Vista de referencia"
(P3.4). Synthetic packages only, except the PG-06 replays of real requests,
read at the commit that sealed them (CHG-0972).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import frontend_routes, pg06_baseline, plan_lots, write_scope
from pilot.orchestrator import native_lot_binding, native_verified_integration
from pilot.orchestrator.native_write_scope import WriteScopeError, validate_write_paths

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("pilot/worker_v08", "vendor/programming-agent/src"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

import derive_context                                           # noqa: E402
import lot_preflight                                            # noqa: E402

REQUESTS = pinned_repo.storage_roots()[0]
SEAL_1364 = "576f30333b05266b656bef0174ebb5164a5fe40d"
APP = "frontend/src/app"
HOME = ["/saly-colaboradores", "/saly-colaboradores/carga", "/saly-colaboradores/bajas",
        "/saly-adelantos", "/saly-autorizaciones", "/saly-pagos", "/saly-reportes",
        "/saly-historial"]
PAGES = sorted(f"{APP}{r}/page.tsx" for r in HOME)


def _package(config: dict, *, screen: str | None = "/saly-inicio", rid: str = "R1") -> dict:
    package = {"applicable_rules": [{"requirement_id": rid, "rule_code": "SBX-H-PLACEHOLDER",
                                     "valor_config": config}]}
    if screen:
        package["applicable_rules"].append({"requirement_id": rid, "rule_code": "SBX-H-SCREEN",
                                            "valor_config": {"page_route": screen}})
    return package


def _list(routes=HOME, **extra) -> dict:
    return {"placeholder_title": "Vista de referencia", frontend_routes.LIST_KEY: list(routes), **extra}


# ----------------------------------------------------------------- the list

def test_each_listed_destination_is_a_provisional_page_with_its_reference():
    rows = frontend_routes.declared(_package(_list()), ["R1"])
    provisional = [r for r in rows if r["kind"] == "PROVISIONAL"]
    assert sorted(r["path"] for r in provisional) == PAGES
    carga = next(r for r in provisional if r["route"] == "/saly-colaboradores/carga")
    assert carga["path"] == "frontend/src/app/saly-colaboradores/carga/page.tsx"
    assert carga["reference"] == "ficha:rules/SBX-H-PLACEHOLDER/config/missing_destination_routes/1"
    assert [r["route"] for r in rows if r["kind"] == "SCREEN"] == ["/saly-inicio"]


def test_a_listed_destination_that_exists_is_not_required(tmp_path):
    for route in ("/saly-pagos", "/saly-colaboradores/carga"):
        page = tmp_path / f"{APP}{route}/page.tsx"
        page.parent.mkdir(parents=True)
        page.write_text("", encoding="utf-8")
    pages = frontend_routes.provisional_pages(_package(_list()), ["R1"], root=tmp_path)
    assert pages == set(PAGES) - {f"{APP}/saly-pagos/page.tsx",
                                  f"{APP}/saly-colaboradores/carga/page.tsx"}


def test_the_screen_route_in_the_list_is_the_screen_page_not_a_reference_view():
    rows = frontend_routes.declared(_package(_list(["/saly-inicio", "/saly-pagos"])), ["R1"])
    assert [(r["kind"], r["route"]) for r in rows] == [("SCREEN", "/saly-inicio"),
                                                        ("PROVISIONAL", "/saly-pagos")]


def test_rules_of_other_requirements_do_not_add_pages():
    assert frontend_routes.declared(_package(_list()), ["R2"]) == []


@pytest.mark.parametrize("value", [
    [], "/saly-pagos", ["/saly-pagos", "/saly-pagos"], ["saly-pagos"], ["/Saly"],
    ["/api/saly/pagos"], ["/api"], ["/a/b/c/d/e"], [{"route": "/saly-pagos"}], None])
def test_a_list_that_is_not_a_list_of_page_routes_stops_the_planning(value):
    with pytest.raises(frontend_routes.RouteBlocked,
                       match="FRONTEND_MISSING_DESTINATIONS_INVALID:SBX-H-PLACEHOLDER"):
        frontend_routes.declared(_package({frontend_routes.LIST_KEY: value}), ["R1"])


def test_more_than_twelve_reference_views_stop_the_planning():
    routes = [f"/m{i}" for i in range(13)]
    with pytest.raises(frontend_routes.RouteBlocked, match="FRONTEND_PROVISIONAL_PAGES_EXCEED:13>12"):
        frontend_routes.declared(_package(_list(routes)), ["R1"])
    assert len(frontend_routes.provisional_pages(_package(_list(routes[:12])), ["R1"])) == 12


def test_the_single_default_route_keeps_working_beside_the_list():
    config = _list(["/saly-pagos"], default_route="/saly-reportes", missing_destination="Vista de referencia")
    rows = frontend_routes.declared(_package(config), ["R1"])
    assert {(r["route"], r["reference"].rsplit("/config/", 1)[1]) for r in rows if r["kind"] == "PROVISIONAL"} == {
        ("/saly-pagos", "missing_destination_routes/0"), ("/saly-reportes", "default_route")}


# ------------------------------------------------------ several segments

@pytest.mark.parametrize("route,path", [
    ("/a", "frontend/src/app/a/page.tsx"),
    ("/saly-colaboradores/carga", "frontend/src/app/saly-colaboradores/carga/page.tsx"),
    ("/a/b/c/d", "frontend/src/app/a/b/c/d/page.tsx")])
def test_a_route_of_several_segments_is_the_nested_page_of_the_export(route, path):
    assert frontend_routes.page_path(route) == path
    assert frontend_routes.page_file(path)


@pytest.mark.parametrize("route", ["/api/saly", "/api", "/a//b", "/a/B", "/a/b/", "/a/b/c/d/e",
                                   "/a/1b", "a/b", "/a/../b"])
def test_routes_out_of_the_page_shape_are_refused(route):
    with pytest.raises(frontend_routes.RouteBlocked, match="FRONTEND_ROUTE_INVALID"):
        frontend_routes.page_path(route)


def test_entry_screen_and_default_routes_accept_several_segments_and_api_stays_out():
    package = {"applicable_rules": [
        {"requirement_id": "R1", "rule_code": "A", "valor_config": {"route": "/saly-colaboradores/carga"}},
        {"requirement_id": "R1", "rule_code": "B", "valor_config": {"route": "/api/saly/colaboradores"}},
        {"requirement_id": "R1", "rule_code": "C", "valor_config": {"page_route": "/saly/inicio"}},
        {"requirement_id": "R1", "rule_code": "D", "valor_config": {
            "default_route": "/saly-colaboradores/bajas", "missing_destination": "x"}}]}
    rows = frontend_routes.declared(package, ["R1"])
    assert [(r["kind"], r["route"]) for r in rows] == [
        ("PROVISIONAL", "/saly-colaboradores/bajas"), ("ENTRY", "/saly-colaboradores/carga"),
        ("SCREEN", "/saly/inicio")]


def test_page_file_follows_the_template_and_rejects_everything_else():
    assert not frontend_routes.page_file("frontend/src/app/api/x/page.tsx")
    assert not frontend_routes.page_file("frontend/src/app/a/page.ts")
    assert not frontend_routes.page_file("frontend/src/lib/a/page.tsx")
    assert not frontend_routes.page_file("frontend/src/app/page.tsx")
    assert not frontend_routes.page_file("frontend/src/app/*/page.tsx")
    assert frontend_routes.page_file("web/x/page.tsx", "web/{route}/page.tsx")


# ---------------------------------------------- the bound of one lot (6 + 12)

LIB = ["frontend/src/lib/sbx-saly-home.ts", f"{APP}/saly-inicio/page.tsx"]
NOT_PAGES = [f"frontend/src/lib/x{i}.ts" for i in range(7)]


def test_six_files_besides_the_reference_views_fit_and_a_seventh_does_not():
    six = LIB + NOT_PAGES[:4]
    assert frontend_routes.write_scope_fits(six + PAGES, set(PAGES))
    # with the ficha, only ITS reference views ride: the screen page counts
    assert not frontend_routes.write_scope_fits(six + [NOT_PAGES[4]] + PAGES, set(PAGES))
    assert not frontend_routes.write_scope_fits(six + PAGES, set(PAGES[:-1]))
    # without the ficha (registration, integration, Worker) any page file of
    # the export may ride, never another file, and never more than twelve
    assert frontend_routes.write_scope_fits(NOT_PAGES[:6] + PAGES)
    assert not frontend_routes.write_scope_fits(NOT_PAGES + PAGES)
    assert not frontend_routes.write_scope_fits(NOT_PAGES[:6] + [f"{APP}/m{i}/page.tsx" for i in range(13)])
    assert frontend_routes.write_scope_fits([f"frontend/src/lib/x{i}.ts" for i in range(6)])
    assert not frontend_routes.write_scope_fits([f"frontend/src/lib/x{i}.ts" for i in range(7)])


def test_the_planner_admits_an_atom_with_its_reference_views_only():
    package = _package(_list())
    atom = {"area": "FRONTEND", "requirement_ids": ["R1"], "paths": sorted(LIB + PAGES)}
    assert plan_lots._reference_views_fit(package, atom)
    assert not plan_lots._reference_views_fit(package, {**atom, "area": "BACKEND"})
    assert not plan_lots._reference_views_fit(_package({}), atom)
    bad = _package({frontend_routes.LIST_KEY: "x"})
    assert not plan_lots._reference_views_fit(bad, atom)


def test_the_t24_authority_admits_reference_views_and_nothing_else():
    paths = sorted(LIB + PAGES)
    assert validate_write_paths(paths, area="FRONTEND") == set(paths)
    with pytest.raises(WriteScopeError, match="TASK_SCOPE_UNSAFE"):
        validate_write_paths(NOT_PAGES)
    with pytest.raises(WriteScopeError, match="TASK_SCOPE_UNSAFE"):
        validate_write_paths(sorted(NOT_PAGES[:6] + [f"{APP}/m{i}/page.tsx" for i in range(13)]))


def test_registration_and_integration_bounds_follow_the_same_rule(monkeypatch):
    paths = sorted(LIB + PAGES)
    base = "a" * 40
    reg = {"task_spec": {"base_head_sha": base, "write_path_patterns": paths}}
    assert native_verified_integration.allowed_paths(reg) == (base, set(paths))
    over = NOT_PAGES
    with pytest.raises(native_verified_integration.IntegrationBlocked, match="TASK_SCOPE_INVALID"):
        native_verified_integration.allowed_paths({"task_spec": {"base_head_sha": base,
                                                                 "write_path_patterns": over}})
    assert "write_scope_fits" in Path(native_lot_binding.__file__).read_text("utf-8")


def test_the_worker_context_and_preflight_bounds_follow_the_same_rule(tmp_path):
    paths = sorted(LIB + PAGES)
    assert derive_context._write_fits(paths)
    assert not derive_context._write_fits(NOT_PAGES)
    assert lot_preflight.write_scope_fits is derive_context._write_fits
    (tmp_path / "frontend/src/lib").mkdir(parents=True)
    (tmp_path / "frontend/src/lib/sbx-saly-home.ts").write_text("export const x = 1;\n", encoding="utf-8")
    derived = derive_context.derive(tmp_path, paths, [])
    assert derived["write_files"] == len(paths) == 10
    with pytest.raises(derive_context.ContextBlocked, match="LOTE_DEMASIADO_GRANDE"):
        derive_context.derive(tmp_path, [f"frontend/src/lib/x{i}.ts" for i in range(7)], [])


# --------------------------------------------- T1 and the route control

def _replay_1364_with(config_extra: dict, tmp_path: Path):
    """req-1364 as PG-06 replays it, with the list added to the FRONTEND rule
    that already declares the provisional destination (P3.4)."""
    read = lambda name: pinned_repo.read_json(f"{REQUESTS}/req-1364/{name}", SEAL_1364)
    fixture, package = read("atomized_inputs.json"), read("analysis.json")
    try:
        ledger = read("reuse_assessment.json")
    except pinned_repo.PinnedRepoError:
        ledger = None
    rules = [r for r in package["applicable_rules"]
             if isinstance(r.get("valor_config"), dict) and "missing_destination" in r["valor_config"]]
    assert rules, "req-1364 declares its provisional destination in one rule"
    rules[0]["valor_config"].update(config_extra)
    source = fixture["target_binding"]["base_head_sha"]
    view = tmp_path / "view"
    pg06_baseline._historical_source_view(ROOT, source, view)
    return fixture, pg06_baseline.replay_atomize(ROOT, source, view, package, "req-1364", ledger)


def test_t1_keeps_the_reference_views_in_the_screen_atom_and_nothing_else_changes(tmp_path):
    fixture, replay = _replay_1364_with({frontend_routes.LIST_KEY: HOME}, tmp_path)
    fe = [a for a in replay["atoms"] if a["area"] == "FRONTEND"]
    assert len(fe) == 1, "eight reference views do not split the screen's atom"
    assert set(PAGES) <= set(fe[0]["paths"]) and len(fe[0]["paths"]) == 4 + len(PAGES)
    others = lambda d: [a for a in d["atoms"] if a["area"] != "FRONTEND"]
    assert others(replay) == others(fixture)


def test_the_route_control_covers_listed_and_nested_destinations(tmp_path):
    package = _package(_list())
    lots = {"lots": [{"id": "SOL-003", "area": "FRONTEND", "requirement_ids": ["R1"],
                      "write_paths": LIB}]}
    rows = write_scope.routes(package, lots, root=tmp_path)
    decisions = write_scope.route_decisions("SBX-SALY-HOME", rows)
    assert sorted(d["code"] for d in decisions) == sorted(
        f"REQUIRES_DECISION:SBX-SALY-HOME:RUTA#{r}" for r in HOME)
    assert {d["classification"] for d in decisions} == {write_scope.ROUTE_CLASSIFICATION}
    fixed = {"lots": [dict(lots["lots"][0], write_paths=sorted(LIB + PAGES))]}
    assert write_scope.route_decisions("SBX-SALY-HOME", write_scope.routes(package, fixed, root=tmp_path)) == []
