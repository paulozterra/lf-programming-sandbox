"""CHG-1152: the SBX-SALY-HOME ficha v3 (owner decision 21/12/2026, 19:56 Lima).

Tablet and mobile follow the prototype: the theme selector in the top bar from
768 px and in «Mi perfil» at every size, the corporation and company selectors
behind a button and the «Seleccionar contexto» dialog up to 900 px, the first
four quick accesses on mobile, «Requieren atención» and «Operaciones recientes»
collapsible on tablet and mobile, the mobile subtitle and the fixed support
button, and what only the prototype has written down as out of scope.

Each change lives in its rule's config (CHG-0978 fingerprint) and every new
element has its place in the composition by screen size. Nothing changes in
the API contract, the deferrals or the screen sizes. Reads only the fixtures of
this checkout; no exam, no oracle, no GitHub call.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "analysis/fixtures/sbx_saly_home"
LOGIN = ROOT / "analysis/fixtures/sbx_saly_login"
H = "SBX-SALY-HOME"
DATE = "2026-12-21"
NEW_ELEMENTS = {
    "PROFILE-THEME-SELECTOR": "THEME_SELECTOR",
    "CONTEXT-BUTTON": "SECONDARY_CTA",
    "CONTEXT-DIALOG": "CONTEXT_DIALOG",
    "CONTEXT-DIALOG-NOTE": "HEADER_LABEL",
    "CONTEXT-DIALOG-CORPORATION": "CONTEXT_SELECTOR",
    "CONTEXT-DIALOG-COMPANY": "CONTEXT_SELECTOR",
    "CONTEXT-APPLY": "PRIMARY_CTA",
    "ATTENTION-TOGGLE": "SECONDARY_CTA",
    "ATTENTION-COUNT": "HEADER_LABEL",
    "QUICK-TOGGLE": "SECONDARY_CTA",
    "RECENT-TOGGLE": "SECONDARY_CTA",
    "SUPPORT-WHATSAPP": "SUPPORT_LINK",
}
CHANGED_RULES = ["THEME-RESOLUTION", "CONTEXT-SELECTION", "QUICK-ACCESS", "ATTENTION-SECTION",
                 "RECENT-OPERATIONS", "SUPPORT-PENDING", "HOME-OPERATIONAL", "A11Y-INTERACTION"]


def _json(path: Path):
    return json.loads(path.read_text("utf-8"))


def _configs(folder: Path) -> dict:
    return {r["code"]: r["valor_config"] for r in _json(folder / "direct_rules.json")["valor_config"]}


def _elements() -> dict:
    return {e["code"]: e for e in _json(HOME / "elements.json")["elements"]}


def _regions() -> dict:
    regions = _json(HOME / "screen_contract.json")["contract"]["visual"]["composition"]["regions"]
    return {r["region"]: r for r in regions}


def _placed(region: dict) -> list:
    return [x["code"] if isinstance(x, dict) else x for x in region["elements"]]


def test_direct_and_effective_agree_and_the_pin_is_current():
    direct = _json(HOME / "direct_rules.json")
    effective = {r["code"]: r for r in _json(HOME / "effective_rules.json")["rules"]}
    for code, config in _configs(HOME).items():
        assert effective[code]["config"] == config, code
    for rule in direct["linked_rules"]:
        assert effective[rule["code"]]["descripcion"] == rule["descripcion"], rule["code"]
    for row in _json(HOME / "SOURCE_PIN.json")["files"]:
        assert hashlib.sha256((HOME / row["file"]).read_bytes()).hexdigest() == row["sha256"], row["file"]
    contract = _json(HOME / "screen_contract.json")["contract"]
    assert contract["context"]["elements"] == _json(HOME / "elements.json")["elements"]
    assert "; v3 (21/12/2026): " in contract["metadata"]["derived_from"]


def test_every_change_is_in_its_rules_config_with_the_owner_date():
    configs = _configs(HOME)
    for name in CHANGED_RULES:
        dated = [v for v in configs[f"{H}-R-{name}"].values()
                 if isinstance(v, dict) and v.get("owner_decision_date") == DATE]
        assert dated, name


def test_theme_in_the_bar_from_768_and_in_my_profile_everywhere():
    theme = _configs(HOME)[f"{H}-R-THEME-RESOLUTION"]
    login = _configs(LOGIN)["SBX-SALY-LOGIN-R-THEME-RESOLUTION"]
    for key in ("options", "order", "storage"):
        assert theme[key] == login[key], key
    place = theme["placement"]
    assert place["topbar_selector"] == {"element": f"{H}-EL-THEME-SELECTOR", "min_width_px": 768}
    assert place["profile_selector"]["viewports"] == "ALL" and place["synchronized"] is True
    elements = _elements()
    mine = elements[f"{H}-EL-PROFILE-THEME-SELECTOR"]
    assert mine["options"] == elements[f"{H}-EL-THEME-SELECTOR"]["options"] == ["Automático", "Claro", "Oscuro"]
    assert mine["label_visible"] == "Tema visual"
    regions = _regions()
    assert {"code": f"{H}-EL-THEME-SELECTOR", "min_width_px": 768} in regions["TOPBAR"]["elements"]
    assert _placed(regions["PROFILE_DIALOG"]) == [f"{H}-EL-PROFILE-THEME-SELECTOR"]
    assert set(regions["PROFILE_DIALOG"]["placement"].values()) == {"MODAL"}


def test_context_up_to_900_px_is_a_button_and_a_dialog_applied_on_demand():
    rule = _configs(HOME)[f"{H}-R-CONTEXT-SELECTION"]
    assert rule["on_change"] == ["CLEAR_SCOPE_DATA", "RECALC_MENU", "GO_HOME"]
    compact = rule["compact"]
    assert (compact["topbar_selectors_min_width_px"], compact["max_width_px"]) == (901, 900)
    assert compact["button"]["accessible_label"] == "Cambiar corporación o empresa"
    assert compact["button"]["lines"] == ["CORPORATION_NAME", "SCOPE"]
    assert compact["button"]["scope_all_label"] == rule["all_scope_label"]
    assert compact["dialog"]["title"] == "Seleccionar contexto"
    assert compact["dialog"]["note"] == "Solo empresas autorizadas de la corporación."
    assert compact["on_corporation_change_in_dialog"] == ["RELOAD_COMPANIES", "SELECT_ALL_COMPANIES"]
    assert compact["applies_only_on"] == f"{H}-EL-CONTEXT-APPLY"
    assert (compact["on_apply_changed"], compact["on_apply_unchanged"]) == ("on_change", "CLOSE")
    assert compact["focus_returns_to"] == f"{H}-EL-CONTEXT-BUTTON"
    elements = _elements()
    assert elements[f"{H}-EL-CONTEXT-APPLY"]["label_visible"] == "Aplicar selección"
    assert elements[f"{H}-EL-CONTEXT-BUTTON"]["interaction"]["target"] == f"{H}-EL-CONTEXT-DIALOG"
    for code, field in (("CORPORATION", "F-CORPORATION"), ("COMPANY", "F-COMPANY")):
        assert elements[f"{H}-EL-CONTEXT-DIALOG-{code}"]["field"] == f"{H}-{field}"
    regions = _regions()
    for code in ("CORPORATION-SELECTOR", "COMPANY-SELECTOR"):
        assert {"code": f"{H}-EL-{code}", "min_width_px": 901} in regions["TOPBAR"]["elements"]
    row = regions["TOPBAR_SECOND_ROW"]
    assert row["max_width_px"] == 900 and _placed(row) == [f"{H}-EL-CONTEXT-BUTTON"]
    assert _placed(regions["CONTEXT_DIALOG"]) == [f"{H}-EL-CONTEXT-DIALOG-{c}" for c in
                                                   ("NOTE", "CORPORATION", "COMPANY")] + [f"{H}-EL-CONTEXT-APPLY"]
    assert f"{H}-EL-CONTEXT-DIALOG" in regions["OVERLAY"]["elements"]


def test_quick_accesses_on_mobile_show_four_and_a_toggle():
    rule = _configs(HOME)[f"{H}-R-QUICK-ACCESS"]
    mobile = rule["mobile"]
    assert mobile["visible_first"] == 4 and mobile["toggle"]["shown_when_enabled_over"] == 4
    assert (mobile["toggle"]["label_collapsed"], mobile["toggle"]["label_expanded"]) == \
        ("Ver todos los accesos", "Ver menos")
    assert mobile["toggle"]["aria_expanded"] is True and mobile["from_width_px_all_enabled"] == 768
    toggle = _elements()[f"{H}-EL-QUICK-TOGGLE"]
    assert (toggle["label_visible"], toggle["label_alt"]) == ("Ver todos los accesos", "Ver menos")
    assert len(toggle["expands"]) == len(rule["items"]) == 6
    row = next(x for x in _regions()["CONTENT"]["elements"] if x["code"] == f"{H}-EL-QUICK-TOGGLE")
    assert row["viewports"] == ["viewport_mobile"]


def test_attention_and_recent_collapse_on_tablet_and_mobile():
    configs = _configs(HOME)
    attention = configs[f"{H}-R-ATTENTION-SECTION"]
    recent = configs[f"{H}-R-RECENT-OPERATIONS"]
    for rule in (attention, recent):
        assert rule["collapsible"]["viewports"] == ["viewport_tablet", "viewport_mobile"]
        assert rule["collapsible"]["aria_expanded"] is True
    assert attention["collapsible"]["initial"] == {"viewport_tablet": "OPEN", "viewport_mobile": "OPEN"}
    assert recent["collapsible"]["initial"] == {"viewport_tablet": "OPEN", "viewport_mobile": "CLOSED"}
    total = attention["pending_total"]
    assert total["label"] == "{cantidad} pendientes"
    assert total["shown_when"] == ["LOADED", "PERMITTED", "TOTAL_GREATER_THAN_ZERO"]
    assert configs[total["error_is_not_zero_ref"]]["error_is_not_zero"] is True
    content = {x["code"]: x for x in _regions()["CONTENT"]["elements"]}
    for code in ("ATTENTION-HEADING", "RECENT-HEADING"):
        assert content[f"{H}-EL-{code}"]["viewports"] == ["viewport_desktop"]
    for code in ("ATTENTION-TOGGLE", "ATTENTION-COUNT", "RECENT-TOGGLE"):
        assert content[f"{H}-EL-{code}"]["viewports"] == ["viewport_tablet", "viewport_mobile"]


def test_mobile_subtitle_and_the_fixed_support_button():
    configs = _configs(HOME)
    texts = configs[f"{H}-R-HOME-OPERATIONAL"]["mobile_texts"]
    assert texts["subtitle"] == {"element": f"{H}-EL-SCOPE-LABEL", "label": "Tu operación, en un solo lugar."}
    elements = _elements()
    assert elements[f"{H}-EL-SCOPE-LABEL"]["label_by_viewport"] == \
        {"viewport_mobile": "Tu operación, en un solo lugar."}
    support = configs[f"{H}-R-SUPPORT-PENDING"]
    assert support["channel"] == "SUPPORT_CHANNEL_PENDING"
    button = support["mobile_button"]
    assert button["label"] == "Soporte por WhatsApp" and button["viewports"] == ["viewport_mobile"]
    assert (button["channel"], button["phone_number"], button["sends_data"]) == (None, None, False)
    assert button["hidden_when"] == ["DRAWER_OPEN", "DIALOG_OPEN"]
    assert button["menu_entry_kept"] == f"{H}-EL-SUPPORT" and f"{H}-EL-SUPPORT" in elements
    assert elements[f"{H}-EL-SUPPORT-WHATSAPP"]["info_dialog"] == elements[f"{H}-EL-SUPPORT"]["info_dialog"]
    fixed = _regions()["SUPPORT_FIXED"]
    assert fixed["placement"]["viewport_mobile"] == "BOTTOM_FIXED"
    assert {fixed["placement"][v] for v in ("viewport_desktop", "viewport_tablet")} == {"HIDDEN"}


def test_prototype_only_things_are_written_out_of_scope():
    out = _configs(HOME)[f"{H}-R-HOME-OPERATIONAL"]["prototype_only_not_built"]
    assert out["items"] == ["NOTIFICATIONS", "NEW_BADGE", "NEWS_CARD", "TOASTS", "OPERATION_DETAIL",
                            "DEMO_VIEW", "DEMO_FOOTER"]
    assert (out["build"], out["examine"], out["even_if_in_mockups"]) == (False, False, True)
    decisions = _json(HOME / "screen_contract.json")["contract"]["visual"]["decisions"]
    assert f"{H}-VD-PROTOTYPE-ONLY" in {d["code"] for d in decisions}


def test_every_new_element_has_a_role_a_place_and_accessibility():
    elements, regions = _elements(), _regions()
    placed = {c for r in regions.values() for c in _placed(r)}
    for code, role in NEW_ELEMENTS.items():
        element = elements[f"{H}-EL-{code}"]
        assert element["role"] == role and element["status"] == "VIGENTE", code
        if code != "CONTEXT-DIALOG":
            assert f"{H}-EL-{code}" in placed, code
    assert f"{H}-EL-CONTEXT-DIALOG" in placed
    a11y = _configs(HOME)[f"{H}-R-A11Y-INTERACTION"]
    assert a11y["touch_target"]["mobile_min_px"] == 44
    covered = set(a11y["applies_to_v3_elements"]["elements"])
    interactive = {f"{H}-EL-{c}" for c, r in NEW_ELEMENTS.items()
                   if r in ("SECONDARY_CTA", "PRIMARY_CTA", "SUPPORT_LINK", "THEME_SELECTOR",
                            "CONTEXT_SELECTOR", "CONTEXT_DIALOG")}
    assert interactive <= covered <= set(elements)


def test_contract_sizes_and_deferrals_do_not_change():
    from analysis.host.ficha_request_readiness import _services
    services = {r["code"] for r in _json(HOME / "direct_rules.json")["valor_config"]
                for _ in _services(r["valor_config"])}
    assert services == {f"{H}-R-INT-CONTEXT-API", f"{H}-R-INT-HOME-API"}
    sizes = _configs(HOME)[f"{H}-R-RESP-VIEWPORTS"]
    assert sizes == {"mobile_max": 767, "tablet": [768, 1023], "desktop_min": 1024, "drawer_max": 900,
                     "same_as": "SBX-SALY-LOGIN-R-RESP-VIEWPORTS"}
    deferred = {row["code"] for row in _json(HOME / "decision_asof.json")["deferred"]}
    assert deferred == {"DIFERIDO:SBX-SALY-HOME:SESSION-IDLE", "DIFERIDO:SBX-SALY-HOME:SESSION-REPLACED"}


def test_readiness_only_warns_about_unclassified_roles():
    from analysis.host import ficha_readiness as fr
    contract, rules, general = fr.from_fixture(HOME)
    rows = fr.gaps(contract, rules, error_rule_codes=general,
                   service_rules=fr.rr.fixture_rules_from_folder(HOME),
                   checklist_spec=fr.checklist(), pending=fr.fixture_pending(HOME))
    assert {row["missing"] for row in rows} == {"rol_no_clasificado"}
    assert {row["severity"] for row in rows} == {"AVISA"}
    assert len(rows) == 17
