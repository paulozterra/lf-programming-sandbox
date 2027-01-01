"""CHG-1079: the visible gate measures screens that need a session.

A screen that reads its session from the browser's storage on load and goes
to its login without one (the ficha says so: a rule config with
"on_missing_token") cannot be measured by loading it bare. The visual spec
declares, once, a precondition taken from the ficha (fictitious storage
entries, the local API answers the screen asks for, and the guard: where the
screen goes without a session); the suite carries it; the gate applies it
before each case's page load, a state's own mock answers over it, and it is
cleared so nothing passes to the next case. A suite without it runs exactly
as before.

Unit tests always run. The browser tests (synthetic pages, main's real Next
pages, and the equivalence with the gate before CHG-1079 on suites without a
precondition) run only in a route-rehearsal side job (GITHUB_JOB base/ref,
suites-diff) or with LF_GATE_EQUIVALENCE=1.
"""
from __future__ import annotations

import copy
import http.server
import importlib.util
import io
import json
import os
import socketserver
import sys
import threading
import time
from contextlib import contextmanager, redirect_stderr
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot import pinned_repo  # noqa: E402
from pilot.ux import visual_spec, visual_tests  # noqa: E402
from pilot.worker_v08 import playwright_gate as gate  # noqa: E402

# main just before CHG-1079 (Merge PR #1572): the gate without preconditions.
PRE = "d6d8e90179100dff10994002094222e55567725a"
GATE = "pilot/worker_v08/playwright_gate.py"
HOME = ROOT / "pilot/ux/fixtures/session_precondition/home_precondition.json"
ENABLED = (os.environ.get("LF_GATE_EQUIVALENCE") == "1"
           or (os.environ.get("GITHUB_ACTIONS") == "true"
               and os.environ.get("GITHUB_JOB") in ("base", "ref")))
browser_only = pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) "
                                                     "o con LF_GATE_EQUIVALENCE=1")
TIMEOUT_MS = 8000


def home_precondition() -> dict:
    return json.loads(HOME.read_text("utf-8"))["precondition"]


# --- format: spec, suite, gate ------------------------------------------------------

def test_gate_accepts_only_a_well_formed_precondition():
    pre = visual_spec.suite_precondition({"precondition": home_precondition()})
    assert gate.check_precondition(copy.deepcopy(pre)) == pre
    bad = [
        {}, {"storage": []}, {"storage": [], "responses": []}, {"other": 1},
        {"storage": [{"area": "COOKIE", "key": "k", "value": "v"}]},
        {"storage": [{"area": "SESSION", "key": "k", "value": "v w"}]},
        {"storage": [{"area": "SESSION", "key": "k", "value": "v"}] * 2},
        {"responses": [{"method": "GET", "path": "/api/x?y=1", "status": 200}]},
        {"responses": [{"method": "GET", "path": "http://example.com/x", "status": 200}]},
        {"responses": [{"method": "GET", "path": gate.SEED_PATH, "status": 200}]},
        {"responses": [{"method": "GET", "path": "/api/x", "status": 200, "json": []}]},
        {"responses": [{"method": "GET", "path": "/api/x", "status": 200}], "guard": {"redirects_to": "/a?b"}},
        {"responses": [{"method": "GET", "path": "/api/x", "status": 200}], "guard": {}},
    ]
    for item in bad:
        with pytest.raises(gate.BrowserBlocked, match="BROWSER_PRECONDITION_INVALID"):
            gate.check_precondition(item)


def test_suite_file_carries_its_precondition_to_each_case(tmp_path):
    pre = visual_spec.suite_precondition({"precondition": home_precondition()})
    case = {"id": "c1", "path": "/saly-inicio", "selector": "main", "count": 1}
    for name, data in {"s": {"covers": [], "precondition": pre, "cases": [case, {**case, "id": "c2"}]},
                       "t": {"covers": [], "cases": [{**case, "id": "c3"}]},
                       "u": {"covers": [], "precondition": {}, "cases": [{**case, "id": "c4"}]}}.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "suite.json").write_text(json.dumps(data), "utf-8")
    cases = gate.load_suite(tmp_path, "s")
    assert [c[gate.CASE_PRECONDITION] for c in cases] == [pre, pre]
    assert cases[0][gate.CASE_PRECONDITION] is cases[1][gate.CASE_PRECONDITION]   # one per file
    assert gate.CASE_PRECONDITION not in gate.load_suite(tmp_path, "t")[0]
    with pytest.raises(gate.BrowserBlocked):
        gate.load_suite(tmp_path, "u")


