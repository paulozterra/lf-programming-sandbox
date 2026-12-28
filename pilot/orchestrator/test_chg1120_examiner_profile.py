"""CHG-1120 (E3 A3): the examiner's format command, cache preparation and app
ports come from the project profile.

format_command also reaches the Worker (lf_rule_gate.py, api_lot.py and the
registration in register_task_context): every use gives the same bytes as main
on the stored data. The sandbox declares no prepare_cache: no new step runs.
Plus the B3 note: a service a failing visible command leaves behind never holds
the port when the hidden exam starts its own. No network, no token.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08",
              ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import test_chg1119_generator_profile as lifecycle  # noqa: E402
from pilot import pinned_repo  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from pilot.config.project_config import storage_path  # noqa: E402
from pilot.orchestrator import exam_canary, exam_canary_quarkus, maven_cache_prepare  # noqa: E402
from pilot.orchestrator import publish_exam  # noqa: E402
from pilot.worker_v08.register_task_context import format_command  # noqa: E402
from programming_agent_runner.worker_commands import run_acceptance_suite  # noqa: E402

# main before A3 (with A1; format_command, lf_rule_gate and api_lot unchanged since).
MAIN = "9c7d897d60c7be0128f6e3e5c234f28b103a2239"
PARITY = ROOT / "pilot/orchestrator/format_command_parity.py"
LEGACY_FORMAT = {"name": "std-be-05-spotless-check",
                 "argv": ["mvn", "-B", "-q", "-f", "apps/time-service/pom.xml", "spotless:check"],
                 "timeout_seconds": 600, "max_output_bytes": 16000}


# ---------------------------------------------------------------- rule 8
@pytest.fixture(scope="module")
def pinned_main(tmp_path_factory) -> Path:
    """main at MAIN, code and stored request data (CHG-0972: never the live tree)."""
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", MAIN, paths=None)


def _parity(code: Path, data: Path) -> tuple[dict, str]:
    done = subprocess.run([sys.executable, str(PARITY), str(code), str(data)], cwd=ROOT,
                          capture_output=True, text=True, timeout=600, check=True)
    head, body = done.stdout.split("\n", 1)
    return json.loads(head), body


def test_every_use_of_the_format_command_gives_main_s_bytes(pinned_main, tmp_path):
    """format_command, lf_rule_gate (STD-BE-05 credit), api_lot.admit and
    publish_exam.standards_commands on every task stored at MAIN: main's code
    == this branch's code, on the same pinned data."""
    driver = tmp_path / "format_command_parity.py"     # same driver on both sides
    shutil.copy(PARITY, driver)
    main_code = pinned_repo.checkout(tmp_path / "code", MAIN, paths=None)
    shutil.copy(driver, main_code / "pilot/orchestrator/format_command_parity.py")
    before_head, before = _parity(main_code, pinned_main)
    after_head, after = _parity(ROOT, pinned_main)
    assert after == before and after_head == before_head
    out = json.loads(after)
    assert out["format_command"] == {"flat": LEGACY_FORMAT, "package": LEGACY_FORMAT}
    credited = [k for k, v in out.items() if k.startswith("lf_rule_gate/")
                and isinstance(v, list) and v[0]["coverage"] == "MACHINE"]
    added = [k for k, v in out.items() if k.startswith("standards_commands/") and v == [LEGACY_FORMAT]]
    admitted = [k for k, v in out.items() if k.startswith("api_lot/") and "error" not in v]
    # Coverage that must not vanish silently.
    assert len(credited) >= 15 and len(added) >= 15 and len(admitted) >= 5


def test_the_sandbox_format_command_is_today_s():
    assert format_command() == LEGACY_FORMAT


def test_every_registered_format_command_is_the_current_one(pinned_main):
    runs = storage_path("requests_root", root=pinned_main)
    found = []
    for pack in runs.glob("*/proposal_requests/*.task-pack.json"):
        for command in json.loads(pack.read_text("utf-8"))["user_payload"]["task"]["acceptance_commands"]:
            if command["name"] == LEGACY_FORMAT["name"]:
                found.append(command)
    assert len(found) >= 15 and all(c == LEGACY_FORMAT for c in found)


