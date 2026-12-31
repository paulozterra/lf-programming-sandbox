"""CHG-1235: a Train stopped by an unstable check that later passed on the same
HEAD, or by GitHub's request limit, runs again by itself; a real failure never
does. Offline."""
from __future__ import annotations

import json

import pytest

from pilot.config.route_identity import REQUIRED_PR_CHECKS
from pilot.orchestrator import bot_main_update as upd
from pilot.orchestrator.test_h1_train_retry import Labeled, train
from pilot.orchestrator.test_t20_main_update import BRANCH, HEAD, REPO

FLAKY = "estándares (catálogo y checks)"
OLD = 162799841492                       # the real failed check of #1682
RESET = 1_800_000_000


def log(code, detail):
    return f"merge\tUNKNOWN STEP\t2026-12-29T20:55:46Z TRAIN_BLOCKED {code} {json.dumps(detail)}\n"


FAILED = log("CHECK_FAILED", {FLAKY: {"id": OLD, "status": "completed", "conclusion": "failure"}})
LIMIT = log("API_RATE_LIMIT", {"head": HEAD, "reset": RESET})


def check(id, name=FLAKY, conclusion="success", status="completed", **over):
    return {"id": id, "name": name, "head_sha": HEAD, "status": status, "conclusion": conclusion,
            "app": {"slug": "github-actions"}, **over}


BASE = [check(i, name) for i, name in enumerate(REQUIRED_PR_CHECKS, 1)]
RED = check(OLD, conclusion="failure")
AGAIN = check(OLD + 1)


class Stopped(Labeled):
    def __init__(self, checks=(), **kw):
        super().__init__(**{"log": FAILED, **kw})
        self.checks, self.check_reads = list(checks), 0

    def api(self, path):
        if path.startswith(f"commits/{HEAD}/check-runs?filter=all"):
            self.check_reads += 1
            return {"total_count": len(self.checks), "check_runs": self.checks}
        if path == "pulls/901" and self.login == "a-human":
            return dict(super().api(path), user={"login": "a-human"})
        return super().api(path)

    def dispatched(self):
        return [c for c in self.calls if c[:3] == ("gh", "workflow", "run")]


def by_label(id_, branch=BRANCH, **over):
    return dict(train(id_), event="pull_request", head_branch=branch,
                display_title="any title", head_repository={"full_name": REPO}, **over)


def test_real_case_the_check_passed_again_on_the_same_head():
    w = Stopped(BASE + [RED, AGAIN])
    assert w.sweep() == [{"pr": 901, "head_sha": HEAD, "status": "TRAIN_REDISPATCHED",
                          "failed_train": 500, "reason": "CHECK_FAILED"}]
    assert len(w.dispatched()) == 1 and "era inestable" in w.comments[-1]["body"]
    w.calls.clear()
    assert w.sweep() == [] and w.dispatched() == []       # once per failed Train


@pytest.mark.parametrize("checks", [
    BASE + [RED],                                          # never passed again: real
    BASE + [RED, check(OLD + 1, conclusion="failure")],
    BASE + [RED, AGAIN, check(OLD + 2, conclusion="failure")],
    BASE + [RED, check(OLD + 1, status="in_progress", conclusion=None)],
    BASE + [check(OLD - 1), RED],                          # the green one is older
    BASE + [AGAIN],                                        # the red one is of another HEAD
    BASE + [dict(RED, head_sha="b" * 40), AGAIN],
    BASE + [RED, dict(AGAIN, app={"slug": "other"})],
    BASE[1:] + [RED, AGAIN],                               # another required one is missing
    BASE + [RED, AGAIN, check(OLD + 5, "extra", "failure")],
    [],
])
def test_a_real_or_unproven_failure_is_never_relaunched(checks):
    w = Stopped(checks)
    assert w.sweep() == [] and w.dispatched() == []


def test_every_failed_check_must_have_passed():
    two = log("CHECK_FAILED", {FLAKY: {"id": OLD}, REQUIRED_PR_CHECKS[0]: {"id": OLD + 7}})
    first = REQUIRED_PR_CHECKS[0]
    red = BASE + [RED, AGAIN, check(OLD + 7, first, "failure")]
    assert Stopped(red, log=two).sweep() == []
    assert Stopped(red + [check(OLD + 8, first)], log=two).sweep()[0]["status"] == "TRAIN_REDISPATCHED"