def test_spec_validates_the_precondition_block():
    pre = home_precondition()
    err = []
    visual_spec._validate_precondition(pre, err.append)
    assert err == []
    for mutate, code in [
        (lambda p: p.pop("rules"), "SPEC_PRECONDITION"),
        (lambda p: p["storage"][0].update(value="token-real"), "SPEC_PRECONDITION_STORAGE"),
        (lambda p: p["responses"][0].update(path="/api/x?y=1"), "SPEC_PRECONDITION_RESPONSE"),
        (lambda p: p.update(guard={"redirects_to": "saly-login"}), "SPEC_PRECONDITION_GUARD"),
    ]:
        item = copy.deepcopy(pre)
        mutate(item)
        err = []
        visual_spec._validate_precondition(item, err.append)
        assert code in err, (code, err)


def test_only_the_home_ficha_requires_a_session_today():
    found = {f.name: visual_spec.requires_session(f)
             for f in sorted((ROOT / "analysis/fixtures").iterdir()) if f.is_dir()}
    assert {k: v for k, v in found.items() if v} == {
        "sbx_saly_home": {"SBX-SALY-HOME-R-INT-SESSION-REQUIRED": {"/saly-login"}}}


def test_home_precondition_comes_from_the_ficha_only():
    pre = home_precondition()
    assert visual_spec.precondition_problems(ROOT, {"fixture": "sbx_saly_home", "precondition": pre}) == []
    assert visual_spec.precondition_problems(ROOT, {"fixture": "sbx_saly_home"}) == [
        "VISUAL_SPEC_PRECONDITION_MISSING:SBX-SALY-HOME-R-INT-SESSION-REQUIRED"]
    # a screen without a session rule needs none
    assert visual_spec.precondition_problems(ROOT, {"fixture": "sbx_saly_login"}) == []
    cases = {
        "VISUAL_SPEC_PRECONDITION_VALUE_UNDECLARED:GET /api/saly/context":
            lambda p: p["responses"][1]["json"].update(user_display_name="Persona inventada"),
        "VISUAL_SPEC_PRECONDITION_FIELD_UNDECLARED:GET /api/saly/home:campo_inventado":
            lambda p: p["responses"][2]["json"].update(campo_inventado=1),
        "VISUAL_SPEC_PRECONDITION_OPERATION_UNDECLARED:GET /api/saly/otra":
            lambda p: p["responses"].append({"method": "GET", "path": "/api/saly/otra", "status": 200}),
        "VISUAL_SPEC_PRECONDITION_STORAGE_UNDECLARED:otra-clave":
            lambda p: p["storage"][0].update(key="otra-clave"),
        "VISUAL_SPEC_PRECONDITION_GUARD_MISSING:/saly-login": lambda p: p.pop("guard"),
        "VISUAL_SPEC_PRECONDITION_RULE_MISSING:SBX-SALY-HOME-R-INT-SESSION-REQUIRED":
            lambda p: p["rules"].remove("SBX-SALY-HOME-R-INT-SESSION-REQUIRED"),
        "VISUAL_SPEC_PRECONDITION_RULE_UNKNOWN:SBX-SALY-HOME-R-INVENTADA":
            lambda p: p["rules"].append("SBX-SALY-HOME-R-INVENTADA"),
    }
    for code, mutate in cases.items():
        item = copy.deepcopy(pre)
        mutate(item)
        found = visual_spec.precondition_problems(ROOT, {"fixture": "sbx_saly_home", "precondition": item})
        assert code in found, (code, found)


def test_generated_suite_carries_the_precondition_and_is_unchanged_without_it():
    spec = visual_spec.load(ROOT / "analysis/fixtures/sbx_saly_login/visual_spec.json")
    suite_file = ROOT / "analysis/fixtures/sbx_saly_login/visual_tests.json"
    # rule 8: without a precondition the suite is byte for byte the ficha's
    assert visual_tests.suite_text(visual_tests.generate(spec)) == suite_file.read_text("utf-8")
    with_pre = {**spec, "precondition": {"rules": ["SBX-SALY-LOGIN-R-INT-SESSION-ISSUE"],
                                         "responses": [{"method": "GET", "path": "/api/saly/auth/session",
                                                        "status": 401}]}}
    assert not visual_spec.validate(with_pre)
    suite = visual_tests.generate(with_pre)
    assert list(suite) == ["covers", "precondition", "cases"]
    assert suite["precondition"] == {"responses": with_pre["precondition"]["responses"]}
    assert suite["cases"] == visual_tests.generate(spec)["cases"]


def test_lot_material_and_characterization_carry_the_precondition(tmp_path):
    from pilot.worker_v08 import business_context, characterization_covers
    pre = visual_spec.suite_precondition({"precondition": home_precondition()})
    case = {"id": "c1", "path": "/saly-inicio", "selector": "main h1", "text": "Vista de referencia"}
    full = business_context._full_suite({"covers": ["REQ-X"], "precondition": pre, "cases": [case]})
    assert full["precondition"] == pre
    assert "precondition" not in business_context._full_suite({"covers": ["REQ-X"], "cases": [case]})
    folder = tmp_path / "frontend/visible-tests"
    folder.mkdir(parents=True)
    (folder / "c.json").write_text(json.dumps({"covers": ["REQ-SBX-A"], "precondition": pre,
                                               "cases": [case]}), "utf-8")
    assert characterization_covers.check(tmp_path, "frontend/visible-tests/c.json", ["REQ-SBX-A"]) == 1
    (folder / "d.json").write_text(json.dumps({"covers": ["REQ-SBX-A"], "precondition": {"x": 1},
                                               "cases": [case]}), "utf-8")
    with pytest.raises(characterization_covers.CoverageBlocked, match="BROWSER_PRECONDITION_INVALID"):
        characterization_covers.check(tmp_path, "frontend/visible-tests/d.json", ["REQ-SBX-A"])


