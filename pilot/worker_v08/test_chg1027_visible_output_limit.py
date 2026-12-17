"""CHG-1027: the output limit of the visible commands that run a test suite."""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import visible_output_limit as vol  # noqa: E402

PACKAGE = {"name": "backend-package", "argv": ["mvn", "-B", "-q", "-f", "apps/time-service/pom.xml", "package"],
           "timeout_seconds": 600, "max_output_bytes": 32000}
# The req-1426 template as main had it when CHG-1027 was written (CHG-0972: a
# real request is read at a fixed commit, never live).
PINNED_MAIN = "e424305d5ea4d6d46c29f0ead20cd5643eba7101"


def test_only_commands_that_run_a_maven_suite_get_the_limit():
    suite = [["mvn", "-B", "-q", "-f", "x/pom.xml", goal] for goal in ("test", "package", "verify", "install")]
    other = [["mvn", "-U", "-B", "-q", "-f", "x/pom.xml", "-DskipTests", "package"],
             ["mvn", "-B", "-q", "-f", "x/pom.xml", "-Dmaven.test.skip=true", "package"],
             ["mvn", "-B", "-q", "-f", "x/pom.xml", "spring-boot:start"],
             ["mvn", "-B", "-q", "-f", "x/pom.xml", "spotless:check"],
             ["lf-python", "pilot/worker_v08/playwright_gate.py", "--suite", "frontend/visible-tests"],
             ["npm", "--prefix", "frontend", "test"], [], None]
    assert all(vol.runs_maven_suite(a) for a in suite)
    assert not any(vol.runs_maven_suite(a) for a in other)


def test_the_limit_is_raised_never_lowered_and_the_input_is_not_changed():
    commands = [dict(PACKAGE), dict(PACKAGE, name="characterization-covers",
                                    argv=["lf-python", "pilot/worker_v08/characterization_covers.py"])]
    raised = vol.with_visible_limits(commands)
    assert [c["max_output_bytes"] for c in raised] == [vol.MAVEN_SUITE_LIMIT, 32000]
    assert commands[0]["max_output_bytes"] == 32000           # a copy, not the template
    bigger = dict(PACKAGE, max_output_bytes=500000)
    assert vol.with_visible_limits([bigger])[0]["max_output_bytes"] == 500000
    assert vol.MAVEN_SUITE_LIMIT <= 2_000_000                 # vendor worker_spec maximum


def test_req1426_backend_lots_get_the_limit_and_their_templates_stay():
    for task in ("req1426backend2", "req1426backend3"):
        raw = subprocess.run(["git", "-C", str(ROOT), "show",
                              f"{PINNED_MAIN}:pilot/runs/req-1426/templates/{task}.task.json"],
                             check=True, capture_output=True, timeout=60).stdout
        commands = json.loads(raw)["task_spec"]["acceptance_commands"]
        limits = {c["name"]: c["max_output_bytes"] for c in vol.with_visible_limits(commands)}
        assert limits["backend-package"] == vol.MAVEN_SUITE_LIMIT
        assert all(v == 32000 for k, v in limits.items() if k != "backend-package")


def test_registrations_written_before_are_replayed_with_their_own_rule():
    # Every stored registration that runs a Maven suite was written with 32000:
    # T47 (t4_admission) replays it with visible_output_limits=False.
    from pilot import pinned_repo
    found = 0
    for path in pinned_repo.files("pilot/worker_v08/native_tasks/", PINNED_MAIN):
        if not path.endswith(".json"):
            continue
        spec = pinned_repo.read_json(path, PINNED_MAIN).get("task_spec", {})
        commands = spec.get("acceptance_commands", [])
        if any(vol.runs_maven_suite(c.get("argv")) for c in commands):
            found += 1
            assert not vol.limits_applied(spec), path
            assert vol.with_visible_limits(commands) != commands
    assert found >= 1
    assert vol.limits_applied({"acceptance_commands": vol.with_visible_limits([PACKAGE])})
    assert vol.limits_applied({"acceptance_commands": []})
    import register_task_context
    assert inspect.signature(register_task_context.register).parameters["visible_output_limits"].default is True
    source = (ROOT / "pilot/orchestrator/t4_admission.py").read_text("utf-8")
    assert "visible_output_limits=limits_applied(registered)" in source


def test_f1c_and_api_lot_accept_the_raised_command_and_nothing_else():
    raised = vol.with_visible_limits([PACKAGE])[0]
    assert vol.same_command(PACKAGE, PACKAGE) and vol.same_command(PACKAGE, raised)
    assert not vol.same_command(PACKAGE, dict(raised, timeout_seconds=601))
    assert not vol.same_command(PACKAGE, dict(PACKAGE, max_output_bytes=64000))
    other = dict(PACKAGE, argv=["lf-python", "x.py"])
    assert not vol.same_command(other, dict(other, max_output_bytes=vol.MAVEN_SUITE_LIMIT))
    report = (ROOT / "pilot/orchestrator/intervention_report.py").read_text("utf-8")
    assert "same_command(cmd, registered)" in report
    lot = (ROOT / "pilot/worker_v08/api_lot.py").read_text("utf-8")
    assert "with_visible_limits(expected)" in lot


def test_the_builder_still_receives_only_the_tail(tmp_path):
    """A bigger limit lets the command finish; what reaches GPT stays the
    vendor's last 4000 characters of each stream."""
    from programming_agent_runner.worker import _output_record
    from programming_agent_runner.worker_commands import run_acceptance_command
    from programming_agent_runner.worker_spec import AcceptanceCommand
    argv = (sys.executable, "-c", "import sys; sys.stdout.write('x' * 40000 + 'END')")
    old = run_acceptance_command(tmp_path, AcceptanceCommand("suite", argv, 60, 32000))
    new = run_acceptance_command(tmp_path, AcceptanceCommand("suite", argv, 60, vol.MAVEN_SUITE_LIMIT))
    assert (old.status, old.reason) == ("FAIL", "OUTPUT_LIMIT_EXCEEDED")
    assert (new.status, new.reason) == ("PASS", "COMMAND_SUCCEEDED")
    record = _output_record(new)
    assert len(record["stdout_excerpt"]) == 4000 and record["stdout_excerpt"].endswith("END")
    assert len(_output_record(old)["stdout_excerpt"]) == 4000


def test_examiner_brief_is_unchanged():
    # The brief keeps the template's commands byte for byte (CHG-0982 pins it);
    # the examiner's own preflight applies limit_for (CHG-1026).
    source = (ROOT / "pilot/orchestrator/examiner_brief.py").read_text("utf-8")
    assert "visible_output_limit" not in source
