#!/usr/bin/env python3
"""CHG-0818/CHG-0824: a human ready-to-merge label wakes Policy C by event, offline.

The job condition is read from the workflow file and evaluated with a small
evaluator of the GitHub Actions expression subset it uses, so the tests check
the real condition, not a copy of it.
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/policy-c-on-label.yml"
POLICY_C = ROOT / ".github/workflows/auto-integrate.yml"
REPO = "paulozterra/lf-programming-sandbox"

TOKEN = re.compile(r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<op>==|!=|&&|\|\||[!(),])"
                   r"|(?P<name>[A-Za-z_][A-Za-z0-9_.-]*))")


def tokens(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    text = text.strip()
    while pos < len(text):
        match = TOKEN.match(text, pos)
        if match is None or match.end() == pos:
            raise ValueError("EXPRESSION_UNSUPPORTED:" + text[pos:pos + 20])
        kind = match.lastgroup
        out.append((kind, match.group(kind)))
        pos = match.end()
    return out


class Expression:
    """GitHub Actions expressions: '', ==, !=, !, &&, ||, (), context paths
    and endsWith/startsWith. String comparison ignores case, as on GitHub."""

    def __init__(self, text: str, context: dict):
        self.items, self.at, self.context = tokens(text), 0, context

    def value(self):
        result = self.disjunction()
        if self.at != len(self.items):
            raise ValueError("EXPRESSION_TRAILING_TOKENS")
        return result

    def peek(self):
        return self.items[self.at] if self.at < len(self.items) else (None, None)

    def take(self, expected=None):
        item = self.peek()
        if expected is not None and item[1] != expected:
            raise ValueError("EXPRESSION_EXPECTED:" + expected)
        self.at += 1
        return item

    def disjunction(self):
        left = self.conjunction()
        while self.peek()[1] == "||":
            self.take()
            right = self.conjunction()
            left = left or right
        return left

    def conjunction(self):
        left = self.comparison()
        while self.peek()[1] == "&&":
            self.take()
            right = self.comparison()
            left = left and right
        return left

    def comparison(self):
        left = self.unary()
        if self.peek()[1] in ("==", "!="):
            op = self.take()[1]
            right = self.unary()
            same = (left.lower() == right.lower()
                    if isinstance(left, str) and isinstance(right, str) else left == right)
            return same if op == "==" else not same
        return left

    def unary(self):
        if self.peek()[1] == "!":
            self.take()
            return not self.unary()
        if self.peek()[1] == "(":
            self.take()
            inner = self.disjunction()
            self.take(")")
            return inner
        kind, text = self.take()
        if kind == "str":
            return text[1:-1].replace("''", "'")
        if kind == "name" and self.peek()[1] == "(":
            self.take()
            first = self.disjunction()
            self.take(",")
            second = self.disjunction()
            self.take(")")
            first, second = str(first or "").lower(), str(second or "").lower()
            if text == "endsWith":
                return first.endswith(second)
            if text == "startsWith":
                return first.startswith(second)
            raise ValueError("EXPRESSION_FUNCTION_UNSUPPORTED:" + text)
        if kind == "name":
            node = self.context
            for part in text.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            return "" if node is None else node
        raise ValueError("EXPRESSION_TOKEN_UNSUPPORTED:" + str(text))


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def triggers(doc: dict) -> dict:
    return doc.get("on", doc.get(True))


def event(*, label="ready-to-merge", sender="paulozterra", sender_type="User",
          head_repo=REPO, base="main") -> dict:
    return {"github": {
        "repository": REPO,
        "event": {"label": {"name": label},
                  "sender": {"login": sender, "type": sender_type},
                  "pull_request": {"number": 1119,
                                   "head": {"repo": {"full_name": head_repo}},
                                   "base": {"ref": base}}}}}


class PolicyCOnLabel(unittest.TestCase):
    def setUp(self):
        self.doc = load(WORKFLOW)
        self.job = self.doc["jobs"]["wake-policy-c"]

    def wakes(self, context: dict) -> bool:
        return bool(Expression(self.job["if"], context).value())

    def test_a_human_ready_to_merge_label_wakes_policy_c(self):
        self.assertTrue(self.wakes(event()))
        # A draft or conflicted bot PR (the #1119 case) carries the same payload.
        self.assertTrue(self.wakes(event(sender="another-maintainer")))

    def test_a_bot_label_never_wakes_policy_c(self):
        self.assertFalse(self.wakes(event(sender="github-actions[bot]", sender_type="Bot")))
        self.assertFalse(self.wakes(event(sender="some-app[bot]", sender_type="Bot")))
        self.assertFalse(self.wakes(event(sender="some-app[bot]", sender_type="User")))
        self.assertFalse(self.wakes(event(sender_type="Organization")))

    def test_any_other_label_does_nothing(self):
        for label in ("lf-request-blocked", "lf-request", "ready", "ready-to-merge-later", ""):
            self.assertFalse(self.wakes(event(label=label)), label)

    def test_a_fork_pr_cannot_wake_it_even_with_the_label(self):
        self.assertFalse(self.wakes(event(head_repo="someone/lf-programming-sandbox")))
        self.assertFalse(self.wakes(event(head_repo="")))
        self.assertFalse(self.wakes(event(base="release")))

    def test_missing_payload_fields_fail_closed(self):
        self.assertFalse(self.wakes({"github": {"repository": REPO, "event": {}}}))

    def test_only_the_labeled_event_of_pull_request_never_pull_request_target(self):
        # CHG-0824: pull_request_target is blocked by default on public
        # repositories (startup_failure on every label, 06/12/2026) and the
        # owner keeps that protection closed; same trigger as the Train.
        self.assertEqual(triggers(self.doc), {"pull_request": {"types": ["labeled"]}})
        self.assertIsNone(re.search(r"(?m)^\s*pull_request_target\s*:",
                                    WORKFLOW.read_text(encoding="utf-8")))
        train = triggers(load(ROOT / ".github/workflows/sandbox-train.yml"))
        self.assertEqual(train["pull_request"], {"types": ["labeled"]})
        self.assertEqual(list(self.doc["jobs"]), ["wake-policy-c"])

    def test_minimal_permissions_no_checkout_no_secrets_no_pr_input(self):
        self.assertEqual(self.doc["permissions"], {})
        self.assertEqual(self.job["permissions"], {"actions": "write"})
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("secrets.", text)
        self.assertNotIn("uses:", text)          # no checkout, no third-party action
        steps = self.job["steps"]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["env"], {"GH_TOKEN": "${{ github.token }}"})
        self.assertEqual(steps[0]["run"].strip(),
                         'gh workflow run auto-integrate.yml --repo "$GITHUB_REPOSITORY" --ref main')
        self.assertNotIn("${{", steps[0]["run"])   # nothing from the event reaches a shell
        self.assertEqual(self.job["timeout-minutes"], 5)

    def test_policy_c_keeps_its_cron_fallback_and_treats_the_dispatch_as_a_sweep(self):
        policy = triggers(load(POLICY_C))
        self.assertIn("schedule", policy)
        self.assertIn("workflow_dispatch", policy)
        self.assertIn("workflow_run", policy)
        source = (ROOT / "pilot/auto_integrate.py").read_text(encoding="utf-8")
        self.assertIn('scheduled = os.environ.get("GITHUB_EVENT_NAME") in ("schedule", "workflow_dispatch")',
                      source)
        # Policy C, not this workflow, decides: only an admin's label after the
        # last Train dispatches it (T42).
        self.assertIn('permission.get("permission") != "admin"', source)

    def test_the_evaluator_itself(self):
        ctx = {"a": {"b": "X"}}
        self.assertTrue(Expression("a.b == 'x'", ctx).value())
        self.assertTrue(Expression("!(a.b != 'x') && endsWith(a.b, 'X')", ctx).value())
        self.assertFalse(Expression("a.c == 'x' || startsWith(a.b, 'y')", ctx).value())
        with self.assertRaises(ValueError):
            Expression("contains(a.b, 'x')", ctx).value()


if __name__ == "__main__":
    unittest.main()
