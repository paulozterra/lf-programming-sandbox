"""T21: deterministic native pre-admission retry, plus real git ancestry."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pilot.orchestrator.native_infra_retry import retry_native_infra, INFRA_STEP
from pilot.worker_v08.native_proposal_push_guard import validate_proposal_only

REPO = "paulozterra/lf-programming-sandbox"
SHA = "a" * 40
TASK = "synthetic1"
TITLE = f"lf-native-auto-lf/native-proposal/{TASK}-{SHA}"


def entry(id=200, title=TITLE, event="workflow_run", status="completed",
          conclusion="failure"):
    return dict(id=id, display_title=title, event=event,
                status=status, conclusion=conclusion)


def exercise(rows, step=INFRA_STEP, branch_sha=SHA, **kwargs):
    called = []
    def api(path):
        if path == "actions/workflows/worker-native.yml/runs?per_page=100":
            return {"total_count": len(rows), "workflow_runs": rows}
        if path == "actions/runs/200/jobs?per_page=100":
            return {"total_count": 1, "jobs": [{
                "name": "native", "steps": [
                    {"name": step, "conclusion": "failure"},
                    {"name": "Admit task and registered base (fail closed until Claude registers ex6)",
                     "conclusion": "skipped"}]}]}
        raise AssertionError(path)
    def run(*args):
        called.append(args)
        if args[:3] == ("git", "ls-remote", "origin"):
            return branch_sha + "\trefs/heads/lf/native-proposal/" + TASK
        return ""
    with patch("pilot.orchestrator.native_infra_retry.validate_proposal_only",
               return_value={"task": TASK}):
        result = retry_native_infra("b" * 40, run, api, REPO, Path("."), **kwargs)
    return result, called


def test_pre_admission_runtime_failure_dispatch_once_without_proposal_write():
    result, calls = exercise([entry()])
    assert result[0]["status"] == "NATIVE_INFRA_RETRY_DISPATCHED"
    dispatch = [x for x in calls if x[:3] == ("gh", "workflow", "run")]
    assert len(dispatch) == 1
    assert "proposal_commit_sha=" + SHA in dispatch[0]
    assert "infra_retry=true" in dispatch[0]
    assert not any("push" in x for x in calls)


def test_retry_run_ledger_prevents_second_dispatch_even_when_retry_failed():
    manual = entry(201, f"lf-native-infra-retry-{TASK}-{SHA}",
                   "workflow_dispatch", conclusion="failure")
    result, calls = exercise([entry(), manual])
    assert result == []
    assert not any(x[:3] == ("gh", "workflow", "run") for x in calls)


def test_failure_after_admission_never_retries_and_head_change_blocks():
    result, calls = exercise([entry()], step="Execute original run_verified_worker")
    assert result == [] and not any(x[:3] == ("gh", "workflow", "run") for x in calls)
    result, calls = exercise([entry()], branch_sha="c" * 40)
    assert result == [] and not any(x[:3] == ("gh", "workflow", "run") for x in calls)


def _git(cwd, *args):
    return subprocess.check_output(["git", "-C", str(cwd), *args],
                                   stderr=subprocess.DEVNULL).decode().strip()


def test_historical_main_ancestor_proposal_remains_eligible():
    with TemporaryDirectory() as td:
        repo = Path(td)
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "synthetic")
        _git(repo, "config", "user.email", "synthetic@example.invalid")
        task = "synthetic1"
        reg = repo / "pilot/worker_v08/native_tasks"
        reg.mkdir(parents=True)
        (reg / (task + ".json")).write_text(json.dumps({"task_spec": {
            "write_path_patterns": ["contracts/synthetic.openapi.yaml"]}}))
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "registered")
        base = _git(repo, "rev-parse", "HEAD")
        _git(repo, "checkout", "-b", "lf/native-proposal/" + task)
        proposals = repo / "pilot/native_proposals"
        proposals.mkdir(parents=True)
        (proposals / (task + ".json")).write_text("{}")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "one proposal")
        proposal = _git(repo, "rev-parse", "HEAD")
        _git(repo, "checkout", "main")
        (repo / "later.txt").write_text("Train merged another change")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "unrelated Train main merge")
        head = _git(repo, "rev-parse", "HEAD")
        assert head != base
        result = validate_proposal_only(
            repo, proposal, main_sha=head, branch="lf/native-proposal/" + task,
            allow_historical_base=True)
        assert result["base_commit_sha"] == base
        assert result["task"] == task


def test_chg1014_the_filter_picks_and_the_live_check_authorizes_the_dispatch():
    asked = []
    # The filter lets the candidate through; the live check right before the
    # dispatch says the request closed meanwhile: nothing is dispatched.
    result, calls = exercise([entry()], filter_task=lambda t: asked.append(("filter", t)) or True,
                             allowed_task=lambda t: asked.append(("live", t)) or False)
    assert asked == [("filter", TASK), ("live", TASK)]
    assert not any(x[:3] == ("gh", "workflow", "run") for x in calls)
    # Without filter_task the filter is allowed_task, exactly as before.
    asked.clear()
    result, calls = exercise([entry()], allowed_task=lambda t: asked.append(t) or True)
    assert asked == [TASK, TASK] and result[0]["status"] == "NATIVE_INFRA_RETRY_DISPATCHED"


# --- CHG-1038: any step before the admission, by position --------------------
import pytest

from pilot.orchestrator.native_infra_retry import (
    ADMISSION_STEP, PRE_ADMISSION_STEPS, RUNNER_STEPS, pre_admission_failure,
    workflow_pre_admission_steps)

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/worker-native.yml").read_text()
STEPS = [s.get("name") or s.get("uses") for s in __import__("yaml").safe_load(WORKFLOW)["jobs"]["native"]["steps"]]
AFTER = STEPS[STEPS.index(ADMISSION_STEP):]


def job_failing(failed, *, admission="skipped", always_ok=True):
    """A GitHub jobs row for the native job of worker-native.yml with the
    step ``failed`` failed and every later step skipped (as in run
    50377212738); the always() reconcile step may still succeed."""
    rows = [{"number": 1, "name": "Set up job", "conclusion": "success"},
            {"number": 2, "name": "Initialize containers", "conclusion": "success"}]
    for number, name in enumerate(STEPS, start=3):
        rows.append({"number": number, "name": name, "conclusion": "success"})
    for row in rows:
        if row["name"] == failed:
            row["conclusion"] = "failure"
            index = rows.index(row)
            for later in rows[index + 1:]:
                later["conclusion"] = "skipped"
            break
    else:
        raise AssertionError(failed)
    for row in rows:
        if row["name"] == ADMISSION_STEP and row["conclusion"] == "skipped":
            row["conclusion"] = admission
        if always_ok and row["name"] == "Reconcile control receipt with attempt evidence (S1)":
            row["conclusion"] = "success"
    return {"name": "native", "steps": rows}


def exercise_job(rows, job, **kwargs):
    called = []
    def api(path):
        if path == "actions/workflows/worker-native.yml/runs?per_page=100":
            return {"total_count": len(rows), "workflow_runs": rows}
        if path == "actions/runs/200/jobs?per_page=100":
            return {"total_count": 1, "jobs": [job]}
        raise AssertionError(path)
    def run(*args):
        called.append(args)
        if args[:3] == ("git", "ls-remote", "origin"):
            return SHA + "\trefs/heads/lf/native-proposal/" + TASK
        return ""
    with patch("pilot.orchestrator.native_infra_retry.validate_proposal_only",
               return_value={"task": TASK}):
        result = retry_native_infra("b" * 40, run, api, REPO, Path("."), **kwargs)
    return result, [x for x in called if x[:3] == ("gh", "workflow", "run")]


def test_chg1038_pre_admission_list_is_the_workflow_order():
    # Single source: a step added before the admission in worker-native.yml
    # must be classified here too, or this fails.
    assert workflow_pre_admission_steps(WORKFLOW) == list(PRE_ADMISSION_STEPS)
    assert INFRA_STEP in PRE_ADMISSION_STEPS and ADMISSION_STEP not in PRE_ADMISSION_STEPS
    with pytest.raises(ValueError):
        workflow_pre_admission_steps(WORKFLOW.replace(ADMISSION_STEP, "renamed admission"))


@pytest.mark.parametrize("step", list(RUNNER_STEPS) + list(PRE_ADMISSION_STEPS))
def test_chg1038_any_step_before_admission_gets_one_retry(step):
    result, dispatch = exercise_job([entry()], job_failing(step))
    assert len(dispatch) == 1 and "infra_retry=true" in dispatch[0]
    assert "proposal_commit_sha=" + SHA in dispatch[0] and "attempt=1" in "".join(dispatch[0])
    assert result == [{"status": "NATIVE_INFRA_RETRY_DISPATCHED", "task": TASK, "proposal_sha": SHA,
                       "source_run_id": 200, "failed_step": step}]


@pytest.mark.parametrize("step", AFTER)
def test_chg1038_failure_at_or_after_admission_is_never_retried(step):
    job = job_failing(step)
    assert pre_admission_failure(job) is None
    result, dispatch = exercise_job([entry()], job)
    assert result == [] and dispatch == []


def test_chg1038_real_case_run_50377212738_shape():
    # Step 3 "Checkout trusted main control code" failed (network); the
    # always() reconcile step ran and succeeded; the admission was skipped.
    job = job_failing("Checkout trusted main control code")
    assert [s["number"] for s in job["steps"] if s["name"] == "Checkout trusted main control code"] == [3]
    assert pre_admission_failure(job) == "Checkout trusted main control code"
    # The ledger (any run named lf-native-infra-retry-<task>-<sha>) stops a
    # second one, whatever its result, as the manual relaunch 50381322462 did.
    for conclusion in ("failure", "success", None):
        manual = entry(201, f"lf-native-infra-retry-{TASK}-{SHA}", "workflow_dispatch",
                       status="completed" if conclusion else "in_progress", conclusion=conclusion)
        assert exercise_job([entry(), manual], job) == ([], [])


def test_chg1038_admission_not_skipped_or_ambiguous_is_not_infrastructure():
    for admission in ("success", "failure", None):
        assert pre_admission_failure(job_failing("Set up Python", admission=admission)) is None
    job = job_failing("Set up Python")
    job["steps"].append({"number": 98, "name": ADMISSION_STEP, "conclusion": "skipped"})
    assert pre_admission_failure(job) is None  # admission listed twice
    job = job_failing("Set up Python")
    job["steps"][0]["number"] = "1"
    assert pre_admission_failure(job) is None  # untrusted step numbering
    job = job_failing("Set up Python")
    job["name"] = "other"
    assert pre_admission_failure(job) is None
    # An unknown step name before the admission (workflow changed but the
    # list did not): not classified, no retry.
    job = job_failing("Set up Python")
    job["steps"][4]["name"] = "Some new step"
    assert pre_admission_failure(job) is None
    # No failed step at all (runner lost): conservative, no retry.
    job = job_failing("Set up Python")
    for row in job["steps"]:
        row["conclusion"] = "skipped" if row["conclusion"] == "failure" else row["conclusion"]
    assert pre_admission_failure(job) is None


def test_chg1038_rule8_the_t13_check_of_before_is_kept():
    # T21 as it was: T13 failed and the admission, if listed, skipped. Also
    # the old unnumbered shape without the admission row still retries.
    legacy = {"name": "native", "steps": [{"name": INFRA_STEP, "conclusion": "failure"}]}
    assert pre_admission_failure(legacy) == INFRA_STEP
    result, dispatch = exercise_job([entry()], legacy)
    assert len(dispatch) == 1 and result[0]["failed_step"] == INFRA_STEP
    result, dispatch = exercise_job([entry()], job_failing(INFRA_STEP))
    assert len(dispatch) == 1 and result[0]["failed_step"] == INFRA_STEP


def test_chg1038_a_later_worker_run_for_the_same_sha_supersedes():
    later = entry(300, conclusion="success")
    result, dispatch = exercise_job([entry(), later], job_failing("Set up Python"))
    assert result == [] and dispatch == []


def test_chg1038_closed_request_and_moved_head_never_dispatch():
    job = job_failing("Checkout trusted main control code")
    result, dispatch = exercise_job([entry()], job, allowed_task=lambda t: False)
    assert result == [{"task": TASK, "status": "REQUEST_CLOSED"}] and dispatch == []
