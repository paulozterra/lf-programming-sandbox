"""CHG-0834: an owner's ready-to-merge label on a conflicted human PR.

GitHub runs no pull_request workflow while a PR has merge conflicts, so the
label starts no Train. Policy C dispatches the Train once per label; a real
conflict gets one typed notice and no new dispatch. Network-free.
"""
from __future__ import annotations

from copy import deepcopy
import unittest
from unittest.mock import patch

from pilot import auto_integrate as policy
from pilot.orchestrator.lifecycle_test_support import content, CONTROL
from pilot.orchestrator import request_lifecycle

NUMBER = 1128
BRANCH = "lf/chg-human-fixture"
LABEL_AT = "2026-12-06T05:00:00Z"
DISPATCH = "/actions/workflows/sandbox-train.yml/dispatches"


def human_pr(**changes):
    pr = {"number": NUMBER, "state": "open", "draft": False, "mergeable": False,
          "labels": [{"name": policy.READY_LABEL}],
          "user": {"login": "paulozterra"},
          "base": {"ref": "main", "repo": {"full_name": policy.REPOSITORY}},
          "head": {"ref": BRANCH, "sha": "a" * 40,
                   "repo": {"full_name": policy.REPOSITORY}}}
    pr.update(changes)
    return pr


def train_run(run_id, *, event="workflow_dispatch", status="completed",
              conclusion="failure", created=LABEL_AT.replace("05:00", "05:10"),
              branch="main"):
    return {"id": run_id, "event": event, "status": status, "conclusion": conclusion,
            "created_at": created, "head_branch": branch,
            "head_repository": {"full_name": policy.REPOSITORY},
            "display_title": f"sandbox-train PR #{NUMBER}" if event == "workflow_dispatch"
            else "[CHG-0999] human fixture"}


class Api:
    """GitHub double: dispatching a Train adds its queued run, like GitHub."""

    def __init__(self, pr=None, *, actor="paulozterra", permission="admin",
                 runs=(), comments=(), log=b"", listing=None):
        self.pr = pr if pr is not None else human_pr()
        self.actor, self.permission = actor, permission
        self.runs, self.comments, self.log = list(runs), list(comments), log
        self.listing = listing
        self.writes = []

    def pages(self, path, field):
        if path == "/pulls?state=open":
            return deepcopy(self.listing if self.listing is not None else [self.pr])
        if path == f"/issues/{NUMBER}/events":
            return [{"event": "labeled", "label": {"name": policy.READY_LABEL},
                     "actor": {"login": self.actor}, "created_at": LABEL_AT}]
        if path == f"/pulls/{NUMBER}/files":
            return [{"filename": "standards/changes/CHG-0999.json"},
                    {"filename": "standards/CAMBIOS.md"},
                    {"filename": "pilot/new_name.py", "previous_filename": "pilot/old_name.py",
                     "status": "renamed"}]
        if path == f"/issues/{NUMBER}/comments":
            return deepcopy(self.comments)
        raise AssertionError("unexpected read " + path)

    def request(self, method, path, data=None, *, raw=False):
        if method == "GET" and path == f"/pulls/{NUMBER}":
            return deepcopy(self.pr)
        if method == "GET" and path.startswith("/collaborators/"):
            return {"permission": self.permission}
        if method == "GET" and path.startswith("/actions/workflows/sandbox-train.yml/runs?event="):
            event = path.split("event=", 1)[1].split("&", 1)[0]
            return {"workflow_runs": [deepcopy(r) for r in self.runs if r["event"] == event]}
        if method == "GET" and path.startswith("/actions/runs/") and "/jobs" in path:
            return {"jobs": [{"id": 77, "name": "merge"}]}
        if method == "GET" and path == "/actions/jobs/77/logs":
            assert raw is True
            return self.log
        if method == "GET" and path == f"/contents/{CONTROL}?ref=main":
            return content({})
        if method == "POST":
            self.writes.append((path, data))
            if path == DISPATCH:
                self.runs.append(train_run(900 + len(self.runs), status="queued",
                                           conclusion=None,
                                           created="2026-12-06T05:20:00Z"))
            if path.endswith("/comments"):
                self.comments.append({"user": {"login": policy.BOT}, "body": data["body"]})
            return {}
        raise AssertionError(f"unexpected {method} {path}")

    def dispatches(self):
        return [w for w in self.writes if w[0] == DISPATCH]


