"""CHG-0963: uncharged precheck for the constructor before a native attempt.

Synthetic repositories, tasks and envelopes only. The end-to-end case with
the real envelope of req1338backend2's attempt 2 is the route-rehearsal kind
native-precheck."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("vendor/programming-agent/src", "pilot/worker_v08", "pilot/orchestrator"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

import native_precheck as pc                                   # noqa: E402
import native_run                                               # noqa: E402
import native_proposal_client                                   # noqa: E402
from programming_agent_runner.hashutil import (canonical_json_bytes,  # noqa: E402
                                               source_snapshot_sha256)

WORKFLOWS = ROOT / ".github/workflows"
TASK = "req9backend1"
PACK = "e" * 64


def _yaml(name):
    return yaml.safe_load((WORKFLOWS / name).read_text("utf-8"))


def _steps(doc, job):
    return doc["jobs"][job]["steps"]


# --- same environment and code as the Worker, nothing charged ---------------

def test_environment_steps_are_the_workers_verbatim():
    worker = _steps(_yaml("worker-native.yml"), "native")
    precheck = _steps(_yaml("worker-native-precheck.yml"), "precheck")
    first = next(i for i, s in enumerate(worker) if s.get("name") == "Set up Python")
    last = next(i for i, s in enumerate(worker)
                if s.get("name") == "Check vendored source integrity before execution")
    start = next(i for i, s in enumerate(precheck) if s.get("name") == "Set up Python")
    assert precheck[start:start + last - first + 1] == worker[first:last + 1]
    w, p = _yaml("worker-native.yml")["jobs"]["native"], _yaml("worker-native-precheck.yml")["jobs"]["precheck"]
    assert p["services"] == w["services"] and p["env"] == w["env"]
    assert p["runs-on"] == w["runs-on"] and p["timeout-minutes"] == w["timeout-minutes"]


def test_precheck_never_touches_the_exam_or_the_attempt_ledger():
    text = (WORKFLOWS / "worker-native-precheck.yml").read_text("utf-8")
    for word in ("secrets.", "age-bin", "holdout_age", "PILOT_HOLDOUT", "--reference",
                 "native-attempt-proof", "native-no-attempt", "native_run.py execute",
                 "native-verified-patch", "worker.patch"):
        assert word not in text, word
    doc = _yaml("worker-native-precheck.yml")
    step = next(s for s in _steps(doc, "precheck") if s.get("name") == pc.RUN_STEP)
    assert "GH_TOKEN" not in step.get("env", {}) and "GITHUB_TOKEN" not in step.get("env", {})
    # The attempt history reads worker-native.yml only, and no workflow chains
    # on the precheck (no integration, no attempt, no sweep).
    import native_run_history
    assert native_run_history._WORKFLOW == "worker-native.yml"
    assert _yaml("worker-native.yml")[True]["workflow_run"]["workflows"] == ["LF Native proposal trigger"]
    for file in WORKFLOWS.glob("*.yml"):
        on = yaml.safe_load(file.read_text("utf-8")).get(True) or {}
        chained = (on.get("workflow_run") or {}).get("workflows", []) if isinstance(on, dict) else []
        assert doc["name"] not in chained, file.name
    trigger = _yaml("worker-native-precheck-trigger.yml")
    assert trigger["permissions"] == {"contents": "read"}
    assert trigger[True]["push"]["branches"] == ["lf/native-precheck/**"]
    assert doc[True]["workflow_run"]["workflows"] == [trigger["name"]]
    assert "secrets." not in (WORKFLOWS / "worker-native-precheck-trigger.yml").read_text("utf-8")


def test_limit_is_a_parameter():
    config = pc.limit_config()
    assert config == {"schema_version": pc.LIMIT_SCHEMA, "max_runs_per_task": 5, "window_minutes": 60}


@pytest.mark.parametrize("bad", [{}, {"schema_version": pc.LIMIT_SCHEMA, "max_runs_per_task": 0,
                                       "window_minutes": 60},
                                  {"schema_version": pc.LIMIT_SCHEMA, "max_runs_per_task": 5,
                                   "window_minutes": 60, "extra": 1}])
def test_invalid_limit_config_is_refused(tmp_path, bad):
    path = tmp_path / "limit.json"
    path.write_text(json.dumps(bad))
    with pytest.raises(pc.PrecheckRefused, match="NATIVE_PRECHECK_LIMIT_CONFIG_INVALID"):
        pc.limit_config(path)


# --- the limit counts this workflow's executed prechecks of the task ------------

NOW = dt.datetime(2026, 12, 14, 18, 0, tzinfo=dt.timezone.utc)


def _api(runs, executed):
    def api(route):
        if route.startswith("actions/workflows/"):
            return {"workflow_runs": runs}
        run_id = int(route.split("/")[2])
        conclusion = "success" if run_id in executed else "skipped"
        return {"jobs": [{"steps": [{"name": pc.RUN_STEP, "conclusion": conclusion,
                                     "status": "completed"}]}]}
    return api


def _run(run_id, task=TASK, minutes_ago=10, path=".github/workflows/worker-native-precheck.yml"):
    return {"id": run_id, "event": "workflow_run", "path": path,
            "display_title": f"lf-native-precheck-lf/native-precheck/{task}-{'a' * 40}",
            "created_at": pc._iso(NOW - dt.timedelta(minutes=minutes_ago))}


def test_admit_counts_only_executed_prechecks_of_the_task_inside_the_window():
    config = {"max_runs_per_task": 5, "window_minutes": 60}
    runs = [_run(1), _run(2), _run(3), _run(4, minutes_ago=50),
            _run(5, task="other"), _run(6, minutes_ago=90), _run(7),
            _run(8, path=".github/workflows/worker-native.yml"), _run(99)]
    verdict = pc.admit(_api(runs, {1, 2, 4, 5, 6, 8, 99}), TASK, 99, NOW, config)
    assert verdict == {"admitted": True, "used": 3, "limit": 5, "window_minutes": 60,
                       "retry_after": None}


def test_admit_refuses_over_the_limit_and_says_when():
    config = {"max_runs_per_task": 2, "window_minutes": 60}
    runs = [_run(1, minutes_ago=50), _run(2, minutes_ago=20), _run(3, minutes_ago=5)]
    verdict = pc.admit(_api(runs, {1, 2, 3}), TASK, 99, NOW, config)
    assert not verdict["admitted"] and verdict["used"] == 3
    # The window frees a slot when the second oldest leaves it.
    assert verdict["retry_after"] == pc._iso(NOW - dt.timedelta(minutes=20) + dt.timedelta(hours=1))


# --- the guard: the Worker's push guard on the precheck branch -----------------

def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _guard_repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "user.email", "t@example.invalid")
    spec = json.loads((ROOT / "pilot/worker_v08/native_tasks/req186contrato1.json")
                      .read_text())["task_spec"]
    spec = dict(spec, write_path_patterns=["contracts/req9.openapi.yaml"])
    registered = root / "pilot/worker_v08/native_tasks" / f"{TASK}.json"
    registered.parent.mkdir(parents=True)
    registered.write_text(json.dumps({"task_spec": spec}))
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "main")
    main = _git(root, "rev-parse", "HEAD")
    _git(root, "switch", "-q", "-c", "lf/native-precheck/" + TASK)
    envelope = root / "pilot/native_proposals" / f"{TASK}.json"
    envelope.parent.mkdir(parents=True)
    envelope.write_text(json.dumps({"proposal": {}}))
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "envelope")
    head = _git(root, "rev-parse", "HEAD")
    _git(root, "switch", "-q", "main")
    return root, main, head


def test_guard_accepts_the_precheck_branch_and_an_older_main(tmp_path):
    root, main, head = _guard_repo(tmp_path)
    assert pc.guard(root, head, "lf/native-precheck/" + TASK)["task"] == TASK
    (root / "later.txt").write_text("later")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "main moves on")
    assert pc.guard(root, head, "lf/native-precheck/" + TASK)["task"] == TASK


@pytest.mark.parametrize("branch,code", [
    ("lf/native-precheck/req9other1", "NATIVE_PUSH_BRANCH_TASK_MISMATCH"),
    ("lf/native-proposal/" + TASK, "NATIVE_PRECHECK_BRANCH_INVALID"),
    ("lf/native-precheck/Bad", "NATIVE_PRECHECK_BRANCH_INVALID")])
def test_guard_refuses_with_a_fixed_code(tmp_path, branch, code):
    root, _, head = _guard_repo(tmp_path)
    with pytest.raises(pc.PrecheckRefused, match=code):
        pc.guard(root, head, branch)


def test_guard_refuses_a_source_file_in_the_commit(tmp_path):
    root, main, _ = _guard_repo(tmp_path)
    _git(root, "switch", "-q", "-c", "x", main)
    (root / "contracts").mkdir()
    (root / "contracts/req9.openapi.yaml").write_text("openapi: 3.0.0\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "source")
    head = _git(root, "rev-parse", "HEAD")
    _git(root, "switch", "-q", "main")
    with pytest.raises(pc.PrecheckRefused, match="NATIVE_PUSH_SCOPE_INVALID"):
        pc.guard(root, head, "lf/native-precheck/" + TASK)


# --- the run: the vendor's run_worker, whole output, nothing charged -----------

COMMANDS = [
    ("long-output", "print('a' * 9000)"),
    ("fails-long", "import sys; print('L' * 7000); print('E' * 5000, file=sys.stderr); sys.exit(3)"),
    ("after-failure", "print('ran')"),
]


def _source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    _git(source, "config", "user.name", "t")
    _git(source, "config", "user.email", "t@example.invalid")
    (source / "app").mkdir()
    (source / "app/x.txt").write_text("one\n")
    (source / "context.txt").write_text("context\n")
    _git(source, "add", ".")
    _git(source, "commit", "-q", "-m", "base")
    base = json.loads((ROOT / "pilot/worker_v08/native_tasks/req186contrato1.json")
                      .read_text())["task_spec"]
    spec = dict(base, task_id="LF-WORKER-NATIVE-REQ9BACKEND1",
                base_head_sha=_git(source, "rev-parse", "HEAD"),
                source_snapshot_sha256=source_snapshot_sha256(source),
                write_path_patterns=["app/x.txt"], context_path_patterns=["context.txt"],
                protected_path_patterns=["pilot/**"],
                acceptance_commands=[{"name": n, "argv": ["python3", "-c", code],
                                      "timeout_seconds": 60, "max_output_bytes": 32000}
                                     for n, code in COMMANDS])
    return source, spec


def _patch(source):
    (source / "app/x.txt").write_text("two\n")
    patch = subprocess.run(["git", "-C", str(source), "diff"], check=True,
                           capture_output=True, text=True).stdout
    _git(source, "checkout", "--", "app/x.txt")
    return patch


def _envelope(tmp_path, source, *, pack=PACK, tamper=False):
    proposal = {"schema_version": 1, "summary": "change x", "patch": _patch(source),
                "changed_paths": ["app/x.txt"]}
    value = {"task_pack_sha256": pack,
             "proposal_sha256": hashlib.sha256(canonical_json_bytes(proposal)).hexdigest(),
             "proposal": proposal, "author": "GPT_NATIVE"}
    if tamper:
        value["proposal_sha256"] = "0" * 64
    checkout = tmp_path / "proposal"
    file = checkout / "pilot/native_proposals" / f"{TASK}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(canonical_json_bytes(value))
    return checkout


@pytest.fixture
def registered(tmp_path, monkeypatch):
    source, spec = _source(tmp_path)
    monkeypatch.setattr(native_run, "load_registration", lambda control, task: (spec, "0" * 64))
    monkeypatch.setattr(native_proposal_client, "task_pack_sha256", lambda *a: PACK)
    for key in ("DB_URL", "DB_USERNAME", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    control = tmp_path / "control"
    control.mkdir()
    return source, control


def test_run_reports_every_visible_command_whole_and_charges_nothing(tmp_path, registered):
    source, control = registered
    proposal = _envelope(tmp_path, source)
    private = tmp_path / "private"
    report = pc.run(control, source, proposal, private, TASK, 7, "b" * 40)
    assert report["status"] == "FAIL" and report["error"] is None
    assert report["charged"] is False and report["attempt_registered"] is False
    assert report["hidden_exam"] == "NOT_RUN"
    assert report["envelope"]["status"] == "PASS"
    assert report["envelope"]["changed_paths"] == ["app/x.txt"]
    assert report["reuse_gate"]["status"] == "NOT_APPLICABLE"
    assert report["rule_gate"]["status"] == "NOT_APPLICABLE"
    assert report["worker_visible"]["status"] == "FAIL"
    names = [c["name"] for c in report["commands"]]
    assert names == ["long-output", "fails-long", "after-failure"]
    first, failing, after = report["commands"]
    # Whole output, not the vendor's 4,000-character excerpt.
    assert first["status"] == "PASS" and len(first["stdout"]) == 9001
    assert failing["status"] == "FAIL" and failing["returncode"] == 3
    assert len(failing["stdout"]) == 7001 and len(failing["stderr"]) == 5001
    assert first["worker_runs_it"] and failing["worker_runs_it"]
    assert after["worker_runs_it"] is False and after["stdout"] == "ran\n"
    leftovers = {p.name for p in private.rglob("*")} if private.exists() else set()
    assert not leftovers & {"attempt-proof.json", "no-attempt.json", "worker.patch",
                            "holdout.oracle.json", "control-receipt.json"}
    public = tmp_path / "public"
    pc.write_report(public, report)
    assert (public / "logs/02-fails-long.stdout.txt").read_text() == "L" * 7000 + "\n"
    assert json.loads((public / "precheck-report.json").read_text())["status"] == "FAIL"


def test_run_passes_when_every_control_passes(tmp_path, registered, monkeypatch):
    source, control = registered
    spec = native_run.load_registration(control, TASK)[0]
    spec["acceptance_commands"] = spec["acceptance_commands"][:1]
    report = pc.run(control, source, _envelope(tmp_path, source), tmp_path / "private",
                    TASK, 7, "b" * 40)
    assert report["status"] == "PASS"
    assert [c["status"] for c in report["commands"]] == ["PASS"]


def test_pack_mismatch_is_the_envelope_verdict_and_runs_nothing(tmp_path, registered, monkeypatch):
    source, control = registered
    monkeypatch.setattr(native_proposal_client, "task_pack_sha256", lambda *a: "f" * 64)
    report = pc.run(control, source, _envelope(tmp_path, source), tmp_path / "private",
                    TASK, 7, "b" * 40)
    assert report["status"] == "FAIL" and report["commands"] == []
    assert report["envelope"] == {"status": "FAIL", "reason": "NATIVE_PACK_MISMATCH"}


def test_tampered_envelope_sha_fails_before_anything_runs(tmp_path, registered):
    source, control = registered
    report = pc.run(control, source, _envelope(tmp_path, source, tamper=True),
                    tmp_path / "private", TASK, 7, "b" * 40)
    assert report["envelope"] == {"status": "FAIL", "reason": "NATIVE_PROPOSAL_SHA_MISMATCH"}
    assert report["reuse_gate"]["status"] == "NOT_RUN" and report["commands"] == []


def test_t7_and_t8_are_the_workers_gates(tmp_path, registered, monkeypatch):
    source, control = registered
    seen = []
    monkeypatch.setattr(native_run, "_reuse_gate",
                        lambda s, raw, patch: (seen.append(("T7", patch)), (True, "DUPLICA_COMPONENTE_EXISTENTE:endpoint:X"))[1])
    monkeypatch.setattr(native_run, "_rule_receipts", lambda raw, task: ["r"])
    monkeypatch.setattr(native_run, "_rule_gate", lambda s, c, raw, task, patch: (
        seen.append(("T8", patch)),
        ({"status": "FAIL", "violations": [{"rule_id": "STD-BE-01", "code": "X", "path": "app/x.txt"}]}, []))[1])
    report = pc.run(control, source, _envelope(tmp_path, source), tmp_path / "private",
                    TASK, 7, "b" * 40)
    assert report["reuse_gate"] == {"status": "FAIL", "reason": "DUPLICA_COMPONENTE_EXISTENTE:endpoint:X"}
    assert report["rule_gate"]["violations"] == [{"rule_id": "STD-BE-01", "code": "X", "path": "app/x.txt"}]
    assert [k for k, _ in seen] == ["T7", "T8"] and seen[0][1] == seen[1][1]
    # The visible commands still run: one precheck shows every failure.
    assert len(report["commands"]) == 3 and report["status"] == "FAIL"


def test_base_drift_is_a_route_error_not_a_proposal_failure(tmp_path, registered):
    source, control = registered
    (source / "context.txt").write_text("drift\n")
    _git(source, "commit", "-qam", "drift")
    report = pc.run(control, source, _envelope(tmp_path, source), tmp_path / "private",
                    TASK, 7, "b" * 40)
    assert report["status"] == "ERROR"
    assert report["error"] == "NATIVE_BASE_OR_SOURCE_SNAPSHOT_DRIFT"


def test_public_text_masks_secrets_workspace_and_exam_patterns(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    workspace = f"{private}/programming-agent-worker-ab12/commands-1/src/A.java"
    assert pc._public_text(f"error at {workspace}:3", private) == "error at <worker-workspace>/src/A.java:3"
    assert pc._public_text("see pilot/holdouts/x", private) == "[OMITIDO:PATRON_PRIVADO]"
    assert pc._public_text("-----BEGIN RSA PRIVATE KEY-----\nabc", private) in (
        "[REDACTED_PROBABLE_SECRET]", "[OMITIDO:PATRON_PRIVADO]")


# --- the comment ---------------------------------------------------------------

def _report(**over):
    report = {"schema_version": pc.SCHEMA, "task": TASK, "proposal_commit_sha": "b" * 40,
              "run_id": 7, "status": "FAIL", "error": None, "charged": False,
              "envelope": {"status": "PASS", "reason": "ENVELOPE_AND_SCOPE_VALID"},
              "reuse_gate": {"status": "PASS", "reason": None},
              "rule_gate": {"status": "NOT_APPLICABLE", "reason": None, "violations": []},
              "worker_visible": {"status": "FAIL", "reason": "VISIBLE_ACCEPTANCE_FAILED"},
              "commands": [
                  {"name": "build", "argv": [], "status": "PASS", "reason": "COMMAND_SUCCEEDED",
                   "returncode": 0, "duration_ms": 1200, "worker_runs_it": True,
                   "stdout": "built\n", "stderr": ""},
                  {"name": "std-be-05-spotless-check", "argv": [], "status": "FAIL",
                   "reason": "EXIT_NONZERO", "returncode": 1, "duration_ms": 3400,
                   "worker_runs_it": True, "stdout": "x" * 9000 + "~~~~~ fence\n", "stderr": ""}]}
    report.update(over)
    return report


def test_comment_has_the_marker_the_table_and_the_whole_failing_output():
    body = pc.comment_body(_report())
    assert body.startswith(pc.marker(TASK) + "\n")
    assert "**Resultado:** FAIL" in body and "| T7 reutilización" in body
    assert "x" * 9000 + "~~~~~ fence" in body and "~~~~~~text" in body
    assert "actions/runs/7" in body and "no corre el examen oculto" in body


def test_comment_keeps_head_and_tail_when_output_exceeds_the_budget():
    huge = "H" * 50_000 + "MIDDLE" + "T" * 50_000
    report = _report()
    report["commands"][1]["stdout"] = huge
    body = pc.comment_body(report)
    assert len(body) <= 65_000
    assert "caracteres solo en el artefacto" in body and "MIDDLE" not in body
    assert "native-precheck-report" in body


def test_comment_for_limit_and_refusal():
    body = pc.comment_body({"task": TASK, "run_id": 7, "proposal_commit_sha": "b" * 40,
                            "status": "LIMIT", "used": 5, "limit": 5, "window_minutes": 60,
                            "retry_after": "2026-12-14T19:00:00Z"})
    assert "5 de 5" in body and "2026-12-14T19:00:00Z" in body
    body = pc.comment_body({"task": TASK, "run_id": 7, "proposal_commit_sha": "b" * 40,
                            "status": "REFUSED", "error": "NATIVE_PUSH_SCOPE_INVALID"})
    assert "`NATIVE_PUSH_SCOPE_INVALID`" in body and "### Comandos" not in body


def test_publish_replaces_the_previous_precheck_comment_only(tmp_path, monkeypatch):
    import native_feedback_delivery
    from pilot.orchestrator import request_lifecycle
    monkeypatch.setattr(native_feedback_delivery, "issue_for_task", lambda root, task: 42)
    monkeypatch.setattr(request_lifecycle, "request_state", lambda *a, **k: request_lifecycle.OPEN)
    bot = {"login": "github-actions[bot]"}
    comments = [{"id": 1, "user": bot, "body": pc.marker(TASK) + "\nold"},
                {"id": 2, "user": bot, "body": "<!-- LF_NATIVE_VISIBLE_FEEDBACK:x -->"},
                {"id": 3, "user": {"login": "someone"}, "body": pc.marker(TASK) + "\nfake"},
                {"id": 4, "user": bot, "body": pc.marker("req9other1") + "\nother task"}]
    calls = []

    def run_cmd(*args):
        calls.append(args)
        if "-X" in args and "POST" in args:
            return json.dumps({"id": 10})
        if "-X" in args and "DELETE" in args:
            return ""
        return json.dumps(comments)
    status = pc.publish(run_cmd, None, pc.REPO, tmp_path, TASK, pc.comment_body(_report()))
    assert status == "PRECHECK_PUBLISHED"
    deletes = [a[-1] for a in calls if "DELETE" in a]
    assert deletes == [f"repos/{pc.REPO}/issues/comments/1"]
    post = next(i for i, a in enumerate(calls) if "POST" in a)
    assert post < next(i for i, a in enumerate(calls) if "DELETE" in a)


def test_publish_skips_an_inactive_request(tmp_path, monkeypatch):
    import native_feedback_delivery
    from pilot.orchestrator import request_lifecycle
    monkeypatch.setattr(native_feedback_delivery, "issue_for_task", lambda root, task: 42)
    monkeypatch.setattr(request_lifecycle, "request_state", lambda *a, **k: "CLOSED")
    monkeypatch.setattr(request_lifecycle, "inactive_reason", lambda state: "REQUEST_CLOSED")
    status = pc.publish(lambda *a: pytest.fail("no GitHub write"), None, pc.REPO, tmp_path,
                        TASK, pc.comment_body(_report()))
    assert status == "REQUEST_CLOSED"


def test_modo_continuo_tells_gpt_to_precheck_first():
    text = (ROOT / "pilot/orchestrator/MODO_CONTINUO.md").read_text("utf-8")
    assert "lf/native-precheck/<tarea>" in text and "LF_NATIVE_PRECHECK:<tarea>" in text
