"""Quarkus canary (CHG-1117), informative: can today's exam machinery
(publish_exam.rehearse, unchanged) examine Quarkus code?

It is a pretend exam that runs apart from everything else: no request uses
it, it blocks nobody, it never touches pilot/holdouts/ and uses no key. The
code comes from a clone of the product repository at the one commit pinned in
fixtures/quarkus_canary/source.json (public repository, no token); the clone
is checked (origin and HEAD) before anything runs.

Two cases, separate from the three canaries of exam_canary.py (unchanged):
  BACKEND  build core, start it, /api/q/health and GET /api/info; mutants: the
           answer of /api/info, and a domain class importing jakarta.ws.rs
           (only the layer rule of the product's architecture test fails).
  DATA     V1 with Flyway 11, the table, the rollback U1, V1 again; mutant: a
           U1 that leaves V1 in Flyway's history.

Each case first runs the route's real path. When that path stops at a point
hard-wired to the sandbox's Spring project (see FINDINGS), the case is run a
second time with only that point left out, and reported as DIAGNOSTIC: it
says whether the rest of the machinery could examine Quarkus. A diagnostic is
never EXAM_READY_TO_PUBLISH and never turns the verdict green.

    python3 -m pilot.orchestrator.exam_canary_quarkus --fetch DIR   # clone + check
    lf-python -m pilot.workflow_entrypoint pilot/orchestrator/exam_canary_quarkus.py \
        --worktree DIR --python /usr/local/bin/lf-python
    exit 0 the canary ran (verdict in QUARKUS_CANARY_VERDICT); 1 the source or
    the run itself is broken (never a finding about Quarkus).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "quarkus_canary"
SOURCE = FIXTURES / "source.json"
SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
COMMAND_CAP_SECONDS = 900          # one visible or hidden command
STEP_CAP_SECONDS = 35 * 60         # publish_exam.WORKER_STEP_BUDGET_SECONDS
SETTINGS = ".github/maven/settings.xml"

# The visible commands this canary examines. Written here by hand: E3 A2
# (CHG-1119) makes the generator produce a Quarkus lot's commands from the
# profile (generator_today, below); A3 puts them on the examiner's real path.
MVN = ["mvn", "-B", "-q", "-s", SETTINGS, "-f", "core/pom.xml"]
CASES = {
    "BACKEND": {
        "request": "req-990011", "task": "req990011backend1", "lot": "L-QCANARY-BACKEND",
        "area": "BACKEND",
        "write_paths": ["core/src/main/java/pe/saly/core/InfoResource.java",
                        "core/src/main/java/pe/saly/core/canary/domain/CanaryProbe.java"],
        # verify: tests (OpenAPI contract, health without a database, the
        # migration cycle, ArchUnit) and Spotless, as the product's CI.
        "visible": [{"name": "quarkus-core-verify", "argv": [*MVN, "verify"],
                     "timeout_seconds": COMMAND_CAP_SECONDS, "max_output_bytes": 16000}],
    },
    "DATA": {
        "request": "req-990012", "task": "req990012data1", "lot": "L-QCANARY-DATA",
        "area": "DATA",
        "write_paths": ["core/src/main/resources/db/migration/V1__init.sql",
                        "core/src/main/resources/db/rollback/U1__init.sql"],
        "visible": [{"name": "quarkus-core-migration-cycle",
                     "argv": [*MVN, "-Dtest=MigrationCycleTest",
                              "-Dsurefire.failIfNoSpecifiedTests=false", "test"],
                     "timeout_seconds": COMMAND_CAP_SECONDS, "max_output_bytes": 16000}],
    },
}

# The failure code each mutant must end with: the answer of /api/info, ONLY
# the layer rule of the product's architecture test, and the rollback.
EXPECTED_CODES = {
    "BACKEND": {"info-name": "CANARY_Q_INFO", "arch-domain-jakarta": "CANARY_Q_ARCH_LAYER"},
    "DATA": {"rollback-keeps-history": "CANARY_Q_DATA_ROLLBACK"},
}

# Points of today's code that are hard-wired to the sandbox's Spring project.
# Each names the file, what it does today and what it should read from the
# project's profile instead (the E3 list). `neutralize` leaves out exactly
# that point for the DIAGNOSTIC run; nothing here changes those files.
FINDINGS = {
    "std-be-05-spotless-check": {
        "file": "pilot/worker_v08/register_task_context.py", "function": "format_command",
        "today": "every BACKEND lot gets mvn -f <sandbox BACKEND build_file> spotless:check "
                 "(until CHG-1120: format_command now reads the profile)",
        "profile": "the product component's build file, Maven settings (-s) and its format goal",
        "via": "pilot/orchestrator/publish_exam.py standards_commands",
    },
}


def source() -> dict:
    data = json.loads(SOURCE.read_text("utf-8"))
    if data.get("schema_version") != "LF_QUARKUS_CANARY_SOURCE_V1" \
            or not isinstance(data.get("repo"), str) or REPO.fullmatch(data["repo"]) is None \
            or not isinstance(data.get("commit_sha"), str) or SHA.fullmatch(data["commit_sha"]) is None:
        raise SystemExit("QUARKUS_CANARY_SOURCE_INVALID")
    return data


def _git(dest: Path, *args: str) -> str:
    # No credential of this job reaches the clone: no global or system git
    # config (where a checkout could leave a token), no prompt.
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(dest.parent),
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
           "LANG": "C.UTF-8"}
    for key in ("HTTPS_PROXY", "https_proxy", "SSL_CERT_FILE", "GIT_SSL_CAINFO"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return subprocess.run(["git", "-C", str(dest), *args], check=True, capture_output=True,
                          text=True, timeout=300, env=env).stdout.strip()


def url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def fetch(dest: Path) -> dict:
    """Clone the pinned commit into an empty `dest`, then verify it."""
    data = source()
    dest.mkdir(parents=True, exist_ok=False)
    _git(dest, "init", "-q")
    _git(dest, "remote", "add", "origin", url(data["repo"]))
    _git(dest, "fetch", "-q", "--depth=1", "origin", data["commit_sha"])
    _git(dest, "checkout", "-q", "--detach", "FETCH_HEAD")
    return verify(dest)


def verify(dest: Path) -> dict:
    """The clone is of the pinned repository at the pinned commit, clean."""
    data = source()
    origin = _git(dest, "remote", "get-url", "origin")
    head = _git(dest, "rev-parse", "HEAD")
    dirty = _git(dest, "status", "--porcelain")
    if origin.lower() != url(data["repo"]).lower():
        raise SystemExit("QUARKUS_CANARY_SOURCE_MISMATCH:origin")
    if head != data["commit_sha"]:
        raise SystemExit("QUARKUS_CANARY_SOURCE_MISMATCH:head")
    if dirty:
        raise SystemExit("QUARKUS_CANARY_SOURCE_MISMATCH:dirty")
    return {"repo": data["repo"], "commit_sha": head}


def write_request(data_root: Path, case: dict) -> None:
    """lots.json, chain_plan.json and the lot template, as exam_canary does,
    with the hand-written Quarkus visible commands of CASES."""
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=data_root) / case["request"]
    template = folder / "templates" / f"{case['task']}.task.json"
    template.parent.mkdir(parents=True)
    lot = {"id": case["lot"], "area": case["area"], "write_paths": case["write_paths"],
           "requirement_ids": []}
    (folder / "lots.json").write_text(json.dumps({"lots": [lot]}), "utf-8")
    (folder / "chain_plan.json").write_text(json.dumps({
        "request_id": case["request"],
        "bindings": [{"lot_id": case["lot"], "task_name": case["task"],
                      "template_path": template.relative_to(data_root).as_posix()}]}), "utf-8")
    template.write_text(json.dumps({"task_spec": {
        "write_path_patterns": case["write_paths"],
        "acceptance_commands": case["visible"]}}), "utf-8")


def generator_probe(area: str, paths: list[str], *, raw: bool = False) -> dict:
    """What the route's own generator gives a Quarkus lot (E3 evidence). CHG-1119
    (A2): the generator reads the test profile fixtures/quarkus_canary/project.json
    (project "quarkus-canary"); DATA shows the "V2" commands and the code of the
    "V3" Flyway restart, which a component with its own commands has not yet."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    from pilot.orchestrator.generate_chain import acceptance
    profile = json.loads((FIXTURES / "project.json").read_text("utf-8"))

    def run(**extra) -> dict:
        try:
            commands = acceptance(area, paths, has_contract=True, project=profile["project_id"], **extra)
        except Exception as exc:  # the finding is the refusal itself
            return {"blocked": str(exc).split("\n")[0][:200]}
        return {"commands": [{"name": c["name"], "argv": " ".join(c["argv"])} for c in commands],
                "raw": commands}
    with active_profile():
        if area != "DATA":
            found = run()
        else:
            found = run(data_chain=[])
            found["flyway_restart"] = run(data_chain=[], data_flyway=True)
    if not raw:
        found.pop("raw", None)
        found.get("flyway_restart", {}).pop("raw", None)
    return found


