"""CHG-1075: how long the visual suite of a screen takes in the Worker's gate,
measured on GitHub's runners (route-rehearsal.yml, kind suites-diff, owner
decision 20/12/2026: within 20 % of the gate's 300 s budget we propose how to
lower it, never by dropping cases).

Runs only in a route-rehearsal side job (GITHUB_JOB base/ref) or when
LF_VISUAL_SUITE_TIME=1 is set locally: it installs the frontend, starts the
Next dev server as the gate does and drives Chromium for several minutes.

What is measured is the cost the gate pays for a page that passes: every case
of sbx_saly_login's visual_tests.json navigated and measured
(case_mismatches) and, for each css/box case, every mutation (discriminates,
in the page just loaded since CHG-1076), with the gate's own context routes. The page is main's real
login page; its elements receive their data-sbx-el hooks at run time, so no
case waits for a missing hook. Nothing here implements the visual spec: the
values do not have to match (a mismatch costs the same navigations), and no
page is written to the repository.

Each budget below is a separate test so the rehearsal's failed count gives the
time band: with N budgets failing, the suite took at least the N-th smallest
budget. CHG-1076: the target is 150 s, half of SUITE_BUDGET_SECONDS (owner,
20/12/2026); before CHG-1076 the 240 s one was the 20 % margin.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUITE = "analysis/fixtures/sbx_saly_login/visual_tests.json"
BUDGETS = (30, 45, 60, 75, 90, 120, 150, 210, 300)   # CHG-1076: the target is half of 300 s
ENABLED = (os.environ.get("LF_VISUAL_SUITE_TIME") == "1"
           or (os.environ.get("GITHUB_ACTIONS") == "true"
               and os.environ.get("GITHUB_JOB") in ("base", "ref")))

# Main's real elements for each hook (several candidates: the first visible
# one at the current size receives the hook, as a page that implements the
# spec would have exactly one visible element per hook).
HOOKS = {
    "LAYOUT": ["main.saly-page"],
    "LOGO": [".saly-brand-panel img", ".saly-mobile-brand img"],
    "HEADER-CONTEXT": [".saly-brand-panel strong", ".saly-mobile-brand strong"],
    "BRAND-COPY": [".saly-brand-panel p"],
    "THEME-SELECTOR": ["#saly-theme"],
    "HEADING": [".saly-form-column header h1"],
    "SUBTITLE": [".saly-form-column header p"],
    "EMAIL": ["#saly-email"],
    "PASSWORD": ["#saly-password"],
    "CREDENTIAL-ICONS": [".saly-field-icon"],
    "PASSWORD-VISIBILITY": ["button.saly-visibility"],
    "RECOVERY-LINK": ["a.saly-link"],
    "SUBMIT": ["button[type='submit'].saly-cta"],
    "SUPPORT": [".saly-form-column > button.saly-text-button"],
    "TERMS": ["footer.saly-footer button:nth-of-type(1)"],
    "PRIVACY": ["footer.saly-footer button:nth-of-type(2)"],
}
HOOK_SCRIPT = """(hooks) => {
  const mark = () => {
    for (const [name, selectors] of Object.entries(hooks)) {
      const value = "SBX-SALY-LOGIN-EL-" + name;
      if (document.querySelector('[data-sbx-el="' + value + '"]')) continue;
      for (const sel of selectors) {
        const hit = [...document.querySelectorAll(sel)].find(
          (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden");
        if (hit) { hit.setAttribute("data-sbx-el", value); break; }
      }
    }
  };
  new MutationObserver(mark).observe(document, {childList: true, subtree: true});
  document.addEventListener("DOMContentLoaded", mark);
}"""

_measured: dict = {}


def browsers_path() -> None:
    """The gate's browser folder, set BEFORE Playwright starts its driver (the
    driver reads it once at start; CHG-1076: set later, the first launch after
    the install below still looked in the default folder)."""
    if not os.environ.get("LF_VISUAL_SUITE_TIME_CHROMIUM"):
        from pilot.worker_v08 import playwright_gate as gate
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = gate.BROWSERS_DIR


def _browser(p):
    path = os.environ.get("LF_VISUAL_SUITE_TIME_CHROMIUM")
    if path:
        return p.chromium.launch(headless=True, executable_path=path)
    browsers_path()
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        subprocess.run([sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"],
                       check=True, timeout=300, stdin=subprocess.DEVNULL)
        return p.chromium.launch(headless=True)


def measure() -> dict:
    if _measured:
        return _measured
    sys.path.insert(0, str(ROOT))
    from pilot.config import project_config
    from pilot.worker_v08 import playwright_gate as gate
    from playwright.sync_api import sync_playwright
    web = project_config.area_component("FRONTEND", "npm")
    if not (ROOT / web["root"] / "node_modules").is_dir():
        subprocess.run(["npm", "--prefix", web["root"], "ci", "--no-audit", "--no-fund"],
                       cwd=ROOT, check=True, timeout=300, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL)
    cases = gate.load_suite_file(ROOT, SUITE)
    frontend = gate._spawn(["npm", "--prefix", web["root"], "run", "dev", "--", "--hostname", "127.0.0.1",
                            "--port", str(gate.FRONTEND_PORT)], ROOT)
    try:
        gate.wait_local(gate.FRONTEND_PORT, frontend, name="FRONTEND")
        browsers_path()
        with sync_playwright() as p:
            browser = _browser(p)
            try:
                context = browser.new_context(service_workers="block")
                context.route("**/*", lambda route: route.continue_() if gate.local_url(route.request.url)
                              else route.abort("blockedbyclient"))
                context.add_init_script(script=f"({HOOK_SCRIPT})({__import__('json').dumps(HOOKS)})")
                page = context.new_page()
                loads = []
                page.on("domcontentloaded", lambda _: loads.append(1))
                # The dev server compiles the route on its first request; the
                # gate pays that inside its budget too, so it is counted.
                started = time.monotonic()
                for case in cases:
                    gate.case_mismatches(page, case, 15000)
                    if case.get("css") or case.get("box"):
                        # As run_suite does for a passing case (CHG-1076: in
                        # the page just loaded); a value that does not match
                        # costs the same work.
                        try:
                            gate.discriminates(page, case, 15000, page.locator(case["selector"]).first)
                        except gate.BrowserBlocked:
                            pass
                seconds = time.monotonic() - started
                navigations = len(loads)
                context.close()
            finally:
                browser.close()
    finally:
        gate._stop(frontend)
    _measured.update(seconds=seconds, navigations=navigations, cases=len(cases))
    return _measured


@pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) o con LF_VISUAL_SUITE_TIME=1")
@pytest.mark.parametrize("budget", BUDGETS)
def test_visual_suite_fits_budget(budget):
    if shutil.which("npm") is None:
        pytest.fail("NPM_NO_DISPONIBLE")
    result = measure()
    print(f"VISUAL_SUITE_TIME: {result['seconds']:.1f} s, {result['navigations']} navegaciones, "
          f"{result['cases']} casos")
    assert result["seconds"] < budget, (
        f"VISUAL_SUITE_TIME {result['seconds']:.1f} s >= {budget} s "
        f"({result['navigations']} navegaciones)")
