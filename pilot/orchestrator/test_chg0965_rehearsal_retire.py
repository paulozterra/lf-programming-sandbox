"""CHG-0965: a failed registration rehearsal opens the E2 retire by itself;
the stage watchdog does not call a request stalled while its step runs.

Synthetic GitHub state only. The end-to-end case with the real req-1338
history (#1349 and the merges of #1340 and #1344) is the route-rehearsal kind
retire-trigger."""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("", "pilot", "pilot/orchestrator"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

import rehearsal_retire_trigger as rt                           # noqa: E402
from pilot.orchestrator import request_lifecycle as rl           # noqa: E402

_spec = importlib.util.spec_from_file_location("request_stage_watchdog",
                                               ROOT / "pilot/request_stage_watchdog.py")
wd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wd)

TASK = "req9backend2"
REQUEST = "req-9"
HEAD = "a" * 40
MAIN = "b" * 40
FAILED_AT = "2026-12-14T19:55:15Z"
T0 = datetime(2026, 12, 14, 19, 55, 15, tzinfo=timezone.utc)


def _run(**extra):
    run = {"id": 4242, "path": ".github/workflows/exam-rehearsal.yml",
           "repository": {"full_name": rt.REPO}, "head_repository": {"full_name": rt.REPO},
           "event": "pull_request", "status": "completed", "conclusion": "failure",
           "head_branch": f"lf/native-registration/{TASK}-e6e6eab5370a", "head_sha": HEAD,
           "updated_at": FAILED_AT}
    run.update(extra)
    return run


# --- which runs are a failed registration rehearsal -----------------------------

def test_only_a_failed_pull_request_rehearsal_of_a_registration_draft_counts():
    assert rt.failed_registration(_run()) == TASK
    assert rt.failed_registration(_run(
        head_branch=f"lf/native-registration/reanchor-{TASK}-e6e6eab5370a")) == TASK
    # CHG-1017: the early T40 that CP3.6 dispatches on a registration draft.
    assert rt.failed_registration(_run(event="workflow_dispatch")) == TASK
    refusals = {
        "RETIRE_TRIGGER_NOT_A_FAILURE": [_run(conclusion="success"), _run(conclusion="cancelled")],
        "RETIRE_TRIGGER_NOT_A_REGISTRATION": [_run(head_branch="exam/req9backend2"),
                                              _run(head_branch="lf/native-registration/x"),
                                              _run(event="workflow_dispatch", head_branch="main")],
        "RETIRE_TRIGGER_RUN_UNTRUSTED": [
            _run(path=".github/workflows/ci.yml"), _run(event="push"), _run(event="workflow_run"),
            _run(head_repository={"full_name": "someone/fork"}), _run(status="in_progress"),
            _run(head_sha="xyz"), _run(id="4242")],
    }
    for code, runs in refusals.items():
        for run in runs:
            with pytest.raises(rt.TriggerRefused, match=code):
                rt.failed_registration(run)


# --- dispatch, watch, notify ----------------------------------------------------

class FakeGitHub:
    def __init__(self, *, queued=0, pulls=None, comments=None, rehearse="failure"):
        self.queued, self.pulls = queued, list(pulls or [])
        self.comments = list(comments or [])
        self.rehearse = rehearse
        self.posts = []

    def registration(self):
        return {"number": 1349, "created_at": "2026-12-14T19:46:58Z", "state": "open",
                "head": {"ref": f"lf/native-registration/{TASK}-e6e6eab5370a", "sha": HEAD}}

    def api(self, method, path, body=None):
        if method == "POST":
            self.posts.append((path, body))
            return {}
        if path.startswith("/pulls?state=all"):
            return [self.registration(), *self.pulls]
        if path == f"/commits/{HEAD}/check-runs?per_page=100":
            return {"check_runs": [{"id": 1, "name": "rehearse", "status": "completed",
                                    "conclusion": self.rehearse, "started_at": FAILED_AT}]}
        if path.startswith("/actions/workflows/chain-lots.yml/runs?status=queued"):
            return {"total_count": self.queued, "workflow_runs": []}
        if path == "/git/ref/heads/main":
            return {"object": {"sha": MAIN}}
        raise AssertionError((method, path))

    def pages(self, path):
        assert path == f"/issues/{REQUEST[4:]}/comments"
        return self.comments


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(rt, "request_of", lambda task: REQUEST)
    monkeypatch.setattr(rl, "request_state", lambda *a, **k: rl.OPEN)
    notices = []
    import request_failure_notify
    monkeypatch.setattr(request_failure_notify, "emit",
                        lambda api, run, jobs: notices.append(run) or "RUTA_NOTIFIED")
    return notices


