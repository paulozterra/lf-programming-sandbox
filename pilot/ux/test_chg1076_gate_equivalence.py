"""CHG-1076: the in-page mutation check gives the same verdict as before.

Runs the Worker's visible gate as it was before CHG-1076 (playwright_gate.py
read from main at PRE, pinned) and as it is now, on the same pages, with
--mutation-check, and requires the same failures case by case (id, property,
expected, observed and code), while the new one navigates less.

Pages (the same ones that validated the gate, CHG-1000 and CHG-1075):
- the synthetic faithful page and the synthetic page that followed today's
  ficha (pilot/ux/fixtures/synthetic_saly_login), with the visual suite derived
  from their stored measurements, plus weak cases that the mutation check must
  reject (a position whose tolerance hides the mutation, a property that no
  candidate can change);
- main's real login page (Next dev server) with the visible suite of the
  repository (frontend/visible-tests): most of its cases pass, so their
  mutations run. (The visual suite of sbx_saly_login on main's page is not
  compared: no case passes there, so no mutation runs, and main's page,
  measured before it hydrates, gives slightly different failures from one run
  to the next with either gate. Its time is measured in
  test_chg1075_visual_suite_time.py.)

Runs only in a route-rehearsal side job (GITHUB_JOB base/ref, suites-diff) or
with LF_GATE_EQUIVALENCE=1: it starts a static server, the Next dev server and
Chromium for several minutes. Nothing is written to the repository.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot import pinned_repo  # noqa: E402

# main just before CHG-1076: the gate that validated CHG-1000 and CHG-1075.
PRE = "ca73f859c34f091f5a183a5067fead59f0596280"
GATE = "pilot/worker_v08/playwright_gate.py"
ENABLED = (os.environ.get("LF_GATE_EQUIVALENCE") == "1"
           or (os.environ.get("GITHUB_ACTIONS") == "true"
               and os.environ.get("GITHUB_JOB") in ("base", "ref")))
pytestmark = pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) "
                                                    "o con LF_GATE_EQUIVALENCE=1")
TIMEOUT_MS = 15000


@pytest.fixture(scope="module")
def gates(tmp_path_factory):
    from pilot.worker_v08 import playwright_gate as new
    folder = tmp_path_factory.mktemp("pre") / "a" / "b"
    folder.mkdir(parents=True)
    (folder / "playwright_gate.py").write_bytes(pinned_repo.show(GATE, PRE))
    spec = importlib.util.spec_from_file_location("playwright_gate_pre_chg1076", folder / "playwright_gate.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    assert not hasattr(old, "SNAPSHOT_JS") and hasattr(new, "SNAPSHOT_JS")
    return {"old": old, "new": new}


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


def run(gate, browser, cases, hooks: bool = False) -> dict:
    """The gate's run_suite in a context like the gate's (network outside the
    local apps blocked), counting the navigations of the page."""
    from pilot.ux import test_chg1075_visual_suite_time as timing
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.continue_() if gate.local_url(route.request.url)
                  else route.abort("blockedbyclient"))
    if hooks:
        context.add_init_script(script=f"({timing.HOOK_SCRIPT})({json.dumps(timing.HOOKS)})")
    page = context.new_page()
    loads = []
    page.on("domcontentloaded", lambda _: loads.append(1))
    started = time.monotonic()
    try:
        failures, pending = gate.run_suite(page, cases, TIMEOUT_MS, True)
    finally:
        seconds = time.monotonic() - started
        context.close()
    return {"failures": [(f["id"], f["property"], f["expected"], f["observed"], f["code"]) for f in failures],
            "pending": pending, "navigations": len(loads), "seconds": round(seconds, 1)}


def compare(name, gates, browser, cases, hooks=False) -> dict:
    old = run(gates["old"], browser, cases, hooks)
    new = run(gates["new"], browser, cases, hooks)
    print(f"GATE_EQUIVALENCE {name}: {len(cases)} casos; antes {old['navigations']} navegaciones "
          f"{old['seconds']} s; ahora {new['navigations']} navegaciones {new['seconds']} s; "
          f"fallas {len(new['failures'])}")
    assert old["pending"] == new["pending"] == 0
    assert new["failures"] == old["failures"]
    assert new["navigations"] <= old["navigations"]
    return {"old": old, "new": new}


# --- synthetic pages (CHG-1000) ----------------------------------------------------
def synthetic_suite() -> list[dict]:
    from pilot.ux import derive_spec, visual_tests
    from pilot.ux.synthetic_rehearsal import FICHA, FIX
    contract = pinned_repo.read_json(FICHA + "/screen_contract.json", PRE)["contract"]
    block = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "0" * 64,
             "ciphertext_sha256": "1" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
    contract["visual"]["prototype"] = block
    load = lambda name: json.loads((FIX / name).read_text("utf-8"))  # noqa: E731
    spec = derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=contract, fixture="sbx_saly_login", prototype=block, date="2026-12-16")
    return spec, visual_tests.generate(spec)["cases"]


def weak_cases(cases) -> list[dict]:
    """Valid cases the mutation check must reject, before and after CHG-1076: a
    property no candidate value can change (BROWSER_CASE_NOT_MUTABLE), on the
    first six elements of the suite, each at its own size and theme. (A case
    that mutates but does not discriminate is in test_playwright_gate: on these
    pages every valid size or position assertion moves with its mutation.)"""
    weak = []
    for case in cases:
        if case.get("css") and len(weak) < 6:
            weak.append({**{k: v for k, v in case.items() if k not in ("css", "box", "id", "text", "count")},
                         "id": f"weak-css-{len(weak) + 1}", "css": {"direction": "ltr"}})
    return weak


def _gate_cases(gates, cases):
    """CHG-1077: only what the gate before CHG-1076 understood. A spec derived
    today also has states with their steps and FONT/REL/... assertions, which
    that gate does not run: cases with steps are left out and the new
    assertions are removed (they have their own tests, test_chg1077)."""
    new = gates["new"]
    old_keys = [{k: v for k, v in c.items() if k not in new.NEW_ASSERTIONS}
                for c in cases if "setup" not in c]
    return [new.check_case(copy.deepcopy(c)) for c in old_keys if c.get("css") or c.get("box") or c.get("text")
            or "count" in c or "title" in c]


def test_synthetic_faithful_page_same_verdicts(gates, browser):
    from pilot.ux.synthetic_rehearsal import FIX, serve
    spec, cases = synthetic_suite()
    weak = weak_cases(cases)
    with serve(FIX / "impl_good", gates["new"].FRONTEND_PORT, spec["route"]):
        result = compare("sintetica_fiel", gates, browser, _gate_cases(gates, cases + weak))
    codes = {f[0]: f[4] for f in result["new"]["failures"]}
    # every real case passes and discriminates; every weak case is rejected
    assert codes == {w["id"]: "BROWSER_CASE_NOT_MUTABLE:" + w["id"] for w in weak} and len(weak) == 6
    assert result["new"]["navigations"] < result["old"]["navigations"]


def test_synthetic_page_of_todays_ficha_same_verdicts(gates, browser):
    from pilot.ux.synthetic_rehearsal import FIX, serve
    spec, cases = synthetic_suite()
    with serve(FIX / "impl_old", gates["new"].FRONTEND_PORT, spec["route"]):
        result = compare("sintetica_ficha_de_hoy", gates, browser, _gate_cases(gates, cases))
    assert result["new"]["failures"]          # it still fails (CHG-1000's findings)


# --- main's real login page (Next dev server) -----------------------------------------
@pytest.fixture(scope="module")
def frontend(gates):
    from pilot.config import project_config
    gate = gates["new"]
    web = project_config.area_component("FRONTEND", "npm")
    if not (ROOT / web["root"] / "node_modules").is_dir():
        subprocess.run(["npm", "--prefix", web["root"], "ci", "--no-audit", "--no-fund"], cwd=ROOT,
                       check=True, timeout=300, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    proc = gate._spawn(["npm", "--prefix", web["root"], "run", "dev", "--", "--hostname", "127.0.0.1",
                        "--port", str(gate.FRONTEND_PORT)], ROOT)
    try:
        gate.wait_local(gate.FRONTEND_PORT, proc, name="FRONTEND")
        yield proc
    finally:
        gate._stop(proc)


def test_login_visible_suite_same_verdicts(gates, browser, frontend):
    cases = gates["new"].load_suite(ROOT, "frontend/visible-tests")
    compare("login_suite_visible", gates, browser, cases)
