"""CHG-1119 (E3 A2): the generator takes each component's commands from the
project profile, and component_service keeps a foreground service alive for
the next visible command and always stops it.

Rule 8: main's generator and this one give the same bytes for every stored
request (pinned main, the data of this checkout). Quarkus: the test profile
pilot/orchestrator/fixtures/quarkus_canary/project.json. The service lifecycle
runs real processes through the vendor runner itself
(worker_commands.run_acceptance_suite: one session per command, the group
killed on TIMEOUT, nothing more after the first failure). No network, no token.
"""
from __future__ import annotations

import contextlib
import json
import re
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import generate_chain  # noqa: E402
from pilot import pinned_repo  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from programming_agent_runner.worker_commands import run_acceptance_suite  # noqa: E402
from programming_agent_runner.worker_spec import AcceptanceCommand, _acceptance_commands  # noqa: E402

# main before E3 (A1 does not touch the generator): the generator of today.
MAIN = "a78a30860a79953122838ff06427d4bd49c690e3"
HELPER = ROOT / "pilot/orchestrator/generator_regeneration.py"
FIXTURE = ROOT / "pilot/orchestrator/fixtures/quarkus_canary/project.json"
TOOL = ROOT / "pilot/orchestrator/component_service.py"


# ---------------------------------------------------------------- rule 8
def _regenerate(code: Path, *options: str) -> tuple[dict, str]:
    done = subprocess.run([sys.executable, str(HELPER), str(code), str(ROOT), *options], cwd=ROOT,
                          capture_output=True, text=True, timeout=600, check=True)
    head, body = done.stdout.split("\n", 1)
    return json.loads(head), body


def _without_groups(value):
    """CHG-1246: the visible suite's commands as they were with one group."""
    if isinstance(value, dict):
        return {k: _without_groups(v) for k, v in value.items()}
    if not isinstance(value, list):
        return value
    kept = [v for v in value if not (isinstance(v, dict) and re.fullmatch(
        "frontend-visible-suite-[2-9]", str(v.get("name"))))]
    return [{**v, "argv": v["argv"][:-2]} if isinstance(v, dict) and v.get("name") == "frontend-visible-suite"
            and v["argv"][-2] == "--group" else _without_groups(v) for v in kept]


def test_every_stored_request_regenerates_the_same_bytes(tmp_path):
    main = pinned_repo.checkout(tmp_path / "main", MAIN, paths=None)
    shutil.copy(HELPER, main / "pilot/orchestrator/generator_regeneration.py")  # same driver
    before_head, before = _regenerate(main)
    after_head, after = _regenerate(ROOT)
    entries = json.loads(after)
    # The groups of the visible suite are the only difference (CHG-1246).
    assert _without_groups(entries) == json.loads(before)
    assert after_head["entries"] == before_head["entries"]
    lots = {k: v for k, v in entries.items() if "/" in k}
    names = {c["name"] for v in lots.values() if isinstance(v, list) for c in v}
    # Coverage that must not vanish silently: the five areas' commands.
    assert len([v for v in lots.values() if isinstance(v, list)]) >= 100
    assert {"backend-package", "backend-start-openapi", "backend-contract-operations",
            "backend-stop-openapi", "frontend-install", "data-rollback-visible",
            "data-flyway-restart-visible", "infra-build", "contract-source-coverage"} <= names
    assert any("templates" in v for k, v in entries.items() if "/" not in k)
    # CHG-1333: with the plans exactly as stored, today's generator writes the
    # same; only the plan's digest follows the mark.
    stored = json.loads(_regenerate(ROOT, "--recorded")[1])
    for value in (*entries.values(), *stored.values()):
        if isinstance(value, dict) and "plan" in value:
            value["plan"].pop("lots_sha256")
    assert stored == entries