def _finding(status: str, seen: list[dict]) -> str | None:
    if status.startswith("EXAM_REFERENCE_FAILS_VISIBLE"):
        for name in FINDINGS:
            if name in status or (seen and name in " ".join(map(str, seen[-1]["argv"]))):
                return name
    return None


@contextlib.contextmanager
def active_profile():
    """The test profile's components (fixtures/quarkus_canary/project.json)
    in place of the active project's, for this process only: what E2 will do
    with LF_ACTIVE_PROJECT for the real product profile. The storage (data
    root, request folders) stays the active project's, read from its file."""
    from pilot.config import project_config as pc
    profile = json.loads((FIXTURES / "project.json").read_text("utf-8"))
    pc.validate(profile)
    name = profile["project_id"]
    real_config = pc._repo_config
    pc._repo_config = lambda project=None: (json.loads(json.dumps(profile))
                                            if project in (None, name) else real_config(project))
    try:
        yield profile
    finally:
        pc._repo_config = real_config


def rehearse(name: str, worktree: Path, python: str, *, leave_out: str | None = None,
             prepare: bool = True) -> dict:
    from pilot.orchestrator import exam_canary as ec
    from pilot.orchestrator import publish_exam as pe
    from pilot.orchestrator.exam_convention_v2 import exit_map
    case = CASES[name]
    cases: dict = {}
    started = time.monotonic()
    events: list[dict] = []
    seen: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="lf-quarkus-canary-") as tmp:
        data_root = Path(tmp) / "data"
        write_request(data_root, case)
        reference = Path(tmp) / "ref"   # the pinned commit, unchanged
        reference.mkdir()
        args = SimpleNamespace(
            task=case["task"], request=case["request"],
            script=FIXTURES / name.lower() / "exam.py", trace=FIXTURES / name.lower() / "trace.json",
            family="quarkus-" + name.lower(), version="canary", name="holdout", timeout=600,
            max_output=8000, worktree=worktree, reference=reference,
            mutants=FIXTURES / name.lower() / "mut", python=python)
        saved = (pe.VISIBLE_DIAGNOSTIC, pe.CLEANUP_DIAGNOSTIC, pe.standards_commands,
                 os.environ.get("MAVEN_ARGS"))
        pe.VISIBLE_DIAGNOSTIC = lambda argv, ended, tail: seen.append(
            {"argv": argv, "ended": ended, "tail": tail})

        def on_event(event: dict) -> None:
            events.append(event)
            print(ec.timeline_line("quarkus-" + name, time.monotonic() - started, event),
                  file=sys.stderr, flush=True)
        pe.CLEANUP_DIAGNOSTIC = on_event
        os.environ["MAVEN_ARGS"] = " ".join(filter(None, (saved[3], *ec.MAVEN_TRACE_ARGS)))
        if leave_out == "std-be-05-spotless-check":
            pe.standards_commands = lambda folder, task, commands: []
        prepared: list = []
        pe.CACHE_DIAGNOSTIC = prepared.extend
        # The empty-cache finding (CHG-1117) is kept apart: there publish_exam's
        # own preparation (CHG-1120) is switched off, as for a profile without
        # prepare_cache; with "prepared" it runs, as for a real lot.
        real_prepare = pe.prepare_lot_cache
        if not prepare:
            pe.prepare_lot_cache = lambda *a, **k: []
        try:
            # CHG-1120 (E3 A3): the real path. The lot's project is the test
            # profile, so publish_exam's own STD-BE-05 command and cache
            # preparation come from core's commands (not a substitute).
            with active_profile():
                _, results, _ = pe.rehearse(data_root, args, True)
            status, killed = "EXAM_READY_TO_PUBLISH", len(results) - 1
            # Which failure code each case ended with (the fixtures are public).
            codes = {str(exit_code): code for code, exit_code in
                     exit_map(args.script.read_text("utf-8")).items()}
            cases = {label: (codes.get(str(result[2]), result[1]) if result[0] != "PASS" else "PASS")
                     for label, result in results.items()}
        except pe.ExamBlocked as exc:
            status, killed = str(exc), None
        finally:
            pe.VISIBLE_DIAGNOSTIC, pe.CLEANUP_DIAGNOSTIC, pe.standards_commands = saved[:3]
            pe.CACHE_DIAGNOSTIC = None
            pe.prepare_lot_cache = real_prepare
            if saved[3] is None:
                os.environ.pop("MAVEN_ARGS", None)
            else:
                os.environ["MAVEN_ARGS"] = saved[3]
    commands = [{"event": e["event"], "seconds": e.get("seconds"),
                 "what": (e.get("reason") if e["event"] == "oracle" else
                          " ".join(map(str, e.get("argv") or []))[-80:])}
                for e in events if e.get("event") in ("visible", "oracle")]
    longest = max((c["seconds"] or 0 for c in commands), default=0)
    outcome = {"canary": "QUARKUS_" + name, "status": status,
               "seconds": round(time.monotonic() - started), "commands": commands,
               "longest_command_seconds": round(longest, 1),
               "over_command_cap": longest > COMMAND_CAP_SECONDS,
               "over_step_cap": time.monotonic() - started > STEP_CAP_SECONDS}
    if killed is not None:
        outcome["mutants_killed"] = killed
        outcome["cases"] = cases
        outcome["mutants_as_expected"] = {
            label: cases.get(label) == code for label, code in EXPECTED_CODES[name].items()}
    if seen and status.startswith("EXAM_REFERENCE_FAILS_VISIBLE"):
        outcome["visible_failed"] = {"argv": " ".join(map(str, seen[-1]["argv"])),
                                     "ended": seen[-1]["ended"],
                                     "tail": ec.sanitize_lines(seen[-1]["tail"] or "", 25)}
    outcome["cache_prepared"] = prepared
    finding = _finding(status, seen)
    if finding:
        outcome["finding"] = finding
    return outcome