def test_the_sandbox_prepares_no_cache_and_keeps_its_app_ports(monkeypatch, pinned_main):
    for area in sorted(pc.AREAS):
        assert maven_cache_prepare.lot_prepare_commands(area) == []
    # publish_exam's step runs nothing for a stored sandbox lot.
    monkeypatch.setattr(maven_cache_prepare, "prepare",
                        lambda *a, **k: pytest.fail("no preparation for the sandbox"))
    runs = storage_path("requests_root", root=pinned_main)
    templates = sorted(runs.glob("req-*/templates/*.task.json"))
    assert len(templates) >= 40
    for template in templates:
        assert publish_exam.prepare_lot_cache(pinned_main, template.parents[1].name,
                                              template.name.split(".")[0], pinned_main) == []
    assert exam_canary.app_ports() == exam_canary.APP_PORTS == (8080, 3000)


# -------------------------------------------------------------- Quarkus
def test_quarkus_gets_its_own_format_cache_and_port(tmp_path):
    sandbox_runs = storage_path("requests_root", root=tmp_path)
    with exam_canary_quarkus.active_profile() as profile:
        commands = profile["components"]["core"]["commands"]
        assert format_command() == {**LEGACY_FORMAT, "argv": commands["format_check"]}
        assert "-s" in format_command()["argv"]
        assert maven_cache_prepare.lot_prepare_commands("BACKEND") == commands["prepare_cache"]
        assert maven_cache_prepare.lot_prepare_commands("DATA") == commands["prepare_cache"]
        assert exam_canary.app_ports() == (8080,)
        # The data root and request folders stay the active project's (the
        # canary run of e20d1beb failed with PROJECT_CONFIG_INVALID here).
        assert storage_path("requests_root", root=tmp_path) == sandbox_runs
    assert format_command() == LEGACY_FORMAT   # restored


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pom.xml").write_text("<project/>", "utf-8")
    (repo / "untracked.txt").write_text("x", "utf-8")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "add", "pom.xml"], cwd=repo, check=True, env=env)
    return repo


def test_preparation_runs_on_a_copy_and_never_on_the_worktree(tmp_path):
    repo = _repo(tmp_path)
    marker = tmp_path / "ran.txt"
    goal = [sys.executable, "-c",
            "import os,sys; open(sys.argv[1],'a').write(os.getcwd()+'\\n'); "
            "assert os.path.exists('pom.xml') and not os.path.exists('untracked.txt'); "
            "os.makedirs('target', exist_ok=True)", str(marker)]
    rows = maven_cache_prepare.prepare(repo, [goal, goal], {"PATH": os.environ["PATH"]})
    assert [r["exit"] for r in rows] == [0, 0] and [r["index"] for r in rows] == [0, 1]
    places = marker.read_text().split()
    assert len(places) == 2 and all(Path(p) != repo for p in places)
    assert not (repo / "target").exists() and not Path(places[0]).exists()
    assert maven_cache_prepare.prepare(repo, [], {}) == []


def test_a_failing_goal_stops_the_preparation_with_its_index(tmp_path):
    repo = _repo(tmp_path)
    ok = [sys.executable, "-c", "pass"]
    bad = [sys.executable, "-c", "import sys; print('resolver says no'); sys.exit(3)"]
    with pytest.raises(maven_cache_prepare.CachePrepareError) as caught:
        maven_cache_prepare.prepare(repo, [ok, bad, ok], {"PATH": os.environ["PATH"]})
    code, rows = caught.value.args
    assert code == "CACHE_PREPARE_FAILED:1" and len(rows) == 2
    assert rows[1]["exit"] == 3 and "resolver says no" in rows[1]["tail"]