def test_only_the_later_contract_mark_is_replaced():
    """CHG-1333: nothing else of a plan is touched, so any other difference
    between the two generators still fails the comparison."""
    from generator_regeneration import LATER_CONTRACT_MARKS, comparable
    assert LATER_CONTRACT_MARKS == {generate_chain.OWN_CONTRACT: "contract_validate"}
    plan = {"lots": [{"id": "SOL-1", "contract_reuse": {"path": "a", "validated_with": mark}}
                     for mark in (generate_chain.OWN_CONTRACT, "contract_validate", "another")] + [{"id": "SOL-2"}]}
    want = json.loads(json.dumps(plan))
    want["lots"][0]["contract_reuse"]["validated_with"] = "contract_validate"
    assert comparable(plan) == want


def test_the_generator_has_no_command_literal_left():
    source = (ROOT / "pilot/orchestrator/generate_chain.py").read_text("utf-8")
    for literal in ('"spring-boot:start"', '"spring-boot:stop"', "/v3/api-docs",
                    '"/rollback/U"', '"-DskipTests","package"'):
        assert literal not in source, literal


# -------------------------------------------------------------- Quarkus
@contextlib.contextmanager
def quarkus_project():
    profile = json.loads(FIXTURE.read_text("utf-8"))
    pc.validate(profile)
    real = pc._repo_config

    def repo_config(project=None):
        return json.loads(json.dumps(profile)) if project == "quarkus-canary" else real(project)
    pc._repo_config = repo_config
    try:
        yield profile
    finally:
        pc._repo_config = real


def test_quarkus_backend_gets_its_own_commands():
    with quarkus_project() as profile:
        got = generate_chain.acceptance("BACKEND", ["core/src/main/java/pe/saly/core/InfoResource.java"],
                                        has_contract=True, project="quarkus-canary")
    commands = profile["components"]["core"]["commands"]
    assert [c["name"] for c in got] == ["backend-package", "backend-start-openapi",
                                        "backend-contract-operations", "backend-stop-openapi"]
    assert got[0]["argv"] == commands["build"]
    assert got[1]["argv"] == ["lf-python", "pilot/orchestrator/component_service.py", "start",
                              "--name", "core", "--port", "8080", "--ready", "http",
                              "--path", "/api/q/health", "--ready-timeout", "120",
                              "--lease", "1260", "--", *commands["service"]["run"]]
    assert got[1]["timeout_seconds"] == 180
    assert got[2]["argv"] == ["lf-python", "pilot/orchestrator/contract_validate.py",
                              "--compare-live", "http://127.0.0.1:8080/api/q/openapi?format=json"]
    assert got[3]["argv"] == ["lf-python", "pilot/orchestrator/component_service.py", "stop",
                              "--name", "core", "--port", "8080"]
    # The lease covers every command after start, stop included.
    assert 1260 == got[2]["timeout_seconds"] + got[3]["timeout_seconds"] + 60
    # Every mvn carries the profile's -s (D2); nothing Spring.
    assert all("-s" in c["argv"] for c in got if c["argv"][0] == "mvn")
    assert "spring-boot" not in json.dumps(got)
    # The vendor Worker's own parser accepts them (argv size, characters, no secret).
    assert [c.argv for c in _acceptance_commands(got)] == [tuple(c["argv"]) for c in got]


def test_quarkus_backend_without_contract_only_packages():
    with quarkus_project() as profile:
        got = generate_chain.acceptance("BACKEND", ["core/src/main/java/pe/saly/core/X.java"],
                                        project="quarkus-canary")
    assert got == [{"name": "backend-package", "argv": profile["components"]["core"]["commands"]["build"],
                    "timeout_seconds": 600, "max_output_bytes": 32000}]


