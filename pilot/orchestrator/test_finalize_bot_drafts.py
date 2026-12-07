"""CHG-0868: closing a request, or finding it already closed, closes its bot
drafts; the CP3.6 sweep does the same as a fallback.

Offline: the real finalize close path (mod.close) with a GitHub double, and
closed_request_drafts.sweep with chain_lots' transport patched.
"""
import json
import re
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import yaml

from pilot.orchestrator import request_finalize as mod, request_lifecycle as life
from pilot.orchestrator import closed_request_drafts as drafts
from pilot.orchestrator.lifecycle_test_support import fake_api, TEST_MAIN
from pilot.orchestrator.test_request_finalize import fixture, SLUG


# CHG-0877: p4-prioridad is retired on main. These fixtures still use it as an
# enrolled plan without an issue, exactly as before the retirement.
_ENROLLED = None


def setUpModule():
    global _ENROLLED
    from pilot.orchestrator.lifecycle_test_support import enrolled_synthetic
    _ENROLLED = enrolled_synthetic("p4-prioridad")
    _ENROLLED.__enter__()


def tearDownModule():
    _ENROLLED.__exit__(None, None, None)

ROOT = Path(__file__).resolve().parents[2]
REPO = "example/sandbox"
ENV = {"GH_TOKEN": "offline", "GITHUB_RUN_ID": "123", "GITHUB_REPOSITORY": REPO}
SHA12 = "0123456789ab"


def pull(number, ref, *, login="github-actions[bot]", draft=True, repo=REPO, state="open"):
    return {"id": 7000 + number, "number": number, "state": state, "draft": draft,
            "user": {"login": login},
            "head": {"ref": ref, "repo": {"full_name": repo}}}


class GitHub:
    """Request issue 17 plus open pulls; mutations are recorded in ops."""

    def __init__(self, root, pulls, *, request_state="open", suspend_after_listing=False,
                 listing_error=None, branch_error=None):
        self.root = root
        self.issue_state = request_state
        self.pulls = {row["number"]: dict(row) for row in pulls}
        self.comments = {}
        self.ops = []
        self.listings = 0
        self.suspended = False
        self.suspend_after_listing = suspend_after_listing
        self.listing_error = listing_error
        self.branch_error = branch_error

    def call(self, method, path, payload=None):
        if method == "GET":
            if path.startswith("/pulls?state=open&"):
                self.listings += 1
                if self.listing_error is not None:
                    raise self.listing_error
                self.suspended = self.suspend_after_listing
                return [dict(row) for _, row in sorted(self.pulls.items()) if row["state"] == "open"]
            one = re.fullmatch(r"/pulls/([0-9]+)", path)
            if one:
                return dict(self.pulls[int(one.group(1))])
            comments = re.fullmatch(r"/issues/([0-9]+)/comments\?.*", path)
            if comments:
                return list(self.comments.get(int(comments.group(1)), []))
            if path == "/issues/17":
                return {"number": 17, "state": self.issue_state, "labels": []}
            ledger = ({SLUG: {"state": life.SUSPENDING, "authorization_pr": 77}}
                      if self.suspended else {})
            return fake_api(ledger, issue_state=self.issue_state, root=self.root)(path.lstrip("/"))
        if method == "DELETE" and path.startswith("/git/refs/heads/"):
            self.ops.append(("DELETE_BRANCH", path[len("/git/refs/heads/"):]))
            if self.branch_error is not None:
                raise self.branch_error
            return {}
        number = int(path.split("/")[2])
        if method == "POST":
            self.ops.append(("COMMENT", number))
            self.comments.setdefault(number, []).append(
                {"id": len(self.ops), "user": {"login": mod.BOT}, "body": payload["body"]})
            return {}
        if path.startswith("/pulls/"):
            self.ops.append(("CLOSE_PR", number))
            self.pulls[number]["state"] = "closed"
            return {}
        self.ops.append((method, number, payload.get("state_reason") if payload else None))
        if method == "PATCH":
            self.issue_state = "closed"
        return {}