class ConflictedHumanPr(unittest.TestCase):
    def test_owner_label_dispatches_once_then_waits(self):
        api = Api()
        self.assertEqual(policy.run(api, None, scheduled=True),
                         [{"pr": NUMBER, "decision": "HUMAN_CONFLICT_TRAIN_DISPATCHED"}])
        self.assertEqual(api.dispatches(),
                         [(DISPATCH, {"ref": "main", "inputs": {"pr_number": str(NUMBER)}})])
        # Second pass: the dispatched Train is queued; no duplicate Train.
        self.assertEqual(policy.run(api, None, scheduled=True),
                         [{"pr": NUMBER, "decision": "HUMAN_TRAIN_IN_PROGRESS"}])
        self.assertEqual(len(api.dispatches()), 1)

    def test_draft_human_pr_is_dispatched_like_the_label_event(self):
        api = Api(human_pr(draft=True))
        self.assertEqual(policy.evaluate_human_labeled(api, NUMBER),
                         "HUMAN_CONFLICT_TRAIN_DISPATCHED")

    def test_real_conflict_gets_one_typed_notice_and_no_retry(self):
        log = (b"2026-12-06T05:11:00Z {\"event\": \"local_merge_and_render\"}\n"
               b"2026-12-06T05:11:01Z TRAIN_BLOCKED BRANCH_CONFLICT pilot/a.py,pilot/b.py\n")
        api = Api(runs=[train_run(901)], log=log)
        for _ in range(3):
            self.assertEqual(policy.evaluate_human_labeled(api, NUMBER),
                             "PR_CONFLICTO_REQUIERE_HUMANO")
        self.assertEqual(api.dispatches(), [])
        notices = [w for w in api.writes if w[0] == f"/issues/{NUMBER}/comments"]
        self.assertEqual(len(notices), 1)
        body = notices[0][1]["body"]
        self.assertTrue(body.startswith("PR_CONFLICTO_REQUIERE_HUMANO train=901\n"))
        self.assertIn("BRANCH_CONFLICT pilot/a.py,pilot/b.py", body)

    def test_notice_without_readable_log_is_still_typed(self):
        api = Api(runs=[train_run(902, conclusion="cancelled")], log=b"no train line")
        self.assertEqual(policy.evaluate_human_labeled(api, NUMBER),
                         "PR_CONFLICTO_REQUIERE_HUMANO")
        self.assertIn("detalle no disponible", api.writes[0][1]["body"])
        self.assertEqual(api.dispatches(), [])

    def test_label_train_by_event_counts_as_the_one_train(self):
        # Labeled while clean: the pull_request Train ran and then failed on
        # a conflict with a newer main. No second Train for the same label.
        failed = train_run(903, event="pull_request", branch=BRANCH)
        api = Api(runs=[failed])
        self.assertEqual(policy.evaluate_human_labeled(api, NUMBER),
                         "PR_CONFLICTO_REQUIERE_HUMANO")
        self.assertEqual(api.dispatches(), [])

    def test_trains_before_the_label_or_of_other_prs_do_not_count(self):
        older = train_run(904, created="2026-12-06T04:00:00Z")
        other_pr = dict(train_run(905), display_title=f"sandbox-train PR #{NUMBER}0")
        other_branch = train_run(906, event="pull_request", branch=BRANCH + "x")
        fork = dict(train_run(907, event="pull_request", branch=BRANCH),
                    head_repository={"full_name": "someone/fork"})
        skipped = train_run(908, event="pull_request", branch=BRANCH, conclusion="skipped")
        api = Api(runs=[older, other_pr, other_branch, fork, skipped])
        self.assertEqual(policy.evaluate_human_labeled(api, NUMBER),
                         "HUMAN_CONFLICT_TRAIN_DISPATCHED")
        self.assertEqual(len(api.dispatches()), 1)

    def test_merged_train_with_pr_still_open_blocks(self):
        api = Api(runs=[train_run(909, conclusion="success")])
        with self.assertRaisesRegex(policy.PolicyBlocked, "TRAIN_SUCCEEDED_PR_STILL_OPEN"):
            policy.evaluate_human_labeled(api, NUMBER)
        self.assertEqual(api.writes, [])


