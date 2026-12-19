"""CHG-1026: a failed T40 of an exam PR, the examiner's wait and Worker parity.

Synthetic data only: no exam, reference or oracle is read (rule 4). The real
case (#1460, run 50151707156) is replayed with its public verdict line."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))

from pilot.orchestrator import exam_t40_failure as ef  # noqa: E402
from pilot.orchestrator import examiner_t40_wait as ew  # noqa: E402
from pilot.orchestrator import examiner_queue as eq  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402

TASK = "req1426backend2"
HEAD = "baae21a6dc684914a64f142fe1e83baa8b35047e"
REAL_LINE = (f"2026-12-17T20:53:54.6Z {TASK}: REHEARSAL_FAIL:VISIBLE_MAX_ATTEMPTS_EXHAUSTED "
             "visible_failed=backend-package registration=simulada api=SIN_SIMULACION\n")
REPO = ef.REPO


def run(**over):
    value = {"id": 50151707156, "path": ".github/workflows/exam-rehearsal.yml",
             "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
             "event": "pull_request", "status": "completed", "conclusion": "failure",
             "head_sha": HEAD, "head_branch": f"exam/{TASK}"}
    value.update(over)
    return value


def exam_issue(labels=("exam-request",)):
    body = (f"<!-- LF_EXAM_REQUEST_TASK:{TASK} -->\n- Task ID: `{TASK}`\n- Pedido: `req-1426`\n"
            "- Lote: `SOL-004`\n- Rutas de escritura: `[\"apps/time-service/src/**\"]`\n"
            "- REQ: `[\"REQ-SBX-1\"]`\n")
    return {"number": 1457, "state": "open", "title": f"EXAM_REQUEST: {TASK}", "body": body,
            "user": {"login": "github-actions[bot]"},
            "labels": [{"name": n} for n in labels]}


class FakeApi:
    def __init__(self, *, log=REAL_LINE, pr_head=HEAD, issue=None, comments=None,
                 request_comments=None, state="open", pr_labels=("ready-to-merge",)):
        self.calls = 0
        self.writes = []
        self.log, self.pr_head, self.state = log, pr_head, state
        self.issue = issue or exam_issue()
        self.comments = comments or []
        self.request_comments = request_comments or []
        self.pr_labels = pr_labels

    def get(self, path):
        self.calls += 1
        if path.startswith("actions/runs/") and path.endswith("/jobs?per_page=100"):
            return {"jobs": [{"id": 1, "name": f"rehearse_task ({TASK})", "conclusion": "failure"},
                             {"id": 2, "name": "rehearse", "conclusion": "failure"}]}
        if path.startswith("pulls?state=open&head="):
            return [{"number": 1460, "head": {"ref": f"exam/{TASK}", "sha": self.pr_head,
                                               "repo": {"full_name": REPO}},
                     "labels": [{"name": n} for n in self.pr_labels]}]
        if path.startswith("issues?state=open&labels=exam-request"):
            return [self.issue]
        if path == "issues/1426":
            return {"number": 1426, "state": self.state, "labels": [], "body": ""}
        if path.startswith("issues/1457/comments"):
            return self.comments if "page=1" in path else []
        if path.startswith("issues/1426/comments"):
            return self.request_comments if "page=1" in path else []
        raise AssertionError(path)

    def raw(self, path):
        self.calls += 1
        assert path == "actions/jobs/1/logs"
        return self.log

    def pages(self, path):
        return ef.GhApi.pages(self, path)

    def post(self, path, body):
        self.calls += 1
        self.writes.append(("POST", path, body))

    def delete(self, path):
        self.calls += 1
        self.writes.append(("DELETE", path, None))


@pytest.fixture(autouse=True)
def lifecycle(monkeypatch):
    from pilot.orchestrator import request_lifecycle
    monkeypatch.setattr(request_lifecycle, "request_state",
                        lambda request, fetch, **kw: request_lifecycle.OPEN
                        if fetch("issues/1426")["state"] == "open" else "CLOSED")


def bot(body):
    return {"user": {"login": "github-actions[bot]"}, "body": body}


# --- the route step ---------------------------------------------------------

def test_real_case_1460_retries_on_the_same_branch():
    api = FakeApi()
    out = ef.handle(api, run())
    assert out["status"] == "EXAM_T40_RETRY" and out["pr"] == 1460 and out["issue"] == 1457
    assert out["code"] == "VISIBLE_MAX_ATTEMPTS_EXHAUSTED"
    assert ("DELETE", "issues/1460/labels/ready-to-merge", None) in api.writes
    posted = [w for w in api.writes if w[1] == "issues/1457/comments"][0][2]["body"]
    assert f"<!-- LF_EXAM_T40_FAILED:{TASK}:{HEAD[:12]}:" in posted
    assert "`backend-package`" in posted and "REHEARSAL_FAIL:VISIBLE_MAX_ATTEMPTS_EXHAUSTED" in posted
    assert ("POST", "issues/1457/labels", {"labels": ["exam-retry"]}) in api.writes
    assert not any("1426" in w[1] for w in api.writes)          # no notice on the request yet


def test_the_reason_travels_and_nothing_else_from_the_log():
    line = (f"{TASK}: REHEARSAL_FAIL:VISIBLE_MAX_ATTEMPTS_EXHAUSTED visible_failed=backend-package "
            "visible_reason=OUTPUT_LIMIT_EXCEEDED registration=simulada\n[INFO] secret output line\n")
    api = FakeApi(log="noise\n" + line)
    ef.handle(api, run())
    posted = [w for w in api.writes if w[1] == "issues/1457/comments"][0][2]["body"]
    assert "`backend-package` (`OUTPUT_LIMIT_EXCEEDED`)" in posted
    assert "secret" not in posted and "registration" not in posted


def test_idempotent_per_head():
    first = FakeApi()
    ef.handle(first, run())
    body = [w for w in first.writes if w[1] == "issues/1457/comments"][0][2]["body"]
    again = FakeApi(comments=[bot(body)])
    assert ef.handle(again, run())["status"] == "EXAM_T40_ALREADY_HANDLED"
    assert again.writes == []


def test_second_failure_with_the_same_cause_blocks_and_notices_the_request():
    first = FakeApi()
    ef.handle(first, run())
    body = [w for w in first.writes if w[1] == "issues/1457/comments"][0][2]["body"]
    new_head = "c" * 40
    api = FakeApi(comments=[bot(body)], pr_head=new_head)
    out = ef.handle(api, run(head_sha=new_head))
    assert out["status"] == "EXAM_T40_BLOCK" and out["failures"] == 2
    assert ("POST", "issues/1457/labels", {"labels": ["examiner-blocked"]}) in api.writes
    notice = [w for w in api.writes if w[1] == "issues/1426/comments"]
    assert len(notice) == 1 and f"LF_EXAM_NOTICE:{TASK}:EXAM_T40_REPEATED_FAILURE" in notice[0][2]["body"]
    assert ("POST", "issues/1457/labels", {"labels": ["exam-retry"]}) not in api.writes


def test_different_causes_block_only_at_the_third_and_an_owner_unblock_resets():
    marks = [bot(f"<!-- LF_EXAM_T40_FAILED:{TASK}:{c * 12}:CODE_{c}|| -->") for c in "ab"]
    api = FakeApi(comments=marks)
    assert ef.handle(api, run())["status"] == "EXAM_T40_BLOCK"
    reset = marks + [bot(f"<!-- LF_EXAM_T40_BLOCKED:{TASK}:{'d' * 12}:CODE_D|| -->")]
    assert ef.handle(FakeApi(comments=reset), run())["status"] == "EXAM_T40_RETRY"
    # A marker from anyone else is not the route's.
    forged = [{"user": {"login": "someone"}, "body": m["body"]} for m in marks]
    assert ef.handle(FakeApi(comments=forged), run())["status"] == "EXAM_T40_RETRY"


def test_loop_stop_and_blocked_issue_never_ask_for_a_retry():
    stopped = FakeApi(request_comments=[bot(f"<!-- LF_EXAM_NOTICE:{TASK}:EXAM_REHEARSAL_LOOP_STOPPED -->")])
    assert ef.handle(stopped, run())["status"] == "EXAM_T40_LOOP_STOPPED"
    assert not any(w[1] == "issues/1457/labels" for w in stopped.writes)
    blocked = FakeApi(issue=exam_issue(("exam-request", "examiner-blocked")))
    assert ef.handle(blocked, run())["status"] == "EXAM_T40_EXAMINER_BLOCKED"
    assert not any(w[1] == "issues/1457/labels" for w in blocked.writes)


def test_nothing_is_written_when_it_is_not_the_examiners_or_not_current():
    cases = [
        (FakeApi(log=f"{TASK}: REHEARSAL_FAIL:EXAM_DEPENDENCY_NOT_INTEGRATED:SOL-003\n"), run(),
         "EXAM_T40_NOT_EXAMINER_CAUSE"),
        (FakeApi(log="setup failed\n"), run(), "EXAM_T40_FAILURE_WITHOUT_VERDICT"),
        (FakeApi(pr_head="d" * 40), run(), "EXAM_T40_FAILURE_SUPERSEDED"),
        (FakeApi(state="closed"), run(), "EXAM_T40_REQUEST_NOT_OPEN"),
    ]
    for api, value, status in cases:
        try:
            out = ef.handle(api, value)["status"]
        except ef.Refused as exc:
            out = str(exc)
        assert out == status and api.writes == []


def test_only_failed_t40_runs_of_exam_prs_are_taken():
    for over, code in [({"conclusion": "success"}, "EXAM_T40_NOT_A_FAILURE"),
                       ({"head_branch": "lf/native-registration/x-0123456789ab"}, "EXAM_T40_NOT_AN_EXAM_PR"),
                       ({"event": "workflow_dispatch"}, "EXAM_T40_RUN_UNTRUSTED"),
                       ({"head_repository": {"full_name": "fork/x"}}, "EXAM_T40_RUN_UNTRUSTED"),
                       ({"path": ".github/workflows/ci.yml"}, "EXAM_T40_RUN_UNTRUSTED")]:
        with pytest.raises(ef.Refused, match=code):
            ef.failed_exam_run(run(**over))


def test_api_budget_per_failure():
    api = FakeApi()
    ef.handle(api, run())
    # The lifecycle is stubbed here (1 read); the real one costs about 8 reads
    # (measured on #1460 in a dry run: 16 calls in all).
    assert api.calls <= 12


def test_workflow_job_sits_next_to_the_unchanged_e2_job():
    text = (ROOT / ".github/workflows/exam-rehearsal-retire.yml").read_text("utf-8")
    assert "startsWith(github.event.workflow_run.head_branch, 'lf/native-registration/')" in text
    assert "startsWith(github.event.workflow_run.head_branch, 'exam/')" in text
    assert "pilot/orchestrator/exam_t40_failure.py" in text
    assert "rehearsal_retire_trigger.py" in text


# --- the examiner's wait ------------------------------------------------------

class WaitApi:
    def __init__(self, states, head=HEAD):
        self.states, self.head, self.calls = list(states), head, 0

    def get(self, path):
        self.calls += 1
        if path.startswith("pulls/"):
            return {"head": {"sha": self.head}}
        if path.startswith("commits/"):
            state = self.states.pop(0) if self.states else None
            if state is None:
                return {"check_runs": [{"name": "rehearse", "status": "in_progress"}]}
            return {"check_runs": [{"name": "rehearse", "status": "completed", "conclusion": state,
                                    "started_at": "2026-12-17T20:36:00Z"}]}
        if path.startswith("actions/runs?head_sha="):
            return {"workflow_runs": [{"id": 7, "path": ".github/workflows/exam-rehearsal.yml",
                                       "conclusion": "failure"}]}
        if path.startswith("actions/runs/7/jobs"):
            return {"jobs": [{"id": 1, "name": f"rehearse_task ({TASK})", "conclusion": "failure"}]}
        raise AssertionError(path)

    def raw(self, path):
        self.calls += 1
        return REAL_LINE


def test_wait_reports_pass_fail_and_pending():
    clock = iter(range(0, 10000, 60))
    tick = lambda: next(clock)  # noqa: E731
    assert ew.wait(WaitApi([None, "success"]), 1460, TASK, 30, sleep=lambda s: None, clock=tick)[0] == "T40_PASS"
    line, code = ew.wait(WaitApi(["failure"]), 1460, TASK, 30, sleep=lambda s: None, clock=tick)
    assert code == 3 and line.startswith("T40_FAIL:REHEARSAL_FAIL:VISIBLE_MAX_ATTEMPTS_EXHAUSTED")
    assert "visible_failed=backend-package" in line
    clock2 = iter(range(0, 10000, 600))
    assert ew.wait(WaitApi([None] * 10), 1460, TASK, 30, sleep=lambda s: None,
                   clock=lambda: next(clock2)) == ("T40_PENDING", 4)
    # A cancelled run (replaced by a newer one of the same head) keeps waiting.
    assert ew.wait(WaitApi(["cancelled", "success"]), 1460, TASK, 30, sleep=lambda s: None,
                   clock=tick)[0] == "T40_PASS"


# --- the queue -----------------------------------------------------------------

def test_queue_takes_a_retry_whose_exam_pr_is_open(monkeypatch):
    monkeypatch.setattr(eq, "template_matches", lambda root, row, key=None: True)
    monkeypatch.setattr(eq, "exam_published", lambda root, task: False)
    pr = [{"head": {"ref": f"exam/{TASK}"}}]
    plain = eq.build_queue([exam_issue()], pr)
    assert [r["task"] for r in plain["in_flight"]] == [TASK] and plain["pending"] == []
    retry = eq.build_queue([exam_issue(("exam-request", "exam-retry"))], pr)
    assert retry["pending"][0]["exam_pr_open"] is True and retry["in_flight"] == []
    working = eq.build_queue([exam_issue(("exam-request", "exam-retry", "examiner-working"))], pr)
    assert [r["task"] for r in working["in_flight"]] == [TASK]
    free = eq.build_queue([exam_issue(("exam-request", "exam-retry"))], [])
    assert "exam_pr_open" not in free["pending"][0] and "retry" not in free["pending"][0]


# --- parity of the examiner's visible preflight with the Worker -----------------

def test_visible_command_gets_the_worker_environment_not_the_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("JAVA_TOOL_OPTIONS", "-Dsession=1")
    monkeypatch.setenv("MAVEN_OPTS", "-Dsession=1")
    monkeypatch.setenv("LF_SESSION_ONLY", "1")
    probe = ("import json, os, sys; json.dump({k: os.environ.get(k) for k in "
             "('HOME', 'PATH', 'JAVA_TOOL_OPTIONS', 'MAVEN_OPTS', 'LF_SESSION_ONLY', 'CI', 'LANG', "
             "'TMPDIR', 'LF_WORKER_TASK')}, open('env.json', 'w')); "
             "sys.exit(0 if os.listdir(os.environ['HOME']) == [] else 7)")
    assert pe._visible_command([sys.executable, "-c", probe], tmp_path, 30, task=TASK) == 0
    env = json.loads((tmp_path / "env.json").read_text())
    assert env["PATH"] == "/usr/local/bin:/usr/bin:/bin" and env["CI"] == "true"
    assert env["LANG"] == "C.UTF-8" and env["LF_WORKER_TASK"] == TASK
    assert env["JAVA_TOOL_OPTIONS"] is None and env["MAVEN_OPTS"] is None and env["LF_SESSION_ONLY"] is None
    assert env["HOME"] != str(Path.home()) and env["TMPDIR"].startswith(str(Path(env["HOME"]).parent))
    assert not Path(env["HOME"]).exists()          # each command's runtime is thrown away


def test_output_limit_kills_like_the_worker(tmp_path):
    from programming_agent_runner.worker_commands import run_acceptance_command
    from programming_agent_runner.worker_spec import AcceptanceCommand
    noisy = [sys.executable, "-c", "import sys, time\nfor _ in range(400): print('x' * 100); sys.stdout.flush()"]
    quiet = [sys.executable, "-c", "print('ok')"]
    assert run_acceptance_command(tmp_path, AcceptanceCommand("v", tuple(noisy), 30, 32000)).reason \
        == "OUTPUT_LIMIT_EXCEEDED"
    assert pe._visible_command(noisy, tmp_path, 30, max_output=32000) == pe.OUTPUT_LIMIT_EXCEEDED
    assert pe._visible_command(noisy, tmp_path, 30) == 0             # no limit given: as before
    assert pe._visible_command(quiet, tmp_path, 30, max_output=32000) == 0


def test_preflight_blocks_with_the_output_limit_code(tmp_path, monkeypatch):
    import subprocess as sp
    work = tmp_path / "work"
    work.mkdir()
    sp.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "base.txt").write_text("base")
    sp.run(["git", "add", "."], cwd=work, check=True)
    ref = tmp_path / "ref"
    ref.mkdir()
    folder = tmp_path / "runs/req-1/templates"
    folder.mkdir(parents=True)
    folder.joinpath("t1.task.json").write_text(json.dumps({"task_spec": {"acceptance_commands": [
        {"name": "backend-package", "argv": ["lf-python", "-c", "print('x' * 40000)"],
         "timeout_seconds": 30, "max_output_bytes": 32000}]}}))
    monkeypatch.setattr(pe, "storage_path", lambda key, root: tmp_path / "runs")
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_REFERENCE_FAILS_VISIBLE:backend-package:OUTPUT_LIMIT_EXCEEDED$"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)



def test_preflight_uses_the_limit_the_registration_gives(tmp_path, monkeypatch):
    """CHG-1027: a Maven test suite gets MAVEN_SUITE_LIMIT, as the Worker runs it;
    any other command keeps its own limit."""
    import subprocess as sp
    from pilot.worker_v08.visible_output_limit import MAVEN_SUITE_LIMIT
    work = tmp_path / "work"
    work.mkdir()
    sp.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "base.txt").write_text("base")
    sp.run(["git", "add", "."], cwd=work, check=True)
    ref = tmp_path / "ref"
    ref.mkdir()
    folder = tmp_path / "runs/req-1/templates"
    folder.mkdir(parents=True)
    folder.joinpath("t1.task.json").write_text(json.dumps({"task_spec": {"acceptance_commands": [
        {"name": "backend-package", "argv": ["mvn", "-B", "-q", "-f", "apps/x/pom.xml", "package"],
         "timeout_seconds": 30, "max_output_bytes": 32000},
        {"name": "characterization-covers", "argv": ["lf-python", "x.py"],
         "timeout_seconds": 30, "max_output_bytes": 32000}]}}))
    monkeypatch.setattr(pe, "storage_path", lambda key, root: tmp_path / "runs")
    seen = []
    monkeypatch.setattr(pe, "_visible_command",
                        lambda argv, case, timeout, task=None, max_output=None: seen.append(max_output) or 0)
    pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert seen == [MAVEN_SUITE_LIMIT, 32000]

def test_t40_line_carries_the_fixed_reason_only():
    sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
    from pilot.worker_v08.native_exam_control import visible_failure_reasons
    receipt = {"attempts": [{"acceptance": [
        {"name": "backend-package", "status": "FAIL", "reason": "OUTPUT_LIMIT_EXCEEDED", "stdout": "x"},
        {"name": "characterization-covers", "status": "PASS", "reason": "COMMAND_SUCCEEDED"},
        {"name": "other", "status": "BLOCKED", "reason": "COMMAND_START_FAILED: OSError"},
        {"name": "weird", "status": "FAIL", "reason": "leaked: secret"}]}]}
    assert visible_failure_reasons(receipt) == ["OUTPUT_LIMIT_EXCEEDED", "COMMAND_START_FAILED", "OTHER"]
    text = (ROOT / "pilot/worker_v08/exam_rehearsal.py").read_text("utf-8")
    assert '" visible_reason=" + ",".join(reasons)' in text