def test_quarkus_data_finds_its_migration_and_rollback():
    paths = ["core/src/main/resources/db/migration/V2__orders.sql",
             "core/src/main/resources/db/rollback/U2__orders.sql"]
    chain = ["core/src/main/resources/db/migration/V1__init.sql"]
    with quarkus_project():
        got = generate_chain.acceptance("DATA", paths, data_chain=chain, project="quarkus-canary")
        assert generate_chain.data_chain_paths(paths, chain, project="quarkus-canary") == (
            paths[0], paths[1], chain)
        # CHG-1149: the Flyway restart ("V3") runs the goal the block declares.
        v3 = generate_chain.acceptance("DATA", paths, data_chain=chain, data_flyway=True,
                                       project="quarkus-canary")
        assert v3[3] == {"name": "data-flyway-restart-visible", "argv": [
            v3[0]["argv"][0], "pilot/orchestrator/data_flyway_restart.py", "--undo", paths[1]],
            "timeout_seconds": 900, "max_output_bytes": v3[3]["max_output_bytes"]}
        # A U<n> outside the declared rollback root is no rollback.
        with pytest.raises(ValueError, match="T3_DATA_MIGRATIONS_MISSING"):
            generate_chain.data_chain_paths(
                [paths[0], "core/src/main/resources/db/other/rollback/U2__orders.sql"], chain,
                project="quarkus-canary")
    assert [c["name"] for c in got] == ["data-classpath-migrations", "data-migration-visible",
                                        "data-rollback-visible"]
    assert got[2]["argv"][-4:] == ["-f", paths[1], "-f", paths[0]]


def test_quarkus_infra_build_comes_from_the_profile():
    with quarkus_project() as profile:
        got = generate_chain.acceptance("INFRA", ["core/pom.xml"], infra_dependencies=[],
                                        project="quarkus-canary")
    assert got[1] == {"name": "infra-build", "argv": profile["components"]["core"]["commands"]["infra_build"],
                      "timeout_seconds": 600, "max_output_bytes": 32000}


def test_a_contract_without_url_is_refused():
    with quarkus_project() as profile:
        profile["components"]["core"]["commands"]["service"]["contract_url"] = None
        real = pc._repo_config
        pc._repo_config = lambda project=None: profile if project == "quarkus-canary" else real(project)
        try:
            with pytest.raises(ValueError, match="T2_CONTRACT_URL_NOT_CONFIGURED"):
                generate_chain.acceptance("BACKEND", ["core/src/main/java/X.java"], has_contract=True,
                                          project="quarkus-canary")
        finally:
            pc._repo_config = real


# ----------------------------------------------------- service lifecycle
SERVICE = textwrap.dedent('''
    import http.server, os, sys, time
    delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0
    mode = sys.argv[3] if len(sys.argv) > 3 else "ok"
    if mode == "exit":
        print("boom: missing configuration", flush=True)
        sys.exit(3)
    time.sleep(delay)
    if mode == "never":
        time.sleep(3600)
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = (str(os.getpid()) if self.path == "/pid" else "UP").encode()
            self.send_response(200 if self.path in ("/health", "/pid") else 404)
            self.end_headers(); self.wfile.write(body)
        def log_message(self, *a): pass
    http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
''')

CHECK = textwrap.dedent('''
    import sys, time, urllib.request
    port, mode = sys.argv[1], sys.argv[2]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    pid = opener.open(f"http://127.0.0.1:{port}/pid", timeout=5).read().decode()
    open("seen.pid", "w").write(pid)
    if mode == "fail":
        sys.exit(1)
    if mode == "hang":
        time.sleep(3600)
''')


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "pilot/orchestrator").mkdir(parents=True)
    shutil.copy(TOOL, ws / "pilot/orchestrator/component_service.py")
    (ws / "svc.py").write_text(SERVICE, "utf-8")
    (ws / "check.py").write_text(CHECK, "utf-8")
    return ws


def _cmd(name, argv, timeout=60):
    return AcceptanceCommand(name, tuple(argv), timeout, 16000)


