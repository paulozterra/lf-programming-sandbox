"""CHG-0889: protected visible tests checked against the request's new screen contract.

Hermetic: synthetic suite, registry and contract in tmp_path (no network, no gh).
- A protected 512 case against a 560 contract blocks with the exact detail.
- A compatible case gives nothing; an underivable one gets its own code and no
  invented value; a screen without visible tests or registry gives nothing.
- resolve rewrites only the contradicting cases (id kept, derived_from added).
- The real registry binds every login case of main and finds the real V2 case
  (tests before CHG-0761 against req-1005's contract): 512 vs 560.
- Parity: T7 only runs it for a new plan with a FRONTEND lot.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pilot.orchestrator import t7_entry, visible_contract as vc
from pilot.orchestrator import visible_contract_notice as notice

ROOT = Path(__file__).resolve().parents[2]
SUITE = "frontend/visible-tests"
FILE = "sol-kx.json"


def _visual(desktop=560, tablet_token="tablet_ratio", stretch=False):
    email = {"code": "EL-EMAIL", "order": 1}
    if stretch:
        email["align"] = "STRETCH"
    return {
        "viewports": [
            {"viewport": "viewport_desktop", "min_width": 1280, "max_width": None},
            {"viewport": "viewport_tablet", "min_width": 768, "max_width": 1279},
            {"viewport": "viewport_mobile", "min_width": 0, "max_width": 767}],
        "layout_tokens": [
            {"token": "form_max", "px": desktop},
            {"token": "tablet_ratio", "ratio": 0.6, "max_token": "form_max"},
            {"token": "pad", "by_viewport": {"viewport_desktop": 40, "viewport_tablet": "space_16",
                                             "viewport_mobile": 24}}],
        "spacing_and_radius": [{"token": "space_16", "px": 16}, {"token": "radius_12", "px": 12}],
        "typography": [{"token": "text_h2", "size_px": 32, "weight": 700}],
        "composition": {"regions": [{
            "region": "MAIN", "elements": [email],
            "controls": {"radius": "radius_12"},
            "width": {"viewport_desktop": "form_max", "viewport_tablet": tablet_token,
                      "viewport_mobile": "FILL_MINUS_PADDING"}}]}}


def _package(visual):
    return {"programming_context_snapshot": {"decision_context": {"material_ledger": {
        "source_detail": {"a3_material_contract": {"contract_sections": {
            "visual": visual,
            "context": {"elements": [{"code": "EL-HEADING", "component_token": "text_h2"}]}}}}}}}}


CASES = [
    {"id": "desktop", "path": "/login", "selector": ".form", "css": {"max-width": "512px"},
     "viewport": {"width": 1440, "height": 900}},
    {"id": "tablet", "path": "/login", "selector": ".form", "css": {"max-width": "512px"},
     "viewport": {"width": 768, "height": 1024}},
    {"id": "field", "path": "/login", "selector": "#email", "box": {"width": 512, "tolerance_px": 2},
     "viewport": {"width": 1440, "height": 900}},
    {"id": "radius", "path": "/login", "selector": "#email", "css": {"border-radius": "12px"}},
    {"id": "heading", "path": "/login", "selector": "h1", "css": {"font-size": "32px",
                                                                "font-weight": "700"}},
    {"id": "text", "path": "/login", "selector": "label", "text": "Correo"},
    {"id": "new-one", "path": "/login?next=/x", "selector": "h1", "count": 1},
    {"id": "other-screen", "path": "/home", "selector": "h1", "count": 1},
]


def _entry(case, prop, source):
    return {"file": FILE, "case": case, "property": prop, "source": source}


ENTRIES = [
    _entry("desktop", "css:max-width", {"kind": "REGION_TOKEN", "region": "MAIN",
                                        "path": ["width"], "derive": "MAX_PX"}),
    _entry("tablet", "css:max-width", {"kind": "REGION_TOKEN", "region": "MAIN",
                                       "path": ["width"], "derive": "MAX_PX"}),
    _entry("field", "box:width", {"kind": "ELEMENT_FILLS_REGION", "element": "EL-EMAIL",
                                  "region": "MAIN", "path": ["width"]}),
    _entry("radius", "css:border-radius", {"kind": "REGION_TOKEN", "region": "MAIN",
                                           "path": ["controls", "radius"], "derive": "PX"}),
    _entry("heading", "css:font-size", {"kind": "ELEMENT_TYPOGRAPHY", "element": "EL-HEADING",
                                        "field": "size_px"}),
    _entry("heading", "css:font-weight", {"kind": "ELEMENT_TYPOGRAPHY", "element": "EL-HEADING",
                                          "field": "weight"}),
    {"file": FILE, "case": "text", "unbound": "texto: fuera del alcance"},
]


def _repo(tmp_path, cases=CASES, entries=ENTRIES, screen="SBX-X"):
    folder = tmp_path / SUITE
    folder.mkdir(parents=True, exist_ok=True)
    (folder / FILE).write_text(json.dumps({"covers": ["REQ-X"], "cases": cases}, indent=2,
                                          ensure_ascii=False) + "\n", "utf-8")
    registry = tmp_path / vc.BINDINGS
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps({"schema_version": vc.BINDINGS_VERSION, "screens": {
        screen: {"routes": ["/login"], "entries": entries}}}), "utf-8")
    return tmp_path


def test_protected_512_against_a_560_contract_blocks_with_the_exact_detail(tmp_path):
    report = vc.check(_repo(tmp_path), "SBX-X", _package(_visual()), SUITE)
    assert vc.blocking_code(report) == "VISIBLE_TEST_CONTRADICTS_CONTRACT"
    assert [d["code"] for d in report["contradictions"]] == [
        "VISIBLE_TEST_CONTRADICTS_CONTRACT:desktop:css:max-width:512px:560px",
        "VISIBLE_TEST_CONTRADICTS_CONTRACT:tablet:css:max-width:512px:560px"]
    assert report["contradictions"][0]["derived_from"] == \
        "pantalla.json MAIN.width.viewport_desktop = form_max = 560 px"
    assert "tope max_token form_max = 560 px" in report["contradictions"][1]["derived_from"]
    # The field width is a relation the contract does not declare: never invented.
    assert [(d["case"], d["code"]) for d in report["underivable"]] == [
        ("field", "VISIBLE_TEST_CONTRACT_UNDERIVABLE:field")]
    assert sorted(report["compatible"]) == ["heading:css:font-size", "heading:css:font-weight",
                                            "radius:css:border-radius"]
    # Unbound (declared and unregistered on the screen's routes) only warn.
    assert [(d["case"], d["reason"][:12]) for d in report["unbound"]] == [
        ("text", "texto: fuera"), ("new-one", "NO_REGISTRAD")]


def test_compatible_contract_gives_nothing_blocking(tmp_path):
    report = vc.check(_repo(tmp_path), "SBX-X", _package(_visual(desktop=512, stretch=True)), SUITE)
    assert report["contradictions"] == [] and report["underivable"] == []
    assert vc.blocking_code(report) is None
    assert "field:box:width" in report["compatible"]   # declared STRETCH: derivable


def test_box_tolerance_is_the_case_tolerance(tmp_path):
    report = vc.check(_repo(tmp_path), "SBX-X", _package(_visual(desktop=513, stretch=True)), SUITE)
    assert "field:box:width" in report["compatible"]
    report = vc.check(_repo(tmp_path), "SBX-X", _package(_visual(desktop=515, stretch=True)), SUITE)
    assert "VISIBLE_TEST_CONTRADICTS_CONTRACT:field:box:width:512px:515px" in [
        d["code"] for d in report["contradictions"]]


@pytest.mark.parametrize("visual,case,why", [
    (_visual(tablet_token="tablet_ratio"), {"id": "tablet", "path": "/login", "css": {
        "width": "300px"}, "viewport": {"width": 900}}, "proporción"),
    (_visual(), {"id": "tablet", "path": "/login", "css": {"max-width": "100%"},
                 "viewport": {"width": 900}}, "no es un valor numérico"),
    (_visual(), {"id": "tablet", "path": "/login", "css": {"max-width": "512px"}},
     "depende del viewport"),
    (_visual(), {"id": "tablet", "path": "/login", "css": {"max-width": "512px"},
                 "viewport": {"width": 390}}, "FILL_MINUS_PADDING no es un token"),
])
def test_underivable_value_gets_its_own_code_and_no_invented_value(tmp_path, visual, case, why):
    prop = "css:" + next(iter(case["css"]))
    derive = "PX" if prop == "css:width" else "MAX_PX"
    entries = [_entry("tablet", prop, {"kind": "REGION_TOKEN", "region": "MAIN",
                                       "path": ["width"], "derive": derive})]
    report = vc.check(_repo(tmp_path, [case], entries), "SBX-X", _package(visual), SUITE)
    assert vc.blocking_code(report) == "VISIBLE_TEST_CONTRACT_UNDERIVABLE"
    assert report["contradictions"] == [] and report["compatible"] == []
    assert report["underivable"][0]["code"] == "VISIBLE_TEST_CONTRACT_UNDERIVABLE:tablet"
    assert why in report["underivable"][0]["reason"] or (
        why == "FILL_MINUS_PADDING no es un token"
        and "FILL_MINUS_PADDING" in report["underivable"][0]["reason"])


def test_screen_without_visible_tests_or_registry_gives_nothing(tmp_path):
    assert vc.check(tmp_path, "SBX-X", _package(_visual()), SUITE) is None   # no registry
    _repo(tmp_path)
    assert vc.check(tmp_path, "SBX-OTHER", _package(_visual()), SUITE) is None


@pytest.mark.parametrize("mutate", [
    lambda e: e.append(dict(e[0])),                                   # duplicated
    lambda e: e[0].update(extra=1),                                   # extra key
    lambda e: e[0].pop("source"),                                     # neither source nor unbound
    lambda e: e[0]["source"].update(derive="GUESS"),
    lambda e: e[0]["source"].update(kind="NEAREST_TOKEN"),
    lambda e: e[0].update(case="gone"),                               # stale case
    lambda e: e.append({"file": FILE, "case": "x", "unbound": "ver https://x.invalid"}),
    lambda e: e.append({"file": FILE, "case": "radius", "unbound": "todo el caso"}),  # mixes
])
def test_malformed_registry_stops(tmp_path, mutate):
    entries = json.loads(json.dumps(ENTRIES))
    mutate(entries)
    with pytest.raises(vc.VisibleContractBlocked, match="^VISIBLE_CONTRACT_BINDINGS_INVALIDO"):
        vc.check(_repo(tmp_path, entries=entries), "SBX-X", _package(_visual()), SUITE)


def test_resolve_updates_only_the_contradicting_cases(tmp_path):
    root = _repo(tmp_path)
    before = json.loads((root / SUITE / FILE).read_text("utf-8"))
    report = vc.check(root, "SBX-X", _package(_visual()), SUITE)
    assert vc.resolve(root, report) == [FILE + ":desktop:css:max-width",
                                        FILE + ":tablet:css:max-width"]
    after = json.loads((root / SUITE / FILE).read_text("utf-8"))
    assert [c["id"] for c in after["cases"]] == [c["id"] for c in before["cases"]]
    changed = {c["id"]: c for c in after["cases"]}
    assert changed["desktop"]["css"]["max-width"] == "560px"
    assert changed["desktop"]["derived_from"].startswith(
        "pantalla.json MAIN.width.viewport_desktop = form_max = 560 px; antes 512px")
    for old, new in zip(before["cases"], after["cases"]):
        if old["id"] not in ("desktop", "tablet"):
            assert old == new                                          # untouched
    # Re-checking: no contradiction is left; the underivable one is still there.
    again = vc.check(root, "SBX-X", _package(_visual()), SUITE)
    assert again["contradictions"] == [] and len(again["underivable"]) == 1


# ------------------------------------------------------------------ T7 hook (parity)

class _Stop(Exception):
    pass


def test_t7_runs_the_detector_only_for_a_new_plan_with_a_frontend_lot(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(vc, "check", lambda *a: calls.append(a) or None)
    t7_entry._visible_contract(tmp_path, "req-9", "SBX-X", {}, {"lots": [{"area": "BACKEND"}]}, "a" * 40)
    assert calls == []
    t7_entry._visible_contract(tmp_path, "req-9", "SBX-X", {}, {"lots": [{"area": "FRONTEND"}]}, "a" * 40)
    assert len(calls) == 1


def test_t7_blocks_with_the_typed_code_and_writes_the_report(tmp_path, monkeypatch, capsys):
    root = _repo(tmp_path)
    monkeypatch.setattr(t7_entry.generate_chain, "_visible_suite_root", lambda: SUITE)
    monkeypatch.setenv(vc.REPORT_DIR_ENV, str(tmp_path / "reports"))
    with pytest.raises(t7_entry.EntryBlocked, match="^VISIBLE_TEST_CONTRADICTS_CONTRACT$"):
        t7_entry._visible_contract(root, "req-9", "SBX-X", _package(_visual()),
                                   {"lots": [{"area": "FRONTEND"}]}, "a" * 40)
    err = capsys.readouterr().err.splitlines()
    assert err[-1].startswith("T7_VISIBLE_CONTRACT:VISIBLE_TEST_CONTRACT_UNDERIVABLE:field")
    assert "T7_VISIBLE_CONTRACT:VISIBLE_TEST_CONTRADICTS_CONTRACT:desktop:css:max-width:512px:560px" in err
    saved = json.loads((tmp_path / "reports/req-9.json").read_text("utf-8"))
    assert saved["request"] == "req-9" and len(saved["contradictions"]) == 2


def test_t7_without_findings_writes_nothing_and_does_not_block(tmp_path, monkeypatch, capsys):
    cases = [c for c in CASES if c["id"] in ("radius", "heading")]
    entries = [e for e in ENTRIES if e["case"] in ("radius", "heading")]
    root = _repo(tmp_path, cases, entries)
    monkeypatch.setattr(t7_entry.generate_chain, "_visible_suite_root", lambda: SUITE)
    monkeypatch.setenv(vc.REPORT_DIR_ENV, str(tmp_path / "reports"))
    t7_entry._visible_contract(root, "req-9", "SBX-X", _package(_visual()),
                               {"lots": [{"area": "FRONTEND"}]}, "a" * 40)
    assert capsys.readouterr().err == "" and not (tmp_path / "reports").exists()


def test_t7_entry_calls_the_detector_only_when_no_plan_was_stored():
    text = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    assert "planned_before = (folder / \"lots.json\").exists()" in text
    assert "if not planned_before:\n" in text


# ------------------------------------------------------------------ issue notice

def test_notice_posts_once_with_the_full_list(tmp_path):
    root = _repo(tmp_path)
    report = vc.check(root, "SBX-X", _package(_visual()), SUITE)
    meta = tmp_path / "pilot/runs/req-9/request_meta.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"issue": 9}), "utf-8")
    out = tmp_path / "reports"
    out.mkdir()
    (out / "req-9.json").write_text(json.dumps({**report, "request": "req-9",
                                                 "base_sha": "a" * 40}), "utf-8")
    posted = []

    def gh(args, payload=None):
        if payload is not None:
            posted.append(payload["body"])
            return {}
        if args[-1].startswith("repos/o/r/issues/9/comments") or "--paginate" in args:
            return [[{"user": {"login": "github-actions[bot]"}, "body": b} for b in posted]]
        return {"state": "open", "labels": [{"name": "lf-request"}]}

    assert notice.notify(tmp_path, out / "req-9.json", "o/r", gh) == "VISIBLE_CONTRACT_NOTICE_POSTED"
    assert notice.notify(tmp_path, out / "req-9.json", "o/r", gh) == \
        "VISIBLE_CONTRACT_NOTICE_ALREADY_POSTED"
    body = posted[0]
    assert "VISIBLE_TEST_CONTRADICTS_CONTRACT:desktop:css:max-width:512px:560px" in body
    assert "VISIBLE_TEST_CONTRACT_UNDERIVABLE:field" in body and "NO_REGISTRADO" in body
    meta.write_text(json.dumps({"issue": 8}), "utf-8")
    assert notice.notify(tmp_path, out / "req-9.json", "o/r", gh) == \
        "VISIBLE_CONTRACT_NOTICE_ISSUE_INVALID"


# ------------------------------------------------------------------ real registry and the real V2 case

def _git_show(rev, path):
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:{path}"],
                          capture_output=True, text=True, encoding="utf-8")


def test_real_registry_lists_every_login_case_of_main():
    screens = vc.load_bindings(ROOT)
    block = screens["SBX-B2B-LOGIN"]
    cases = vc._suite_cases(ROOT, SUITE)
    listed = {(e["file"], e["case"]) for e in block["entries"]}
    login = {(f, c) for f, rows in cases.items() for c, case in rows.items()
             if vc._route(case) in block["routes"] or (f, c) in listed}
    assert listed == login                                             # nothing NO_REGISTRADO


def test_real_v2_case_is_found_before_the_manual_fix(tmp_path):
    """Tests before CHG-0761 (2b5db25c) against req-1005's 560 px contract."""
    rev = "2b5db25c"
    suite = _git_show(rev, "frontend/visible-tests/sol-k91c33077cc68.json")
    package = _git_show(rev, "pilot/runs/req-1005/analysis.json")
    if suite.returncode or package.returncode:
        pytest.skip("history before CHG-0761 not in this checkout")
    (tmp_path / SUITE).mkdir(parents=True)
    (tmp_path / SUITE / "sol-k91c33077cc68.json").write_text(suite.stdout, "utf-8")
    (tmp_path / "pilot/registry").mkdir(parents=True)
    (tmp_path / vc.BINDINGS).write_bytes((ROOT / vc.BINDINGS).read_bytes())
    report = vc.check(tmp_path, "SBX-B2B-LOGIN", json.loads(package.stdout), SUITE)
    assert [d["code"] for d in report["contradictions"]] == [
        "VISIBLE_TEST_CONTRADICTS_CONTRACT:req652-characterization-desktop:css:max-width:512px:560px",
        "VISIBLE_TEST_CONTRADICTS_CONTRACT:req652-characterization-tablet:css:max-width:512px:560px"]
    assert [d["code"] for d in report["underivable"]] == [
        "VISIBLE_TEST_CONTRACT_UNDERIVABLE:req652-characterization-desktop-field-width"]