# CHG-1120: whether publish_exam's own cache preparation runs (main() sets it
# from --cache: off for "empty", the CHG-1117 finding kept apart).
PREPARE = True


def run(name: str, worktree: Path, python: str) -> dict:
    prepare = PREPARE
    outcome = rehearse(name, worktree, python, prepare=prepare)
    outcome["generator_today"] = generator_probe(CASES[name]["area"], CASES[name]["write_paths"])
    if outcome.get("finding") and outcome["status"] != "EXAM_READY_TO_PUBLISH":
        diagnostic = rehearse(name, worktree, python, leave_out=outcome["finding"], prepare=prepare)
        diagnostic["canary"] += "_DIAGNOSTIC"
        diagnostic["left_out"] = outcome["finding"]
        diagnostic["note"] = "DIAGNOSTIC_ONLY: never EXAM_READY; one hard-wired point left out"
        outcome["diagnostic"] = diagnostic
    return outcome


# Artifact origins with an empty cache and an isolated HOME (as every command
# of the vendor executor gets): "global" is the T57 settings that
# examiner_env.sh installs in Maven's conf/ (what the Worker has today);
# "explicit" adds the product's mirror settings with -s and an explicit path.
# Every row runs on its own copy of the clone's git-tracked files (no
# core/target: a target left by another row's local repository breaks
# Quarkus's test bootstrap) and its own empty local repository.
MEASURE_GOALS = {
    "verify": ["verify"],
    "flyway-migrate": ["org.flywaydb:flyway-maven-plugin:11.20.3:migrate"],
    "package": ["-DskipTests", "package"],
}
MEASURE_PLAN = (
    ("global", "verify", ()), ("global", "flyway-migrate", ()),
    ("explicit", "verify", ()), ("explicit", "flyway-migrate", ()),
    # Output size under the visible commands' flags: the vendor executor
    # stops a command past max_output_bytes (16000 in CASES).
    ("explicit", "package", ("-q",)),
    ("explicit", "verify", ("-q",)),
    ("explicit", "verify", ("-q", "-ntp")),
)
DOWNLOADED = re.compile(r"Downloaded from ([A-Za-z0-9._-]+): ")
TRANSFER_LINE = re.compile(r"^(?:\[INFO\] )?Download(?:ing|ed) from ", re.MULTILINE)
RESOLVER_LINE = re.compile(r"DefaultArtifactResolver")


