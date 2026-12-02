# Examiner canary, FRONTEND (CHG-0755). Not an exam of any request: it runs
# through publish_exam.py exactly like a real hidden FRONTEND exam (convention
# v2, vendor executor, fixed PATH, empty HOME, disposable database): npm ci of
# the real frontend, then the Worker's own browser gate (real backend + next
# dev + Chromium) with an examiner case on an existing page.
import json
import subprocess
from pathlib import Path


def component(kind):
    """The project's component of this kind, read as data from the workspace."""
    config = Path("pilot/config")
    active = json.loads((config / "active_project.json").read_text("utf-8"))["project_id"]
    project = json.loads((config / "projects" / (active + ".json")).read_text("utf-8"))
    return next(item for item in project["components"].values() if item["kind"] == kind)


HOME_TEXT = "Repo de calificación del agente de Programación."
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
print("CANARY_FRONTEND_PASS")