def test_report_says_the_redirect_once_and_first():
    failures = [{"id": f"c{i}", "path": "/saly-inicio", "viewport": "1440x900 light", "selector": "main",
                 "property": gate.REDIRECT, "expected": "/saly-inicio",
                 "observed": "/saly-login" + (" (no medido)" if i else "")} for i in range(3)]
    out = io.StringIO()
    with redirect_stderr(out):
        gate.report(failures, 0, 3)
    lines = out.getvalue().splitlines()
    assert lines[0] == "BROWSER_PAGE_REDIRECTED: /saly-inicio fue a /saly-login (3 casos)"
    assert lines[1].startswith("BROWSER_SUITE_FAILED: 3 de 3")


def test_no_precondition_means_no_new_failure_code():
    """A suite without a precondition never reports a redirect (rule 8: its
    output is what it was); the code exists only for preconditioned cases."""
    class Page:
        url = "http://127.0.0.1:3000/otra"
    case = {"id": "c", "path": "/saly-inicio", "selector": "main", "count": 1}
    assert gate._gone(Page(), case) == []
    assert gate._gone(Page(), {**case, gate.CASE_PRECONDITION: {"responses": []}})[0]["property"] == gate.REDIRECT


# --- browser: synthetic pages -------------------------------------------------------
# A page that needs a session (reads it from sessionStorage, asks the local API
# who the user is, goes to /acceso without one), the same page without the rule
# (it shows itself anyway), and /acceso (says whether a token is stored).
SESSION_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>p</title></head>
<body style="margin:0"><main data-sbx-el="SBX-DEMO-EL-PANEL" hidden
style="width:420px;height:200px;border-radius:24px;background:rgb(255, 255, 255)">
<h1 data-sbx-el="SBX-DEMO-EL-TITLE" style="font-size:44px;margin:0"></h1>
<button data-sbx-el="SBX-DEMO-EL-RELOAD">r</button></main>
<script>
const panel = document.querySelector('main'), title = document.querySelector('h1');
function load() {
  const token = sessionStorage.getItem('sbx-demo-token');
  fetch('/api/demo/session', {headers: {Authorization: 'Bearer ' + token}})
    .then(r => r.ok ? r.json() : Promise.reject(r.status))
    .then(d => { title.textContent = d.name; panel.hidden = false; })
    .catch(() => {});
}
RULE
document.querySelector('button').addEventListener('click', load);
</script></body></html>"""
WITH_RULE = SESSION_PAGE.replace("RULE", "if (!sessionStorage.getItem('sbx-demo-token')) "
                                         "location.replace('/acceso?next=/pantalla'); else load();")
WITHOUT_RULE = SESSION_PAGE.replace("RULE", "load();")
ACCESS = """<!doctype html><html><head><meta charset="utf-8"><title>a</title></head><body>
<p data-sbx-el="SBX-DEMO-EL-STATE"></p><script>
document.querySelector('p').textContent = sessionStorage.getItem('sbx-demo-token') ? 'con-token' : 'sin-token';
</script></body></html>"""

PRECONDITION = {"storage": [{"area": "SESSION", "key": "sbx-demo-token", "value": "SBX-TEST-DEMO"}],
                "responses": [{"method": "GET", "path": "/api/demo/session", "status": 200,
                               "json": {"name": "Operador demo"}}],
                "guard": {"redirects_to": "/acceso"}}


@contextmanager
def site(pages: dict):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = pages.get(self.path.split("?")[0])
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((body or "no").encode("utf-8"))

        def log_message(self, *args):
            pass
    socketserver.TCPServer.allow_reuse_address = True
    server = socketserver.TCPServer(("127.0.0.1", gate.FRONTEND_PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()


def suite_cases(pre: dict | None, path="/pantalla") -> list[dict]:
    cases = [
        {"id": "panel", "path": path, "selector": '[data-sbx-el="SBX-DEMO-EL-PANEL"]',
         "viewport": {"width": 1024, "height": 768},
         "css": {"border-top-left-radius": "24px"}, "box": {"width": 420, "height": 200, "tolerance_px": 1}},
        {"id": "title", "path": path, "selector": '[data-sbx-el="SBX-DEMO-EL-TITLE"]',
         "viewport": {"width": 1024, "height": 768}, "text": "Operador demo", "css": {"font-size": "44px"}},
        {"id": "title-mobile", "path": path, "selector": '[data-sbx-el="SBX-DEMO-EL-TITLE"]',
         "viewport": {"width": 390, "height": 844}, "css": {"font-size": "44px"}},
        # a state's own mock answers over the precondition
        {"id": "state", "path": path, "selector": '[data-sbx-el="SBX-DEMO-EL-TITLE"]',
         "viewport": {"width": 1024, "height": 768}, "text": "Otro nombre",
         "setup": [{"mock": {"method": "GET", "path": "/api/demo/session", "status": 200,
                             "json": {"name": "Otro nombre"}}},
                   {"click": '[data-sbx-el="SBX-DEMO-EL-RELOAD"]'},
                   # the title is already visible with the previous text: the
                   # click's fetch must land before it is read (RUTINA_UX 2.4)
                   {"pause": 300}]},
    ]
    data = {"covers": [], "cases": cases}
    if pre is not None:
        data["precondition"] = pre
    return data


def load(tmp_path, data, name="suite") -> list[dict]:
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    (folder / "suite.json").write_text(json.dumps(data), "utf-8")
    return gate.load_suite(tmp_path, name)


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    from pilot.ux import test_chg1075_visual_suite_time as timing
    timing.browsers_path()
    with sync_playwright() as p:
        b = timing._browser(p)
        try:
            yield b
        finally:
            b.close()


def run(module, browser, cases, mutate=True, after=None) -> dict:
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.continue_() if module.local_url(route.request.url)
                  else route.abort("blockedbyclient"))
    page = context.new_page()
    loads = []
    page.on("domcontentloaded", lambda _: loads.append(1))
    started = time.monotonic()
    try:
        failures, pending = module.run_suite(page, cases, TIMEOUT_MS, mutate)
        extra = after(page) if after else None
    finally:
        seconds = time.monotonic() - started
        context.close()
    return {"failures": [(f["id"], f["property"], f["expected"], f["observed"], f["code"]) for f in failures],
            "pending": pending, "navigations": len(loads), "seconds": round(seconds, 1), "after": extra}


@browser_only
def test_session_page_passes_with_its_precondition(browser, tmp_path):
    with site({"/pantalla": WITH_RULE, "/acceso": ACCESS}):
        result = run(gate, browser, load(tmp_path, suite_cases(PRECONDITION)),
                     after=lambda page: page.evaluate("sessionStorage.length + localStorage.length"))
    print("CHG1079_SESSION_PAGE", json.dumps(result, ensure_ascii=False))
    assert result["failures"] == [] and result["pending"] == 0
    assert result["after"] == 0          # nothing left in the storage after the suite


@browser_only
def test_session_page_without_its_session_fails_with_the_redirect_code(browser, tmp_path):
    bare = {k: v for k, v in PRECONDITION.items() if k != "storage"}
    with site({"/pantalla": WITH_RULE, "/acceso": ACCESS}):
        result = run(gate, browser, load(tmp_path, suite_cases(bare)))
    print("CHG1079_NO_SESSION", json.dumps(result, ensure_ascii=False))
    codes = {f[4].split(":")[0] for f in result["failures"]}
    assert codes == {"BROWSER_PAGE_REDIRECTED"}
    assert {f[0] for f in result["failures"]} == {"panel", "title", "title-mobile", "state"}
    assert all(f[3].startswith("/acceso") for f in result["failures"])
    assert result["seconds"] < 4 * TIMEOUT_MS / 1000      # no element wait per case


@browser_only
def test_page_that_drops_the_session_rule_fails_the_guard(browser, tmp_path):
    with site({"/pantalla": WITHOUT_RULE, "/acceso": ACCESS}):
        result = run(gate, browser, load(tmp_path, suite_cases(PRECONDITION)))
    print("CHG1079_NO_RULE", json.dumps(result, ensure_ascii=False))
    assert [(f[0], f[4]) for f in result["failures"]] == [("precondition-guard",
                                                           "BROWSER_PRECONDITION_GUARD_FAILED")]


@browser_only
def test_nothing_passes_to_a_case_without_precondition(browser, tmp_path):
    with site({"/pantalla": WITH_RULE, "/acceso": ACCESS}):
        cases = load(tmp_path, suite_cases(PRECONDITION))
        plain = load(tmp_path, {"covers": [], "cases": [
            {"id": "plain", "path": "/acceso", "selector": '[data-sbx-el="SBX-DEMO-EL-STATE"]',
             "text": "sin-token"}]}, name="plain")
        result = run(gate, browser, cases[:1] + plain + cases[1:2] + [{**plain[0], "id": "plain-2"}])
    assert result["failures"] == []


@browser_only
def test_mutation_check_runs_on_the_preconditioned_page(browser, tmp_path):
    weak = suite_cases(PRECONDITION)
    weak["cases"] = [{**weak["cases"][0], "id": "weak", "css": {"direction": "ltr"}}]
    del weak["cases"][0]["box"]
    with site({"/pantalla": WITH_RULE, "/acceso": ACCESS}):
        result = run(gate, browser, load(tmp_path, weak))
    # measured (the page showed itself) and rejected by the mutation check
    assert [(f[0], f[4]) for f in result["failures"]] == [("weak", "BROWSER_CASE_NOT_MUTABLE:weak")]


# --- browser: rule 8, suites without a precondition -----------------------------------
@pytest.fixture(scope="module")
def old_gate(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pre1079") / "a" / "b"
    folder.mkdir(parents=True)
    (folder / "playwright_gate.py").write_bytes(pinned_repo.show(GATE, PRE))
    spec = importlib.util.spec_from_file_location("playwright_gate_pre_chg1079", folder / "playwright_gate.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    assert not hasattr(old, "check_precondition")
    return old


def compare(name, old_gate, browser, cases, exact_navigations=True) -> dict:
    """Same failures case by case. On static pages also the same navigations
    (the same calls); on the Next dev server the count moves with its own
    reloads while it compiles a page for the first time, so it is printed."""
    old = run(old_gate, browser, copy.deepcopy(cases))
    new = run(gate, browser, copy.deepcopy(cases))
    print(f"CHG1079_RULE8 {name}: {len(cases)} casos; antes {old['navigations']} navegaciones "
          f"{old['seconds']} s; ahora {new['navigations']} navegaciones {new['seconds']} s; "
          f"fallas {len(new['failures'])}")
    assert old["pending"] == new["pending"] == 0
    assert new["failures"] == old["failures"]
    if exact_navigations:
        assert new["navigations"] == old["navigations"]
    return {"old": old, "new": new}


@browser_only
def test_synthetic_login_suites_same_as_before(old_gate, browser):
    from pilot.ux import test_chg1076_gate_equivalence as eq
    from pilot.ux.synthetic_rehearsal import FIX, serve
    spec, cases = eq.synthetic_suite()
    cases = [gate.check_case(copy.deepcopy(c)) for c in cases]
    with serve(FIX / "impl_good", gate.FRONTEND_PORT, spec["route"]):
        compare("sintetica_fiel", old_gate, browser, cases)
    with serve(FIX / "impl_old", gate.FRONTEND_PORT, spec["route"]):
        result = compare("sintetica_ficha_de_hoy", old_gate, browser, cases)
    assert result["new"]["failures"]


# --- EKB lesson (registered by the coordinator, not here) -------------------------------
def test_ekb_lesson_is_what_the_governed_writer_accepts_and_reaches_no_builder_lot():
    sys.path.insert(0, str(ROOT / "pilot/ekb"))
    import route_ekb as r
    before = pinned_repo.read_json("pilot/ekb/route_error_catalog.json", PRE)["entries"]
    catalog, cfg = r.load_catalog(), r.load_config()
    code = "COMPUERTA_VISUAL_SIN_SESION"
    # CHG-1153 adds its own lesson after this one (pilot/ekb/test_chg1153_ekb_lesson.py).
    assert list(catalog)[:len(before) + 1] == list(before) + [code]
    assert all(catalog[c] == before[c] for c in before)
    entry = catalog[code]
    assert set(entry) == set(catalog["REGRESION_CAPACIDAD_EN_USO"])
    assert r._valid_tags(entry["aplicabilidad"])
    writable = {**r._writable(entry), "codigo": r.route_code(code), "evidencia": "CHG-1079"}
    assert r.validate_entry(writable, cfg)["codigo"] == "LF-ROUTE-COMPUERTA-VISUAL-SIN-SESION"
    assert all(r.is_clean(entry[f]) for f in r.WRITE_TEXT)
    for area, skills in (("FRONTEND", ["NEXTJS"]), ("BACKEND", ["SPRINGBOOT_EXP"]), ("DATA", ["FLYWAY_EXP"])):
        profile = r.lot_profile(area, skills)
        assert r.select_codes(catalog, profile) == r.select_codes(before, profile), area


@browser_only
def test_ux_review_measures_the_integrated_page_with_the_precondition(browser):
    """The closing UX review (measure.py on the integrated page) applies the
    same precondition; without it the screen is not measured (it left)."""
    from pilot.ux import measure
    probe = {"probe": "SBX_UX_PROBE_V1", "entry": "/pantalla",
             "elements": {"SBX-DEMO-EL-PANEL": '[data-sbx-el="SBX-DEMO-EL-PANEL"]'}}
    vps = [{"code": "DESKTOP", "width": 1024, "height": 768}]
    base = f"http://127.0.0.1:{gate.FRONTEND_PORT}"
    with site({"/pantalla": WITH_RULE, "/acceso": ACCESS}):
        seen = {}
        for name, pre in (("con", PRECONDITION), ("sin", None)):
            context = browser.new_context()
            page = context.new_page()
            try:
                result = measure.measure(page, base, probe, vps, ["LIGHT"], timeout_ms=TIMEOUT_MS,
                                         precondition=pre)
            finally:
                context.close()
            seen[name] = [(s["visible"], s.get("rect", {}).get("width")) for s in result["samples"]]
    assert seen == {"con": [(True, 420)], "sin": [(False, None)]}


# --- point 11: named variants of a state --------------------------------------------

def _with_variants(spec: dict) -> dict:
    """The login spec with two named variants of OPEN on the dialog (the same
    setup twice, as a format test: each variant has its own row and criteria)."""
    out = copy.deepcopy(spec)
    open_row = next(r for r in out["states"] if r["state"] == "GENERAL_ERROR")
    out["states"] += [{"state": "OPEN", "variant": "PANEL_A", "setup": open_row["setup"]},
                      {"state": "OPEN", "variant": "PANEL_B", "setup": open_row["setup"]}]
    components = {c["element"] for c in out["components"]}
    gate_default = next(c for c in out["criteria"] if c["check"] == "GATE" and c["state"] == "DEFAULT"
                        and c["kind"] == "CSS" and "part" not in c and c["element"] in components)
    last = max(int(c["id"].rsplit("-", 1)[1]) for c in out["criteria"])
    for i, variant in enumerate(("PANEL_A", "PANEL_B"), 1):
        out["criteria"].append({**gate_default, "id": gate_default["id"].rsplit("-", 1)[0] + f"-{last + i:04d}",
                                "state": "OPEN", "variant": variant})
    return out


def test_a_spec_without_variants_gives_the_same_suite():
    for fixture in ("sbx_saly_login",):
        spec = visual_spec.load(ROOT / f"analysis/fixtures/{fixture}/visual_spec.json")
        assert not any("variant" in r for r in spec.get("states", []))
        assert visual_tests.suite_text(visual_tests.generate(spec)) == \
            (ROOT / f"analysis/fixtures/{fixture}/visual_tests.json").read_text("utf-8")


def test_named_variants_each_have_their_setup_and_their_cases():
    spec = visual_spec.load(ROOT / "analysis/fixtures/sbx_saly_login/visual_spec.json")
    varied = _with_variants(spec)
    assert not visual_spec.validate(varied)
    suite = visual_tests.generate(varied)
    base = visual_tests.generate(spec)["cases"]
    new = [c for c in suite["cases"] if c["id"] not in {b["id"] for b in base}]
    assert len(new) == 2 and all(c["setup"] for c in new)
    assert sorted("-open-panel-a-" in c["id"] or "-open-panel-b-" in c["id"] for c in new) == [True, True]
    assert new[0]["id"] != new[1]["id"]
    # the cases of the spec without variants keep their ids and order
    assert [c for c in suite["cases"] if c["id"] in {b["id"] for b in base}] == base


@pytest.mark.parametrize("change, problem", [
    (lambda s: s["states"].append({**s["states"][-1]}), "SPEC_STATES"),                    # same variant twice
    (lambda s: s["states"][-1].update(variant="open"), "SPEC_STATES"),                     # not a label
    (lambda s: s["states"][-1].update(variant="HOVER"), "SPEC_STATES"),                    # a state name
    (lambda s: s["criteria"][-1].update(variant="PANEL_C"), "SPEC_CRITERION_GATE_STATE"),  # no setup for it
    (lambda s: s["criteria"][-1].update(state="DEFAULT"), "SPEC_CRITERION_VARIANT"),       # DEFAULT has none
])
def test_spec_refuses_a_bad_variant(change, problem):
    spec = _with_variants(visual_spec.load(ROOT / "analysis/fixtures/sbx_saly_login/visual_spec.json"))
    change(spec)
    assert any(p.startswith(problem) for p in visual_spec.validate(spec))


def test_component_variant_labels_need_their_gate():
    spec = _with_variants(visual_spec.load(ROOT / "analysis/fixtures/sbx_saly_login/visual_spec.json"))
    element = spec["criteria"][-1]["element"]
    comp = next(c for c in spec["components"] if c["element"] == element)
    comp["states"] = [s for s in comp["states"] if s["state"] != "OPEN"] + \
        [{"state": "OPEN", "variants": ["PANEL_A", "PANEL_B", "PANEL_C"]}]
    assert not visual_spec.validate(spec)
    gaps = visual_spec.enforcement_gaps(spec)
    assert f"VISUAL_SPEC_STATE_WITHOUT_GATE:{element}:OPEN.PANEL_C" in gaps
    assert not any(g.endswith(("OPEN.PANEL_A", "OPEN.PANEL_B")) for g in gaps)


def test_derive_review_and_mockups_keep_variants_apart():
    from pilot.ux import derive_spec, mockups, ux_review
    sample = {"viewport": "DESKTOP", "theme": "LIGHT", "target": "element", "code": "SBX-DEMO-EL-PANEL",
              "visible": True, "rect": {"x": 0, "y": 0, "width": 420, "height": 200},
              "styles": {"font-size": "16px", "color": "rgb(0, 0, 0)"}}
    measurements = {"measurements": "SBX_UX_MEASUREMENTS_V1", "viewports": [{"code": "DESKTOP"}],
                    "themes": ["LIGHT"],
                    "samples": [{**sample, "state": "DEFAULT"},
                                {**sample, "state": "OPEN", "variant": "PANEL_A", "rect": {**sample["rect"], "width": 300}},
                                {**sample, "state": "OPEN", "variant": "PANEL_B", "rect": {**sample["rect"], "width": 200}}]}
    annotations = {"annotations": "SBX_UX_ANNOTATIONS_V1",
                   "requirements": [{"code": "SBX-DEMO-VR-01", "title": "Panel",
                                     "elements": ["SBX-DEMO-EL-PANEL"]}],
                   "states_setup": [{"state": "OPEN", "variant": "PANEL_A", "setup": [{"click": "x"}]}],
                   "review_reasons": {"OPEN.PANEL_B": "TIMING_OR_ANIMATION"}}
    spec = derive_spec.derive(measurements=measurements, annotations=annotations,
                              contract={"metadata": {"screen_code": "SBX-DEMO"}, "context": {"route": "/demo"}},
                              fixture="sbx_demo", prototype={"ref": "r", "content_sha256": "0" * 64},
                              date="2026-12-22")
    widths = {(c["state"], c.get("variant"), c["check"], c.get("review_reason")): c["expected"]
              for c in spec["criteria"] if c["property"] == "width"}
    assert widths == {("DEFAULT", None, "GATE", None): 420, ("OPEN", "PANEL_A", "GATE", None): 300,
                      ("OPEN", "PANEL_B", "REVIEW", "TIMING_OR_ANIMATION"): 200}
    # the review compares each variant with its own measurement
    seen = ux_review._index(measurements)
    assert seen[("SBX-DEMO-EL-PANEL", "DESKTOP", "LIGHT", "OPEN.PANEL_A")]["rect"]["width"] == 300
    rows = ux_review.compare_criteria({"viewports": [{"code": "DESKTOP", "width": 1440}],
                                       "criteria": spec["criteria"]}, measurements)
    assert rows == []
    # one reference capture per viewport for each variant
    names = mockups.required({"viewports": [{"code": "DESKTOP"}], "themes": ["LIGHT", "DARK"],
                              "states": [{"state": "OPEN", "variant": "PANEL_A", "setup": []}]})
    assert ("DESKTOP", "LIGHT", "VARIANT", "OPEN.PANEL_A") in names and len(names) == 3
    assert mockups.FILE.fullmatch(mockups.file_name("DESKTOP", "LIGHT", "VARIANT", "OPEN.PANEL_A"))


# --- point 11: gate time with more cases (MAX_CASES) --------------------------------

def test_the_case_cap_is_300_in_the_generator_and_the_gate(tmp_path):
    """Owner decision 22/12/2026: 200 -> 300, the same in both; one more is refused."""
    assert visual_tests.MAX_CASES == gate.MAX_CASES == 300
    _, cases = _many(49)
    assert len(cases) == 300 and len(load(tmp_path, {"covers": [], "cases": cases}, "ok")) == 300
    extra = {**cases[0], "id": "one-more"}
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_SUITE_TOO_MANY_CASES:301:300$"):   # CHG-1246: says why
        load(tmp_path, {"covers": [], "cases": cases + [extra]}, "over")


def _many(n_elements: int) -> tuple[str, list[dict]]:
    """A session page with n elements and a panel a click opens (a variant), and
    a passing suite of 6 cases per element (3 viewports x 2 themes) plus one
    open-panel case per viewport x theme."""
    items = "".join(f'<p data-sbx-el="SBX-DEMO-EL-I{i}" style="font-size:16px;margin:0;width:200px">{i}</p>'
                    for i in range(n_elements))
    page = WITH_RULE.replace('<button data-sbx-el="SBX-DEMO-EL-RELOAD">r</button>',
                             '<button data-sbx-el="SBX-DEMO-EL-RELOAD">r</button>' + items
                             + '<div data-sbx-el="SBX-DEMO-EL-SHEET" hidden style="width:300px">s</div>'
                             + '<button data-sbx-el="SBX-DEMO-EL-OPEN" onclick="document.querySelector('
                             + "'[data-sbx-el=SBX-DEMO-EL-SHEET]').hidden=false\">o</button>")
    cases = []
    for vp in ({"width": 1440, "height": 900}, {"width": 1024, "height": 768}, {"width": 390, "height": 844}):
        for scheme in ("light", "dark"):
            for i in range(n_elements):
                cases.append({"id": f"i{i}-{vp['width']}-{scheme}", "path": "/pantalla",
                              "selector": f'[data-sbx-el="SBX-DEMO-EL-I{i}"]', "viewport": vp,
                              "color_scheme": scheme, "css": {"font-size": "16px"},
                              "box": {"width": 200, "tolerance_px": 1}})
            cases.append({"id": f"sheet-{vp['width']}-{scheme}", "path": "/pantalla",
                          "selector": '[data-sbx-el="SBX-DEMO-EL-SHEET"]', "viewport": vp,
                          "color_scheme": scheme, "setup": [{"click": '[data-sbx-el="SBX-DEMO-EL-OPEN"]'}],
                          "box": {"width": 300, "tolerance_px": 1}})
    return page, cases


@browser_only
@pytest.mark.parametrize("n_elements", [33, 49])          # 204 and 300 cases
def test_gate_time_with_more_cases_and_a_precondition(browser, tmp_path, n_elements):
    page, cases = _many(n_elements)
    assert len(cases) <= gate.MAX_CASES       # the owner's cap (22/12/2026), not a patched one
    with site({"/pantalla": page, "/acceso": ACCESS}):
        result = run(gate, browser, load(tmp_path, {"covers": [], "precondition": PRECONDITION, "cases": cases}))
    print("CHG1079_GATE_TIME", json.dumps({"cases": len(cases), "navigations": result["navigations"],
                                           "seconds": result["seconds"],
                                           "seconds_per_navigation": round(result["seconds"]
                                                                           / max(result["navigations"], 1), 3),
                                           "failures": len(result["failures"]),
                                           "pending": result["pending"]}))
    assert result["failures"] == [] and result["pending"] == 0


# --- browser: main's real Next pages (last in the file: the module-scoped dev server
# keeps port 3000 until the module ends, and the synthetic pages above use that port) ---

@pytest.fixture(scope="module")
def frontend():
    """main's Next dev server, as test_chg1076 starts it."""
    import subprocess
    from pilot.config import project_config
    web = project_config.area_component("FRONTEND", "npm")
    if not (ROOT / web["root"] / "node_modules").is_dir():
        subprocess.run(["npm", "--prefix", web["root"], "ci", "--no-audit", "--no-fund"], cwd=ROOT,
                       check=True, timeout=300, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    proc = gate._spawn(["npm", "--prefix", web["root"], "run", "dev", "--", "--hostname", "127.0.0.1",
                        "--port", str(gate.FRONTEND_PORT)], ROOT)
    try:
        gate.wait_local(gate.FRONTEND_PORT, proc, name="FRONTEND")
        # The dev server compiles a route on its first request; on a CI runner
        # that can take longer than a case's timeout. Compile the pages these
        # tests visit first (the login is where the Home goes without session),
        # so what is compared is the gate, not the first compile.
        import urllib.request
        for path in ("/saly-login", "/sbx-b2b-login", "/saly-inicio"):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{gate.FRONTEND_PORT}{path}", timeout=180).read()
            except Exception:
                pass
        yield proc
    finally:
        gate._stop(proc)


@browser_only
def test_real_visible_suites_same_as_before(old_gate, browser, frontend):
    """Every suite of frontend/visible-tests (the /saly-login and
    /sbx-b2b-login characterizations among them) on main's real pages."""
    cases = gate.load_suite(ROOT, "frontend/visible-tests")
    paths = {urlpath(c.get("path", "/")) for c in cases}
    assert {"/saly-login", "/sbx-b2b-login"} <= paths
    compare("frontend_visible_tests", old_gate, browser, cases, exact_navigations=False)


def urlpath(path: str) -> str:
    return path.split("?")[0]


@browser_only
def test_real_home_page_with_and_without_its_precondition(browser, frontend, tmp_path):
    """Main's /saly-inicio (today a reference view that keeps the session rule):
    with the ficha's precondition it shows itself and the guard holds; without
    the stored session it goes to /saly-login, reported as such."""
    pre = visual_spec.suite_precondition({"precondition": home_precondition()})
    case = {"id": "home-reference", "path": "/saly-inicio", "selector": "main h1",
            "viewport": {"width": 1440, "height": 900}, "text": "Vista de referencia"}
    data = {"covers": [], "precondition": pre, "cases": [case, {**case, "id": "home-mobile",
                                                              "viewport": {"width": 390, "height": 844}}]}
    with_pre = run(gate, browser, load(tmp_path, data), mutate=False)
    print("CHG1079_HOME_WITH", json.dumps(with_pre, ensure_ascii=False))
    assert with_pre["failures"] == []
    bare = {**data, "precondition": {k: v for k, v in pre.items() if k != "storage"}}
    without = run(gate, browser, load(tmp_path, bare, name="bare"), mutate=False)
    print("CHG1079_HOME_WITHOUT", json.dumps(without, ensure_ascii=False))
    assert {(f[0], f[4].split(":")[0], f[3].split(" ")[0]) for f in without["failures"]} == {
        ("home-reference", "BROWSER_PAGE_REDIRECTED", "/saly-login"),
        ("home-mobile", "BROWSER_PAGE_REDIRECTED", "/saly-login")}