# ------------------------------------------------- B3: the hidden exam's port
def _bind(port: int) -> bool:
    """Can a new server listen on the port? SO_REUSEADDR as the JVM servers
    (Quarkus, Spring) set it: closed connections in TIME_WAIT do not count."""
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            sock.listen()
            return True
        except OSError:
            return False


def test_worker_order_the_hidden_exam_finds_the_port_free(tmp_path):
    """The vendor Worker runs the hidden oracle only after an attempt whose
    visible commands all passed (verified_worker). That attempt's start took
    the port over from a failed attempt's leftover service and its stop ended
    it: the hidden exam can bind the port at once, whatever starts it."""
    port = lifecycle._free_port()
    first = lifecycle._workspace(tmp_path / "attempt1")
    failed = run_acceptance_suite(first, (lifecycle._start(port, lease=600), lifecycle._check(port, "fail")))
    leftover = int((first / "seen.pid").read_text())
    assert [r.status for r in failed] == ["PASS", "FAIL"] and lifecycle._alive(leftover)
    assert not _bind(port)            # the leftover holds it until its lease or a takeover
    second = lifecycle._workspace(tmp_path / "attempt2")
    passed = run_acceptance_suite(second, (lifecycle._start(port), lifecycle._check(port), lifecycle._stop(port)))
    assert [r.status for r in passed] == ["PASS"] * 3
    assert not lifecycle._alive(leftover)
    assert _bind(port)                # the hidden exam starts its own service


def test_worker_temporary_directory_removed_frees_the_port(tmp_path):
    """If no attempt passes, no hidden exam runs; still, when the Worker
    removes its temporary directory the leftover ends within seconds."""
    port = lifecycle._free_port()
    ws = lifecycle._workspace(tmp_path / "worker")
    run_acceptance_suite(ws, (lifecycle._start(port, lease=600), lifecycle._check(port, "fail")))
    leftover = int((ws / "seen.pid").read_text())
    shutil.rmtree(tmp_path / "worker")
    begun = time.monotonic()
    while time.monotonic() - begun < 15 and not _bind(port):
        time.sleep(0.2)
    assert _bind(port) and not lifecycle._alive(leftover)


HARNESS = """
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1] + "/vendor/programming-agent/src", sys.argv[1]]
import os
from pilot.orchestrator import publish_exam as pe
from programming_agent_runner.worker_commands import run_acceptance_suite
from programming_agent_runner.worker_spec import AcceptanceCommand
ws, port = Path(sys.argv[2]), sys.argv[3]
assert pe._become_subreaper()
baseline = set(pe.descendants(os.getpid()))
tool = [sys.executable, "pilot/orchestrator/component_service.py"]
start = AcceptanceCommand("start", tuple(tool + ["start", "--name", "core", "--port", port, "--ready", "http",
    "--path", "/health", "--ready-timeout", "20", "--lease", "600", "--", sys.executable, "svc.py", port]), 60, 16000)
fail = AcceptanceCommand("check", (sys.executable, "check.py", port, "fail"), 30, 16000)
results = run_acceptance_suite(ws, (start, fail))
pid = int((ws / "seen.pid").read_text())
pe._kill_survivors(baseline)
print(json.dumps({"statuses": [r.status for r in results], "pid": pid}))
"""


def test_the_examiner_kills_the_leftover_when_a_visible_command_fails(tmp_path):
    """publish_exam is the subreaper of what the visible commands start: after
    a failing visible command (ExamBlocked) it kills every survivor, the
    supervisor and the service included, so no hidden case meets it."""
    port = lifecycle._free_port()
    ws = lifecycle._workspace(tmp_path)
    (tmp_path / "harness.py").write_text(HARNESS, "utf-8")
    done = subprocess.run([sys.executable, str(tmp_path / "harness.py"), str(ROOT), str(ws), str(port)],
                          capture_output=True, text=True, timeout=120)
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["statuses"] == ["PASS", "FAIL"]
    assert lifecycle._gone(out["pid"], port, 5) and _bind(port)
