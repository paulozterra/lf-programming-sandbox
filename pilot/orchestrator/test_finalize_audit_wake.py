"""CHG-0860: T9 exposes the requests it closed so the workflow dispatches T48.

Offline: the real finalize close path (mod.close) with the GitHub double of
the CHG-0839 tests, plus the request-finalize.yml wiring.
"""
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import yaml

from pilot.orchestrator import request_finalize as mod
from pilot.orchestrator.lifecycle_test_support import TEST_MAIN
from pilot.orchestrator.test_finalize_exam_requests import ENV, GitHub
from pilot.orchestrator.test_request_finalize import fixture, SLUG

ROOT = Path(__file__).resolve().parents[2]


class FinalizeAnnouncesClosedRequests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        fixture(self.root, merged=("A", "B"))
        self.output = self.root / "github_output"
        self.output.write_text("", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_close(self, api):
        outcome = mod.terminal_outcome(mod.LocalView(self.root), SLUG)
        row = dict(slug=SLUG, issue=17, revision=TEST_MAIN, stage=outcome["stage"],
                   fingerprint=outcome["fingerprint"], intervencion_manual=False)
        (self.root / "manifest.json").write_text(json.dumps([row]), newline="\n")
        env = dict(ENV, GITHUB_OUTPUT=str(self.output))
        with patch.object(mod, "ROOT", self.root), patch.object(mod, "API", return_value=api), \
             patch.dict("os.environ", env):
            return mod.close(self.root)

    def test_a_close_in_this_run_is_written_to_the_step_output(self):
        api = GitHub(self.root, [])
        self.assertEqual(self.run_close(api), [SLUG])
        self.assertIn(("PATCH", 17, "completed"), api.ops)
        self.assertEqual(self.output.read_text(encoding="utf-8"), f"closed={SLUG}\n")

    def test_an_already_closed_request_wakes_nothing_again(self):
        api = GitHub(self.root, [], request_state="closed")
        self.assertEqual(self.run_close(api), [])
        self.assertEqual(self.output.read_text(encoding="utf-8"), "")

    def test_a_close_that_happened_is_announced_even_if_the_run_then_fails(self):
        def close_then_fail(api, rows, url, listing, closed_now):
            closed_now.append(SLUG)
            raise mod.GlobalCloseError("T9_GLOBAL_API_FAILURE")

        with patch.object(mod, "_close_rows", close_then_fail):
            with self.assertRaises(mod.GlobalCloseError):
                self.run_close(GitHub(self.root, []))
        self.assertEqual(self.output.read_text(encoding="utf-8"), f"closed={SLUG}\n")

    def test_without_github_output_it_only_prints(self):
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop("GITHUB_OUTPUT", None)
            with patch("builtins.print") as printed:
                mod.announce_closed([SLUG])
        printed.assert_called_once_with(f"T9_REQUESTS_CLOSED:{SLUG}")


class FinalizeWorkflowWakesT48(unittest.TestCase):
    def test_close_step_output_drives_one_t48_dispatch(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/request-finalize.yml").read_text("utf-8"))
        steps = workflow["jobs"]["finalize"]["steps"]
        names = [s.get("name", "") for s in steps]
        close = steps[names.index("Notify submitter with terminal state and report link, then close")]
        wake = steps[names.index("Wake T48 audit request after closing a request")]
        self.assertEqual(close["id"], "close")
        self.assertEqual(names.index(wake["name"]), names.index(close["name"]) + 1)
        self.assertIn("always()", wake["if"])
        self.assertIn("steps.close.outputs.closed != ''", wake["if"])
        self.assertIn("gh workflow run audit-request.yml", wake["run"])
        self.assertIn("-f project=lf", wake["run"])
        self.assertIn("|| echo", wake["run"])     # a failed dispatch never fails the close
        self.assertEqual(wake["env"]["GH_TOKEN"], "${{ github.token }}")
        self.assertEqual(workflow["jobs"]["finalize"]["permissions"]["actions"], "write")


if __name__ == "__main__":
    unittest.main()
