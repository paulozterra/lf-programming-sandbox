"""CHG-1077 (owner decision 21/12/2026): what the visual spec defines is enforced.

Offline (CI step "CHG-1000: UX stage"): no browser, no network.

- the spec format: states with their gate steps (deterministic API mocks),
  anatomy parts, edge screen sizes, the new criterion kinds (FONT, ASSET,
  ALPHA, REL, SHAPE, FIT) and REVIEW only with its reason;
- completeness: every state of every component has GATE cases;
- the generator: setup steps and the new assertions in the visible suite;
- the gate: the new keys, their checks and one mutation each;
- the approval of an asset follows the owner's exceptions in CLAUDE.md;
- the lot's material (V3 form, every case, within the budget);
- the UX review compares the new kinds;
- rule 8: the login spec as it was on main gives byte for byte the same suite
  and the same lot material; nothing changes for a suite without the new keys.

Real data is read pinned (CHG-0972): the login spec, suite and lot material
of main at MAIN_B10A5A6 (just before CHG-1077), the ficha of CHG-1000's tests.
The browser rehearsal (main fails on the dialog, the font and the photo; a
page that meets the spec passes with --mutation-check) is in the CHG.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot import pinned_repo  # noqa: E402
from pilot.ux import derive_spec, ux_review, visual_spec, visual_tests  # noqa: E402
from pilot.ux.spec_testing import as_enforceable  # noqa: E402
from pilot.worker_v08 import business_context, playwright_gate as gate  # noqa: E402

MAIN_B10A5A6 = "b10a5a65b1d85a9d1ed83757e7f57511b3d303bc"   # main just before CHG-1077
MAIN_EDBDA5E = "edbda5e41222b31ad7725f6098d3856c55d0dd40"   # the ficha CHG-1000's tests derive from
LOGIN = "analysis/fixtures/sbx_saly_login"
FIX = Path(__file__).resolve().parent / "fixtures/synthetic_saly_login"
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "a" * 64,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
S = "SBX-SALY-LOGIN-EL-"
DIALOG = S + "ERROR-DIALOG"
LOGIN_API = {"method": "POST", "path": "/api/saly/auth/login"}


# --- fixtures ----------------------------------------------------------------------

@pytest.fixture(scope="module")
def contract() -> dict:
    c = pinned_repo.read_json(LOGIN + "/screen_contract.json", MAIN_EDBDA5E)["contract"]
    c["visual"]["prototype"] = dict(BLOCK)
    return c


@pytest.fixture(scope="module")
def v2() -> dict:
    """The login spec on main before CHG-1077 (v2: dialog, states and font REVIEW)."""
    return pinned_repo.read_json(LOGIN + "/visual_spec.json", MAIN_B10A5A6)


def _load(name):
    return json.loads((FIX / name).read_text("utf-8"))


@pytest.fixture()
def synthetic(contract) -> dict:
    return derive_spec.derive(measurements=_load("measurements.json"), annotations=_load("annotations.json"),
                              contract=contract, fixture="sbx_saly_login", prototype=BLOCK, date="2026-12-16")


def _add(spec, **row):
    n = max(int(c["id"].rsplit("-", 1)[1]) for c in spec["criteria"]) + 1
    spec["criteria"].append({"id": f"SBX-SALY-LOGIN-VC-{n:04d}", "requirement": spec["requirements"][0]["code"],
                             "viewport": "DESKTOP", "theme": "LIGHT", "check": "GATE", **row})


def enforced(spec: dict) -> dict:
    """The synthetic spec with every CHG-1077 construct: server states with
    mocks, dialog anatomy parts, an edge screen size and each new kind."""
    spec = copy.deepcopy(spec)
    spec["hooks"]["part_attribute"] = visual_spec.PART_ATTRIBUTE
    fill = [{"fill": {"target": S + "EMAIL", "input": "VALID_EMAIL"}},
            {"fill": {"target": S + "PASSWORD", "input": "VALID_PASSWORD"}}, {"click": S + "SUBMIT"}]
    spec["states"] = [
        {"state": "GENERAL_ERROR", "setup": [{"mock": {**LOGIN_API, "status": 401, "outcome": "INVALID_CREDENTIALS",
                                                       "error_code": "SBX-SALY-LOGIN-E-CREDENTIALS",
                                                       "trace_code": "SBX-20261221-UXGATE01"}}]
         + fill + [{"wait": DIALOG}]},
        {"state": "NETWORK_ERROR", "setup": [{"mock": {**LOGIN_API, "status": 502}}] + fill + [{"wait": DIALOG}]},
        {"state": "PROCESSING", "setup": [{"hold": dict(LOGIN_API)}] + fill + [{"pause": 300}]},
    ]
    spec["edge_viewports"] = [{"code": "EDGE_1024", "width": 1024, "height": 900, "layout": "DESKTOP"}]
    for comp in spec["components"]:
        if comp["element"] == DIALOG:
            comp["states"] = [{"state": "DEFAULT", "description": "Cerrado"},
                              {"state": "OPEN", "description": "Abierto", "variants": ["GENERAL_ERROR", "NETWORK_ERROR"]}]
    for st in ("GENERAL_ERROR", "NETWORK_ERROR"):
        base = {"element": DIALOG, "state": st}
        _add(spec, **base, part="SCRIM", kind="ALPHA", property="background", expected={"min": 0.39, "max": 0.59})
        _add(spec, **base, part="ICON", kind="SHAPE", property="round", expected=True)
        _add(spec, **base, part="ICON", kind="REL", property="center_x", expected=0,
             anchor={"element": DIALOG}, tolerance_px=4)
        _add(spec, **base, part="ICON", kind="REL", property="above", expected=True,
             anchor={"element": DIALOG, "part": "TITLE"}, tolerance_px=2)
        _add(spec, **base, part="TITLE", kind="CSS", property="text-align", expected="center")
        _add(spec, **base, part="CLOSE_X", kind="REL", property="center_x_right", expected=-31.5,
             anchor={"element": DIALOG}, tolerance_px=8)
        _add(spec, **base, part="PRIMARY_ACTION", kind="REL", property="left", expected=28,
             anchor={"element": DIALOG}, tolerance_px=4)
    _add(spec, element=S + "SUBMIT", state="PROCESSING", kind="CSS", property="color", expected="rgb(255, 255, 255)")
    # one truly non-deterministic measure stays REVIEW, with its reason
    review = next(c for c in spec["criteria"] if c["kind"] == "CSS" and c["property"] == "box-shadow")
    review.update(check="REVIEW", review_reason="PLATFORM_RENDERING")
    for asset in spec["assets"]:
        if asset["code"] == "SBX-SALY-ASSET-LOGIN-BG":
            asset.update(approval="APPROVED", approval_ref="CHG-1053")
    _add(spec, element=S + "LAYOUT", state="DEFAULT", kind="ASSET", property="background-image",
         expected="SBX-SALY-ASSET-LOGIN-BG")
    for el in (S + "LAYOUT", S + "SUBMIT"):
        _add(spec, element=el, viewport="EDGE_1024", state="DEFAULT", kind="FIT", property="inside_viewport",
             expected=True)
    return as_enforceable(spec)


# --- rule 8: what was on main stays as it was --------------------------------------

def test_login_spec_of_main_gives_the_same_suite(v2):
    suite = pinned_repo.show(LOGIN + "/visual_tests.json", MAIN_B10A5A6).decode("utf-8")
    assert visual_tests.suite_text(visual_tests.generate(v2)) == suite


def test_lot_material_without_the_new_keys_is_byte_for_byte_the_same(v2):
    """req1520frontend3's especificacion_visual.json (registered with v2) is
    what the lot material gives for v2 today: the V2 form, unchanged."""
    stored = pinned_repo.read_json(".lf/worker-context/req1520frontend3/especificacion_visual.json", MAIN_B10A5A6)
    suite = visual_tests.generate(v2)
    assert not any(k in case for case in suite["cases"] for k in business_context.NEW_CASE_KEYS)
    assert stored["schema_version"] == business_context.VISUAL_SCHEMA
    assert business_context._compact_suite(suite, v2) == stored["suite"]


def test_login_spec_of_main_is_not_enforceable_any_more(v2, contract):
    gaps = visual_spec.enforcement_gaps(v2)
    assert "VISUAL_SPEC_REVIEW_WITHOUT_REASON:284" in gaps
    assert f"VISUAL_SPEC_STATE_WITHOUT_GATE:{DIALOG}:OPEN" in gaps
    assert f"VISUAL_SPEC_STATE_WITHOUT_GATE:{S}SUBMIT:PROCESSING" in gaps
    assert set(gaps) <= set(visual_spec.completeness(v2, contract))


# --- the format ----------------------------------------------------------------------

def test_enforced_spec_is_valid_complete_and_public_safe(synthetic, contract):
    spec = enforced(synthetic)
    assert visual_spec.validate(spec) == []
    assert visual_spec.public_safety(spec) == []
    assert visual_spec.completeness(spec, contract) == []


def test_a_state_without_gate_cases_or_a_review_without_reason_is_a_gap(synthetic):
    spec = enforced(synthetic)
    spec["criteria"] = [c for c in spec["criteria"] if c["state"] != "NETWORK_ERROR"]
    assert f"VISUAL_SPEC_STATE_WITHOUT_GATE:{DIALOG}:NETWORK_ERROR" in visual_spec.enforcement_gaps(spec)
    spec = enforced(synthetic)
    review = next(c for c in spec["criteria"] if c["check"] == "REVIEW")
    del review["review_reason"]   # (as_enforceable gives a reason only to those without one)
    assert "VISUAL_SPEC_REVIEW_WITHOUT_REASON:1" in visual_spec.enforcement_gaps(spec)


def _crit(spec, **match):
    return next(c for c in spec["criteria"] if all(c.get(k) == v for k, v in match.items()))


BAD = {
    "rel_without_anchor": lambda s: _crit(s, kind="REL").pop("anchor"),
    "fit_not_true": lambda s: _crit(s, kind="FIT").update(expected=False),
    "edge_criterion_not_fit": lambda s: _crit(s, kind="FONT").update(viewport="EDGE_1024"),
    "part_not_in_anatomy": lambda s: _crit(s, kind="SHAPE").update(part="WINGS"),
    "part_without_part_hook": lambda s: s["hooks"].pop("part_attribute"),
    "gate_state_without_setup": lambda s: s.update(states=[r for r in s["states"] if r["state"] != "PROCESSING"]),
    "review_reason_on_a_gate": lambda s: _crit(s, kind="FONT").update(review_reason="CAPTURE_ONLY"),
    "unknown_review_reason": lambda s: _crit(s, check="REVIEW").update(review_reason="BECAUSE"),
    "mock_outside_a_route": lambda s: s["states"][0]["setup"][0]["mock"].update(path="https://x.test/api"),
    "fill_with_free_text": lambda s: s["states"][0]["setup"][1]["fill"].update(input="usuario@real.test"),
    "click_unknown_target": lambda s: s["states"][0]["setup"].__setitem__(3, {"click": "body > button"}),
    "edge_code_mismatch": lambda s: s["edge_viewports"][0].update(width=1000),
    "alpha_range_inverted": lambda s: _crit(s, kind="ALPHA").update(expected={"min": 0.6, "max": 0.4}),
    "asset_not_an_image_code": lambda s: _crit(s, kind="ASSET").update(expected="SBX-FONT-INTER"),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_malformed_constructs_are_rejected(synthetic, name):
    spec = enforced(synthetic)
    BAD[name](spec)
    assert visual_spec.validate(spec), name


# --- the generator and the gate --------------------------------------------------------

def test_generated_suite_runs_states_and_new_assertions_in_the_gate(synthetic):
    spec = enforced(synthetic)
    suite = visual_tests.generate(spec)
    cases = [gate.check_case(copy.deepcopy(c)) for c in suite["cases"]]
    by_id = {c["id"]: c for c in cases}
    icon = by_id["ux-sbx-saly-login-desktop-light-general-error-error-dialog-icon"]
    assert icon["selector"] == f'[data-sbx-part="{DIALOG}:ICON"]'
    assert icon["round"] is True and {"center_x": 0} .items() <= icon["relative"][0].items()
    assert icon["setup"][0] == {"mock": {**LOGIN_API, "status": 401, "json": {
        "outcome": "INVALID_CREDENTIALS", "error_code": "SBX-SALY-LOGIN-E-CREDENTIALS",
        "trace_code": "SBX-20261221-UXGATE01", "correlation_id": visual_tests.MOCK_CORRELATION}}}
    assert icon["setup"][1] == {"fill": {"selector": f'[data-sbx-el="{S}EMAIL"]',
                                         "value": visual_tests.INPUT_VALUES["VALID_EMAIL"]}}
    assert by_id["ux-sbx-saly-login-desktop-light-network-error-error-dialog-scrim"]["alpha"] == {"min": 0.39,
                                                                                               "max": 0.59}
    held = by_id["ux-sbx-saly-login-desktop-light-processing-submit"]["setup"]
    assert held[0] == {"hold": LOGIN_API} and held[-1] == {"pause": 300}
    assert by_id["ux-sbx-saly-login-desktop-light-layout"]["asset"].startswith("/brand/saly/sbx-saly-login-bg.")
    edge = by_id["ux-sbx-saly-login-edge_1024-light-submit"]
    assert edge["viewport"] == {"width": 1024, "height": 900} and edge["inside_viewport"] is True
    # the default cases come first, exactly as before CHG-1077
    first_setup = next(i for i, c in enumerate(cases) if "setup" in c or "inside_viewport" in c)
    assert all("setup" not in c for c in cases[:first_setup])


@pytest.mark.parametrize("setup", [
    [{"mock": {"method": "POST", "path": "https://x.test/api", "status": 200}}],
    [{"mock": {"method": "POST", "path": "/api/x", "status": 99}}],
    [{"mock": {"method": "TRACE", "path": "/api/x", "status": 200}}],
    [{"mock": {"method": "POST", "path": "/api/x", "status": 200, "json": {"x": "y" * 3000}}}],
    [{"fill": {"selector": "#a", "value": "x" * 200}}],
    [{"pause": 5000}],
    [{"evaluate": "document.body.remove()"}],
    [{"click": "#a"}] * 13,
    [],
])
def test_gate_rejects_unsafe_setups(setup):
    case = {"id": "c", "path": "/saly-login", "selector": "#a", "css": {"color": "rgb(0, 0, 0)"}, "setup": setup}
    with pytest.raises(gate.BrowserBlocked):
        gate.check_case(case)


def test_each_new_assertion_has_its_own_mutation_and_sizes_cap_first():
    case = {"font": "Inter", "asset": "/brand/x.jpg", "alpha": {"min": 0.4, "max": 0.6}, "round": True,
            "inside_viewport": True, "relative": [{"selector": "#p", "tolerance_px": 4, "center_x": 0},
                                                  {"selector": "#p", "tolerance_px": 4, "width": 0}],
            "box": {"width": 358, "tolerance_px": 4}}
    plan = gate.mutations(case)
    props = [set(m) for m in plan]
    for expected in ({"font-family"}, {"background-image"}, {"background-color", "opacity"},
                     {"border-radius"}, {"translate"}):
        assert expected in props
    # a box capped by max-width: 100% (the dialog on a phone) changes only if
    # max-width moves before width; the page ends with the same four values
    size = next(m for m in plan if "min-width" in m and "358" not in str(m) and m["width"] != ["1777px"])
    assert list(size) == ["flex-shrink", "max-width", "width", "min-width"]
    wide = next(m for m in plan if m.get("width") == ["1777px"])
    assert list(wide) == ["flex-shrink", "max-width", "width", "min-width"]


def test_shape_family_and_relations_are_measured_with_tolerance():
    assert gate._is_round({"w": 60, "h": 60, "r": "50%"})
    assert gate._is_round({"w": 60, "h": 60, "r": "30px"})
    assert not gate._is_round({"w": 60, "h": 60, "r": "12px"})
    assert not gate._is_round({"w": 60, "h": 40, "r": "50%"})
    assert gate._first_family('"Inter", system-ui, sans-serif') == "inter"

    class Anchor:
        def __init__(self, box):
            self.box = box

        @property
        def first(self):
            return self

        def wait_for(self, **_):
            return None

        def bounding_box(self):
            return self.box

    class Page:
        def locator(self, _):
            return Anchor({"x": 510, "y": 262, "width": 420, "height": 376})

    icon = {"x": 690, "y": 282, "width": 60, "height": 60}
    ok = {"selector": "#p", "tolerance_px": 4, "center_x": 0, "top": 20}
    assert gate._relative_misses(Page(), icon, ok, 1000) == []
    left = {"x": 538, "y": 282, "width": 60, "height": 60}   # the icon on the left (main today)
    misses = gate._relative_misses(Page(), left, ok, 1000)
    assert [m["property"].rsplit(":", 1)[1] for m in misses] == ["center_x"]
    below = {"selector": "#p", "tolerance_px": 2, "above": True}
    assert gate._relative_misses(Page(), {"x": 0, "y": 700, "width": 1, "height": 1}, below, 1000)


# --- asset approval -------------------------------------------------------------------

def _root(tmp_path, claude_md: str) -> Path:
    (tmp_path / "CLAUDE.md").write_text(claude_md, "utf-8")
    return tmp_path


def test_the_photo_left_pending_with_its_exception_is_stale(v2, tmp_path):
    root = _root(tmp_path, pinned_repo.show("CLAUDE.md", MAIN_B10A5A6).decode("utf-8"))
    assert visual_spec.owner_exceptions(root)["CHG-1053"] == {"SBX-SALY-ASSET-LOGIN-BG"}
    assert visual_spec.approval_problems(root, v2) == ["VISUAL_ASSET_APPROVAL_STALE:SBX-SALY-ASSET-LOGIN-BG:CHG-1053"]
    fixed = copy.deepcopy(v2)
    for asset in fixed["assets"]:
        if asset["code"] == "SBX-SALY-ASSET-LOGIN-BG":
            asset.update(approval="APPROVED", approval_ref="CHG-1053")
    assert visual_spec.approval_problems(root, fixed) == []


def test_an_approval_must_cite_an_owner_exception(v2, tmp_path):
    text = ("Excepción conocida (decisión del owner, 12/12/2026, CHG-0939): logos.\n"
            "Excepción conocida (decisión del owner, 17/12/2026, CHG-1062): la fuente Inter.\n")
    root = _root(tmp_path, text)
    assert visual_spec.approval_problems(root, v2) == []           # the photo: pending, no exception
    fixed = copy.deepcopy(v2)
    for asset in fixed["assets"]:
        if asset["code"] == "SBX-SALY-ASSET-LOGIN-BG":
            asset.update(approval="APPROVED", approval_ref="CHG-1053")
    assert visual_spec.approval_problems(root, fixed) == [
        "VISUAL_ASSET_APPROVAL_UNKNOWN:SBX-SALY-ASSET-LOGIN-BG:CHG-1053"]


# --- the lot's material ------------------------------------------------------------------

def test_lot_material_full_form_carries_every_case_verbatim(synthetic):
    """Owner decision (21/12/2026): no compact rewriting for a suite with
    states; every case as the gate runs it, steps and part hooks included."""
    spec = enforced(synthetic)
    suite = visual_tests.generate(spec)
    assert any(k in case for case in suite["cases"] for k in business_context.NEW_CASE_KEYS)
    full = business_context._full_suite(suite)
    assert full == {"path": suite["cases"][0]["path"], "covers": suite["covers"], "cases": suite["cases"]}
    assert {c["id"] for c in full["cases"]} == {c["id"] for c in suite["cases"]}
    assert any("setup" in c for c in full["cases"])
    assert any(c["selector"] == f'[data-sbx-part="{S}ERROR-DIALOG:ICON"]' for c in full["cases"])
    assert not hasattr(business_context, "_compact_suite_v3")         # the V3 form is gone


# --- the UX review ----------------------------------------------------------------------

def test_review_compares_the_new_kinds():
    spec = {"viewports": [{"code": "DESKTOP", "width": 1440, "height": 900}],
            "edge_viewports": [{"code": "EDGE_1024", "width": 1024, "height": 900, "layout": "DESKTOP"}],
            "criteria": []}
    base = {"requirement": "SBX-SALY-LOGIN-VR-DIALOG", "viewport": "DESKTOP", "theme": "LIGHT",
            "state": "GENERAL_ERROR", "check": "GATE", "element": DIALOG}
    spec["criteria"] = [
        {**base, "id": "VC-1", "part": "ICON", "kind": "REL", "property": "center_x", "expected": 0,
         "anchor": {"element": DIALOG}, "tolerance_px": 4},
        {**base, "id": "VC-2", "part": "ICON", "kind": "SHAPE", "property": "round", "expected": True},
        {**base, "id": "VC-3", "part": "SCRIM", "kind": "ALPHA", "property": "background",
         "expected": {"min": 0.39, "max": 0.59}},
        {**base, "id": "VC-4", "kind": "FONT", "property": "font-family", "expected": "Inter"},
        {**base, "id": "VC-5", "viewport": "EDGE_1024", "state": "DEFAULT", "kind": "FIT",
         "property": "inside_viewport", "expected": True},
    ]
    sample = lambda code, rect, state="GENERAL_ERROR", vp="DESKTOP", **extra: {  # noqa: E731
        "code": code, "viewport": vp, "theme": "LIGHT", "state": state, "target": "part" if ":" in code else "element",
        "visible": True, "rect": rect, **extra}
    panel = {"x": 510, "y": 262, "width": 420, "height": 376}
    measured = {"samples": [
        sample(DIALOG, panel, styles={"font-family": "Arial"}),
        sample(DIALOG + ":ICON", {"x": 538, "y": 282, "width": 60, "height": 60},
               styles={"border-top-left-radius": "12px"}),
        sample(DIALOG + ":SCRIM", {"x": 0, "y": 0, "width": 1440, "height": 900}, styles={}, alpha=1.0),
        sample(DIALOG, {"x": 826, "y": 0, "width": 420, "height": 40}, state="DEFAULT", vp="EDGE_1024", styles={}),
    ]}
    codes = {row["id"]: row["code"] for row in ux_review.compare_criteria(spec, measured)}
    assert codes == {"VC-1": "UX_RELATION_DIFFERS", "VC-2": "UX_SHAPE_DIFFERS", "VC-3": "UX_ALPHA_DIFFERS",
                     "VC-4": "UX_FONT_DIFFERS", "VC-5": "UX_OUTSIDE_VIEWPORT"}


# --- CHG-1077 x CHG-1047: a part of an element's anatomy splits with it --------

def test_selector_element_owns_parts_and_nothing_else():
    from pilot.ux import visual_spec as vs
    spec = {"hooks": {"attribute": "data-sbx-el", "part_attribute": "data-sbx-part"}}
    assert vs.selector_element(spec, '[data-sbx-el="SBX-A-EL-X"]') == "SBX-A-EL-X"
    assert vs.selector_element(spec, '[data-sbx-part="SBX-A-EL-X:CLOSE"]') == "SBX-A-EL-X"
    for bad in ('[data-sbx-el="SBX-A-EL-X:CLOSE"]', '[data-sbx-part="SBX-A-EL-X"]',
                '[data-sbx-part="SBX-A-EL-X:close"]', '.x', None, '[data-other="SBX-A-EL-X"]'):
        assert vs.selector_element(spec, bad) is None


def test_split_part_material_and_gate_filter_keep_part_cases():
    from pilot.orchestrator import lot_split
    from pilot.worker_v08 import playwright_gate as gate
    spec = {"hooks": {"attribute": "data-sbx-el", "part_attribute": "data-sbx-part"},
            "composition": [], "components": [{"element": "SBX-A-EL-X"}, {"element": "SBX-A-EL-Y"}]}
    cases = [{"id": "x", "selector": '[data-sbx-el="SBX-A-EL-X"]'},
             {"id": "xc", "selector": '[data-sbx-part="SBX-A-EL-X:CLOSE"]'},
             {"id": "y", "selector": '[data-sbx-el="SBX-A-EL-Y"]'}]
    _, own = lot_split.part_material(spec, cases, ["SBX-A-EL-X"])
    assert [c["id"] for c in own] == ["x", "xc"]
    assert lot_split.component_bytes(spec, {"cases": cases}, ["SBX-A-EL-X"]) > \
        lot_split.component_bytes(spec, {"cases": cases[:1]}, ["SBX-A-EL-X"])
    assert [c["id"] for c in gate.filter_elements(cases, ["SBX-A-EL-X"])] == ["x", "xc"]
    assert [c["id"] for c in gate.filter_elements(cases, ["SBX-A-EL-Y"])] == ["y"]
