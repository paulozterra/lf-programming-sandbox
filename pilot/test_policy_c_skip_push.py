"""CHG-0869: Policy C skips the ci run of a push to main instead of failing.

The evaluate job's real `if:` is evaluated here for each kind of event
Policy C receives. Only the push-to-main ci run changes (skipped instead of a
TRIGGER_NOT_TRUSTED failure that woke the watchdog); every event accepted
before is still accepted, and the Python trigger guard still rejects a push.
"""
from pathlib import Path
import re
import sys
import unittest

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import auto_integrate as ai  # noqa: E402

WORKFLOW = HERE.parent / ".github/workflows/auto-integrate.yml"
REPO = ai.REPOSITORY
TOKEN = re.compile(r"\s*(&&|\|\||==|!=|\(|\)|'[^']*'|[A-Za-z_][A-Za-z0-9_.-]*)")


def evaluate(expression: str, context: dict) -> bool:
    """Evaluate the subset of GitHub expression syntax the job uses: ==, !=,
    &&, ||, parentheses, string literals and dotted context paths (a missing
    path is null, as in GitHub)."""
    tokens, position = [], 0
    expression = expression.strip()
    while position < len(expression):
        match = TOKEN.match(expression, position)
        if match is None:
            raise ValueError("unsupported expression at " + expression[position:])
        tokens.append(match.group(1))
        position = match.end()

    def value(token):
        if token.startswith("'"):
            return token[1:-1]
        current = context
        for part in token.split("."):
            current = current.get(part) if isinstance(current, dict) else None
        return current

    def parse_or(i):
        left, i = parse_and(i)
        while i < len(tokens) and tokens[i] == "||":
            right, i = parse_and(i + 1)
            left = left or right
        return left, i

    def parse_and(i):
        left, i = parse_cmp(i)
        while i < len(tokens) and tokens[i] == "&&":
            right, i = parse_cmp(i + 1)
            left = left and right
        return left, i

    def parse_cmp(i):
        if tokens[i] == "(":
            result, i = parse_or(i + 1)
            assert tokens[i] == ")"
            return result, i + 1
        left = value(tokens[i])
        operator, right = tokens[i + 1], value(tokens[i + 2])
        assert operator in ("==", "!=")
        return (left == right) if operator == "==" else (left != right), i + 3

    result, end = parse_or(0)
    assert end == len(tokens)
    return bool(result)


def condition() -> str:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["evaluate"]["if"]


def context(event_name, run=None, ref="refs/heads/main"):
    github = {"ref": ref, "event_name": event_name, "repository": REPO, "event": {}}
    if run is not None:
        github["event"]["workflow_run"] = {
            "conclusion": "success", "head_repository": {"full_name": REPO}, **run}
    return {"github": github}


class EvaluateJobCondition(unittest.TestCase):
    def runs(self, ctx):
        return evaluate(condition(), ctx)

    def test_push_to_main_ci_is_skipped(self):
        self.assertFalse(self.runs(context("workflow_run", {"event": "push", "head_branch": "main"})))

    def test_every_event_accepted_before_still_runs(self):
        for run in ({"event": "pull_request", "head_branch": "lf/x"},          # human or bot PR ci
                    {"event": "workflow_dispatch", "head_branch": "main"},     # manual main ci
                    {"event": "workflow_run", "head_branch": "main"}):         # CP3.5 native
            self.assertTrue(self.runs(context("workflow_run", run)), run)
        self.assertTrue(self.runs(context("schedule")))
        self.assertTrue(self.runs(context("workflow_dispatch")))

    def test_failed_foreign_or_off_main_runs_stay_skipped(self):
        self.assertFalse(self.runs(context("workflow_run", {"event": "pull_request",
                                                            "conclusion": "failure"})))
        self.assertFalse(self.runs(context("workflow_run", {
            "event": "pull_request", "head_repository": {"full_name": "fork/sandbox"}})))
        self.assertFalse(self.runs(context("schedule", ref="refs/heads/lf/x")))

    def test_python_guard_still_rejects_a_push(self):
        trigger = {"status": "completed", "conclusion": "success", "run_attempt": 1,
                   "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
                   "event": "push", "head_branch": "main",
                   "path": ".github/workflows/ci.yml", "name": "ci"}
        with self.assertRaises(ai.PolicyBlocked) as caught:
            ai.verify_trigger(trigger)
        self.assertEqual(str(caught.exception), "TRIGGER_NOT_TRUSTED")

    def test_evaluator_matches_github_semantics_on_literals(self):
        self.assertTrue(evaluate("a.b == 'x' && (c != 'y' || d == 'z')",
                                 {"a": {"b": "x"}, "c": "y", "d": "z"}))
        self.assertFalse(evaluate("missing.path == 'x'", {}))
        self.assertTrue(evaluate("missing.path != 'push'", {}))


if __name__ == "__main__":
    unittest.main()