def _start(port, *, lease=60, ready_timeout=20, delay="0", mode="ok", timeout=60):
    return _cmd("backend-start-openapi",
                [sys.executable, "pilot/orchestrator/component_service.py", "start", "--name", "core",
                 "--port", str(port), "--ready", "http", "--path", "/health",
                 "--ready-timeout", str(ready_timeout), "--lease", str(lease), "--",
                 sys.executable, "svc.py", str(port), delay, mode], timeout)


def _stop(port):
    return _cmd("backend-stop-openapi", [sys.executable, "pilot/orchestrator/component_service.py",
                                         "stop", "--name", "core", "--port", str(port)])


def _check(port, mode="ok", timeout=30):
    return _cmd("backend-contract-operations", [sys.executable, "check.py", str(port), mode], timeout)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


def _gone(pid: int, port: int, within: float) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.3)
            open_ = sock.connect_ex(("127.0.0.1", port)) == 0
        if not _alive(pid) and not open_:
            return True
        time.sleep(0.2)
    return False


def _status(result) -> str:
    return json.loads(result.stdout.strip().splitlines()[-1])["status"]


def test_service_lives_for_the_next_command_and_stop_ends_it(tmp_path):
    ws, port = _workspace(tmp_path), _free_port()
    results = run_acceptance_suite(ws, (_start(port), _check(port), _stop(port)))
    assert [r.status for r in results] == ["PASS", "PASS", "PASS"], [r.stdout + r.stderr for r in results]
    assert [_status(results[0]), _status(results[2])] == ["SERVICE_READY", "SERVICE_STOPPED"]
    pid = int((ws / "seen.pid").read_text())   # the service answered the next command
    assert _gone(pid, port, 5)
    assert len(results[0].stdout) < 1000


def test_a_failing_next_command_still_ends_the_service_by_lease(tmp_path):
    ws, port = _workspace(tmp_path), _free_port()
    results = run_acceptance_suite(ws, (_start(port, lease=4), _check(port, "fail"), _stop(port)))
    assert [r.status for r in results] == ["PASS", "FAIL"]   # the runner never runs stop
    pid = int((ws / "seen.pid").read_text())
    assert _alive(pid)
    assert _gone(pid, port, 4 + 12)


def test_a_timed_out_next_command_keeps_the_service_until_the_lease(tmp_path):
    """The runner kills the timed-out command's group; the service, in a
    session of its own, survives that kill and still ends by lease."""
    ws, port = _workspace(tmp_path), _free_port()
    results = run_acceptance_suite(ws, (_start(port, lease=6), _check(port, "hang", timeout=2)))
    assert [r.reason for r in results] == ["COMMAND_SUCCEEDED", "TIMEOUT"]
    pid = int((ws / "seen.pid").read_text())
    assert _alive(pid)
    assert _gone(pid, port, 6 + 12)


def test_the_service_ends_when_the_workspace_disappears(tmp_path):
    ws, port = _workspace(tmp_path), _free_port()
    results = run_acceptance_suite(ws, (_start(port, lease=600), _check(port, "fail")))
    pid = int((ws / "seen.pid").read_text())
    assert [r.status for r in results] == ["PASS", "FAIL"] and _alive(pid)
    shutil.rmtree(ws)
    assert _gone(pid, port, 15)


def test_start_killed_by_its_own_timeout_leaves_nothing(tmp_path):
    """The runner kills `start` (TIMEOUT) while it waits for readiness: the
    supervisor sees start gone without ACK and stops the service."""
    ws, port = _workspace(tmp_path), _free_port()
    results = run_acceptance_suite(ws, (_start(port, ready_timeout=60, mode="never", timeout=3),))
    assert results[0].reason == "TIMEOUT"
    state = json.loads(Path(f"/tmp/lf-component-service-{os.getuid()}/{port}/service.json").read_text())
    assert _gone(state["service_pid"], port, 15)


