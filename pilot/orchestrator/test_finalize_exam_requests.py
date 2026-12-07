"""CHG-0839: closing or cancelling a request closes its open exam requests.

Offline: the real finalize close path (mod.close) with a GitHub double.
"""
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from pilot.orchestrator import request_finalize as mod, request_lifecycle as life
from pilot.orchestrator.lifecycle_test_support import fake_api, TEST_MAIN
from pilot.orchestrator.test_request_finalize import fixture, SLUG

ENV = {"GH_TOKEN": "offline", "GITHUB_RUN_ID": "123", "GITHUB_REPOSITORY": "example/sandbox"}


def exam(number, task, request=SLUG, *, title=None, state="open", **extra):
    body = ("Solicitud automática de examen independiente (T4).\n"
            f"- Task ID: `{task}`\n- Pedido: `{request}`\n")
    return {"id": 9000 + number, "number": number, "state": state,
            "title": title or f"EXAM_REQUEST: {task}", "body": body, **extra}


class GitHub:
    """Issues by number; the open exam-request listing is derived from them."""

    def __init__(self, root, exams, *, request_state="open", suspend_after_listing=False,
                 listing_error=None):
        self.root = root
        self.issues = {17: {"number": 17, "state": request_state, "labels": []}}
        self.issues.update({row["number"]: dict(row) for row in exams})
        self.comments = {}
        self.ops = []
        self.listings = 0
        self.suspended = False
        self.suspend_after_listing = suspend_after_listing
        self.listing_error = listing_error

    def call(self, method, path, payload=None):
        if method == "GET":
            if path.startswith("/issues?state=open&labels=exam-request&"):
                self.listings += 1
                if self.listing_error is not None:
                    raise self.listing_error
                self.suspended = self.suspend_after_listing
                return [dict(row) for n, row in sorted(self.issues.items())
                        if n != 17 and row["state"] == "open"]
            import re
            comments = re.fullmatch(r"/issues/([0-9]+)/comments\?.*", path)
            if comments:
                return list(self.comments.get(int(comments.group(1)), []))
            issue = re.fullmatch(r"/issues/([0-9]+)", path)
            if issue:
                return dict(self.issues[int(issue.group(1))])
            ledger = ({SLUG: {"state": life.SUSPENDING, "authorization_pr": 77}}
                      if self.suspended else {})
            return fake_api(ledger, issue_state=self.issues[17]["state"], root=self.root)(path.lstrip("/"))
        number = int(path.split("/")[2])
        if method == "POST":
            self.ops.append(("COMMENT", number))
            self.comments.setdefault(number, []).append(
                {"id": len(self.ops), "user": {"login": mod.BOT}, "body": payload["body"]})
            return {}
        self.ops.append((method, number, payload.get("state_reason") if payload else None))
        if method == "PATCH":
            self.issues[number]["state"] = "closed"
        return {}


class FinalizeClosesExamRequests(unittest.TestCase):
    def run_close(self, api, root, *, times=1):
        outcome = mod.terminal_outcome(mod.LocalView(root), SLUG)
        row = dict(slug=SLUG, issue=17, revision=TEST_MAIN, stage=outcome["stage"],
                   fingerprint=outcome["fingerprint"], intervencion_manual=False)
        (root / "manifest.json").write_text(json.dumps([row]), newline="\n")
        with patch.object(mod, "ROOT", root), patch.object(mod, "API", return_value=api), \
             patch.dict("os.environ", ENV):
            for _ in range(times):
                mod.close(root)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        fixture(self.root, merged=("A", "B"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_request_close_closes_only_its_own_open_exam_requests(self):
        exams = [exam(30, "req17contrato22"),
                 exam(31, "req170back1", request="req-170"),      # other request
                 exam(32, "req17front1", title="EXAM_REQUEST: other"),  # identity mismatch
                 exam(33, "req17data1", state="closed"),          # already closed
                 exam(34, "req17data2", pull_request={"url": "x"})]  # a PR, not an issue
        api = GitHub(self.root, exams)
        self.run_close(api, self.root, times=2)
        self.assertEqual(api.ops, [("COMMENT", 17), ("PATCH", 17, "completed"),
                                   ("COMMENT", 30), ("PATCH", 30, "not_planned")])
        body = api.comments[30][0]["body"]
        self.assertTrue(body.startswith(f"<!-- LF_EXAM_REQUEST_FINALIZED:{SLUG}:30 -->\n"))
        self.assertIn("`req17contrato22`", body)
        self.assertEqual([api.issues[n]["state"] for n in (31, 32, 34)], ["open"] * 3)

    def test_already_closed_request_closes_leftover_exam_requests_once(self):
        # The #1123 shape: the request was finalized before; its exam request stayed open.
        api = GitHub(self.root, [exam(30, "req17contrato22")], request_state="closed")
        self.run_close(api, self.root, times=3)
        self.assertEqual(api.ops, [("COMMENT", 30), ("PATCH", 30, "not_planned")])

    def test_comment_already_present_is_not_repeated(self):
        api = GitHub(self.root, [exam(30, "req17contrato22")], request_state="closed")
        api.comments[30] = [{"id": 1, "user": {"login": mod.BOT},
                             "body": f"<!-- LF_EXAM_REQUEST_FINALIZED:{SLUG}:30 -->\nprevio"}]
        self.run_close(api, self.root)
        self.assertEqual(api.ops, [("PATCH", 30, "not_planned")])

    def test_listing_is_read_once_per_run(self):
        api = GitHub(self.root, [exam(30, "req17contrato22"), exam(35, "req17front2")],
                     request_state="closed")
        self.run_close(api, self.root)
        self.assertEqual(api.listings, 1)
        self.assertEqual([op for op in api.ops if op[0] == "PATCH"],
                         [("PATCH", 30, "not_planned"), ("PATCH", 35, "not_planned")])

    def test_suspended_request_gets_no_exam_effect(self):
        api = GitHub(self.root, [exam(30, "req17contrato22")], request_state="closed",
                     suspend_after_listing=True)
        self.run_close(api, self.root)
        self.assertEqual(api.ops, [])

    def test_listing_failure_never_blocks_the_request_close(self):
        from urllib.error import HTTPError
        api = GitHub(self.root, [exam(30, "req17contrato22")],
                     listing_error=HTTPError("x", 502, "bad gateway", {}, None))
        with patch("builtins.print") as printed:
            self.run_close(api, self.root)
        self.assertEqual(api.ops, [("COMMENT", 17), ("PATCH", 17, "completed")])
        self.assertIn(f"T9_EXAM_REQUEST_CLOSE_FAILURE:{SLUG}:GlobalCloseError",
                      [c.args[0] for c in printed.call_args_list])


if __name__ == "__main__":
    unittest.main()
