"""CHG-1234: the Train approves nothing once the checks are green, counts the
recovery grace from the end of the CI, and names GitHub's request limit when it
stops. Offline."""
import io
import json
import os
import sys
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sandbox_train as train  # noqa: E402

SHA = "c" * 40
REPO = "paulozterra/lf-programming-sandbox"
NAME = "estándares (catálogo y checks)"
GREEN = {n: {"id": i, "status": "completed", "conclusion": "success"}
         for i, n in enumerate(train.REQUIRED, 1)}


def pr():
    return {"number": 91, "state": "open", "draft": False, "labels": [{"name": "ready-to-merge"}],
            "head": {"sha": SHA, "ref": "lf/generated-t7/x", "repo": {"full_name": REPO}},
            "base": {"ref": "main"}}


def wait(api, checks, clock=None, limit=1500):
    now = clock or [0]
    with patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO}), \
         patch.object(train, "api", side_effect=api), \
         patch.object(train, "pr_data", return_value=pr()), \
         patch.object(train, "needs_rehearsal", return_value=False), \
         patch.object(train, "checks_for_head", side_effect=lambda sha: checks(now[0])), \
         patch.object(train, "WAIT_SECONDS", limit), \
         patch.object(train.time, "monotonic", side_effect=lambda: now[0]), \
         patch.object(train.time, "sleep", side_effect=lambda s: now.__setitem__(0, now[0] + s)):
        return train.await_checks(91, SHA, set())


# 1. #1675, run 52595391151: approved 8 s before the merge with green checks.

def pending_api(posts):
    def api(method, path, body=None, expected=(200,)):
        if method == "POST":
            posts.append(path)
            return {}
        return {"workflow_runs": [{"id": 5, "head_sha": SHA, "event": "pull_request",
                                   "status": "action_required", "path": ".github/workflows/ci.yml",
                                   "head_repository": {"full_name": REPO}}]}
    return api


def test_green_checks_approve_nothing():
    posts = []
    assert wait(pending_api(posts), lambda now: GREEN) == GREEN
    assert posts == []


@pytest.mark.parametrize("bad", [
    {}, {n: v for n, v in GREEN.items() if n != NAME},
    dict(GREEN, **{NAME: {"id": 9, "status": "in_progress", "conclusion": None}})])
def test_any_missing_check_is_approved_as_before(bad):
    posts = []
    assert wait(pending_api(posts), lambda now: GREEN if now else bad) == GREEN
    assert posts == ["/actions/runs/5/approve"]


def test_if_github_still_expects_a_waiting_run_it_is_approved_once():
    posts, puts = [], []
    pending = pending_api(posts)

    def api(method, path, body=None, expected=(200,)):
        if method == "PUT":
            puts.append(path)
            if len(puts) < 4:
                raise train.TrainError("HTTP 405 PUT x: Required status check \"a\" is expected.")
            return {"merged": True, "sha": "m"}
        if path == "/pulls/91":
            return {"head": {"sha": SHA}}
        return pending(method, path, body)
    with patch.object(train, "api", side_effect=api):
        out = train.merge_with_retry(91, SHA, {}, branch="feat/x", sleep=lambda s: None)
    assert out["merged"] and posts == ["/actions/runs/5/approve"]


# 2. #1681, run 52606448829: a check that closed seconds after its run was rerun.

def ended(seconds):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def recover(updated_at, budget):
    run = {"id": 11, "head_sha": SHA, "status": "completed", "conclusion": "success",
           "head_repository": {"full_name": REPO}, "updated_at": updated_at}
    job = {"id": 22, "run_id": 11, "head_sha": SHA, "name": NAME, "status": "completed",
           "conclusion": "success", "check_run_url": "https://x/check-runs/22"}
    with patch.object(train, "ci_workflow_runs_for_head",
                      side_effect=lambda sha, pending_approval=False: [] if pending_approval else [run]), \
         patch.object(train, "api", return_value={"total_count": 1, "jobs": [job]}):
        return train.recover_inconsistent_ci_job(
            SHA, [NAME], {NAME: {"id": 22, "status": "in_progress", "conclusion": None}}, budget)


def test_the_grace_counts_from_the_end_of_the_ci():
    budget = set()
    assert recover(ended(1), budget) == "RECOVERY_SKIPPED:CI_JUST_ENDED" and not budget
    assert recover(ended(train.CHECK_RECOVERY_GRACE_SECONDS - 20), budget).endswith("CI_JUST_ENDED")
    assert recover(ended(train.CHECK_RECOVERY_GRACE_SECONDS + 5), budget) == "RECOVERY_REQUESTED"
    assert recover(ended(900), budget) == "RECOVERY_SKIPPED:BUDGET_USED"   # still once per HEAD