def test_not_ready_in_time_fails_and_stops_the_service(tmp_path):
    ws, port = _workspace(tmp_path), _free_port()
    results = run_acceptance_suite(ws, (_start(port, ready_timeout=2, mode="never"), _stop(port)))
    assert [r.status for r in results] == ["FAIL"] and _status(results[0]) == "SERVICE_NOT_READY"
    state = json.loads(Path(f"/tmp/lf-component-service-{os.getuid()}/{port}/service.json").read_text())
    assert _gone(state["service_pid"], port, 15)


def test_a_service_that_exits_reports_its_log(tmp_path):
    ws, port = _workspace(tmp_path), _free_port()
    results = run_acceptance_suite(ws, (_start(port, mode="exit"),))
    out = json.loads(results[0].stdout.strip().splitlines()[-1])
    assert results[0].status == "FAIL" and out["status"] == "SERVICE_EXITED_BEFORE_READY"
    assert "missing configuration" in out["log_tail"]


def test_a_busy_port_is_refused_without_touching_its_owner(tmp_path):
    ws, port = _workspace(tmp_path), _free_port()
    with socket.socket() as other:
        other.bind(("127.0.0.1", port))
        other.listen()
        results = run_acceptance_suite(ws, (_start(port),))
        assert _status(results[0]) == "SERVICE_PORT_BUSY"
        assert other.fileno() >= 0


def test_a_new_attempt_takes_over_the_port_from_a_failed_one(tmp_path):
    """Attempt 1 fails before stop; attempt 2, in another workspace, starts on
    the same port: the stale service is stopped first, the new one serves."""
    first, port = _workspace(tmp_path / "a"), _free_port()
    run_acceptance_suite(first, (_start(port, lease=600), _check(port, "fail")))
    old = int((first / "seen.pid").read_text())
    second = _workspace(tmp_path / "b")
    results = run_acceptance_suite(second, (_start(port), _check(port), _stop(port)))
    assert [r.status for r in results] == ["PASS", "PASS", "PASS"]
    assert json.loads(results[0].stdout.strip().splitlines()[-1])["took_over"] is True
    new = int((second / "seen.pid").read_text())
    assert new != old and not _alive(old)
    assert _gone(new, port, 5)


def test_stop_without_start_or_after_a_crash_fails(tmp_path):
    ws, port = _workspace(tmp_path), _free_port()
    assert _status(run_acceptance_suite(ws, (_stop(port),))[0]) == "SERVICE_NOT_STARTED"
    results = run_acceptance_suite(ws, (_start(port, lease=60), _check(port)))
    pid = int((ws / "seen.pid").read_text())
    os.kill(pid, 9)
    time.sleep(1.5)
    stop = run_acceptance_suite(ws, (_stop(port),))[0]
    assert stop.status == "FAIL" and _status(stop) == "SERVICE_DIED_EARLY"
    assert [r.status for r in results] == ["PASS", "PASS"]


def test_arguments_are_checked():
    tool = [sys.executable, str(TOOL)]
    bad = [["start", "--name", "Core", "--port", "8080", "--ready", "tcp", "--ready-timeout", "5",
            "--lease", "9", "--", "x"],
           ["start", "--name", "core", "--port", "80", "--ready", "tcp", "--ready-timeout", "5",
            "--lease", "9", "--", "x"],
           ["start", "--name", "core", "--port", "8080", "--ready", "tcp", "--ready-timeout", "601",
            "--lease", "9", "--", "x"]]
    for argv in bad:
        assert subprocess.run([*tool, *argv], capture_output=True, timeout=30).returncode == 2
    for argv in (["start", "--name", "core", "--port", "8080", "--ready", "http", "--ready-timeout", "5",
                  "--lease", "9", "--", "x"],
                 ["start", "--name", "core", "--port", "8080", "--ready", "tcp", "--ready-timeout", "5",
                  "--lease", "9"]):
        done = subprocess.run([*tool, *argv], capture_output=True, text=True, timeout=30)
        assert done.returncode == 2 and "SERVICE_ARGUMENTS_INVALID" in done.stdout
