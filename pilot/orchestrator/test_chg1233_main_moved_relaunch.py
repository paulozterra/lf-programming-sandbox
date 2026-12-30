"""CHG-1233: a CP3.5 integration that stopped before judging or publishing
anything (main advanced under it, or an earlier step failed) is relaunched on
the current main, at most twice; a real failure never is. Offline."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from pilot.config.testing import install_project_config
from pilot.orchestrator import chain_lots
from pilot.orchestrator import native_integration_replay as replay
from pilot.orchestrator import native_verified_integration as cp35

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("chg1233_notify", ROOT / "pilot/request_failure_notify.py")
notify = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(notify)

REPO = "paulozterra/lf-programming-sandbox"
# The real case (29/12/2026): PASS 52629983987, integration 52630704272.
TASK = "req1673backend1"
SOURCE, FAILED = 52629983987, 52630704272
TITLE = f"lf-native-auto-lf/native-proposal/{TASK}-b93ebfa6d19267e2b4134c1871b71c2428c879ea"
MAIN = "0d07c955dbe72326c0c0434c9577f12c908d8de7"
ENDED = datetime(2026, 12, 29, 22, 49, 39, tzinfo=timezone.utc)
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/native-verified-integration.yml").read_text("utf-8"))
NAMES = [step["name"] for step in WORKFLOW["jobs"]["integrate"]["steps"]]


def job(failed=replay.INTEGRATE_STEP, *, moved=True):
    """The jobs row GitHub gives when `failed` is the first failed step."""
    steps, broken = [{"name": "Set up job", "number": 1, "conclusion": "success"}], False
    for number, name in enumerate(NAMES, 2):
        if name == failed:
            conclusion, broken = "failure", True
        elif name == replay.MAIN_MOVED_STEP:
            conclusion = "success" if failed == replay.INTEGRATE_STEP and moved else "skipped"
        elif name.startswith(("Never approve", "Wake request")):
            conclusion = "success"
        else:
            conclusion = "skipped" if broken else "success"
        steps.append({"name": name, "number": number, "conclusion": conclusion})
    return {"name": "integrate", "conclusion": "failure", "steps": steps}


def worker(id=SOURCE, title=TITLE, **over):
    return {"id": id, "status": "completed", "conclusion": "success", "event": "workflow_run",
            "head_branch": "main", "head_sha": MAIN, "run_attempt": 1,
            "repository": {"full_name": REPO}, "path": replay.WORKER_PATH,
            "display_title": title, **over}


def integration(id=FAILED, title="CP3.5 " + TITLE, event="workflow_run", **over):
    return {"id": id, "status": "completed", "conclusion": "failure", "event": event,
            "head_branch": "main", "head_sha": MAIN, "run_attempt": 1,
            "repository": {"full_name": REPO}, "path": replay.INTEGRATION_PATH,
            "display_title": title, "updated_at": ENDED.strftime("%Y-%m-%dT%H:%M:%SZ"), **over}


def recovery(id, **over):
    return integration(id, replay.replay_title(SOURCE), "workflow_dispatch", **over)


def sweep(tmp_path, runs=None, workers=None, jobs=None, branch=False, allowed_task=None,
          log="CP35_MAIN_MOVED_BEFORE_PUBLICATION"):
    install_project_config(tmp_path)
    reg = tmp_path / "pilot/worker_v08/native_tasks" / (TASK + ".json")
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(json.dumps({"task_spec": {"write_path_patterns": [
        "contracts/sbx-rem-list.openapi.yaml"]}}))
    runs = [integration()] if runs is None else runs
    workers = [worker()] if workers is None else workers
    dispatched = []

    def api(path):
        if "/runs?" in path:
            rows = workers if "worker-native.yml" in path else runs
            return {"total_count": len(rows), "workflow_runs": rows}
        found = jobs if jobs is not None else job()
        return {"total_count": 1, "jobs": [found]}

    def run(*args):
        if args[:2] == ("git", "ls-remote"):
            return "f" * 40 + " " + args[-1] if branch else ""
        if args[:3] == ("gh", "run", "view"):
            return "integrate\t" + log
        assert args[:4] == ("gh", "workflow", "run", replay.INTEGRATION), args
        dispatched.append(args)
        return ""
    out = replay.recover("a" * 40, run, api, REPO, tmp_path, allowed_tasks={TASK},
                         allowed_task=allowed_task)
    return out, dispatched


def test_real_case_is_relaunched_on_the_current_main(tmp_path):
    out, dispatched = sweep(tmp_path)
    assert out == [{"status": "INTEGRATION_RELAUNCHED", "relaunch": 1, "source_run_id": SOURCE,
                    "failed_integration_run_id": FAILED, "task": TASK,
                    "failed_step": replay.MAIN_MOVED_STEP}]
    assert len(dispatched) == 1 and dispatched[0][-1] == f"source_run_id={SOURCE}"
    # main may also have moved while the Worker ran: the two SHAs differ.
    assert sweep(tmp_path, runs=[integration(head_sha="b" * 40)])[1]


def test_at_most_two_relaunches_per_pass_run(tmp_path):
    first = [integration(), recovery(FAILED + 1)]
    assert sweep(tmp_path, runs=first)[0][0]["relaunch"] == 2
    out, dispatched = sweep(tmp_path, runs=first + [recovery(FAILED + 2)])
    assert out[0]["status"] == "INTEGRATION_RELAUNCH_EXHAUSTED" and dispatched == []
    # A cancelled relaunch delivered nothing, but it counts.
    cancelled = [integration(), recovery(FAILED + 1, conclusion="cancelled")]
    assert sweep(tmp_path, runs=cancelled)[0][0]["relaunch"] == 2


@pytest.mark.parametrize("step", replay.PRE_INTEGRATION_STEPS)
def test_a_failure_before_the_integration_step_is_relaunched(tmp_path, step):
    out, dispatched = sweep(tmp_path, jobs=job(step))
    assert out[0]["failed_step"] == step and len(dispatched) == 1


@pytest.mark.parametrize("found", [
    job(moved=False),                                        # judged by the integration
    job("Never approve or label ready-to-merge automatically"),
    dict(job(), conclusion="cancelled"),
    dict(job(), name="other"),
    dict(job(), steps=None),
    dict(job(), steps=[s for s in job()["steps"] if s["name"] != replay.INTEGRATE_STEP]),
])
def test_a_real_or_doubtful_failure_is_never_relaunched(tmp_path, found):
    # The log says "main moved" in every case: the text is never the evidence.
    assert sweep(tmp_path, jobs=found) == ([], [])


@pytest.mark.parametrize("world", [
    dict(runs=[integration(), recovery(FAILED + 1, status="queued", conclusion=None)]),
    dict(runs=[integration(), recovery(FAILED + 1, conclusion="success")]),
    dict(runs=[integration(conclusion="cancelled")]),        # recover_unstarted owns it
    dict(runs=[integration(run_attempt=2)]),
    dict(runs=[integration(head_branch="other")]),
    dict(workers=[worker(conclusion="failure")]),
    dict(workers=[worker(), worker(SOURCE - 1)]),            # one title, two PASS runs
    dict(workers=[worker(), worker(SOURCE + 5, TITLE[:-40] + "c" * 40)]),  # a newer PASS
    dict(allowed_task=lambda task: False),                   # request closed meanwhile
])
def test_nothing_is_relaunched_outside_the_rules(tmp_path, world):
    assert sweep(tmp_path, **world) == ([], [])


def test_a_published_branch_is_never_recreated(tmp_path):
    out, dispatched = sweep(tmp_path, branch=True)
    assert [row["status"] for row in out] == ["INTEGRATION_ALREADY_PUBLISHED"] and dispatched == []


def test_workflow_and_classifier_name_the_same_steps():
    at = NAMES.index(replay.INTEGRATE_STEP)
    assert tuple(NAMES[:at]) == replay.PRE_INTEGRATION_STEPS
    assert NAMES[at + 1] == replay.MAIN_MOVED_STEP
    steps = WORKFLOW["jobs"]["integrate"]["steps"]
    assert steps[at]["id"] == "integrate"
    assert steps[at + 1]["if"] == "failure() && steps.integrate.outputs.main_moved == 'true'"


@pytest.mark.parametrize("code,said", [
    ("MAIN_MOVED_BEFORE_PUBLICATION", True), ("MAIN_NOT_CURRENT", True),
    ("TASK_BASE_STALE", False), ("PATCH_SCOPE_INVALID", False), ("C9_CHECK_FAILED", False),
])
def test_only_a_moved_main_opens_the_relaunch(tmp_path, monkeypatch, code, said):
    output = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setattr("sys.argv", ["cp35", "--run-id", "1"])
    monkeypatch.setattr(cp35, "get_verified_patch", lambda run_id: cp35.block(code))
    assert cp35.main() == 1
    assert (output.read_text() if output.exists() else "") == ("main_moved=true\n" if said else "")


def test_main_moved_is_raised_before_anything_is_published():
    import inspect
    text = inspect.getsource(cp35.publish)
    moved = text.index('block("MAIN_MOVED_BEFORE_PUBLICATION")')
    for published in ('"switch", "-c", branch', '"git", "commit"', '"git", "push"', '"gh", "pr", "create"'):
        assert moved < text.index(published), published


def test_one_line_on_the_request_issue(monkeypatch):
    posted = []
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: posted.append(a) or "")
    monkeypatch.setattr(chain_lots, "require_open", lambda *a, **k: None)
    monkeypatch.setattr(chain_lots, "github_api_raw", lambda path: json.dumps(
        {"workflow_runs": [{"id": FAILED + 9, "display_title": replay.replay_title(SOURCE)}]}))
    row = {"status": "INTEGRATION_RELAUNCHED", "source_run_id": SOURCE, "task": TASK,
           "failed_integration_run_id": FAILED, "failed_step": replay.MAIN_MOVED_STEP}
    out = chain_lots.announce_integration_relaunches("req-1673", [row, {"status": "other"}])
    assert [x["status"] for x in out] == ["INFRA_RETRY_NOTICE_POSTED"] and len(posted) == 1
    assert posted[0][3] == "1673" and str(FAILED + 9) in posted[0][-1]
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: chain_lots.deny("X"))
    assert chain_lots.announce_integration_relaunches("req-1673", [row])[0]["status"] == \
        "INFRA_RETRY_NOTICE_FAILED"


class Reads:
    def __init__(self, dispatched=(), original="failure", source="success"):
        self.dispatched, self.original, self.source, self.paths = dispatched, original, source, []

    def api(self, method, path, body=None):
        assert method == "GET"
        self.paths.append(path)
        if "worker-native.yml" in path:
            return {"workflow_runs": [worker()]}
        if "event=workflow_dispatch" in path:
            return {"workflow_runs": list(self.dispatched)}
        if "event=workflow_run" in path:
            return {"workflow_runs": [integration(conclusion=self.original)]}
        assert path == f"/actions/runs/{SOURCE}", path
        return worker(conclusion=self.source)


def test_the_notice_waits_for_the_relaunch_and_the_last_failure_is_notified():
    soon, late = ENDED + timedelta(minutes=5), ENDED + timedelta(hours=2)
    defer = notify.integration_retry_deferral
    assert defer(Reads(), integration(), [job()], soon) == notify.INFRA_PENDING
    assert defer(Reads(), integration(), [job()], late) is None            # it never came
    again = [recovery(FAILED + 1)]
    assert defer(Reads(again), integration(), [job()], late) == notify.INFRA_RELAUNCHED
    assert defer(Reads(again), again[0], [job()], soon) == notify.INFRA_PENDING
    last = again + [recovery(FAILED + 2)]
    assert defer(Reads(last), last[1], [job()], soon) is None              # limit reached
    reads = Reads()
    assert defer(reads, integration(), [job(moved=False)], soon) is None and reads.paths == []


def test_a_cancelled_relaunch_never_hides_the_failure():
    soon, late = ENDED + timedelta(minutes=5), ENDED + timedelta(hours=2)
    defer = notify.integration_retry_deferral
    first, second = (recovery(FAILED + n, conclusion="cancelled") for n in (1, 2))
    # Both cancelled: nothing is left to relaunch, so the original is notified.
    assert defer(Reads([first, second]), integration(), [job()], soon) is None
    # The first failed and the last was cancelled: the first is the one to notify.
    failed = recovery(FAILED + 1)
    assert defer(Reads([failed, second]), failed, [job()], soon) is None
    assert defer(Reads([failed, second]), integration(), [job()], soon) == notify.INFRA_RELAUNCHED
    # One cancelled: the next may come, one hour from that cancellation.
    recent = recovery(FAILED + 1, conclusion="cancelled",
                      updated_at=(late - timedelta(minutes=5)).isoformat())
    assert defer(Reads([recent]), integration(), [job()], late) == notify.INFRA_PENDING
    assert defer(Reads([first]), integration(), [job()], late) is None
    # Still running, or the second one ran: it carries its own result.
    running = recovery(FAILED + 2, status="in_progress", conclusion=None)
    assert defer(Reads([first, running]), integration(), [job()], late) == notify.INFRA_RELAUNCHED


def test_a_failed_relaunch_is_bound_to_its_request():
    bound = notify.bound_integration_relaunch(Reads(), recovery(FAILED + 1))
    assert notify._worker_title_task(bound) == TASK and bound["id"] == FAILED + 1
    # A conflict replay comes from an integration that worked: T46 notifies it.
    replayed = recovery(FAILED + 1)
    assert notify.bound_integration_relaunch(Reads(original="success"), replayed) is replayed
    assert notify.bound_integration_relaunch(Reads(source="failure"), replayed) is replayed
    reads = Reads()
    assert notify.bound_integration_relaunch(reads, integration()) == integration() and reads.paths == []