class Negative(unittest.TestCase):
    def assert_no_effect(self, api, decision):
        self.assertEqual(policy.run(api, None, scheduled=True),
                         [{"pr": NUMBER, "decision": decision}])
        self.assertEqual(api.writes, [])

    def test_non_admin_label_dispatches_nothing(self):
        self.assert_no_effect(Api(permission="write"), "BLOCKED:HUMAN_LABEL_NOT_ADMIN")
        self.assert_no_effect(Api(permission="maintain"), "BLOCKED:HUMAN_LABEL_NOT_ADMIN")

    def test_bot_label_dispatches_nothing(self):
        self.assert_no_effect(Api(actor=policy.BOT), "BLOCKED:HUMAN_LABEL_NOT_ADMIN")
        self.assert_no_effect(Api(actor="not a login"), "BLOCKED:HUMAN_LABEL_NOT_ADMIN")

    def test_fork_dispatches_nothing(self):
        fork = human_pr(head={"ref": BRANCH, "sha": "a" * 40,
                              "repo": {"full_name": "someone/lf-programming-sandbox"}})
        self.assert_no_effect(Api(fork), "BLOCKED:HUMAN_PR_FORK_NOT_ALLOWED")

    def test_other_base_dispatches_nothing(self):
        api = Api(human_pr(base={"ref": "release"}))
        with self.assertRaisesRegex(policy.PolicyBlocked, "HUMAN_PR_BASE_INVALID"):
            policy.evaluate_human_labeled(api, NUMBER)
        self.assertEqual(api.writes, [])

    def test_clean_or_unknown_mergeability_is_left_to_the_event_train(self):
        # CHG-1201: while the label is fresh (its own pull_request Train still
        # to appear); an old label with no Train is pilot/test_chg1201_*.
        with patch.object(policy, "_seconds_since", lambda stamp, now=None: 10):
            self.assert_no_effect(Api(human_pr(mergeable=True)), "HUMAN_CLEAN_TRAIN_BY_EVENT")
        self.assert_no_effect(Api(human_pr(mergeable=None)), "HUMAN_MERGEABILITY_PENDING")

    def test_unlabeled_or_other_base_prs_are_not_listed(self):
        rows = [human_pr(labels=[]), human_pr(labels=[{"name": "other"}]),
                human_pr(user={"login": policy.BOT}, labels=[]),
                human_pr(base={"ref": "release"})]
        api = Api(listing=rows)
        self.assertEqual(policy.run(api, None, scheduled=True), [])
        self.assertEqual(api.writes, [])

    def test_explicit_numbers_never_add_human_prs(self):
        api = Api()
        api.pages = lambda path, field: (_ for _ in ()).throw(AssertionError(path))
        self.assertEqual(policy.run(api, None, numbers=[], scheduled=True), [])


EVIDENCE = "lf/evidence/req-1095-4ae8bb265738"


def bot_pr(branch=EVIDENCE, **changes):
    return human_pr(user={"login": policy.BOT},
                    head={"ref": branch, "sha": "b" * 40,
                          "repo": {"full_name": policy.REPOSITORY}}, **changes)


class RequestOpen(unittest.TestCase):
    """Request-bound bot branches pass the real lifecycle guard; here the
    request is open (the guard itself is covered by its own suites)."""

    def setUp(self):
        self.guard = []
        guard = patch.object(request_lifecycle, "require_pr_open",
                             side_effect=lambda branch, paths, reader: self.guard.append(branch))
        guard.start()
        self.addCleanup(guard.stop)


class OwnerLabeledBotPr(RequestOpen):
    """Owner decision 07/12/2026: the same path for any PR, bot-authored too
    (#1152, an H_REPORT draft labeled while conflicted, got no Train)."""

    def test_closed_request_blocks_before_any_train(self):
        def closed(*_a):
            raise request_lifecycle.RequestStateError("REQUEST_CLOSED")
        with patch.object(request_lifecycle, "require_pr_open", side_effect=closed):
            api = Api(bot_pr())
            self.assertEqual(policy.run(api, None, scheduled=True),
                             [{"pr": NUMBER, "decision": "BLOCKED:REQUEST_CLOSED"}])
            self.assertEqual(api.writes, [])

    def test_conflicted_h_report_draft_gets_one_train_per_label(self):
        api = Api(bot_pr(draft=True))
        self.assertEqual(policy.run(api, None, scheduled=True),
                         [{"pr": NUMBER, "decision": "HUMAN_CONFLICT_TRAIN_DISPATCHED"}])
        self.assertEqual(policy.run(api, None, scheduled=True),
                         [{"pr": NUMBER, "decision": "HUMAN_TRAIN_IN_PROGRESS"}])
        self.assertEqual(len(api.dispatches()), 1)

    def test_failed_train_on_a_bot_pr_gets_the_typed_notice_once(self):
        log = b"TRAIN_BLOCKED BRANCH_CONFLICT pilot/runs/req-1095/H_REPORT.md" + bytes([10])
        api = Api(bot_pr(), runs=[train_run(920)], log=log)
        for _ in range(2):
            self.assertEqual(policy.run(api, None, scheduled=True),
                             [{"pr": NUMBER, "decision": "PR_CONFLICTO_REQUIERE_HUMANO"}])
        self.assertEqual(api.dispatches(), [])
        self.assertEqual(len([w for w in api.writes if w[0].endswith("/comments")]), 1)

    def test_clean_bot_pr_is_left_to_the_label_event(self):
        api = Api(bot_pr(mergeable=True))
        with patch.object(policy, "_seconds_since", lambda stamp, now=None: 10):  # CHG-1201
            self.assertEqual(policy.run(api, None, scheduled=True),
                             [{"pr": NUMBER, "decision": "HUMAN_CLEAN_TRAIN_BY_EVENT"}])
        self.assertEqual(api.writes, [])

    def test_bot_or_non_admin_label_on_a_bot_pr_dispatches_nothing(self):
        for api in (Api(bot_pr(), actor=policy.BOT), Api(bot_pr(), permission="write")):
            self.assertEqual(policy.run(api, None, scheduled=True),
                             [{"pr": NUMBER, "decision": "BLOCKED:HUMAN_LABEL_NOT_ADMIN"}])
            self.assertEqual(api.writes, [])