def test_real_main_login_has_no_contradiction():
    package = json.loads((ROOT / "pilot/runs/req-1005/analysis.json").read_text("utf-8"))
    report = vc.check(ROOT, "SBX-B2B-LOGIN", package, SUITE)
    assert report["contradictions"] == []
    assert [d["case"] for d in report["underivable"]] == ["req652-characterization-desktop-field-width"]


def test_login_fixture_declares_fields_stretch_and_field_width_is_compared():
    """CHG-0891 (owner, 08/12/2026): the login fixture declares that email and
    password fill the form width (align STRETCH, like the submit button). With
    the fixture's visual section the field-width case is compared, not
    underivable: 560 px against 560 px, compatible."""
    fixture = json.loads((ROOT / "analysis/fixtures/sbx_b2b_login/screen_contract.json")
                         .read_text("utf-8"))["contract"]["visual"]
    main = [r for r in fixture["composition"]["regions"] if r.get("region") == "MAIN"]
    align = {e["code"]: e.get("align") for e in main[0]["elements"]}
    assert {k: align[k] for k in ("SBX-B2B-EL-EMAIL", "SBX-B2B-EL-PASSWORD",
                                  "SBX-B2B-EL-SUBMIT")} == dict.fromkeys(
        ("SBX-B2B-EL-EMAIL", "SBX-B2B-EL-PASSWORD", "SBX-B2B-EL-SUBMIT"), "STRETCH")
    package = json.loads((ROOT / "pilot/runs/req-1005/analysis.json").read_text("utf-8"))
    node = package
    for key in vc.CONTRACT_PATH:
        node = node[key]
    node["visual"] = fixture
    report = vc.check(ROOT, "SBX-B2B-LOGIN", package, SUITE)
    assert report["contradictions"] == [] and report["underivable"] == []
    assert "req652-characterization-desktop-field-width:box:width" in report["compatible"]
    source = next(e["source"] for e in vc.load_bindings(ROOT)["SBX-B2B-LOGIN"]["entries"]
                  if e["case"] == "req652-characterization-desktop-field-width")
    assert vc.contract_value(fixture, source, 1440) == (
        560, "pantalla.json MAIN.width.viewport_desktop = sbx_auth_form_max_width = 560 px"
             " (SBX-B2B-EL-EMAIL STRETCH)")