def tracked_copy(worktree: Path, dest: Path) -> Path:
    """The clone's git-tracked files only, as publish_exam.clean_copy."""
    from pilot.orchestrator.publish_exam import clean_copy
    dest.mkdir(parents=True)
    return clean_copy(worktree, dest)


def _maven_env(home: Path) -> dict:
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8", "CI": "true"}
    for key in ("DB_URL", "DB_USERNAME", "DB_PASSWORD", "JAVA_HOME"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    env.update({"FLYWAY_URL": env.get("DB_URL", ""), "FLYWAY_USER": env.get("DB_USERNAME", ""),
                "FLYWAY_PASSWORD": env.get("DB_PASSWORD", ""),
                "FLYWAY_LOCATIONS": "filesystem:core/src/main/resources/db/migration"})
    return env


def _reset_database(env: dict) -> None:
    subprocess.run(["psql", "-X", "-w", "-qAtc", "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public"],
                   env={**env, **_pg(env)}, capture_output=True, timeout=60)


def _maven(command: list[str], cwd: Path, env: dict) -> tuple[object, str, float]:
    started = time.monotonic()
    try:
        done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                              timeout=COMMAND_CAP_SECONDS)
        code, output = done.returncode, done.stdout + done.stderr
    except subprocess.TimeoutExpired as exc:
        code, output = "TIMEOUT", str(exc.stdout or "")
    return code, output, round(time.monotonic() - started, 1)


