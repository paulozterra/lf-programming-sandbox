"""CHG-1042: one relaunch of a T40 rehearsal (registration draft or exam PR)
that failed before «Rehearse this authorized task with the original Worker».

Synthetic GitHub state only; the step names and numbers are the real ones of
run 50371387068 (req1426backend3, attempt 2, approved by the owner). No exam,
reference or oracle is read (rule 4). The rehearsal with a real case is the
first one that happens, watched by the coordinator (CHG-1042)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("", "pilot", "pilot/orchestrator"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

from pilot.orchestrator import t40_infra_rerun as t40          # noqa: E402
from pilot.orchestrator import exam_t40_failure as ef           # noqa: E402
from pilot.orchestrator import request_lifecycle as rl          # noqa: E402
import rehearsal_retire_trigger as rt                           # noqa: E402

TASK = "req9backend2"
REQUEST = "req-9"
HEAD = "a" * 40
MAIN = "b" * 40
RUN_ID = 4242
FAILED_AT = "2026-12-18T19:42:09Z"
T0 = datetime(2026, 12, 18, 19, 45, tzinfo=timezone.utc)
SELECT = ["Set up job", "Checkout trusted main for selection", "Checkout candidate data for selection",
          "Select individual rehearsal tasks (no execution)"]
TASK_STEPS = ["Set up job", "Initialize containers", *t40.PRE_REHEARSE_STEPS, t40.REHEARSE_STEP]


def task_job(failed_step=None, *, conclusion=None, task=TASK):
    """A rehearse_task job: steps up to failed_step succeed, it fails, the
    rest are skipped (GitHub's shape), plus the post steps."""
    steps, state = [], "success"
    for number, name in enumerate(TASK_STEPS, start=1):
        if name == failed_step:
            steps.append({"number": number, "name": name, "conclusion": "failure"})
            state = "skipped"
            continue
        steps.append({"number": number, "name": name, "conclusion": state})
    steps += [{"number": 35, "name": "Post Checkout trusted main control code", "conclusion": "success"},
              {"number": 37, "name": "Complete job", "conclusion": "success"}]
    return {"id": 71, "name": f"rehearse_task ({task})", "steps": steps,
            "conclusion": conclusion or ("failure" if failed_step else "success")}


def select_job(failed_step=None):
    steps, state = [], "success"
    for number, name in enumerate(SELECT, start=1):
        if name == failed_step:
            steps.append({"number": number, "name": name, "conclusion": "failure"})
            state = "skipped"
            continue
        steps.append({"number": number, "name": name, "conclusion": state})
    return {"id": 70, "name": "select", "steps": steps,
            "conclusion": "failure" if failed_step else "success"}


AGGREGATE_FAILED = {"id": 72, "name": "rehearse", "conclusion": "failure",
                    "steps": [{"number": 1, "name": "Set up job", "conclusion": "success"},
                              {"number": 2, "name": "Require all selected rehearsals to complete",
                               "conclusion": "failure"}]}


def infra_jobs(step="Checkout trusted main control code"):
    return [select_job(), task_job(step), AGGREGATE_FAILED]


def t40_run(**over):
    value = {"id": RUN_ID, "path": ".github/workflows/exam-rehearsal.yml",
             "repository": {"full_name": t40.REPO}, "head_repository": {"full_name": t40.REPO},
             "event": "pull_request", "status": "completed", "conclusion": "failure",
             "run_attempt": 1, "head_sha": HEAD, "updated_at": FAILED_AT,
             "head_branch": f"lf/native-registration/{TASK}-e6e6eab5370a"}
    value.update(over)
    return value


# --- the step lists are exam-rehearsal.yml's ------------------------------------

def test_the_step_lists_are_the_workflow_s():
    select, before = t40.workflow_steps((ROOT / ".github/workflows/exam-rehearsal.yml").read_text())
    assert tuple(before) == t40.PRE_REHEARSE_STEPS
    assert list(t40.SELECT_INFRA_STEPS) == select[:2]
    assert select[2] == SELECT[3]          # the selection itself is route logic, not infrastructure


# --- classification by position ---------------------------------------------------

@pytest.mark.parametrize("step", ["Set up job", "Initialize containers", *t40.PRE_REHEARSE_STEPS])
def test_every_step_before_the_rehearsal_is_infrastructure(step):
    assert t40.pre_rehearsal_failure(infra_jobs(step)) == step


def test_the_select_checkouts_are_infrastructure_but_not_the_selection():
    for step in t40.SELECT_INFRA_STEPS:
        assert t40.pre_rehearsal_failure([select_job(step), AGGREGATE_FAILED]) == step
    assert t40.pre_rehearsal_failure([select_job(SELECT[3]), AGGREGATE_FAILED]) is None


def test_the_rehearsal_and_anything_doubtful_are_not():
    rehearsal = task_job(t40.REHEARSE_STEP)
    assert t40.pre_rehearsal_failure([select_job(), rehearsal, AGGREGATE_FAILED]) is None
    # A second task failed in its rehearsal: the run is not only infrastructure.
    other = dict(task_job(t40.REHEARSE_STEP, task="req9backend3"), id=73)
    assert t40.pre_rehearsal_failure([*infra_jobs(), other]) is None
    # Only the aggregate failed (real 50154718851, attempt 1): not infrastructure.
    assert t40.pre_rehearsal_failure([select_job(), task_job(), AGGREGATE_FAILED]) is None
    # The rehearsal step ran (not skipped) though an earlier step is marked failed.
    ran = task_job("Set up Python")
    ran["steps"][len(TASK_STEPS) - 1]["conclusion"] = "failure"
    assert t40.pre_rehearsal_failure([select_job(), ran, AGGREGATE_FAILED]) is None
    # Unknown job, no jobs, malformed steps.
    assert t40.pre_rehearsal_failure([{"name": "other", "conclusion": "failure"}]) is None
    assert t40.pre_rehearsal_failure([]) is None
    assert t40.pre_rehearsal_failure([{"name": f"rehearse_task ({TASK})", "conclusion": "failure",
                                       "steps": [{"name": "x"}]}]) is None


# --- one relaunch, by GitHub's own attempts ----------------------------------------

def reader(attempts=None, jobs=None):
    attempts = attempts or {}
    reads = []

    def read(path):
        reads.append(path)
        if path == t40.jobs_path(t40_run(run_attempt=read.attempt)):
            return {"jobs": infra_jobs() if jobs is None else jobs}
        for number, conclusion in attempts.items():
            if path == f"actions/runs/{RUN_ID}/attempts/{number}":
                return {"conclusion": conclusion}
        raise AssertionError(path)
    read.attempt, read.reads = 1, reads
    return read


def test_the_first_attempt_is_relaunched_once():
    read = reader()
    assert t40.evaluate(read, t40_run(), T0) == (t40.RERUN, "Checkout trusted main control code")
    assert read.reads == [f"actions/runs/{RUN_ID}/attempts/1/jobs?per_page=100"]
    assert t40.rerun_path(t40_run()) == f"actions/runs/{RUN_ID}/rerun-failed-jobs"


def test_an_attempt_after_the_owner_s_approval_is_the_first_execution():
    read = reader({1: "action_required"})
    read.attempt = 2
    assert t40.evaluate(read, t40_run(run_attempt=2), T0)[0] == t40.RERUN


def test_a_relaunch_that_fails_again_is_today_s_behavior():
    read = reader({1: "failure"})
    read.attempt = 2
    assert t40.evaluate(read, t40_run(run_attempt=2), T0) == (t40.TODAY, None)
    read = reader({1: "action_required", 2: "failure"})
    read.attempt = 3
    assert t40.evaluate(read, t40_run(run_attempt=3), T0) == (t40.TODAY, None)
    # Beyond the bound, no read at all.
    read = reader()
    assert t40.evaluate(read, t40_run(run_attempt=5), T0) == (t40.TODAY, None) and read.reads == []


def test_pending_running_or_waiting_for_approval_and_old_runs():
    assert t40.evaluate(reader(), t40_run(status="in_progress", conclusion=None), T0)[0] == t40.PENDING
    waiting = t40_run(run_attempt=2, conclusion="action_required")
    assert t40.evaluate(reader(), waiting, T0)[0] == t40.PENDING
    assert t40.evaluate(reader(), waiting, T0 + timedelta(hours=25))[0] == t40.TODAY
    assert t40.evaluate(reader(), t40_run(), T0 + timedelta(hours=25)) == (t40.TODAY, None)
    assert t40.evaluate(reader(), t40_run(conclusion="cancelled"), T0) == (t40.TODAY, None)
    assert t40.evaluate(reader(jobs=[select_job(), task_job(t40.REHEARSE_STEP), AGGREGATE_FAILED]),
                        t40_run(), T0) == (t40.TODAY, None)
    for untrusted in (t40_run(path=".github/workflows/ci.yml"), t40_run(event="workflow_dispatch"),
                      t40_run(head_repository={"full_name": "x/fork"}), t40_run(run_attempt="1")):
        assert t40.evaluate(reader(), untrusted, T0) == (t40.TODAY, None)


# --- P1, registration: the E2 trigger -----------------------------------------------

class TriggerGitHub:
    def __init__(self, *, jobs=None, attempt=1, comments=None, rerun_fails=False):
        self.jobs = infra_jobs() if jobs is None else jobs
        self.attempt, self.comments, self.rerun_fails = attempt, list(comments or []), rerun_fails
        self.posts = []

    def api(self, method, path, body=None):
        if method == "POST":
            if path.endswith("/rerun-failed-jobs") and self.rerun_fails:
                raise OSError("HTTP 403")
            self.posts.append((path, body))
            return {}
        if path.startswith("/pulls?state=all"):
            return [{"number": 1349, "created_at": "2026-12-18T19:20:00Z", "state": "open",
                     "head": {"ref": f"lf/native-registration/{TASK}-e6e6eab5370a", "sha": HEAD}}]
        if path == f"/commits/{HEAD}/check-runs?per_page=100":
            return {"check_runs": [{"id": 72, "name": "rehearse", "status": "completed",
                                    "conclusion": "failure", "started_at": FAILED_AT}]}
        if path == f"/actions/runs/{RUN_ID}/attempts/{self.attempt}/jobs?per_page=100":
            return {"jobs": self.jobs}
        if path.startswith(f"/actions/runs/{RUN_ID}/attempts/"):
            return {"conclusion": "action_required"}
        if path.startswith("/actions/workflows/chain-lots.yml/runs?status=queued"):
            return {"total_count": 0, "workflow_runs": []}
        if path == "/git/ref/heads/main":
            return {"object": {"sha": MAIN}}
        raise AssertionError((method, path))

    def pages(self, path):
        assert path == f"/issues/{REQUEST[4:]}/comments"
        return self.comments


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(rt, "request_of", lambda task: REQUEST)
    state = {"value": rl.OPEN}
    monkeypatch.setattr(rl, "request_state", lambda *a, **k: state["value"])
    import request_failure_notify
    monkeypatch.setattr(request_failure_notify, "emit", lambda api, run, jobs: "RUTA_NOTIFIED")
    return state


def test_registration_infra_failure_is_relaunched_without_sweep_nor_retire(world):
    gh = TriggerGitHub()
    out = rt.handle(gh, t40_run(), now=lambda: T0, sleep=lambda s: pytest.fail("no watch"))
    assert out["status"] == "T40_INFRA_RERUN_DISPATCHED"
    assert out["failed_step"] == "Checkout trusted main control code"
    assert [p for p, _ in gh.posts] == [f"/actions/runs/{RUN_ID}/rerun-failed-jobs",
                                        f"/issues/{REQUEST[4:]}/comments"]
    body = gh.posts[1][1]["body"]
    assert body.startswith(f"<!-- {t40.MARKER}:{TASK}:{RUN_ID} -->")
    assert "Checkout trusted main control code" in body and "sin retirar el examen" in body
    assert "(intento 1)" in body and "(intento 2)" in body
    assert not any("chain-lots.yml/dispatches" in p for p, _ in gh.posts)


def test_registration_after_approval_and_one_line_only(world):
    gh = TriggerGitHub(attempt=2, comments=[{"user": {"login": "github-actions[bot]"},
                                             "body": f"<!-- {t40.MARKER}:{TASK}:{RUN_ID} -->\nx"}])
    out = rt.handle(gh, t40_run(run_attempt=2), now=lambda: T0, sleep=lambda s: None)
    assert out["status"] == "T40_INFRA_RERUN_DISPATCHED"
    assert [p for p, _ in gh.posts] == [f"/actions/runs/{RUN_ID}/rerun-failed-jobs"]
    gh = TriggerGitHub(attempt=2)
    rt.handle(gh, t40_run(run_attempt=2), now=lambda: T0, sleep=lambda s: None)
    assert "(intento 2)" in gh.posts[1][1]["body"] and "(intento 3)" in gh.posts[1][1]["body"]


def test_registration_rehearsal_failure_keeps_today_s_sweep(world):
    gh = TriggerGitHub(jobs=[select_job(), task_job(t40.REHEARSE_STEP), AGGREGATE_FAILED])
    out = rt.handle(gh, t40_run(), now=lambda: T0, sleep=lambda s: None, minutes=0)
    assert out["sweep"] == "SWEEP_DISPATCHED" and out["status"] == "RETIRE_TRIGGER_NO_RETIRE_NOTIFIED"
    assert not any(p.endswith("/rerun-failed-jobs") for p, _ in gh.posts)


def test_registration_relaunch_not_dispatched_hands_over_to_the_sweep(world):
    gh = TriggerGitHub(rerun_fails=True)
    out = rt.handle(gh, t40_run(), now=lambda: T0, sleep=lambda s: pytest.fail("no watch"))
    assert out["status"] == "T40_INFRA_RERUN_NOT_DISPATCHED" and out["sweep"] == "SWEEP_DISPATCHED"


def test_registration_of_a_closed_request_is_not_relaunched(world):
    world["value"] = "CLOSED"
    gh = TriggerGitHub()
    out = rt.handle(gh, t40_run(), now=lambda: T0, sleep=lambda s: None)
    assert out["status"] == "T40_INFRA_RERUN_REQUEST_NOT_OPEN" and gh.posts == []


# --- P1, registration: the CP3.6 sweep ----------------------------------------------

@pytest.fixture
def sweep(monkeypatch):
    import chain_lots as cl
    import stale_exam as flat
    calls, reads = [], {}
    monkeypatch.setattr(flat, "rehearsal_failure", lambda pulls, checks, task: {
        "pr": 5, "head_sha": HEAD, "job_id": 72, "task_job_id": 71})
    monkeypatch.setattr(flat, "retire_decision", lambda root, task, deps, reason: "RETIRE")
    monkeypatch.setattr(cl, "rehearsal_reason", lambda task, failed: "REHEARSAL_FAIL:X")
    monkeypatch.setattr(cl, "retire_stale_exam", lambda request, task, head, reason=None: (
        calls.append(("retire", reason)) or {"status": "EXAM_STALE_RETIRE_PROPOSED"}))
    monkeypatch.setattr(cl, "require_open", lambda request, api, root=None: calls.append(("open",)))
    monkeypatch.setattr(cl, "api_list", lambda path: reads.get("comments", []))

    def raw(path):
        import json
        if path == "actions/jobs/71":
            return json.dumps({"id": 71, "run_id": RUN_ID})
        if path == f"actions/runs/{RUN_ID}":
            return json.dumps(reads["run"])
        if path == f"actions/runs/{RUN_ID}/attempts/{reads['run']['run_attempt']}/jobs?per_page=100":
            return json.dumps({"jobs": reads.get("jobs", infra_jobs())})
        if path.startswith(f"actions/runs/{RUN_ID}/attempts/"):
            return json.dumps({"conclusion": reads.get("earlier", "action_required")})
        raise AssertionError(path)
    monkeypatch.setattr(cl, "github_api_raw", raw)

    def fake_run(*args, **kw):
        calls.append(args)
        return ""
    monkeypatch.setattr(cl, "run", fake_run)
    reads["run"] = t40_run(updated_at=datetime.now(timezone.utc).isoformat())
    return cl, calls, reads


def test_sweep_relaunches_instead_of_retiring(sweep):
    cl, calls, reads = sweep
    out = cl.rehearsal_retire_step(REQUEST, TASK, "h" * 40, [])
    assert out["status"] == "T40_INFRA_RERUN_DISPATCHED"
    assert ("open",) in calls and not any(c[0] == "retire" for c in calls)
    assert ("gh", "api", "-X", "POST",
            f"repos/{cl.REPO}/actions/runs/{RUN_ID}/rerun-failed-jobs") in calls
    comment = [c for c in calls if c[:3] == ("gh", "issue", "comment")]
    assert len(comment) == 1 and f"{t40.MARKER}:{TASK}:{RUN_ID}" in comment[0][-1]


def test_sweep_waits_while_the_relaunch_runs_or_waits_for_approval(sweep):
    cl, calls, reads = sweep
    reads["run"] = dict(reads["run"], status="in_progress", conclusion=None, run_attempt=2)
    assert cl.rehearsal_retire_step(REQUEST, TASK, "h" * 40, [])["status"] == "T40_INFRA_RERUN_PENDING"
    reads["run"] = dict(reads["run"], status="completed", conclusion="action_required", run_attempt=2)
    assert cl.rehearsal_retire_step(REQUEST, TASK, "h" * 40, [])["status"] == "T40_INFRA_RERUN_PENDING"
    assert calls == []


def test_sweep_after_a_second_failure_retires_as_today(sweep):
    cl, calls, reads = sweep
    reads["run"] = dict(reads["run"], run_attempt=2)
    reads["earlier"] = "failure"
    assert cl.rehearsal_retire_step(REQUEST, TASK, "h" * 40, []) == {"status": "EXAM_STALE_RETIRE_PROPOSED"}
    assert calls == [("retire", "REHEARSAL_FAIL:X")]


def test_sweep_rehearsal_failure_retires_as_today(sweep):
    cl, calls, reads = sweep
    reads["jobs"] = [select_job(), task_job(t40.REHEARSE_STEP), AGGREGATE_FAILED]
    assert cl.rehearsal_retire_step(REQUEST, TASK, "h" * 40, []) == {"status": "EXAM_STALE_RETIRE_PROPOSED"}


def test_sweep_unreadable_github_retires_nothing(sweep, monkeypatch):
    cl, calls, reads = sweep
    monkeypatch.setattr(cl, "github_api_raw", lambda path: (_ for _ in ()).throw(ValueError("X")))
    assert cl.rehearsal_retire_step(REQUEST, TASK, "h" * 40, []) is None and calls == []


def test_sweep_relaunch_refused_retires_nothing_this_sweep(sweep, monkeypatch):
    cl, calls, reads = sweep

    def refused(*args, **kw):
        if args[:4] == ("gh", "api", "-X", "POST"):
            raise ValueError("COMMAND_FAILED")
        return ""
    monkeypatch.setattr(cl, "run", refused)
    out = cl.rehearsal_retire_step(REQUEST, TASK, "h" * 40, [])
    assert out["status"] == "T40_INFRA_RERUN_NOT_DISPATCHED" and ("retire", "REHEARSAL_FAIL:X") not in calls


# --- P2, exam PR (exam/*) -------------------------------------------------------------

class ExamApi:
    def __init__(self, *, jobs=None, attempt=1, request_comments=None, state="open"):
        self.jobs = infra_jobs() if jobs is None else jobs
        self.attempt, self.state = attempt, state
        self.request_comments = list(request_comments or [])
        self.writes = []

    def get(self, path):
        if path == f"actions/runs/{RUN_ID}/attempts/{self.attempt}/jobs?per_page=100":
            return {"jobs": self.jobs}
        if path.startswith(f"actions/runs/{RUN_ID}/attempts/"):
            return {"conclusion": "failure"}
        if path.startswith(f"actions/runs/{RUN_ID}/jobs"):
            return {"jobs": self.jobs}
        if path.startswith("pulls?state=open&head="):
            return [{"number": 1460, "head": {"ref": f"exam/{TASK}", "sha": HEAD,
                                               "repo": {"full_name": ef.REPO}},
                     "labels": [{"name": "ready-to-merge"}]}]
        if path.startswith("issues?state=open&labels=exam-request"):
            body = (f"<!-- LF_EXAM_REQUEST_TASK:{TASK} -->\n- Task ID: `{TASK}`\n- Pedido: `{REQUEST}`\n"
                    "- Lote: `SOL-004`\n- Rutas de escritura: `[\"apps/x/**\"]`\n- REQ: `[\"REQ-SBX-1\"]`\n")
            return [{"number": 1457, "state": "open", "title": f"EXAM_REQUEST: {TASK}", "body": body,
                     "user": {"login": "github-actions[bot]"}, "labels": [{"name": "exam-request"}]}]
        if path == f"issues/{REQUEST[4:]}":
            return {"number": 9, "state": self.state, "labels": [], "body": ""}
        if path.startswith(f"issues/{REQUEST[4:]}/comments"):
            return self.request_comments if "page=1" in path else []
        raise AssertionError(path)

    def raw(self, path):
        return ""

    def pages(self, path):
        return ef.GhApi.pages(self, path)

    def post(self, path, body):
        self.writes.append(("POST", path, body))

    def delete(self, path):
        self.writes.append(("DELETE", path, None))


@pytest.fixture
def exam_world(monkeypatch):
    monkeypatch.setattr(rl, "request_state", lambda request, fetch, **kw: rl.OPEN
                        if fetch(f"issues/{REQUEST[4:]}")["state"] == "open" else "CLOSED")


def exam_run(**over):
    return t40_run(head_branch=f"exam/{TASK}", updated_at=datetime.now(timezone.utc).isoformat(), **over)


def test_exam_infra_failure_is_relaunched_and_the_examiner_left_alone(exam_world):
    api = ExamApi()
    out = ef.handle(api, exam_run())
    assert out["status"] == "EXAM_T40_INFRA_RERUN" and out["pr"] == 1460
    assert [w[:2] for w in api.writes] == [("POST", f"actions/runs/{RUN_ID}/rerun-failed-jobs"),
                                           ("POST", f"issues/{REQUEST[4:]}/comments")]
    assert "PR #1460" in api.writes[1][2]["body"]
    # Nothing else: ready-to-merge stays, no exam-retry, no examiner comment.
    assert not any(w[0] == "DELETE" or "labels" in w[1] or "1457" in w[1] for w in api.writes)


def test_exam_relaunch_failing_again_is_today_s_behavior(exam_world):
    api = ExamApi(attempt=2)
    out = ef.handle(api, exam_run(run_attempt=2))
    assert out["status"] == "EXAM_T40_FAILURE_WITHOUT_VERDICT" and api.writes == []


def test_exam_rehearsal_failure_is_today_s_behavior(exam_world):
    api = ExamApi(jobs=[select_job(), task_job(t40.REHEARSE_STEP), AGGREGATE_FAILED])
    out = ef.handle(api, exam_run())
    assert out["status"] == "EXAM_T40_FAILURE_WITHOUT_VERDICT"
    assert not any(w[1].endswith("rerun-failed-jobs") for w in api.writes)


def test_exam_of_a_closed_request_is_not_relaunched(exam_world):
    api = ExamApi(state="closed")
    assert ef.handle(api, exam_run())["status"] == "EXAM_T40_REQUEST_NOT_OPEN" and api.writes == []


# --- wiring ---------------------------------------------------------------------------

def test_the_exam_job_may_relaunch_and_the_workflow_is_unchanged_otherwise():
    flow = yaml.safe_load((ROOT / ".github/workflows/exam-rehearsal-retire.yml").read_text())
    assert flow["permissions"]["actions"] == "write"
    assert flow["jobs"]["exam_branch"]["permissions"] == {
        "contents": "read", "actions": "write", "issues": "write", "pull-requests": "read"}
    assert "permissions" not in flow["jobs"]["retire"]
