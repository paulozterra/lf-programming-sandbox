"""CHG-1151: the SBX-SALY-HOME ficha v2 (owner decisions of 15/12 and 17/12/2026).

What the ficha must say for ``implementa SBX-SALY-HOME`` to go through A1-A9
and T7 without a decision of its own: the 8 menu and quick-access destinations
as provisional pages (P3.4), the idle and replaced-session notices deferred
(CHG-0955 shape), the login's screen sizes, theme and session (v6.4), the
contract on P1.x, «Perfil y ajustes» opening «Mi perfil» (R-LOGOUT) and the
corporation and company selectors declared on BACKEND and FRONTEND (the
CHG-0971 control stopped the v1 ficha there, on main too). Owner answers of
21/12/2026: the logout is the login's (P1.13, neither declared nor
implemented by the Home), a 401 REPLACED shows the session notice and goes to
the login, 44 px touch area only on mobile, and the three actions of
«Mi perfil» are elements (two provisional).

Reads only the fixtures, the technical profile and the implemented registry
of this checkout; the request runs in a temporary root. No exam, no oracle,
no GitHub call.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "analysis/fixtures/sbx_saly_home"
LOGIN = ROOT / "analysis/fixtures/sbx_saly_login"
PROFILE = ROOT / "analysis/profile/sandbox_technical_profile_v1_3.json"
H = "SBX-SALY-HOME"
DESTINATIONS = ["/saly-colaboradores", "/saly-colaboradores/carga", "/saly-colaboradores/bajas",
                "/saly-adelantos", "/saly-autorizaciones", "/saly-pagos", "/saly-reportes",
                "/saly-historial"]
DEFERRED = {"DIFERIDO:SBX-SALY-HOME:SESSION-IDLE": f"{H}-R-SESSION-IDLE",
            "DIFERIDO:SBX-SALY-HOME:SESSION-REPLACED": f"{H}-R-SESSION-REPLACED"}


def _json(path: Path):
    return json.loads(path.read_text("utf-8"))


def _configs(folder: Path) -> dict:
    return {r["code"]: r["valor_config"] for r in _json(folder / "direct_rules.json")["valor_config"]}


def _effective(folder: Path) -> dict:
    return {r["code"]: r for r in _json(folder / "effective_rules.json")["rules"]}


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    from analysis.host.run_a1_a9_fixture import run_f4
    root = tmp_path_factory.mktemp("home_v2")
    folder = root / "pilot/runs/req-990151"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("implementa SBX-SALY-HOME\n", "utf-8")
    return run_f4(root, slug="req-990151", decision_gate=True)["package"]


def test_direct_and_effective_configs_agree():
    effective = _effective(HOME)
    for code, config in _configs(HOME).items():
        assert effective[code]["config"] == config, code


def test_profile_points_the_ficha_cites_exist():
    points = {row["id"] for row in _json(PROFILE)["points"]}
    configs = _configs(HOME)
    cited = {configs[f"{H}-R-PLACEHOLDER-MODULES"]["profile_ref"],
             configs[f"{H}-R-THEME-RESOLUTION"]["profile_ref"],
             configs[f"{H}-R-LOGOUT"]["client_on_failure"]["profile_ref"],
             configs[f"{H}-R-LOGOUT"]["reused_operation"]["profile_ref"],
             configs[f"{H}-R-INT-SESSION-REQUIRED"]["transport"]["profile_ref"]}
    for code in (f"{H}-R-INT-CONTEXT-API", f"{H}-R-INT-HOME-API"):
        cited |= set(configs[code]["contract_profile_refs"])
    assert {"P3.1", "P3.4", "P3.7", "P3.9", "P1.1", "P1.13"} <= cited
    assert cited <= points


def test_sizes_theme_and_session_are_the_logins():
    home, login = _configs(HOME), _configs(LOGIN)
    sizes = home[f"{H}-R-RESP-VIEWPORTS"]
    assert sizes["same_as"] == "SBX-SALY-LOGIN-R-RESP-VIEWPORTS"
    assert {k: v for k, v in sizes.items() if k not in ("same_as", "drawer_max")} \
        == login["SBX-SALY-LOGIN-R-RESP-VIEWPORTS"]
    assert sizes["drawer_max"] == 900
    theme = home[f"{H}-R-THEME-RESOLUTION"]
    assert theme["shared_with"] == "SBX-SALY-LOGIN-R-THEME-RESOLUTION"
    # CHG-1152: "placement" (top bar from 768 px, «Mi perfil» everywhere) is the Home's own.
    assert {k: v for k, v in theme.items() if k not in ("shared_with", "placement")} \
        == login["SBX-SALY-LOGIN-R-THEME-RESOLUTION"]
    transport = home[f"{H}-R-INT-SESSION-REQUIRED"]["transport"]
    issued = login[transport["defined_by"]]
    assert H in issued["consumers"]
    for key in ("protected_operations", "rejection"):
        assert transport[key] == issued["transport"][key], key
    assert set(transport["covers"]) <= set(issued["transport"])
    derived = _json(LOGIN / "screen_contract.json")["contract"]["metadata"]["derived_from"]
    assert transport["login_ficha_version"] in derived


def test_every_session_rejection_shows_the_expired_notice():
    config = _configs(HOME)[f"{H}-R-INT-SESSION-REQUIRED"]
    reasons = config["transport"]["rejection"]["body"]["session_rejected"].split(" | ")
    assert set(config["rejection_to_error"]) == set(reasons)
    assert set(config["rejection_to_error"].values()) == {f"{H}-E-SESSION-EXPIRED"}


def test_deferred_notices_have_the_chg0955_shape_and_nothing_names_them():
    asof = _json(HOME / "decision_asof.json")
    rows = {row["code"]: row for row in asof["deferred"]}
    assert set(rows) == set(DEFERRED)
    for code, rule in DEFERRED.items():
        row = rows[code]
        assert row["defined_by"] == "OWNER" and row["owner_decision_date"] == "2026-12-15"
        assert rule in row["leaves_out"]["rules"]
    # What stays in the ficha never names what is deferred.
    left = {f"{H}-E-SESSION-REPLACED", *DEFERRED.values()}
    contract = _json(HOME / "screen_contract.json")["contract"]
    kept = json.dumps([e for e in contract["errors"] if e["error_code"] not in left], ensure_ascii=False)
    kept += json.dumps({c: r for c, r in _effective(HOME).items() if c not in left}, ensure_ascii=False)
    for code in left:
        assert code not in kept, code


def test_profile_button_opens_my_profile_where_logout_lives():
    elements = {e["code"]: e for e in _json(HOME / "elements.json")["elements"]}
    interaction = elements[f"{H}-EL-PROFILE"]["interaction"]
    reached = _configs(HOME)[f"{H}-R-LOGOUT"]["reached_from"]
    assert reached["element"] == f"{H}-EL-PROFILE"
    assert interaction["target"] == reached["opens"] == f"{H}-EL-PROFILE-DIALOG"
    assert reached["opens"] in elements
    # The closed vocabulary (CHG-0915, historical pin) is untouched.
    assert interaction["behavior"] == "NO_FUNCTIONAL_DESTINATION"


def test_the_request_is_ready_with_the_deferrals_only_listed(package):
    assert package["decisions_pending"] == []
    assert package["package_readiness_candidate"] != "REQUIRES_DECISION"
    assert package["research_stop"]["blocking_code"] is None
    assert [row["code"] for row in package["deferred_items"]] == sorted(DEFERRED)
    rules = {row["rule_code"] for row in package["applicable_rules"]}
    assert not rules & set(DEFERRED.values())
    assert len(rules) == 21


def _fixed_registry(root: Path, home: bool) -> Path:
    """CHG-1153: a fixed test registry, never the live pilot/registry/implemented.json
    (the Home's own lots enter it when req-1571 integrates). The login's ATTESTED
    FRONTEND lot owns the landing page /saly-inicio; with ``home`` the Home has its
    own ATTESTED FRONTEND lot."""
    import hashlib
    entries = []
    for slug, target, page in (("req-990364", "SBX-SALY-LOGIN", "frontend/src/app/saly-inicio/page.tsx"),
                               ("req-990571", H, "frontend/src/app/saly-inicio/home.tsx"))[:2 if home else 1]:
        run = root / "pilot/runs" / slug / "analysis.json"
        run.parent.mkdir(parents=True)
        run.write_text(json.dumps({"request_context": {"target_ref": target},
                                   "programming_context_snapshot": {"target": target}}), "utf-8")
        file = root / page
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"// {target}\n", "utf-8")
        entries.append({"request": slug, "area": "FRONTEND", "status": "ATTESTED", "lot": "SOL-001",
                        "files": [{"path": page, "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}]})
    registry = root / "pilot/registry/implemented.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"schema_version": "T7_IMPLEMENTED_REGISTRY_V1", "entries": entries}), "utf-8")
    return root


def test_implementa_is_the_verb_the_registry_has_no_home(tmp_path):
    """The landing page /saly-inicio is the login's (req-1364): no ATTESTED
    entry targets SBX-SALY-HOME, so A1 classifies CREATE and T7's UX stage
    reads IMPLEMENTA (IMPLEMENTA_CON_PROTOTIPO). CHG-1153: on a fixed test
    registry; once the Home has an ATTESTED lot of its own it is MODIFY."""
    from analysis.host.request_trace import implementation_state
    from pilot.ux import t7_stage
    assert implementation_state(_fixed_registry(tmp_path / "without", home=False), H) == "CREATE"
    assert implementation_state(_fixed_registry(tmp_path / "with", home=True), H) == "MODIFY"
    assert t7_stage.request_kind("implementa SBX-SALY-HOME\n") == "IMPLEMENTA"


def test_the_eight_destinations_are_provisional_pages(package):
    from pilot.orchestrator import frontend_routes
    ids = {row["requirement_id"] for row in package["applicable_rules"]}
    rows = frontend_routes.declared(package, ids)
    provisional = sorted(row["route"] for row in rows if row["kind"] == "PROVISIONAL")
    assert provisional == sorted(DESTINATIONS)
    assert len(provisional) <= frontend_routes.MAX_PROVISIONAL_PAGES
    assert [row["route"] for row in rows if row["kind"] == "SCREEN"] == ["/saly-inicio"]
    config = _configs(HOME)[f"{H}-R-PLACEHOLDER-MODULES"]
    assert config["self_link"] == "DENY"
    assert config["link_with_session"]["route"] == "/saly-inicio"
    assert config["link_without_session"]["route"] == "/saly-login"


def test_the_selectors_reach_the_frontend(package):
    """CHG-0971: a field names R-CONTEXT-SELECTION; v1 declared no area and
    the analysis gave it to BACKEND only, so T7 stopped (on main too)."""
    code = f"{H}-R-CONTEXT-SELECTION"
    assert _configs(HOME)[code]["obligation_areas"] == ["BACKEND", "FRONTEND"]
    source = {row["requirement_id"]: row.get("source_requirement_id")
              for row in package["requirements"]}
    areas = {str(front.get("execution_area")) for front in package["material_fronts"]
             for rid in front.get("requirement_ids") or [] if source.get(rid) == code}
    assert {"BACKEND", "FRONTEND"} <= areas


def test_derived_from_names_v2():
    derived = _json(HOME / "screen_contract.json")["contract"]["metadata"]["derived_from"]
    assert "; v2 (20/12/2026): " in derived


def test_logout_is_the_logins_and_the_home_does_not_declare_it(package):
    from analysis.host.ficha_request_readiness import _services
    from pilot.orchestrator import contract_ficha
    config = _configs(HOME)[f"{H}-R-LOGOUT"]
    assert list(_services(config)) == []
    assert config["obligation_areas"] == ["FRONTEND"]
    reused = config["reused_operation"]
    assert reused["profile_ref"] == "P1.13"
    assert not reused["declared_in_home_contract"] and not reused["implemented_by_home"]
    owner = _configs(LOGIN)[reused["defined_by"]][reused["at"]]
    assert owner["operation"] == reused["call"] == "POST /api/saly/auth/logout"
    assert owner["auth"] == reused["auth"]
    operations = contract_ficha.declared(package)["operations"]
    assert sorted(operations) == ["GET /api/saly/context", "GET /api/saly/home"]


def test_replaced_session_shows_the_session_notice_then_the_login():
    config = _configs(HOME)[f"{H}-R-INT-SESSION-REQUIRED"]
    step = config["rejection_sequence"]["REPLACED"]
    assert step["shows"] == config["rejection_to_error"]["REPLACED"] == f"{H}-E-SESSION-EXPIRED"
    assert step["then"] == "/saly-login"
    error = next(e for e in _json(HOME / "screen_contract.json")["contract"]["errors"]
                 if e["error_code"] == step["shows"])
    assert error["action"]["target"] == step["then"]


def test_touch_area_is_44_px_only_on_mobile():
    touch = _configs(HOME)[f"{H}-R-A11Y-INTERACTION"]["touch_target"]
    assert touch["mobile_min_px"] == 44
    assert touch["tablet"] == touch["desktop"] == "PROTOTYPE"
    assert touch["viewports_ref"] == f"{H}-R-RESP-VIEWPORTS"
    assert "44 px en móvil" in _effective(HOME)[f"{H}-R-A11Y-INTERACTION"]["descripcion"]


def test_my_profile_actions_are_elements_two_provisional():
    contract = _json(HOME / "screen_contract.json")["contract"]
    elements = _json(HOME / "elements.json")["elements"]
    assert contract["context"]["elements"] == elements
    by_code = {e["code"]: e for e in elements}
    dialog = by_code[f"{H}-EL-PROFILE-DIALOG"]
    config = _configs(HOME)[f"{H}-R-LOGOUT"]
    text = _effective(HOME)[f"{H}-R-LOGOUT"]["descripcion"]
    assert len(dialog["actions"]) == 3
    for code in dialog["actions"]:
        element = by_code[code]
        assert f"«{element['label_visible']}»" in text
        assert element["interaction"]["rule_refs"] == [f"{H}-R-LOGOUT"]
        provisional = code in config["provisional_elements"]
        assert (element["interaction"]["behavior"] == "NO_FUNCTIONAL_DESTINATION") is provisional
    assert by_code[f"{H}-EL-PROFILE-LOGOUT"]["interaction"]["target"] == "/saly-login"
    assert set(config["provisional_elements"]) <= set(dialog["actions"])
    assert len(config["provisional_elements"]) == 2