def _row(code, output: str, seconds: float, **fields) -> dict:
    from pilot.orchestrator.exam_canary import sanitize_lines
    origins: dict[str, int] = {}
    for repo in DOWNLOADED.findall(output):
        origins[repo] = origins.get(repo, 0) + 1
    return {**fields, "exit": code, "seconds": seconds, "output_bytes": len(output.encode("utf-8")),
            "transfer_lines": len(TRANSFER_LINE.findall(output)),
            "resolver_warning_lines": len(RESOLVER_LINE.findall(output)),
            "downloaded": origins, "central": origins.get("central", 0),
            "mirror": sum(n for repo, n in origins.items() if repo != "central"),
            "tail": sanitize_lines(output, 25) if code != 0 else []}


def measure(worktree: Path) -> list[dict]:
    rows = []
    for mode, goal, flags in MEASURE_PLAN:
        with tempfile.TemporaryDirectory(prefix="lf-quarkus-measure-") as tmp:
            work = tracked_copy(worktree, Path(tmp) / "work")
            home = Path(tmp) / "home"
            home.mkdir()
            env = _maven_env(home)
            _reset_database(env)   # every row starts on an empty disposable database
            settings = ["-s", SETTINGS] if mode == "explicit" else []
            # An empty HOME does not empty Maven's cache: Java takes user.home
            # from the system account, not from $HOME (java_user_home()), so
            # each row gets its own empty local repository.
            command = ["mvn", "-B", *flags, *settings, "-Dmaven.repo.local=" + str(Path(tmp) / "repo"),
                       "-f", "core/pom.xml", *MEASURE_GOALS[goal]]
            target_before = (work / "core" / "target").exists()
            code, output, seconds = _maven(command, work, env)
            rows.append(_row(code, output, seconds, mode=mode, goal=goal, flags=" ".join(flags),
                             target_before=target_before))
    return rows


