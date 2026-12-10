# Rehearsal exam, BACKEND (CHG-0908). Synthetic, never an exam of a request
# (CLAUDE.md rule 4): the BACKEND examiner canary (fixtures/exam_canary/backend)
# plus one check, the demo account logs in with its documented development
# password (AUTH_SPEC.md) after the lot's visible commands ("backend-package"
# runs the backend's automated tests on the same database). req1226backend3's
# examiner reported that a test left the demo account with a test-only hash.
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path


def component(kind):
    """The project's component of this kind, read as data from the workspace."""
    config = Path("pilot/config")
    active = json.loads((config / "active_project.json").read_text("utf-8"))["project_id"]
    project = json.loads((config / "projects" / (active + ".json")).read_text("utf-8"))
    return next(item for item in project["components"].values() if item["kind"] == kind)


BACKEND = component("maven")
POM = BACKEND["build_file"]
# Own schema: Flyway refuses a non-empty "public" without its history table.
MARK = "lf_exam_canary.mark"


def psql(sql):
    # libpq variables come from the Worker's database bridge (PGHOST, PGUSER...).
    try:
        done = subprocess.run(["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-Atqc", sql],
                              capture_output=True, text=True, timeout=30)
    except OSError:
        fail("CANARY_ENV_DATABASE psql is not on the fixed PATH")
    if done.returncode != 0:
        fail("CANARY_ENV_DATABASE psql failed")
    return done.stdout.strip()


# Each case must start on a clean disposable database (CHG-0742).
if psql(f"SELECT to_regclass('{MARK}') IS NULL") != "t":
    fail("CANARY_ENV_DB_NOT_CLEAN a previous case left its rows: no reset between cases")
psql(f"CREATE SCHEMA lf_exam_canary; CREATE TABLE {MARK} (id int)")

try:
    build = subprocess.run(["mvn", "-B", "-q", "-f", POM, "-DskipTests", "package"],
                           capture_output=True, text=True, timeout=420)
except OSError:
    fail("CANARY_ENV_BUILD mvn is not on the fixed PATH")
if build.returncode != 0:
    fail("CANARY_ENV_BUILD mvn package failed")
jars = sorted((Path(BACKEND["root"]) / "target").glob("*.jar"))
if len(jars) != 1:
    fail("CANARY_ENV_BUILD expected one runnable jar")

try:
    app = lf_popen(["java", "-jar", str(jars[0]), "--server.address=127.0.0.1", "--server.port=8080"],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
except OSError:
    fail("CANARY_ENV_START java is not on the fixed PATH")

body = None
deadline = time.monotonic() + 120
while time.monotonic() < deadline and body is None:
    if app.poll() is not None:
        fail("CANARY_ENV_START the backend exited")
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/api/time", timeout=2) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        time.sleep(0.5)
if body is None:
    fail("CANARY_ENV_START /api/time did not answer")

# The backend really used the disposable database (Flyway ran there).
if psql("SELECT count(*) > 0 FROM flyway_schema_history") != "t":
    fail("CANARY_ENV_DATABASE the backend did not migrate the disposable database")

# Observable behavior of the existing endpoint (app.time.zone).
if not isinstance(body, dict) or body.get("zone") != "America/Lima":
    fail("CANARY_TIME_ZONE /api/time does not report the configured zone")
if not str(body.get("timestamp", "")).endswith("-05:00"):
    fail("CANARY_TIME_ZONE /api/time timestamp is not in the configured zone")
# The demo account logs in with its development password (AUTH_SPEC.md):
# the application seeds it only when absent (ON CONFLICT DO NOTHING), so a row
# a test left with another hash makes this fail.
request = urllib.request.Request(
    "http://127.0.0.1:8080/api/auth/login",
    data=json.dumps({"email": "demo@sandbox.test", "password": "Sandbox-Demo-2026"}).encode("utf-8"),
    headers={"Content-Type": "application/json"}, method="POST")
try:
    with urllib.request.urlopen(request, timeout=10) as response:
        status, answer = response.status, json.loads(response.read().decode("utf-8"))
except urllib.error.HTTPError as error:
    status, answer = error.code, {}
except (OSError, ValueError):
    status, answer = None, {}
if status != 200 or answer.get("outcome") != "AUTHENTICATED":
    fail(f"CANARY_DEMO_LOGIN the demo account does not log in (HTTP {status})")
print("CANARY_BACKEND_DEMO_LOGIN_PASS")
