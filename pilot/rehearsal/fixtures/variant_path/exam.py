# Synthetic rehearsal exam (CHG-0984): not an exam of req-1364. It runs through
# publish_exam.py like a real hidden FRONTEND exam (convention v2, vendor
# executor, fixed PATH, empty HOME): npm ci of the frontend, then the Worker's
# own browser gate on /saly-login with the email field label the ficha defines.
import json
import subprocess
from pathlib import Path


def component(kind):
    """The project's component of this kind, read as data from the workspace."""
    config = Path("pilot/config")
    active = json.loads((config / "active_project.json").read_text("utf-8"))["project_id"]
    project = json.loads((config / "projects" / (active + ".json")).read_text("utf-8"))
    return next(item for item in project["components"].values() if item["kind"] == kind)


EMAIL_LABEL = "Correo electrónico"
ENV_MARKERS = ("APP_NO_ARRANCA", "NAVEGADOR_NO_DISPONIBLE", "BROWSER_CASE_INVALID")

try:
    install = subprocess.run(["npm", "--prefix", component("npm")["root"], "ci"],
                             capture_output=True, text=True, timeout=420)
except OSError:
    fail("VARIANT_ENV_NODE npm is not on the fixed PATH")
if install.returncode != 0:
    fail("VARIANT_ENV_NODE npm ci failed")

try:
    gate = subprocess.run(["lf-python", "pilot/worker_v08/playwright_gate.py", "--path", "/saly-login",
                           "--selector", "main", "--text", EMAIL_LABEL],
                          capture_output=True, text=True, timeout=420)
except OSError:
    fail("VARIANT_ENV_BROWSER lf-python is not on the fixed PATH")
if gate.returncode != 0:
    output = gate.stdout + gate.stderr
    if "BROWSER_ASSERTION_FAILED" in output:
        fail("VARIANT_EMAIL_LABEL the login page does not show the email field label")
    if any(marker in output for marker in ENV_MARKERS):
        fail("VARIANT_ENV_BROWSER the local app or Chromium did not start")
    fail("VARIANT_ENV_BROWSER the browser gate failed")
print("VARIANT_FRONTEND_PASS")