class LabeledPolicyCFamilyPr(RequestOpen):
    """A Policy C family bot PR already labeled (evaluate_one's label branch)."""

    def test_owner_label_takes_the_conflicted_path(self):
        api = Api(bot_pr("lf/request/req-9"))
        self.assertEqual(policy.labeled_bot_pr(api, NUMBER, "request", "lf/request/req-9"),
                         "HUMAN_CONFLICT_TRAIN_DISPATCHED")
        self.assertEqual(policy.labeled_bot_pr(api, NUMBER, "request", "lf/request/req-9"),
                         "HUMAN_TRAIN_IN_PROGRESS")
        self.assertEqual(len(api.dispatches()), 1)

    def test_t42_dispatches_first_and_is_the_one_train(self):
        branch = "lf/native-integration/req9task-run-1"
        api = Api(bot_pr(branch))
        self.assertEqual(policy.labeled_bot_pr(api, NUMBER, "integration", branch),
                         "OWNER_LABEL_TRAIN_DISPATCHED")
        self.assertEqual(policy.labeled_bot_pr(api, NUMBER, "integration", branch),
                         "HUMAN_TRAIN_IN_PROGRESS")
        self.assertEqual(len(api.dispatches()), 1)

    def test_bot_label_keeps_r4(self):
        api = Api(bot_pr("lf/request/req-9"), actor=policy.BOT,
                  runs=[train_run(921, status="in_progress", conclusion=None)])
        self.assertEqual(policy.labeled_bot_pr(api, NUMBER, "request", "lf/request/req-9"),
                         "ALREADY_LABELED")
        self.assertEqual(api.writes, [])


class NoDuplicateTrainForBotPrs(unittest.TestCase):
    """T42 (bot PRs): the label's own pull_request Train counts as the Train."""

    def t42(self, runs):
        return policy.owner_labeled_after_last_train(Api(runs=runs), NUMBER, BRANCH)

    def test_running_or_merged_event_train_blocks_a_second_one(self):
        for status, conclusion in (("in_progress", None), ("queued", None),
                                   ("completed", "success")):
            run = train_run(910, event="pull_request", branch=BRANCH,
                            status=status, conclusion=conclusion)
            self.assertIs(self.t42([run]), False, (status, conclusion))

    def test_failed_event_train_keeps_the_single_dispatch(self):
        # Rule 8 (#1055): a failed pull_request Train was merged by T42's dispatch.
        for conclusion in ("failure", "cancelled", "timed_out", "startup_failure", "skipped"):
            run = train_run(911, event="pull_request", branch=BRANCH, conclusion=conclusion)
            self.assertIs(self.t42([run]), True, conclusion)

    def test_event_trains_of_other_branches_forks_or_before_the_label_do_not_count(self):
        runs = [train_run(912, event="pull_request", branch="lf/other", conclusion="success"),
                dict(train_run(913, event="pull_request", branch=BRANCH, conclusion="success"),
                     head_repository={"full_name": "someone/fork"}),
                train_run(914, event="pull_request", branch=BRANCH, conclusion="success",
                          created="2026-12-06T04:00:00Z")]
        self.assertIs(self.t42(runs), True)
        self.assertIs(policy.owner_labeled_after_last_train(Api(), NUMBER), True)


if __name__ == "__main__":
    unittest.main()