class Clock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += timedelta(seconds=seconds)


def test_failed_registration_dispatches_one_sweep_and_resolves_on_the_retire(world):
    gh = FakeGitHub()
    clock = Clock(T0 + timedelta(minutes=1))
    retire = {"number": 1350, "created_at": "2026-12-14T19:58:00Z",
              "head": {"ref": f"lf/exam-retire/{TASK}-e6e6eab5370a"}}

    def sleep(seconds):
        clock.sleep(seconds)
        gh.pulls = [retire]          # the sweep opened the retire meanwhile
    out = rt.handle(gh, _run(), now=clock, sleep=sleep)
    assert out["status"] == "RETIRE_TRIGGER_RESOLVED"
    assert out["resolution"] == "RETIRE_OPENED:1350" and out["sweep"] == "SWEEP_DISPATCHED"
    assert gh.posts == [("/actions/workflows/chain-lots.yml/dispatches",
                         {"ref": "main", "inputs": {"sweep": "true", "base_sha": MAIN}})]
    assert world == []


def test_a_queued_sweep_is_not_duplicated(world):
    gh = FakeGitHub(queued=1, pulls=[{"number": 1350, "created_at": "2026-12-14T19:56:00Z",
                                      "head": {"ref": f"lf/exam-retire/{TASK}-e6e6eab5370a"}}])
    out = rt.handle(gh, _run(), now=Clock(T0), sleep=lambda s: None)
    assert out["sweep"] == "SWEEP_ALREADY_QUEUED" and gh.posts == []
    assert out["resolution"] == "RETIRE_OPENED:1350"


def test_an_old_retire_of_the_same_task_does_not_count(world):
    old = {"number": 1200, "created_at": "2026-12-10T10:00:00Z",
           "head": {"ref": f"lf/exam-retire/{TASK}-0123456789ab"}}
    gh = FakeGitHub(pulls=[old])
    clock = Clock(T0)
    out = rt.handle(gh, _run(), now=clock, sleep=clock.sleep)
    assert out["status"] == "RETIRE_TRIGGER_NO_RETIRE_NOTIFIED"


def test_no_retire_after_twenty_minutes_notifies_the_request_once(world):
    gh = FakeGitHub()
    clock = Clock(T0)
    out = rt.handle(gh, _run(), now=clock, sleep=clock.sleep)
    assert out["status"] == "RETIRE_TRIGGER_NO_RETIRE_NOTIFIED" and out["minutes"] >= 20
    assert clock.now - T0 >= timedelta(minutes=20)
    assert clock.now - T0 < timedelta(minutes=22)
    (run,) = world
    assert run["failure_code"] == "PEDIDO_ESTANCADO:REGISTRO_SIN_RETIRO"
    assert run["head_branch"] == f"lf/request/{REQUEST}" and run["id"] == 4242
    assert run["html_url"].endswith("/actions/runs/4242")


def test_loop_stop_superseded_failure_or_closed_request_resolve_without_notice(world, monkeypatch):
    stop = {"user": {"login": "github-actions[bot]"},
            "body": f"<!-- LF_EXAM_NOTICE:{TASK}:EXAM_REHEARSAL_LOOP_STOPPED (REHEARSAL_FAIL:x) -->"}
    out = rt.handle(FakeGitHub(comments=[stop]), _run(), now=Clock(T0), sleep=lambda s: None)
    assert out["resolution"] == "LOOP_STOPPED_NOTIFIED"
    forged = dict(stop, user={"login": "someone"})
    clock = Clock(T0)
    out = rt.handle(FakeGitHub(comments=[forged]), _run(), now=clock, sleep=clock.sleep)
    assert out["status"] == "RETIRE_TRIGGER_NO_RETIRE_NOTIFIED"
    gh = FakeGitHub()
    calls = {"n": 0}

    def sleep(seconds):
        calls["n"] += 1
        gh.rehearse = "success"      # the registration was re-rehearsed and passed
    out = rt.handle(gh, _run(), now=Clock(T0), sleep=sleep)
    assert out["resolution"] == "REHEARSAL_FAILURE_SUPERSEDED" and calls["n"] == 1
    monkeypatch.setattr(rl, "request_state", lambda *a, **k: rl.SUSPENDED)
    out = rt.handle(FakeGitHub(), _run(), now=Clock(T0), sleep=lambda s: None)
    assert out["resolution"] == "REQUEST_NOT_OPEN"
    assert len(world) == 1


