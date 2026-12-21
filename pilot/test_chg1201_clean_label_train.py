"""CHG-1201: an owner's ready-to-merge label on a PR that is clean NOW but
started no Train.

GitHub creates no pull_request run while a PR has merge conflicts. #1567
(21/12/2026) was labeled at 20:33:25Z, 23 s after #1566 entered main and left
it in conflict on standards/CAMBIOS.md; a push resolved the conflict at
20:33:59Z. From then on Policy C saw it clean and answered
HUMAN_CLEAN_TRAIN_BY_EVENT three times (20:34, 20:42, 20:45) with no Train
at all, until a manual dispatch at 20:52:51Z. Network-free.
"""
from __future__ import annotations

from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from pilot import auto_integrate as policy
from pilot.orchestrator import request_lifecycle
from pilot.test_policy_c_human_conflict import (
    Api, BRANCH, DISPATCH, LABEL_AT, NUMBER, bot_pr, human_pr, train_run)

REAL_SECONDS = policy._seconds_since
ONE_HOUR_LATER = datetime(2026, 12, 6, 6, 0, tzinfo=timezone.utc)


def at(now):
    return patch.object(policy, "_seconds_since",
                        lambda stamp, _now=None: REAL_SECONDS(stamp, now))


class CleanPrWithoutTrain(unittest.TestCase):
    def setUp(self):
        guard = patch.object(request_lifecycle, "require_pr_open", lambda *a, **k: None)
        guard.start()
        self.addCleanup(guard.stop)

    def decide(self, api, now=ONE_HOUR_LATER):
        with at(now):
            return policy.evaluate_human_labeled(api, NUMBER)

    def test_old_label_without_train_dispatches_once_then_waits(self):
        api = Api(human_pr(mergeable=True))
        self.assertEqual(self.decide(api), "HUMAN_CLEAN_TRAIN_DISPATCHED_MISSING")
        self.assertEqual(api.dispatches(),
                         [(DISPATCH, {"ref": "main", "inputs": {"pr_number": str(NUMBER)}})])
        self.assertEqual(self.decide(api), "HUMAN_TRAIN_IN_PROGRESS")
        self.assertEqual(len(api.dispatches()), 1)

    def test_fresh_label_is_left_to_its_own_event_train(self):
        api = Api(human_pr(mergeable=True))
        fresh = datetime(2026, 12, 6, 5, 1, 59, tzinfo=timezone.utc)  # 119 s
        self.assertEqual(self.decide(api, fresh), "HUMAN_CLEAN_TRAIN_BY_EVENT")
        self.assertEqual(api.writes, [])
        self.assertEqual(self.decide(api, datetime(2026, 12, 6, 5, 2, 0, tzinfo=timezone.utc)),
                         "HUMAN_CLEAN_TRAIN_DISPATCHED_MISSING")

    def test_unreadable_label_time_is_never_old(self):
        self.assertEqual(REAL_SECONDS("not-a-date", ONE_HOUR_LATER), 0)

    def test_the_label_event_train_counts(self):
        for status, conclusion, decision in (
                ("queued", None, "HUMAN_TRAIN_IN_PROGRESS"),
                ("in_progress", None, "HUMAN_TRAIN_IN_PROGRESS"),
                ("completed", "failure", "HUMAN_CLEAN_TRAIN_FAILED")):
            api = Api(human_pr(mergeable=True), runs=[train_run(
                930, event="pull_request", branch=BRANCH, status=status, conclusion=conclusion)])
            self.assertEqual(self.decide(api), decision, status)
            self.assertEqual(api.writes, [])

    def test_successful_train_with_pr_still_open_blocks(self):
        api = Api(human_pr(mergeable=True), runs=[train_run(931, conclusion="success")])
        with self.assertRaisesRegex(policy.PolicyBlocked, "TRAIN_SUCCEEDED_PR_STILL_OPEN"):
            self.decide(api)
        self.assertEqual(api.writes, [])

    def test_cancelled_train_is_redispatched_up_to_the_limit(self):
        # The Train's concurrency group keeps one pending run: a later Train
        # cancels the label's own one.
        api = Api(human_pr(mergeable=True), runs=[train_run(
            932, event="pull_request", branch=BRANCH, conclusion="cancelled")])
        self.assertEqual(self.decide(api), "HUMAN_CLEAN_TRAIN_REDISPATCHED_CANCELLED")
        self.assertEqual(len(api.dispatches()), 1)
        api = Api(human_pr(mergeable=True), runs=[
            train_run(933 + i, conclusion="cancelled") for i in range(policy.TRAIN_REDISPATCH_LIMIT)])
        with self.assertRaisesRegex(policy.PolicyBlocked, "TRAIN_REDISPATCH_LIMIT"):
            self.decide(api)
        self.assertEqual(api.writes, [])

    def test_trains_of_other_prs_branches_or_before_the_label_do_not_count(self):
        runs = [dict(train_run(940, conclusion="success"), display_title="sandbox-train PR #1"),
                train_run(941, event="pull_request", branch="lf/other", conclusion="success"),
                train_run(942, conclusion="success", created="2026-12-06T04:00:00Z")]
        api = Api(human_pr(mergeable=True), runs=runs)
        self.assertEqual(self.decide(api), "HUMAN_CLEAN_TRAIN_DISPATCHED_MISSING")

    def test_non_admin_or_bot_label_keeps_the_old_answer(self):
        # R4 owns the bot's own labels (labeled_train_recovery): never a second path.
        for api in (Api(human_pr(mergeable=True), permission="write"),
                    Api(human_pr(mergeable=True), actor=policy.BOT),
                    Api(bot_pr(mergeable=True), actor=policy.BOT)):
            self.assertEqual(self.decide(api), "HUMAN_CLEAN_TRAIN_BY_EVENT")
            self.assertEqual(api.writes, [])

    def test_closed_request_blocks_before_any_dispatch(self):
        def closed(*_a, **_k):
            raise request_lifecycle.RequestStateError("REQUEST_CLOSED")
        api = Api(human_pr(mergeable=True))
        with patch.object(request_lifecycle, "require_pr_open", closed):
            with self.assertRaisesRegex(policy.PolicyBlocked, "REQUEST_CLOSED"):
                self.decide(api)
        self.assertEqual(api.writes, [])

    def test_api_calls_line(self):
        api = Api(human_pr(mergeable=True))
        with patch("sys.stderr") as err:
            self.decide(api)
        printed = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertRegex(printed, r"API_CALLS:POLICY_C_CLEAN_LABEL:[1-9][0-9]*")