@pytest.mark.parametrize("text", [
    "TRAIN_BLOCKED CHECK_FAILED\n", "TRAIN_BLOCKED CHECK_FAILED {broken}\n",
    "TRAIN_BLOCKED CHECK_FAILED {}\n", FAILED + log("CHECK_FAILED", {"x": {"id": 1}}),
    log("BRANCH_CONFLICT_UNRESOLVED", {FLAKY: {"id": OLD}}),
])
def test_unreadable_or_other_blocks_do_nothing(text):
    w = Stopped(BASE + [RED, AGAIN], log=text)
    assert w.sweep() == [] and w.dispatched() == [] and w.check_reads == 0


def clock(monkeypatch, now):
    monkeypatch.setattr(upd.time, "time", lambda: now)


def test_the_request_limit_waits_for_its_renewal(monkeypatch):
    clock(monkeypatch, RESET + 59)
    w = Stopped(log=LIMIT)
    assert w.sweep() == [{"pr": 901, "head_sha": HEAD, "status": "TRAIN_RETRY_WAITING",
                          "reason": "API_RATE_LIMIT"}]
    assert w.dispatched() == [] and w.comments == []        # waiting spends no attempt
    clock(monkeypatch, RESET + 60)
    assert w.sweep()[0]["status"] == "TRAIN_REDISPATCHED" and len(w.dispatched()) == 1


@pytest.mark.parametrize("detail", [
    {"head": "b" * 40, "reset": 1}, {"head": None, "reset": 1}, {"head": HEAD}, {"head": HEAD, "reset": "1"}])
def test_the_limit_needs_the_same_head_and_a_renewal_time(detail):
    w = Stopped(log=log("API_RATE_LIMIT", detail))
    assert w.sweep() == [] and w.dispatched() == []


@pytest.mark.parametrize("text", [FAILED, LIMIT])
def test_the_limit_of_three_is_shared(monkeypatch, text):
    clock(monkeypatch, RESET + 999)
    w = Stopped(BASE + [RED, AGAIN], log=text, retries=(300, 400, 450))
    assert w.sweep()[0]["status"] == "TRAIN_RETRY_EXHAUSTED" and w.dispatched() == []


@pytest.mark.parametrize("branch,login,trains", [
    ("exam/req901backend1", "a-human", [by_label(500, "exam/req901backend1")]),
    ("claude/anything", "a-human", [by_label(500, "claude/anything")]),
    ("claude/anything", "a-human", [train(500)]),
    ("lf/generated-t7/" + "a" * 12, "app/github-actions", [train(500)]),
])
def test_it_covers_every_labeled_pr(branch, login, trains):
    w = Stopped(BASE + [RED, AGAIN], branch=branch, login=login, trains=trains)
    assert w.sweep()[0]["status"] == "TRAIN_REDISPATCHED"
    assert Stopped(BASE + [RED, AGAIN], branch=branch, login=login, trains=trains, labels=()).sweep() == []


def test_label_trains_are_matched_strictly():
    good = by_label(500)
    for bad in (dict(good, head_branch="other"), dict(good, head_repository={"full_name": "x/y"}),
                dict(good, conclusion="skipped"), dict(good, conclusion="cancelled")):
        assert Stopped(BASE + [RED, AGAIN], trains=[bad]).sweep() == []
    newer = [good, dict(train(600), conclusion="success")]
    assert Stopped(BASE + [RED, AGAIN], trains=newer).sweep() == []
    # T42 already starts an owner-labeled integration PR again.
    branch = "lf/native-integration/req901backend1-run-5"
    assert Stopped(BASE + [RED, AGAIN], branch=branch, trains=[by_label(500, branch)]).sweep() == []


def test_the_older_codes_keep_their_scope():
    # A non-verdict block of a human PR, or of a label's Train, stays as it was.
    old = "TRAIN_BLOCKED REQUEST_STATE_UNRESOLVED\n"
    assert Stopped(log=old, login="a-human").sweep() == []
    assert Stopped(log=old, trains=[by_label(500)]).sweep() == []
    assert Stopped(log=old).sweep()[0]["reason"] == "REQUEST_STATE_UNRESOLVED"


def test_checks_are_read_complete_or_not_at_all():
    w = Stopped(BASE + [RED, AGAIN])
    w.api_total = w.api
    w.api = lambda path: (dict(w.api_total(path), total_count=99) if "check-runs" in path
                          else w.api_total(path))
    assert w.sweep() == []