def test_a_failure_the_sweep_would_not_see_dispatches_nothing(world):
    gh = FakeGitHub(rehearse="success")
    out = rt.handle(gh, _run(), now=Clock(T0), sleep=lambda s: None)
    assert out["status"] == "RETIRE_TRIGGER_FAILURE_NOT_CURRENT" and gh.posts == []
    gh = FakeGitHub()
    out = rt.handle(gh, _run(head_sha="c" * 40), now=Clock(T0), sleep=lambda s: None)
    assert out["status"] == "RETIRE_TRIGGER_FAILURE_NOT_CURRENT" and gh.posts == []


def test_main_reads_the_run_from_github_and_reports_refusals(monkeypatch, capsys):
    import request_failure_notify
    seen = []

    class Api:
        def __init__(self, token):
            assert token == "t"

        def api(self, method, path, body=None):
            seen.append(path)
            return _run(conclusion="success")
    monkeypatch.setattr(request_failure_notify, "Github", Api)
    monkeypatch.setenv("GITHUB_REPOSITORY", rt.REPO)
    monkeypatch.setenv("GH_TOKEN", "t")
    assert rt.main(["--run-id", "4242"]) == 0
    assert seen == ["/actions/runs/4242"]
    assert '"status": "RETIRE_TRIGGER_NOT_A_FAILURE"' in capsys.readouterr().out


# --- the workflow ---------------------------------------------------------------

def _workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text("utf-8"))


def test_workflow_wakes_on_the_rehearsal_and_runs_trusted_main_only():
    doc = _workflow("exam-rehearsal-retire.yml")
    rehearsal = _workflow("exam-rehearsal.yml")
    assert rehearsal["name"] == rt.REHEARSAL_NAME
    on = doc.get(True) or doc.get("on")
    assert on == {"workflow_run": {"workflows": [rt.REHEARSAL_NAME], "types": ["completed"]}}
    assert doc["permissions"] == {"contents": "read", "actions": "write", "checks": "read",
                                  "issues": "write", "pull-requests": "read"}
    job = doc["jobs"]["retire"]
    for needle in ("conclusion == 'failure'", "event == 'pull_request'",
                   "event == 'workflow_dispatch'",  # CHG-1017
                   "head_repository.full_name == github.repository",
                   "startsWith(github.event.workflow_run.head_branch, 'lf/native-registration/')"):
        assert needle in job["if"]
    checkout = job["steps"][0]
    assert checkout["with"]["ref"] == "refs/heads/main"
    assert checkout["with"]["persist-credentials"] is False
    for step in job["steps"]:
        if "uses" in step:
            assert len(step["uses"].split("@", 1)[1]) == 40
    run = job["steps"][-1]
    assert "pilot/orchestrator/rehearsal_retire_trigger.py" in run["run"]
    assert '--run-id "$REHEARSAL_RUN_ID"' in run["run"]
    assert run["env"]["REHEARSAL_RUN_ID"] == "${{ github.event.workflow_run.id }}"
    assert job["timeout-minutes"] >= run["timeout-minutes"] > rt.NO_RETIRE_MINUTES + 2
    text = (ROOT / ".github/workflows/exam-rehearsal-retire.yml").read_text("utf-8")
    assert "secrets." not in text and "head_sha" not in text


def test_the_sweep_it_dispatches_is_the_one_that_opens_the_retire():
    chain = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    assert "def rehearsal_retire_step(" in chain
    # CHG-0983: on the candidate's own exam (lot task or its registration variant)
    assert "step = rehearsal_retire_step(request, candidate, head, dependency_tasks)" in chain
    workflow = _workflow("chain-lots.yml")
    on = workflow.get(True) or workflow.get("on")
    assert {"sweep", "base_sha"} <= set(on["workflow_dispatch"]["inputs"])


# --- the stage watchdog ---------------------------------------------------------

MERGED = "2026-12-14T17:51:30Z"


