"""CHG-1079 (owner 22/12/2026: MAX_CASES 200 -> 300): the gate's time for a
suite of 300 cases on a screen that needs a session, in the real CI.

What is measured is what the gate pays for a passing suite at the new cap:
gate.run_suite with the mutation check, the Home's precondition (its session
written before every load, its API answered locally, the guard checked once),
on main's real /saly-inicio served by the Next dev server (as test_chg1075
does for the login). Main's Home page has no hooks yet, so the 300 cases
measure its two real elements (the page and its heading) in each viewport and
theme: the navigations, the precondition and the mutations are those of a
300-case suite; nothing implements the visual spec and nothing is written to
the repository.

Each budget below is a separate test so the rehearsal's failed count gives the
time band (CHG-1075): with N budgets failing, the suite took at least the N-th
smallest budget. The target is half of SUITE_BUDGET_SECONDS (CHG-1076).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

HOME = ROOT / "pilot/ux/fixtures/session_precondition/home_precondition.json"
BUDGETS = (30, 45, 60, 75, 90, 120, 150, 210, 300)
ENABLED = (os.environ.get("LF_GATE_EQUIVALENCE") == "1"
           or (os.environ.get("GITHUB_ACTIONS") == "true"
               and os.environ.get("GITHUB_JOB") in ("base", "ref")))
VIEWPORTS = ({"width": 1440, "height": 900}, {"width": 1024, "height": 768}, {"width": 390, "height": 844})
# main's real Home page: what it shows once the session is valid
TARGETS = (("main", {"visibility": "visible", "display": "block"}),
           ("main section h1", {"visibility": "visible", "display": "block"}))

_measured: dict = {}


def suite(cases_wanted: int = 300) -> dict:
    cases = []
    while len(cases) < cases_wanted:
        n = len(cases)
        vp = VIEWPORTS[(n // 2) % 3]
        scheme = ("light", "dark")[(n // 6) % 2]
        selector, css = TARGETS[n % 2]
        cases.append({"id": f"home-{n:03d}", "path": "/saly-inicio", "selector": selector,
                      "viewport": vp, "color_scheme": scheme, "css": css})
    from pilot.ux import visual_spec
    pre = visual_spec.suite_precondition(json.loads(HOME.read_text("utf-8")))   # as the suite carries it
    return {"covers": [], "precondition": pre, "cases": cases}


def measure(tmp: Path) -> dict:
    if _measured:
        return _measured
    from pilot.config import project_config
    from pilot.ux import test_chg1075_visual_suite_time as timing
    from pilot.worker_v08 import playwright_gate as gate
    from playwright.sync_api import sync_playwright
    data = suite()
    (tmp / "home").mkdir(parents=True, exist_ok=True)
    (tmp / "home" / "suite.json").write_text(json.dumps(data), "utf-8")
    cases = gate.load_suite(tmp, "home")
    web = project_config.area_component("FRONTEND", "npm")
    if not (ROOT / web["root"] / "node_modules").is_dir():
        subprocess.run(["npm", "--prefix", web["root"], "ci", "--no-audit", "--no-fund"], cwd=ROOT,
                       check=True, timeout=300, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    frontend = gate._spawn(["npm", "--prefix", web["root"], "run", "dev", "--", "--hostname", "127.0.0.1",
                            "--port", str(gate.FRONTEND_PORT)], ROOT)
    try:
        gate.wait_local(gate.FRONTEND_PORT, frontend, name="FRONTEND")
        timing.browsers_path()
        with sync_playwright() as p:
            browser = timing._browser(p)
            try:
                context = browser.new_context(service_workers="block")
                context.route("**/*", lambda route: route.continue_() if gate.local_url(route.request.url)
                              else route.abort("blockedbyclient"))
                page = context.new_page()
                loads = []
                page.on("domcontentloaded", lambda _: loads.append(1))
                # the dev server compiles the route on its first request; the
                # gate pays that inside its budget too, so it is counted
                started = time.monotonic()
                failures, pending = gate.run_suite(page, cases, 15000, True)
                seconds = time.monotonic() - started
                context.close()
            finally:
                browser.close()
    finally:
        gate._stop(frontend)
    _measured.update(seconds=seconds, navigations=len(loads), cases=len(cases),
                     failures=[(f["id"], f["code"]) for f in failures][:5], pending=pending)
    return _measured


def test_the_measured_suite_is_300_cases_with_the_home_precondition():
    data = suite()
    from pilot.worker_v08 import playwright_gate as gate
    assert len(data["cases"]) == gate.MAX_CASES == 300
    assert {(c["viewport"]["width"], c["color_scheme"]) for c in data["cases"]} == \
        {(v["width"], s) for v in VIEWPORTS for s in ("light", "dark")}


@pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) o con LF_GATE_EQUIVALENCE=1")
@pytest.mark.parametrize("budget", BUDGETS)
def test_gate_with_300_session_cases_fits_budget(budget, tmp_path_factory):
    if shutil.which("npm") is None:
        pytest.fail("NPM_NO_DISPONIBLE")
    result = measure(tmp_path_factory.mktemp("gate_time"))
    print("CHG1079_GATE_TIME_REAL", json.dumps(result))
    # the suite passes (otherwise its mutations were not paid and the time says less)
    assert result["failures"] == [] and result["pending"] == 0, result
    assert result["seconds"] < budget, (
        f"CHG1079_GATE_TIME_REAL {result['seconds']:.1f} s >= {budget} s ({result['navigations']} navegaciones)")