class Replay1567(unittest.TestCase):
    """The real times of #1567 (21/12/2026)."""

    def setUp(self):
        guard = patch.object(request_lifecycle, "require_pr_open", lambda *a, **k: None)
        guard.start()
        self.addCleanup(guard.stop)

    def test_first_policy_c_waits_and_the_next_one_dispatches(self):
        label = "2026-12-21T20:33:25Z"
        api = Api(human_pr(mergeable=True))
        original = api.pages

        def pages(path, field):
            rows = original(path, field)
            if path == f"/issues/{NUMBER}/events":
                rows = [dict(r, created_at=label) for r in rows]
            return rows
        api.pages = pages
        decisions = []
        for now in ("2026-12-21T20:34:05Z", "2026-12-21T20:42:45Z", "2026-12-21T20:45:19Z"):
            moment = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            with at(moment):
                decisions.append(policy.evaluate_human_labeled(api, NUMBER))
            for run in api.runs:  # the double's dispatched run, created now
                run["created_at"] = now
        # 20:34:05 is 40 s after the label; 20:42:45 dispatches; 20:45:19 sees
        # that Train queued (the real manual dispatch came at 20:52:51).
        self.assertEqual(decisions, ["HUMAN_CLEAN_TRAIN_BY_EVENT",
                                     "HUMAN_CLEAN_TRAIN_DISPATCHED_MISSING",
                                     "HUMAN_TRAIN_IN_PROGRESS"])
        self.assertEqual(len(api.dispatches()), 1)


if __name__ == "__main__":
    unittest.main()