class StageAPI:
    def __init__(self, runs):
        self.runs = runs

    def api(self, method, path, body=None):
        if path == "/pulls/1340":
            return {"number": 1340, "merged": True, "merge_commit_sha": MAIN,
                    "merged_at": MERGED, "base": {"ref": "main"},
                    "head": {"ref": "lf/generated-t7/" + "d" * 12, "repo": {"full_name": wd.REPO}}}
        if path == "/actions/runs/777":
            return {"id": 777, "conclusion": "success",
                    "html_url": f"https://github.com/{wd.REPO}/actions/runs/777",
                    "path": ".github/workflows/sandbox-train.yml",
                    "repository": {"full_name": wd.REPO}}
        if path == "/issues/1338":
            return {"number": 1338, "state": "open"}
        if path.startswith("/actions/workflows/chain-lots.yml/runs"):
            return {"workflow_runs": self.runs}
        raise AssertionError((method, path))


def _chain(title, created, status="completed", conclusion="success"):
    return {"path": ".github/workflows/chain-lots.yml", "display_title": title,
            "created_at": created, "status": status, "conclusion": conclusion}


def _evaluate(runs, minutes_after=40, monkeypatch=None):
    monkeypatch.setattr(wd, "request_slugs", lambda pr, sha: ("ANALYSIS_MERGED", [REQUEST_1338]))
    now = datetime(2026, 12, 14, 17, 51, 30, tzinfo=timezone.utc) + timedelta(minutes=minutes_after)
    return wd.evaluate(StageAPI(runs), 1340, MAIN, 777, now, wd.stage_config())


REQUEST_1338 = "req-1338"


def test_a_sweep_after_the_merge_is_the_expected_next_run(monkeypatch):
    # req-1338: the request-specific run was displaced, the sweep ran.
    runs = [_chain("CP3.6 req-1338 PR 1340", "2026-12-14T17:55:47Z", conclusion="cancelled"),
            _chain("CP3.6 sweep 49353815528", "2026-12-14T17:55:48Z")]
    calls = []
    monkeypatch.setattr(wd, "emit", lambda *a: calls.append(a) or "RUTA_NOTIFIED")
    assert _evaluate(runs, monkeypatch=monkeypatch)[0] == "STAGE_NEXT_RUN_FOUND"
    assert calls == []


def test_a_sweep_before_the_merge_or_displaced_still_alerts(monkeypatch):
    calls = []
    monkeypatch.setattr(wd, "emit", lambda *a: calls.append(a) or "RUTA_NOTIFIED")
    for runs in ([_chain("CP3.6 sweep 1", "2026-12-14T17:40:00Z")],
                 [_chain("CP3.6 sweep 2", "2026-12-14T17:55:48Z", conclusion="cancelled")],
                 [_chain("CP3.6 sweep 3", "2026-12-14T17:55:48Z", conclusion="skipped")]):
        assert _evaluate(runs, monkeypatch=monkeypatch)[0] == "STAGE_STALLED_NOTIFIED"
    assert len(calls) == 3


def test_no_stalled_alert_while_the_expected_step_is_in_course(monkeypatch):
    calls = []
    monkeypatch.setattr(wd, "emit", lambda *a: calls.append(a) or "RUTA_NOTIFIED")
    # A CP3.6 run (any title, even started before the merge) still running.
    runs = [_chain("CP3.6 main", "2026-12-14T17:40:00Z", status="in_progress", conclusion=None)]
    status, remaining = _evaluate(runs, monkeypatch=monkeypatch)
    assert (status, remaining) == ("STAGE_AWAITING_NEXT_RUN", 1) and calls == []
    queued = [_chain("CP3.6 main", "2026-12-14T17:40:00Z", status="queued", conclusion=None)]
    assert _evaluate(queued, monkeypatch=monkeypatch)[0] == "STAGE_AWAITING_NEXT_RUN"
    assert calls == []


def test_request_merged_stage_keeps_its_exact_t7_title():
    class T7(StageAPI):
        def api(self, method, path, body=None):
            if path.startswith("/actions/workflows/t7-request.yml/runs"):
                return {"workflow_runs": [{"path": ".github/workflows/t7-request.yml",
                                           "display_title": "CP3.6 sweep 1",
                                           "created_at": "2026-12-14T18:00:00Z",
                                           "status": "completed", "conclusion": "success"}]}
            return super().api(method, path, body)
    assert not wd.next_run_seen(T7([]), "REQUEST_MERGED", 1340, REQUEST_1338, MERGED,
                                wd.stage_config())
