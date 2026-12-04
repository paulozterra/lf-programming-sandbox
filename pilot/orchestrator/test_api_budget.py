"""CHG-0252: GitHub API budget — batched PR reads and failure-only watchdog."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
from pilot.orchestrator.implemented_registry import (  # noqa: E402
    RegistryBlocked, batched_pr_reader)

SHA = "b" * 40


def listed(n, merged=True):
    return {"number": n, "head": {"ref": f"lf/native-integration/t{n}"},
            "base": {"ref": "main"}, "merge_commit_sha": SHA,
            "merged_at": "2026-11-20T00:00:00Z" if merged else None}


class BatchedReaderTests(unittest.TestCase):
    def setUp(self):
        self.list_calls, self.single = 0, []

    def reader(self, rows):
        def list_closed():
            self.list_calls += 1
            return rows
        def one(n):
            self.single.append(n)
            return {"number": n, "merged": True, "source": "single"}
        return batched_pr_reader(list_closed, one)

    def test_one_listing_serves_every_merged_pr(self):
        read = self.reader([listed(n) for n in range(1, 250)])
        for n in range(1, 250):
            row = read(n)
            self.assertTrue(row["merged"])
            self.assertEqual(row["merge_commit_sha"], SHA)
        self.assertEqual(self.list_calls, 1)
        self.assertEqual(self.single, [])

    def test_missing_or_unmerged_falls_back_to_exact_read(self):
        read = self.reader([listed(1), listed(2, merged=False)])
        self.assertEqual(read(2)["source"], "single")
        self.assertEqual(read(9)["source"], "single")
        self.assertEqual(self.single, [2, 9])

    def test_invalid_listing_fails_closed(self):
        with self.assertRaises(RegistryBlocked):
            self.reader({"message": "x"})(1)


class ClosedPullsBoundTests(unittest.TestCase):
    """CHG-0798: one shared bound, real listing codes, non-blocking early notice."""

    def test_one_shared_bound_for_every_closed_pull_reader(self):
        from pilot.orchestrator import implemented_registry as reg
        self.assertEqual(reg.CLOSED_PULLS_MAX_PAGES, 20)
        self.assertEqual(reg.CLOSED_PULLS_WARN_MARGIN, 3)
        registry = (ROOT / "pilot/orchestrator/implemented_registry.py").read_text("utf-8")
        chain = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
        policy = (ROOT / "pilot/auto_integrate.py").read_text("utf-8")
        self.assertIn("range(1, CLOSED_PULLS_MAX_PAGES + 1)", registry)
        self.assertNotIn("range(1, 21)", registry)
        self.assertIn("api_list(CLOSED_PULLS, max_pages=CLOSED_PULLS_MAX_PAGES)", chain)
        self.assertNotIn("api_list(CLOSED_PULLS, max_pages=10)", chain)
        self.assertIn("max_pages=CLOSED_PULLS_MAX_PAGES", policy)

    def test_listing_failure_keeps_its_real_code_through_reconstruct(self):
        from unittest.mock import patch
        from pilot.orchestrator import implemented_registry as reg

        class Limit(ValueError):
            pass
        def list_closed():
            raise Limit("CP36_GITHUB_LIST_PAGINATION_LIMIT")
        def one(n):
            raise AssertionError("a listing failure never falls back to single reads")
        history = SHA + "\tMerge PR #7 via sandbox-train"
        with patch.object(reg, "command", return_value=history):
            with self.assertRaises(reg.RegistryListBlocked) as caught:
                reg.reconstruct(ROOT, SHA, batched_pr_reader(list_closed, one))
        self.assertEqual(str(caught.exception),
                         "REGISTRY_PR_LIST_BLOCKED:CP36_GITHUB_LIST_PAGINATION_LIMIT")
        self.assertNotIn("REGISTRY_PR_UNAVAILABLE", str(caught.exception))

    def test_single_read_failure_is_still_registry_pr_unavailable(self):
        from unittest.mock import patch
        from pilot.orchestrator import implemented_registry as reg
        def one(n):
            raise KeyError("head")
        history = SHA + "\tMerge PR #7 via sandbox-train"
        with patch.object(reg, "command", return_value=history):
            with self.assertRaisesRegex(RegistryBlocked, r"\AREGISTRY_PR_UNAVAILABLE\Z"):
                reg.reconstruct(ROOT, SHA, batched_pr_reader(lambda: [], one))

    def test_unsafe_listing_text_is_reduced_to_its_type(self):
        def list_closed():
            raise ValueError("token ghp_secret in a response body")
        with self.assertRaisesRegex(RegistryBlocked,
                                    r"\AREGISTRY_PR_LIST_BLOCKED:ValueError\Z"):
            batched_pr_reader(list_closed, lambda n: {})(1)

    def test_near_limit_notice_is_logged_and_summarised_without_blocking(self):
        import io
        import os
        import tempfile
        from contextlib import redirect_stderr
        from unittest.mock import patch
        from pilot.orchestrator import implemented_registry as reg
        self.assertEqual(reg.closed_pulls_pages([{}] * 1004), 11)
        self.assertEqual(reg.closed_pulls_pages([{}] * 1700), 18)
        with tempfile.TemporaryDirectory() as tmp:
            summary = os.path.join(tmp, "summary.md")
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": summary}):
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertIsNone(reg.warn_closed_pulls_near_limit(16))
                    rows = [listed(n) for n in range(1, 1651)]   # 17 pages read
                    read = batched_pr_reader(lambda: rows, lambda n: {"merged": True})
                    self.assertTrue(read(5)["merged"])           # still not blocking
                self.assertEqual(err.getvalue().strip(), "REGISTRY_PR_LIST_NEAR_LIMIT:17/20")
                with open(summary, encoding="utf-8") as handle:
                    self.assertIn("REGISTRY_PR_LIST_NEAR_LIMIT:17/20", handle.read())


class WatchdogBudgetTests(unittest.TestCase):
    SOURCES = ("auto-integrate", "chain-lots", "native-verified-integration",
               "pg37-evidence", "request-finalize", "t7-request", "train-handoff")

    def test_dispatch_wake_only_on_failure_or_cancel(self):
        for name in self.SOURCES:
            lines = (ROOT / ".github/workflows" / (name + ".yml")).read_text().splitlines()
            i = next(k for k, l in enumerate(lines)
                     if "gh workflow run request-failure-watchdog.yml" in l)
            guard = [l.strip() for l in lines[max(0, i - 5):i] if l.strip().startswith("if:")]
            self.assertTrue(guard and guard[-1].startswith("if: failure() || cancelled()"), name)

    def test_workflow_run_job_skips_successful_sources(self):
        text = (ROOT / ".github/workflows/request-failure-watchdog.yml").read_text()
        self.assertIn("github.event.workflow_run.conclusion == 'failure'", text)
        self.assertIn("github.event.workflow_run.conclusion == 'timed_out'", text)
        self.assertIn("cron: '*/10 * * * *'", text)  # recovery sweep kept


if __name__ == "__main__":
    unittest.main()
