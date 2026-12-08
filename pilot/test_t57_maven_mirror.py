"""T57: every live workflow that runs Maven uses the Central mirror first.

Maven Central rate-limits (HTTP 429) shared GitHub runner IPs; on 16/11 and
19/11 the CI, Worker and exams failed resolving Spring Boot artifacts. The
mirror is written to Maven's *global* settings so it also applies to the
vendored Worker and exams, which run mvn with an isolated, empty HOME.
Central stays as fallback (profile repositories are tried before it).
"""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import yaml

ROOT = Path(__file__).resolve().parents[1]
LIVE = ("ci.yml", "worker-native.yml", "exam-rehearsal.yml", "pg37-evidence.yml", "route-rehearsal.yml")
STEP = "Maven Central mirror with Central fallback (T57)"
MIRROR = "https://maven-central.storage-download.googleapis.com/maven2/"


def _steps(workflow):
    data = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text("utf-8"))
    for name, job in data["jobs"].items():
        yield name, job.get("steps", [])


def _mirror_steps():
    for workflow in LIVE:
        for job, steps in _steps(workflow):
            for step in steps:
                if step.get("name") == STEP:
                    yield workflow, job, step


def test_every_live_java_job_sets_the_mirror_right_after_setup_java():
    for workflow in LIVE:
        for job, steps in _steps(workflow):
            for i, step in enumerate(steps):
                if "actions/setup-java@" in str(step.get("uses", "")):
                    assert steps[i + 1].get("name") == STEP, (workflow, job)


def test_all_mirror_steps_are_identical():
    runs = {step["run"] for _, _, step in _mirror_steps()}
    assert len(runs) == 1
    assert len(list(_mirror_steps())) >= 6


def test_settings_xml_is_valid_and_keeps_central_as_fallback():
    run = next(_mirror_steps())[2]["run"]
    xml = re.search(r"<<'XML'\n(.*?)\nXML\n", run, re.S).group(1)
    root = ET.fromstring(xml)
    ns = {"m": "http://maven.apache.org/SETTINGS/1.2.0"}
    urls = [e.text for e in root.iterfind(".//m:url", ns)]
    assert urls == [MIRROR, MIRROR]  # repositories + pluginRepositories
    # No <mirrors>: a mirrorOf=central would remove the Central fallback.
    assert root.find("m:mirrors", ns) is None
    assert [e.text for e in root.iterfind(".//m:activeProfile", ns)] == ["lf-maven-mirror"]
    assert all(e.text == "false" for e in root.iterfind(".//m:snapshots/m:enabled", ns))


# CHG-0787: the same five blocks turn Maven Resolver's prefixes filter off
# (it fetched .meta/prefixes-* and slept on 429 retries). Maven 3.10.2 copies
# active settings-profile <properties> into the resolver configuration, so it
# also reaches mvn under env -i with an empty HOME (Worker, exams).
PREFIXES_OFF = "aether.remoteRepositoryFilter.prefixes"


def _xml(text):
    return re.search(r"<<'XML'\n(.*?)\nXML\n", text, re.S).group(1)


def _normalized(xml):
    return "\n".join(line.strip() for line in xml.splitlines())


def test_settings_turn_the_prefixes_filter_off_in_the_mirror_profile():
    root = ET.fromstring(_xml(next(_mirror_steps())[2]["run"]))
    ns = {"m": "http://maven.apache.org/SETTINGS/1.2.0"}
    profile = root.find("m:profiles/m:profile", ns)
    assert profile.find("m:id", ns).text == "lf-maven-mirror"
    assert profile.find(f"m:properties/m:{PREFIXES_OFF}", ns).text == "false"
    assert len(profile.find("m:properties", ns)) == 1


def test_examiner_env_writes_the_same_settings_as_the_workflows():
    script = (ROOT / "pilot/orchestrator/examiner_env.sh").read_text("utf-8")
    workflow = _xml(next(_mirror_steps())[2]["run"])
    assert _normalized(_xml(script)) == _normalized(workflow)


def test_ci_maven_args_keep_retries_and_turn_the_prefixes_filter_off():
    data = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text("utf-8"))
    args = data["env"]["MAVEN_ARGS"].split()
    assert "-Daether.transport.http.retryHandler.count=6" in args
    assert "-Daether.transport.http.retryHandler.interval=10000" in args
    assert "-Daether.transport.http.retryHandler.serviceUnavailable=429,503" in args
    assert f"-D{PREFIXES_OFF}=false" in args


def test_maven_cache_is_saved_only_from_a_push_to_main():
    # CHG-0787: a PR (candidate code) or a dispatch only restores ~/.m2; only a
    # green push to main writes it. setup-java's cache: maven saved on any event.
    for workflow in LIVE:
        for job, steps in _steps(workflow):
            for step in steps:
                uses = str(step.get("uses", ""))
                assert (step.get("with") or {}).get("cache") != "maven", (workflow, job)
                assert not uses.startswith("actions/cache@"), (workflow, job)
                if uses.startswith(("actions/cache/restore@", "actions/cache/save@")):
                    assert re.fullmatch(r"actions/cache/(restore|save)@[0-9a-f]{40}", uses), (workflow, job)
                    paths = step["with"]["path"].split()
                    assert paths[0] == "~/.m2/repository" and "!~/.m2/repository/lf" in paths
                if uses.startswith("actions/cache/save@"):
                    assert step["if"].startswith(
                        "github.event_name == 'push' && github.ref == 'refs/heads/main'"), (workflow, job)
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    assert not any("actions/cache" in str(s.get("uses", "")) for s in jobs["examiner-canary"]["steps"])