def prepare_cache(dest: Path) -> list[dict]:
    """Fill the runner's shared Maven cache (the account's ~/.m2, which every
    command of the vendor executor reads) from a SEPARATE clone, with the
    goals the visible and hidden commands run. The clone that is examined is
    never built here, so it gets no target/."""
    info = fetch(dest)
    rows = []
    with tempfile.TemporaryDirectory(prefix="lf-quarkus-prepare-") as tmp:
        env = _maven_env(Path(tmp))
        for goal in ("verify", "flyway-migrate"):
            _reset_database(env)
            code, output, seconds = _maven(["mvn", "-B", "-q", "-s", SETTINGS, "-f", "core/pom.xml",
                                            *MEASURE_GOALS[goal]], dest, env)
            rows.append(_row(code, output, seconds, mode="explicit", goal=goal, flags="-q",
                             clone=info["commit_sha"]))
        _reset_database(env)
    return rows


def java_user_home() -> str:
    """Java's user.home under the vendor executor's environment (empty HOME)."""
    with tempfile.TemporaryDirectory(prefix="lf-quarkus-home-") as tmp:
        done = subprocess.run(["java", "-XshowSettings:properties", "-version"],
                              env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": tmp, "LANG": "C.UTF-8"},
                              capture_output=True, text=True, timeout=60)
    match = re.search(r"^\s*user\.home = (.*)$", done.stderr, re.MULTILINE)
    return match.group(1).strip() if match else "unknown"


def _pg(env: dict) -> dict:
    match = re.fullmatch(r"jdbc:postgresql://([0-9.]+):([0-9]+)/([A-Za-z0-9_-]+)", env.get("DB_URL", ""))
    if match is None:
        return {}
    return {"PGHOST": match.group(1), "PGPORT": match.group(2), "PGDATABASE": match.group(3),
            "PGUSER": env.get("DB_USERNAME", ""), "PGPASSWORD": env.get("DB_PASSWORD", "")}


# CHG-1119 (E3 A2): the generated BACKEND commands of core, run by the vendor
# runner itself (one session per command, its group killed on TIMEOUT, nothing
# after the first failure), with the product's real quarkus-run.jar.
PROBE = """
import json, os, sys, time, urllib.request
mode, url = sys.argv[1], sys.argv[2]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
state = f"/tmp/lf-component-service-{os.getuid()}/8080/service.json"
open("seen.pid", "w").write(str(json.load(open(state))["service_pid"]))
info = json.loads(opener.open("http://127.0.0.1:8080/api/info", timeout=10).read())
spec = json.loads(opener.open(url, timeout=10).read())
print(json.dumps({"info": info, "openapi_has_info": "/api/info" in spec.get("paths", {})}))
if info.get("service") != "core" or "/api/info" not in spec.get("paths", {}):
    sys.exit(1)
if mode == "fail":
    sys.exit(1)
if mode == "hang":
    time.sleep(3600)
"""


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


def _port_8080_open() -> bool:
    import socket
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", 8080)) == 0


def _gone_after(pid: int, within: float) -> float | None:
    """Seconds until the service process and its port are gone, or None."""
    begun = time.monotonic()
    while time.monotonic() - begun < within:
        if not _pid_alive(pid) and not _port_8080_open():
            return round(time.monotonic() - begun, 1)
        time.sleep(0.5)
    return None


