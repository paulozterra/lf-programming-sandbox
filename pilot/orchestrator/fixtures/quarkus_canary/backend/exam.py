# Quarkus canary, BACKEND (CHG-1117). Not an exam of any request: it runs
# through publish_exam.py like a real hidden exam (convention v2, vendor
# executor, fixed PATH, empty HOME, disposable database) on a clone of the
# product repository (pilot/orchestrator/fixtures/quarkus_canary/source.json),
# to learn whether today's exam machinery can examine Quarkus code.
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

POM = "core/pom.xml"
# The product's own mirror settings, by explicit path: the Worker's HOME is
# empty, so user settings (~/.m2) do not exist there.
SETTINGS = ".github/maven/settings.xml"
RUNNER = Path("core/target/quarkus-app/quarkus-run.jar")
BASE = "http://127.0.0.1:8080/api"
LAYER_RULE = "domain_sin_quarkus_jakarta_ni_jpa"


def mvn(*args, timeout):
    try:
        return subprocess.run(["mvn", "-B", "-q", "-s", SETTINGS, "-f", POM, *args],
                              capture_output=True, text=True, timeout=timeout)
    except OSError:
        fail("CANARY_Q_ENV_MAVEN mvn is not on the fixed PATH")


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=2) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


build = mvn("-DskipTests", "package", timeout=480)
if build.returncode != 0:
    fail("CANARY_Q_ENV_BUILD mvn package of core failed")
if not RUNNER.is_file():
    fail("CANARY_Q_ENV_BUILD core/target/quarkus-app/quarkus-run.jar is missing")

try:
    app = lf_popen(["java", "-Dquarkus.http.host=127.0.0.1", "-Dquarkus.http.port=8080",
                    "-jar", str(RUNNER)],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
except OSError:
    fail("CANARY_Q_ENV_START java is not on the fixed PATH")

health = None
deadline = time.monotonic() + 120
while time.monotonic() < deadline and health is None:
    if app.poll() is not None:
        fail("CANARY_Q_ENV_START core exited before answering")
    try:
        health = get("/q/health")
    except (OSError, ValueError, urllib.error.URLError):
        time.sleep(0.5)
if health is None:
    fail("CANARY_Q_ENV_START /api/q/health did not answer")
status, body = health
if status != 200 or not isinstance(body, dict) or body.get("status") != "UP":
    fail("CANARY_Q_HEALTH /api/q/health is not 200 UP")

try:
    status, info = get("/info")
except (OSError, ValueError, urllib.error.URLError):
    fail("CANARY_Q_INFO GET /api/info did not answer with JSON")
if status != 200 or info != {"service": "core"}:
    fail("CANARY_Q_INFO GET /api/info does not answer the service name")
app.terminate()
try:
    app.wait(timeout=30)
except subprocess.TimeoutExpired:
    app.kill()

# The product's architecture test on the same tree: it prints one
# ARCH_CORE:<rule>:PASS|FAIL line per rule for the main code.
arch = mvn("-Dtest=ArchitectureTest", "-Dsurefire.failIfNoSpecifiedTests=false", "test", timeout=300)
lines = dict(re.findall(r"^ARCH_CORE:([a-z_]+):(PASS|FAIL)$", arch.stdout, re.MULTILINE))
if not lines:
    fail("CANARY_Q_ENV_ARCH the architecture test printed no ARCH_CORE line")
failed = sorted(rule for rule, verdict in lines.items() if verdict == "FAIL")
if failed == [LAYER_RULE]:
    fail("CANARY_Q_ARCH_LAYER a domain class depends on Quarkus, Jakarta or JPA")
if failed:
    fail("CANARY_Q_ENV_ARCH_OTHER another architecture rule fails")
if arch.returncode != 0:
    fail("CANARY_Q_ENV_ARCH the architecture test failed without a failing rule")
print("CANARY_QUARKUS_BACKEND_PASS")