class FinalizeClosesBotDrafts(unittest.TestCase):
    def run_close(self, api, *, times=1):
        outcome = mod.terminal_outcome(mod.LocalView(self.root), SLUG)
        row = dict(slug=SLUG, issue=17, revision=TEST_MAIN, stage=outcome["stage"],
                   fingerprint=outcome["fingerprint"], intervencion_manual=False)
        (self.root / "manifest.json").write_text(json.dumps([row]), newline="\n")
        with patch.object(mod, "ROOT", self.root), patch.object(mod, "API", return_value=api), \
             patch.dict("os.environ", ENV):
            for _ in range(times):
                mod.close(self.root)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        fixture(self.root, merged=("A", "B"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_request_close_closes_only_its_own_bot_drafts(self):
        own = f"lf/chain-complete/{SLUG}-{SHA12}"
        pulls = [pull(40, own),
                 pull(41, f"lf/evidence/{SLUG}-{SHA12}"),
                 pull(42, f"lf/chain-complete/req-170-{SHA12}"),           # other request
                 pull(43, f"lf/evidence/{SLUG}-{SHA12}", login="paulozterra"),  # human
                 pull(44, f"lf/chain-blocked/{SLUG}-{SHA12}", draft=False),     # ready
                 pull(45, f"lf/chain-terminal/{SLUG}-{SHA12}", repo="fork/sandbox"),  # fork
                 pull(46, f"lf/native-registration/plan-x-{SHA12}"),         # other family
                 pull(47, f"lf/evidence/p4-prioridad-{SHA12}")]              # non-request
        api = GitHub(self.root, pulls)
        self.run_close(api, times=2)
        self.assertEqual(api.ops, [("COMMENT", 17), ("PATCH", 17, "completed"),
                                   ("COMMENT", 40), ("CLOSE_PR", 40), ("DELETE_BRANCH", own),
                                   ("COMMENT", 41), ("CLOSE_PR", 41),
                                   ("DELETE_BRANCH", f"lf/evidence/{SLUG}-{SHA12}")])
        body = api.comments[40][0]["body"]
        self.assertTrue(body.startswith(f"<!-- LF_CLOSED_REQUEST_DRAFT:{SLUG}:40 -->\n"))
        self.assertIn("CHG-0868", body)
        self.assertEqual([api.pulls[n]["state"] for n in range(42, 48)], ["open"] * 6)

    def test_already_closed_request_closes_leftover_drafts_once(self):
        # The #1173 shape: req-1095 was finalized; its CHAIN_COMPLETE draft stayed open.
        api = GitHub(self.root, [pull(40, f"lf/chain-complete/{SLUG}-{SHA12}")],
                     request_state="closed")
        self.run_close(api, times=3)
        self.assertEqual(api.ops, [("COMMENT", 40), ("CLOSE_PR", 40),
                                   ("DELETE_BRANCH", f"lf/chain-complete/{SLUG}-{SHA12}")])

    def test_comment_already_present_is_not_repeated(self):
        api = GitHub(self.root, [pull(40, f"lf/evidence/{SLUG}-{SHA12}")], request_state="closed")
        api.comments[40] = [{"id": 1, "user": {"login": mod.BOT},
                             "body": f"<!-- LF_CLOSED_REQUEST_DRAFT:{SLUG}:40 -->\nprevio"}]
        self.run_close(api)
        self.assertEqual([op[0] for op in api.ops], ["CLOSE_PR", "DELETE_BRANCH"])

    def test_listing_is_read_once_per_run(self):
        api = GitHub(self.root, [pull(40, f"lf/evidence/{SLUG}-{SHA12}"),
                                 pull(41, f"lf/chain-complete/{SLUG}-{SHA12}")],
                     request_state="closed")
        self.run_close(api)
        self.assertEqual(api.listings, 1)
        self.assertEqual([op for op in api.ops if op[0] == "CLOSE_PR"],
                         [("CLOSE_PR", 40), ("CLOSE_PR", 41)])

    def test_suspended_request_keeps_its_drafts(self):
        api = GitHub(self.root, [pull(40, f"lf/evidence/{SLUG}-{SHA12}")], request_state="closed",
                     suspend_after_listing=True)
        self.run_close(api)
        self.assertEqual(api.ops, [])

    def test_open_request_issue_keeps_its_drafts(self):
        # Only the request's own close reaches the drafts: an open issue whose
        # close is not enabled never gets as far as the listing.
        api = GitHub(self.root, [pull(40, f"lf/evidence/{SLUG}-{SHA12}")],
                     suspend_after_listing=True)
        api.suspended = True
        self.run_close(api)
        self.assertEqual(api.ops, [])
        self.assertEqual(api.listings, 0)

    def test_listing_failure_never_blocks_the_request_close(self):
        from urllib.error import HTTPError
        api = GitHub(self.root, [pull(40, f"lf/evidence/{SLUG}-{SHA12}")],
                     listing_error=HTTPError("x", 502, "bad gateway", {}, None))
        with patch("builtins.print") as printed:
            self.run_close(api)
        self.assertEqual(api.ops, [("COMMENT", 17), ("PATCH", 17, "completed")])
        self.assertIn(f"T9_BOT_DRAFT_CLOSE_FAILURE:{SLUG}:GlobalCloseError",
                      [c.args[0] for c in printed.call_args_list])

    def test_branch_delete_failure_keeps_the_close(self):
        from urllib.error import HTTPError
        api = GitHub(self.root, [pull(40, f"lf/evidence/{SLUG}-{SHA12}")], request_state="closed",
                     branch_error=HTTPError("x", 422, "unprocessable", {}, None))
        with patch("builtins.print") as printed:
            self.run_close(api)
        self.assertEqual(api.pulls[40]["state"], "closed")
        self.assertIn(f"T9_BOT_DRAFT_BRANCH_KEPT:{SLUG}:40", [c.args[0] for c in printed.call_args_list])

    def test_finalize_job_can_close_prs_and_delete_their_branches(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/request-finalize.yml").read_text("utf-8"))
        permissions = workflow["jobs"]["finalize"]["permissions"]
        self.assertEqual(permissions["pull-requests"], "write")
        self.assertEqual(permissions["contents"], "write")
        self.assertEqual(workflow["jobs"]["prepare"]["permissions"]["pull-requests"], "read")


class Selection(unittest.TestCase):
    def test_cli_rows_follow_the_same_rules(self):
        row = {"number": 9, "headRefName": f"lf/chain-terminal/req-12-{SHA12}",
               "author": {"login": "app/github-actions"}, "isDraft": True,
               "isCrossRepository": False}
        self.assertEqual(drafts.from_cli(row), ("req-12", row["headRefName"]))
        for change in ({"isDraft": False}, {"isCrossRepository": True},
                       {"author": {"login": "paulozterra"}},
                       {"headRefName": f"lf/chain-terminal/req-12-{SHA12}x"},
                       {"headRefName": f"lf/request/req-12"}, {"number": 0}):
            self.assertIsNone(drafts.from_cli({**row, **change}), change)


class SweepFallback(unittest.TestCase):
    def run_sweep(self, rows, states):
        calls = []

        def run(*args, **_):
            calls.append(args)
            if args[:3] == ("gh", "pr", "list"):
                return json.dumps(rows)
            return ""
        lookups = []

        def state(slug, api, root=None):
            lookups.append(slug)
            if isinstance(states[slug], Exception):
                raise states[slug]
            return states[slug]
        from pilot.orchestrator import chain_lots
        with patch.object(chain_lots, "run", run), patch.object(life, "request_state", state):
            result = drafts.sweep()
        return result, [c for c in calls if c[:3] == ("gh", "pr", "close")], lookups

    def row(self, number, ref, **extra):
        return {"number": number, "headRefName": ref, "author": {"login": "app/github-actions"},
                "isDraft": True, "isCrossRepository": False, **extra}

    def test_closes_drafts_of_closed_requests_only(self):
        rows = [self.row(1173, f"lf/chain-complete/req-1095-{SHA12}"),
                self.row(1174, f"lf/evidence/req-1095-{SHA12}"),
                self.row(1175, f"lf/evidence/req-1200-{SHA12}"),               # open request
                self.row(1176, f"lf/evidence/req-1300-{SHA12}"),               # suspended
                self.row(1177, f"lf/evidence/req-1095-{SHA12}", author={"login": "paulozterra"}),
                self.row(1181, f"lf/evidence/p4-prioridad-{SHA12}")]
        result, closes, lookups = self.run_sweep(rows, {
            "req-1095": life.CLOSED_FINALIZED, "req-1200": life.OPEN, "req-1300": life.SUSPENDED})
        self.assertEqual([c[3] for c in closes], ["1173", "1174"])
        self.assertIn("--delete-branch", closes[0])
        self.assertTrue(closes[0][closes[0].index("--comment") + 1].startswith(
            "<!-- LF_CLOSED_REQUEST_DRAFT:req-1095:1173 -->\n"))
        self.assertEqual(lookups, ["req-1095", "req-1200", "req-1300"])  # one read per request
        self.assertEqual(result["status"], "CLOSED_REQUEST_DRAFTS_DONE")
        self.assertEqual([k["pr"] for k in result["kept"]], [1175, 1176])

    def test_nothing_to_do_reads_no_lifecycle(self):
        result, closes, lookups = self.run_sweep([self.row(1, f"lf/evidence/p4-prioridad-{SHA12}")], {})
        self.assertEqual((result["status"], closes, lookups), ("CLOSED_REQUEST_DRAFTS_NONE", [], []))

    def test_unresolved_state_blocks_without_closing(self):
        rows = [self.row(1173, f"lf/chain-complete/req-1095-{SHA12}")]
        with self.assertRaises(life.RequestStateError):
            self.run_sweep(rows, {"req-1095": life.RequestStateError("REQUEST_STATE_UNRESOLVED")})

    def test_full_listing_blocks(self):
        rows = [self.row(n, f"lf/evidence/p4-prioridad-{SHA12}") for n in range(1, drafts.LIST_LIMIT + 1)]
        with self.assertRaises(ValueError):
            self.run_sweep(rows, {})

    def test_main_never_raises(self):
        with patch.object(drafts, "sweep", side_effect=RuntimeError("COMMAND_FAILED:gh:X")), \
             patch("builtins.print") as printed:
            self.assertEqual(drafts.main(["--sweep"]), 1)
        self.assertEqual(json.loads(printed.call_args.args[0])["status"], "CLOSED_REQUEST_DRAFTS_BLOCKED")

    def test_wired_into_the_trusted_main_sweep(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/chain-lots.yml").read_text("utf-8"))
        steps = [s for job in workflow["jobs"].values() for s in job.get("steps", [])]
        step = next(s for s in steps if s.get("name") == "Retire bot drafts of closed requests")
        self.assertIn("inputs.sweep == true", step["if"])
        self.assertIn("github.ref == 'refs/heads/main'", step["if"])
        self.assertIn("always()", step["if"])
        self.assertIn("pilot/orchestrator/closed_request_drafts.py --sweep", step["run"])
        self.assertIn("|| echo", step["run"])  # never fails the CP3.6 sweep


if __name__ == "__main__":
    unittest.main()
