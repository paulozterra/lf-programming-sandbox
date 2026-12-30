# Examiner canary, FRONTEND (CHG-0755). Not an exam of any request: it runs
# through publish_exam.py exactly like a real hidden FRONTEND exam (convention
# v2, vendor executor, fixed PATH, empty HOME, disposable database): npm ci of
# the real frontend, then the Worker's own browser gate (real backend + next
# dev + Chromium) with an examiner case on an existing page.
# CHG-0931 (convention v3): it also simulates one API response the way every
# new exam must: declared in LF_API_RESPONSES (publish_exam and the T40 keep it
# against the lot's contract) and served only by the preamble's lf_api_route.
# CHG-1232: and it starts the screen with the preamble's common start, twice:
# the second start works only if the first was closed completely.
import json
import os
import subprocess
import urllib.request
from pathlib import Path


def component(kind):
    """The project's component of this kind, read as data from the workspace."""
    config = Path("pilot/config")
    active = json.loads((config / "active_project.json").read_text("utf-8"))["project_id"]
    project = json.loads((config / "projects" / (active + ".json")).read_text("utf-8"))
    return next(item for item in project["components"].values() if item["kind"] == kind)


HOME_TEXT = "Repo de calificación del agente de Programación."
# Fictitious data, an existing sandbox contract (collaborators list).
LF_API_RESPONSES = {
    "collaborator": {"operation": "GET /api/v1/collaborators/{id}", "status": 200,
                     "body": {"id": 9001, "document_number": "CANARY-0001",
                              "full_name": "Colaborador Canario", "status": "ACTIVO",
                              "monthly_salary": {"amount": "1000.00", "currency": "PEN"}}},
}
API_URL = "http://127.0.0.1:8080/api/v1/collaborators/9001"
API_BODY = {"id": 9001, "document_number": "CANARY-0001", "full_name": "Colaborador Canario",
            "status": "ACTIVO", "monthly_salary": {"amount": "1000.00", "currency": "PEN"}}
ENV_MARKERS = ("APP_NO_ARRANCA", "NAVEGADOR_NO_DISPONIBLE", "BROWSER_CASE_INVALID")

try:
    install = subprocess.run(["npm", "--prefix", component("npm")["root"], "ci"],
                             capture_output=True, text=True, timeout=420)
except OSError:
    fail("CANARY_ENV_NODE npm is not on the fixed PATH")
if install.returncode != 0:
    fail("CANARY_ENV_NODE npm ci failed")

try:
    gate = subprocess.run(["lf-python", "pilot/worker_v08/playwright_gate.py", "--path", "/",
                           "--selector", "main", "--text", HOME_TEXT],
                          capture_output=True, text=True, timeout=420)
except OSError:
    fail("CANARY_ENV_BROWSER lf-python is not on the fixed PATH")
if gate.returncode != 0:
    output = gate.stdout + gate.stderr
    if "BROWSER_ASSERTION_FAILED" in output:
        fail("CANARY_HOME_TEXT the home page does not show its text")
    if any(marker in output for marker in ENV_MARKERS):
        fail("CANARY_ENV_BROWSER the local app or Chromium did not start")
    fail("CANARY_ENV_BROWSER the browser gate failed")

for _ in range(2):
    base = lf_start_screen()
    if base is None:
        fail("CANARY_ENV_SCREEN the common start did not start the screen")
    with urllib.request.urlopen(base + "/", timeout=60) as answer:
        if answer.status != 200:
            fail("CANARY_ENV_SCREEN the screen did not answer")
    if not lf_stop_screen():
        fail("CANARY_ENV_SCREEN the screen was not closed")

# The declared response, through the helper: the page never reaches a server.
# Chromium in the exam's own process is the Worker's pinned build, as the
# browser gate uses it (playwright_gate.available); HOME is empty here.
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "/tmp/lf-playwright-browsers"
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    fail("CANARY_ENV_BROWSER playwright is not in the exam runtime")
with sync_playwright() as playwright:
    try:
        browser = playwright.chromium.launch(headless=True)
    except Exception:
        fail("CANARY_ENV_BROWSER Chromium did not start in the exam")
    try:
        page = browser.new_page()
        lf_api_route(page, "collaborator")
        response = page.goto(API_URL, timeout=15000)
        seen = None if response is None else (response.status, response.json())
    finally:
        browser.close()
if seen != (200, API_BODY):
    fail("CANARY_API_ROUTE the declared API response was not served")
print("CANARY_FRONTEND_PASS")