def test_without_a_readable_end_it_counts_from_first_sight():
    train.CI_FIRST_SEEN_COMPLETED.clear()
    with patch.object(train.time, "monotonic", side_effect=[0, 0, 170, 170, 185, 185]):
        found = [recover(None, set()) for _ in range(3)]
    train.CI_FIRST_SEEN_COMPLETED.clear()
    assert found == ["RECOVERY_SKIPPED:CI_JUST_ENDED"] * 2 + ["RECOVERY_REQUESTED"]


def test_a_long_check_that_closes_late_is_waited_for_not_rerun():
    """The real sequence: the last check runs for minutes, the run ends, the
    check is seen green one poll later."""
    start, posts = datetime.now(timezone.utc), []
    end = 560
    clock = [0]

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return start + timedelta(seconds=clock[0])

    def api(method, path, body=None, expected=(200,)):
        if method == "POST":
            posts.append(path)
            return {}
        if path.startswith("/actions/runs?"):
            return {"workflow_runs": []}
        done = clock[0] >= end
        return {"workflow_runs": [{
            "id": 11, "head_sha": SHA, "event": "pull_request",
            "status": "completed" if done else "in_progress",
            "conclusion": "success" if done else None, "head_repository": {"full_name": REPO},
            "updated_at": (start + timedelta(seconds=end)).strftime("%Y-%m-%dT%H:%M:%SZ")}]}
    late = dict(GREEN, **{NAME: {"id": 22, "status": "in_progress", "conclusion": None}})
    with patch.object(train, "datetime", Now):
        assert wait(api, lambda now: GREEN if now > end + 10 else late, clock) == GREEN
    assert posts == []


# 3. #1674, run 52582738982: GitHub's request limit.

def http(code, body=b"{}", **headers):
    message = Message()
    for key, value in headers.items():
        message[key.replace("_", "-")] = value
    return urllib.error.HTTPError("https://api.github.com/x", code, "x", message, io.BytesIO(body))


def stopped(error):
    with patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO, "GH_TOKEN": "t"}), \
         patch.object(train.urllib.request, "urlopen", side_effect=error), \
         pytest.raises(train.TrainError) as info:
        train.api("GET", "/pulls/1674/files")
    return info.value


def test_the_limit_is_named_with_its_renewal_and_the_head():
    exc = stopped(http(403, b'{"message": "API rate limit exceeded for user ID 1."}',
                       X_RateLimit_Remaining="0", X_RateLimit_Reset="1767000000"))
    with patch.dict(train.LAST_HEAD, {"sha": SHA}):
        line = train.blocked_line(exc)
    code, detail = line.removeprefix("TRAIN_BLOCKED ").split(" ", 1)
    assert code == "API_RATE_LIMIT" and "\n" not in line
    assert json.loads(detail) == {"head": SHA, "reset": 1767000000}


def test_every_form_of_the_limit():
    assert train.rate_limit_reset(stopped(http(429, Retry_After="60")), 1000) == 1060
    text = b'{"message": "You have exceeded a secondary rate limit."}'
    assert train.rate_limit_reset(stopped(http(403, text)), 1000) == 1000 + 3600


def test_a_limit_hidden_behind_another_code_is_still_named():
    from pilot.auto_integrate import GitHub, PolicyBlocked
    with patch("urllib.request.OpenerDirector.open", side_effect=http(
            403, X_RateLimit_Remaining="0", X_RateLimit_Reset="7")), pytest.raises(PolicyBlocked) as info:
        GitHub("t").request("GET", "/x")
    outer = train.TrainError("REQUEST_STATE_UNRESOLVED")
    outer.__cause__ = info.value
    assert train.blocked_line(outer).startswith("TRAIN_BLOCKED API_RATE_LIMIT ")


@pytest.mark.parametrize("error", [
    http(403, b'{"message": "Resource not accessible by integration"}', X_RateLimit_Remaining="4000"),
    http(404), http(422, b'{"message": "API rate limit exceeded"}')])
def test_other_rejections_keep_their_own_line(error):
    exc = stopped(error)
    assert train.blocked_line(exc) == "TRAIN_BLOCKED " + str(exc)


def test_verdicts_are_untouched():
    for text in ("CHECK_FAILED {\"API rate limit exceeded\": 1}", "PR_CLOSED_OR_DRAFT",
                 "BRANCH_CONFLICT_UNRESOLVED:a.py"):
        assert train.blocked_line(train.TrainError(text)) == "TRAIN_BLOCKED " + text


def test_run_records_the_head_it_reads():
    with patch.dict(train.LAST_HEAD, {"sha": None}), \
         patch.object(train, "pr_data", return_value=pr()), \
         patch.object(train, "guard_request_lifecycle", side_effect=train.TrainError("stop")):
        with pytest.raises(train.TrainError):
            train.run(91)
        assert train.LAST_HEAD["sha"] == SHA