def service_lifecycle(worktree: Path) -> list[dict]:
    vendor = str(ROOT / "vendor/programming-agent/src")
    if vendor not in sys.path:
        sys.path.insert(0, vendor)
    from programming_agent_runner.worker_commands import run_acceptance_suite
    from programming_agent_runner.worker_spec import AcceptanceCommand
    generated = generator_probe("BACKEND", CASES["BACKEND"]["write_paths"], raw=True)["raw"]
    package, start, contract, stop = generated
    url = contract["argv"][-1]

    def cmd(item: dict, argv=None, timeout=None) -> AcceptanceCommand:
        return AcceptanceCommand(item["name"], tuple(argv or item["argv"]),
                                 timeout or item["timeout_seconds"], item["max_output_bytes"])

    def lease(item: dict, seconds: int) -> AcceptanceCommand:
        argv = list(item["argv"])
        argv[argv.index("--lease") + 1] = str(seconds)
        return cmd(item, argv)

    def probe(mode: str, timeout: int = 60) -> AcceptanceCommand:
        return AcceptanceCommand("backend-contract-probe", ("lf-python", "probe.py", mode, url), timeout, 16000)

    def summary(results) -> list:
        out = []
        for r in results:
            last = (r.stdout.strip().splitlines() or [""])[-1]
            try:
                status = json.loads(last).get("status")
            except ValueError:
                status = None
            out.append({"name": r.name, "status": r.status, "reason": r.reason,
                        "service": status, "seconds": round(r.duration_ms / 1000, 1)})
        return out

    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="lf-quarkus-service-") as tmp:
        base = tracked_copy(worktree, Path(tmp) / "base")
        tool = base / "pilot/orchestrator"
        tool.mkdir(parents=True)
        shutil.copy(ROOT / "pilot/orchestrator/component_service.py", tool / "component_service.py")
        (base / "probe.py").write_text(PROBE, "utf-8")
        begun = time.monotonic()
        built = subprocess.run(package["argv"], cwd=base, env=_maven_env(Path(tmp) / "home"),
                               capture_output=True, text=True, timeout=COMMAND_CAP_SECONDS)
        rows.append({"case": "package", "argv": " ".join(package["argv"]), "exit": built.returncode,
                     "seconds": round(time.monotonic() - begun, 1),
                     "jar": (base / "core/target/quarkus-app/quarkus-run.jar").is_file()})
        if built.returncode != 0:
            rows[-1]["tail"] = (built.stdout + built.stderr)[-1500:]
            return rows

        def workspace(name: str) -> Path:
            dest = Path(tmp) / name
            shutil.copytree(base, dest, symlinks=True)
            return dest

        def seen(ws: Path) -> int | None:
            try:
                return int((ws / "seen.pid").read_text())
            except (OSError, ValueError):
                return None

        # 1. the next command passes; stop ends the service.
        ws = workspace("passes")
        results = run_acceptance_suite(ws, (cmd(start), probe("ok"), cmd(stop)))
        pid = seen(ws)
        gone = _gone_after(pid, 15) if pid else None
        rows.append({"case": "next_command_passes", "commands": summary(results), "service_pid_seen": bool(pid),
                     "gone_seconds_after_stop": gone,
                     "as_expected": [r.status for r in results] == ["PASS"] * 3 and gone is not None})
        # 2. the next command fails: the runner never runs stop; the lease ends it.
        for case, mode, timeout in (("next_command_fails", "fail", 60), ("next_command_times_out", "hang", 10)):
            ws = workspace(case)
            results = run_acceptance_suite(ws, (lease(start, 30), probe(mode, timeout), cmd(stop)))
            pid = seen(ws)
            alive = bool(pid) and _pid_alive(pid)
            gone = _gone_after(pid, 30 + 30) if pid else None
            rows.append({"case": case, "lease": 30, "commands": summary(results),
                         "alive_after_failure": alive, "gone_seconds_after_failure": gone,
                         "as_expected": len(results) == 2 and results[0].status == "PASS"
                         and results[1].reason == ("EXIT_NONZERO" if mode == "fail" else "TIMEOUT")
                         and alive and gone is not None})
        # 3. the workspace disappears (the Worker removes its temporary directory).
        ws = workspace("workspace_gone")
        results = run_acceptance_suite(ws, (lease(start, 900), probe("fail")))
        pid = seen(ws)
        alive = bool(pid) and _pid_alive(pid)
        shutil.rmtree(ws)
        gone = _gone_after(pid, 30) if pid else None
        rows.append({"case": "workspace_removed", "lease": 900, "commands": summary(results),
                     "alive_before_removal": alive, "gone_seconds_after_removal": gone,
                     "as_expected": alive and gone is not None})
        # 4. a later attempt in another workspace takes the port over.
        old_ws = workspace("attempt_1")
        run_acceptance_suite(old_ws, (lease(start, 900), probe("fail")))
        old = seen(old_ws)
        new_ws = workspace("attempt_2")
        results = run_acceptance_suite(new_ws, (cmd(start), probe("ok"), cmd(stop)))
        new = seen(new_ws)
        took = json.loads((results[0].stdout.strip().splitlines() or ["{}"])[-1]).get("took_over")
        gone = _gone_after(new, 15) if new else None
        rows.append({"case": "next_attempt_takes_over", "commands": summary(results), "took_over": took,
                     "old_service_gone": bool(old) and not _pid_alive(old), "gone_seconds_after_stop": gone,
                     "as_expected": [r.status for r in results] == ["PASS"] * 3 and took is True
                     and bool(old) and not _pid_alive(old) and gone is not None})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", type=Path, metavar="DIR",
                        help="clone the pinned commit into DIR (must not exist) and verify it")
    parser.add_argument("--worktree", type=Path, help="a verified clone (--fetch)")
    parser.add_argument("--measure", action="store_true",
                        help="only count Maven artifacts by origin (cold cache, isolated HOME)")
    parser.add_argument("--prepare-cache", type=Path, metavar="DIR",
                        help="fill the shared Maven cache from a separate clone in DIR (must not exist)")
    parser.add_argument("--cache", choices=("empty", "prepared"), default="empty",
                        help="label of the Maven cache the cases run with (kept apart in the verdict)")
    parser.add_argument("--area", type=str.upper, choices=(*CASES, "ALL"), default="ALL")
    parser.add_argument("--python", default="/usr/local/bin/lf-python")
    parser.add_argument("--service-lifecycle", action="store_true",
                        help="CHG-1119: core's generated BACKEND commands through the vendor runner")
    args = parser.parse_args()
    if args.fetch:
        print(json.dumps(fetch(args.fetch), sort_keys=True))
        return 0
    if args.prepare_cache:
        for row in prepare_cache(args.prepare_cache):
            print(json.dumps({"prepare": row}, sort_keys=True), flush=True)
        return 0
    if args.worktree is None:
        parser.error("--worktree, --fetch or --prepare-cache")
    print(json.dumps({"source": verify(args.worktree)}, sort_keys=True), flush=True)
    if args.service_lifecycle:
        rows = service_lifecycle(args.worktree)
        for row in rows:
            print(json.dumps({"lifecycle": row}, sort_keys=True), flush=True)
        cases = [r for r in rows if r["case"] != "package"]
        ok = len(cases) == 5 and all(r["as_expected"] for r in cases)
        print("QUARKUS_SERVICE_LIFECYCLE:" + ("OK" if ok else "FINDING") + ":"
              + ",".join(r["case"] + "=" + str(r.get("as_expected", r.get("exit"))) for r in rows))
        return 0
    if args.measure:
        home = java_user_home()
        version = subprocess.run(["mvn", "-v"], capture_output=True, text=True, timeout=60,
                                 env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp"}).stdout
        print(json.dumps({"java_user_home_with_empty_HOME": home,
                          "maven": next((l for l in version.splitlines() if l.startswith("Apache Maven")), "?"),
                          "maven_cache_there": (Path(home) / ".m2" / "repository").is_dir()},
                         sort_keys=True), flush=True)
        for row in measure(args.worktree):
            print(json.dumps({"measure": row}, sort_keys=True), flush=True)
        return 0
    names = list(CASES) if args.area == "ALL" else [args.area]
    verdicts = []
    for name in names:
        target = (args.worktree / "core" / "target").exists()
        global PREPARE
        PREPARE = args.cache == "prepared"
        outcome = {**run(name, args.worktree, args.python), "cache": args.cache,
                   "examined_clone_has_target": target}
        print(json.dumps(outcome, sort_keys=True), flush=True)
        verdicts.append(name + "=" + outcome["status"].split(":", 1)[0]
                        + (":" + outcome["finding"] if outcome.get("finding") else ""))
    ready = all(v.endswith("=EXAM_READY_TO_PUBLISH") for v in verdicts)
    print("QUARKUS_CANARY_VERDICT:" + args.cache + ":" + ("READY" if ready else "NOT_READY") + ":"
          + ",".join(verdicts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
