"""CHG-1114: T9 prepares within its time without losing report content.

Before: every run rebuilt the report of every terminal request of the repo
(8 of 9 already closed on 23/12), ~170-200 GitHub reads each, until the job
passed its 12-minute cap. Now only an open issue gets its report, the request
of the triggering merge goes first, no new report starts after the budget, an
immutable read is made once per run, each phase is logged with its reads, and
an interrupted preparation is said in the request and retried once."""
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from pilot.orchestrator import request_finalize as mod
from pilot.orchestrator.lifecycle_test_support import TEST_MAIN
from pilot.orchestrator.test_intervention_report import BOT, CLAUDE, PAULO, Repo, load
from pilot.orchestrator.test_request_finalize import fixture

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/request-finalize.yml"
ROWS = [("req-825", {"issue": 825}, "CHAIN_COMPLETE_VERIFIED"),
        ("req-1306", {"issue": 1306}, "CHAIN_COMPLETE_VERIFIED"),
        ("req-1520", {"issue": 1520}, "CHAIN_COMPLETE_VERIFIED"),
        ("req-1571", {"issue": 1571}, "CHAIN_COMPLETE_VERIFIED")]


class Issues:
    """GitHub reads of the issues: state per number, every read counted."""

    def __init__(self, states, fail=()):
        self.states, self.fail, self.paths = states, set(fail), []
        self.calls = self.hits = 0

    def __call__(self, path):
        self.paths.append(path)
        self.calls += 1
        number = int(path.split("/")[1])
        if number in self.fail:
            raise OSError("read failed")
        return {"number": number, "state": self.states[number]}


def run_prepare(out, *, states, first=(), fail=(), budget=mod.START_BUDGET_SECONDS, clock=None,
                report_error=None):
    issues = Issues(states, fail)
    built = []

    def report(slug, **kw):
        assert kw["with_labels"] is True and kw["api"] is issues and kw["trace"].request == slug
        built.append(slug)
        if report_error and slug in report_error:
            raise report_error[slug]
        return {"intervencion_manual": "NO"}

    patches = [patch.object(mod, "terminal_requests", return_value=list(ROWS)),
               patch.object(mod, "terminal_outcome", return_value={"fingerprint": "f" * 64}),
               patch.object(mod, "validate_shared_registry"),
               patch.object(mod, "_readers", return_value=(issues, Issues({}))),
               patch.object(mod, "_first_requests", return_value=list(first)),
               patch.object(mod, "_ratelimit", return_value=None),
               patch.object(mod, "report", side_effect=report),
               patch.object(mod, "markdown", return_value="report\n")]
    if clock is not None:
        patches.append(patch("time.monotonic", side_effect=clock))
    log = io.StringIO()
    for p in patches:
        p.start()
    try:
        with redirect_stdout(log):
            rows = mod.prepare(out, revision=TEST_MAIN, budget=budget)
    finally:
        for p in reversed(patches):
            p.stop()
    return rows, built, log.getvalue(), issues


class PrepareSelection(unittest.TestCase):
    def test_only_open_issues_get_a_report_and_closed_ones_keep_their_row(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            rows, built, log, issues = run_prepare(out, states={825: "closed", 1306: "open",
                                                                1520: "closed", 1571: "open"})
            self.assertEqual(built, ["req-1571", "req-1306"])
            self.assertEqual(sorted(p.name for p in out.glob("*.md")),
                             ["req-1306-INTERVENTION_REPORT.md", "req-1571-INTERVENTION_REPORT.md"])
            # Manifest in terminal_requests order, as before; closed rows have no report.
            self.assertEqual([r["slug"] for r in rows], ["req-825", "req-1306", "req-1520", "req-1571"])
            closed = [r for r in rows if r["slug"] in ("req-825", "req-1520")]
            self.assertTrue(all(r["report"] == mod.REPORT_OMITTED and "intervencion_manual" not in r
                                for r in closed))
            self.assertTrue(all(set(r) >= {"slug", "issue", "stage", "fingerprint", "revision"} for r in rows))
            self.assertEqual(json.loads((out / "manifest.json").read_text()), rows)
            self.assertIn("T9_REPORT_OMITTED:req-1520:ISSUE_CLOSED:API_CALLS:1", log)
            self.assertRegex(log, r"T9_REPORT:req-1571:[0-9.]+s:API_CALLS:[0-9]+:CACHE_HITS:")
            self.assertRegex(log, r"T9_PREPARE:REPORTS:2:OMITTED_CLOSED:2:DEFERRED:0:[0-9.]+s:API_CALLS:")

    def test_unknown_issue_state_builds_the_report_as_before(self):
        with tempfile.TemporaryDirectory() as directory:
            rows, built, _log, _ = run_prepare(Path(directory), fail={825},
                                               states={1306: "closed", 1520: "closed", 1571: "closed"})
            self.assertEqual(built, ["req-825"])
            self.assertEqual(rows[0]["intervencion_manual"], "NO")
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(mod, "terminal_requests", return_value=ROWS[:1]), \
                patch.object(mod, "terminal_outcome", return_value={"fingerprint": "f" * 64}), \
                patch.object(mod, "validate_shared_registry"), \
                patch.object(mod, "_readers", return_value=(None, None)), \
                patch.object(mod, "report", return_value={"intervencion_manual": "SI"}) as report, \
                patch.object(mod, "markdown", return_value="r"), redirect_stdout(io.StringIO()):
            rows = mod.prepare(Path(directory), revision=TEST_MAIN)
            self.assertEqual(rows[0]["intervencion_manual"], "SI")
            self.assertEqual(report.call_args.kwargs["api"], None)

    def test_the_triggering_request_goes_first(self):
        with tempfile.TemporaryDirectory() as directory:
            states = {825: "open", 1306: "open", 1520: "open", 1571: "open"}
            _rows, built, _log, _ = run_prepare(Path(directory), states=states, first=["req-1520"])
            self.assertEqual(built, ["req-1520", "req-1571", "req-1306", "req-825"])

    def test_no_new_report_after_the_budget_and_the_first_always_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            states = {825: "open", 1306: "open", 1520: "closed", 1571: "open"}
            ticks = iter([0.0] + [400.0 + i for i in range(100)])
            rows, built, log, _ = run_prepare(Path(directory), states=states, first=["req-1571"],
                                              budget=360, clock=lambda: next(ticks))
            self.assertEqual(built, ["req-1571"])
            self.assertEqual([r["slug"] for r in rows], ["req-1520", "req-1571"])
            self.assertIn("T9_REPORT_DEFERRED:req-1306:", log)
            self.assertIn("T9_REPORT_DEFERRED:req-825:", log)

    def test_deferred_requests_are_a_workflow_output(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "output"
            ticks = iter([0.0] + [400.0 + i for i in range(100)])
            with patch.dict("os.environ", {"GITHUB_OUTPUT": str(target)}):
                run_prepare(Path(directory) / "out", states={825: "open", 1306: "closed",
                                                            1520: "closed", 1571: "open"},
                            budget=1, clock=lambda: next(ticks))
            self.assertEqual(target.read_text(), "deferred=req-825\n")

    def test_an_old_or_failing_request_never_stops_another(self):
        with tempfile.TemporaryDirectory() as directory:
            states = {825: "open", 1306: "open", 1520: "closed", 1571: "open"}
            rows, built, log, _ = run_prepare(Path(directory), states=states,
                                              report_error={"req-1306": ValueError("old")})
            self.assertEqual(built, ["req-1571", "req-1306", "req-825"])
            self.assertIn("T9_LOCAL_REPORT_FAILURE:req-1306:ValueError", log)
            self.assertEqual([r["slug"] for r in rows], ["req-825", "req-1520", "req-1571"])

    def test_first_requests_come_from_the_triggering_commit_and_the_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            import subprocess
            git = lambda *a: subprocess.check_output(["git", "-C", str(root), *a], text=True)  # noqa: E731
            git("init", "-q", "-b", "main")
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.invalid")
            (root / "README.md").write_text("x")
            git("add", ".")
            git("commit", "-qm", "base")
            (root / "pilot/runs/req-1571").mkdir(parents=True)
            (root / "pilot/runs/req-1571/state.json").write_text("{}")
            git("add", ".")
            git("commit", "-qm", "complete")
            with patch.object(mod, "ROOT", root), patch.dict("os.environ", {mod.FIRST_ENV: "req-1306,req-1571"}):
                self.assertEqual(mod._first_requests(), ["req-1571", "req-1306"])


class RunReaderTests(unittest.TestCase):
    def test_only_final_immutable_reads_are_reused(self):
        reads = []

        def reader(path):
            reads.append(path)
            if path.startswith("actions/runs/"):
                return {"status": "completed" if path.endswith("/1") else "in_progress", "n": [1]}
            if path.startswith("pulls/"):
                return {"merged_at": "x" if path == "pulls/7" else None}
            return {"state": "open"}

        run = mod.RunReader(reader)
        for _ in range(3):
            run("actions/runs/5/attempts/1")
            run("actions/runs/5/attempts/2")
            run("pulls/7")
            run("pulls/8")
            run("issues/1571")
            run("issues/1571/events?per_page=100&page=1")
        self.assertEqual(reads.count("actions/runs/5/attempts/1"), 1)
        self.assertEqual(reads.count("pulls/7"), 1)
        for path in ("actions/runs/5/attempts/2", "pulls/8", "issues/1571",
                     "issues/1571/events?per_page=100&page=1"):
            self.assertEqual(reads.count(path), 3, path)
        self.assertEqual((run.calls, run.hits), (14, 4))
        first = run("actions/runs/5/attempts/1")
        first["n"].append(2)
        self.assertEqual(run("actions/runs/5/attempts/1")["n"], [1])


class ReportTraceTests(unittest.TestCase):
    def test_the_trace_changes_nothing_in_the_report_and_logs_each_phase(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\n"})
        r.commit(BOT, {"pilot/runs/demo/analysis.json": "{}", "pilot/runs/demo/lots.json":
                       json.dumps({"lots": [{"write_paths": ["apps/x/src/main/A.java"]}]}),
                       "pilot/runs/demo/templates/t1.task.json": "{}"})
        r.commit(CLAUDE, {"pilot/runs/demo/claude_meta/t1.json": "{}"})
        ir = load(r.root)
        plain = ir.report("demo", "HEAD", with_labels=False)
        lines = []
        traced = ir.report("demo", "HEAD", with_labels=False, trace=ir.ReportTrace("demo", emit=lines.append))
        self.assertEqual(json.dumps(plain, sort_keys=True), json.dumps(traced, sort_keys=True))
        self.assertEqual(ir.markdown(plain), ir.markdown(traced))
        phases = [line.split(":")[2] for line in lines]
        self.assertEqual(phases[:4], ["exercise_conditions", "git_history", "forgiveness", "terminal_projection"])
        self.assertEqual(phases[-1], "backlog_transfers")
        self.assertTrue(all(re.fullmatch(r"T9_PHASE:demo:[a-z_]+:[0-9.]+s:API_CALLS:0", x) for x in lines))

    def test_the_trace_counts_the_reads_of_its_phase(self):
        import pilot.orchestrator.intervention_report as ir
        lines = []
        trace = ir.ReportTrace("req-1", emit=lines.append)
        api = trace.wrap(lambda path: path)
        self.assertIsNone(trace.wrap(None))
        with trace.phase("labels"):
            api("a")
            api("b")
        with trace.phase("runs"):
            api("c")
        self.assertRegex(lines[0], r"T9_PHASE:req-1:labels:[0-9.]+s:API_CALLS:2\Z")
        self.assertRegex(lines[1], r"T9_PHASE:req-1:runs:[0-9.]+s:API_CALLS:1\Z")


class CloseOfOmittedRows(unittest.TestCase):
    class Stub:
        def __init__(self, state):
            self.state, self.ops = state, []

        def call(self, method, path, payload=None):
            if method == "GET" and path == "/issues/17":
                return {"number": 17, "state": self.state, "labels": []}
            self.ops.append((method, path))
            return []

    def test_a_reopened_issue_is_never_closed_without_its_report(self):
        api = self.Stub("open")
        row = dict(slug="req-17", issue=17, stage="CHAIN_COMPLETE_VERIFIED", fingerprint="f" * 64,
                   revision=TEST_MAIN, report=mod.REPORT_OMITTED)
        log = io.StringIO()
        with redirect_stdout(log), patch("pilot.orchestrator.request_lifecycle.require_administrative_close",
                                         side_effect=AssertionError("not reached")):
            mod._close_one(api, row, "https://example.invalid/run")
        self.assertEqual(api.ops, [])
        self.assertIn("T9_LOCAL_REPORT_OMITTED:req-17", log.getvalue())

    def test_a_closed_issue_row_without_report_still_gets_its_cleanup(self):
        api = self.Stub("closed")
        row = dict(slug="req-17", issue=17, stage="CHAIN_COMPLETE_VERIFIED", fingerprint="f" * 64,
                   revision=TEST_MAIN, report=mod.REPORT_OMITTED)
        with patch.object(mod, "_close_exam_requests") as exams, patch.object(mod, "_close_bot_drafts") as drafts:
            mod._close_one(api, row, "https://example.invalid/run")
        self.assertEqual(exams.call_args.args[1], row)
        self.assertEqual(drafts.call_args.args[1], row)


class InterruptedNotice(unittest.TestCase):
    def run_notice(self, root, *, state="open", control="OPEN", comments=()):
        posted = []

        class Stub:
            def call(self, method, path, payload=None):
                if method == "GET" and path == "/issues/17":
                    return {"number": 17, "state": state}
                if method == "GET" and path.startswith("/issues/17/comments"):
                    return list(comments) if "page=1" in path else []
                if method == "POST":
                    posted.append((path, payload["body"]))
                    return {}
                raise AssertionError(path)

        env = {"GH_TOKEN": "offline", "GITHUB_RUN_ID": "99", "GITHUB_REPOSITORY": "example/sandbox"}
        with patch.object(mod, "ROOT", root), patch.object(mod, "API", return_value=Stub()), \
                patch.dict("os.environ", env), \
                patch.object(mod.subprocess, "check_output", return_value=TEST_MAIN + "\n"), \
                patch("pilot.orchestrator.request_lifecycle.control_state", return_value=control), \
                redirect_stdout(io.StringIO()) as log:
            noticed = mod.notify_interrupted("cancelled")
        return noticed, posted, log.getvalue()

    def test_an_open_terminal_request_gets_one_notice_with_a_clear_code(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture(root, merged=("A", "B"))
            noticed, posted, log = self.run_notice(root)
            self.assertEqual(noticed, ["req-17"])
            self.assertEqual(posted[0][0], "/issues/17/comments")
            body = posted[0][1]
            self.assertTrue(body.startswith(f"<!-- LF_T9_INTERRUPTED:req-17:{TEST_MAIN[:12]} -->"))
            self.assertIn("T9_PREPARACION_INTERRUMPIDA", body)
            self.assertIn("https://github.com/example/sandbox/actions/runs/99", body)
            self.assertIn("T9_INTERRUPTED:T9_PREPARACION_INTERRUMPIDA:req-17", log)
            again, posted, _ = self.run_notice(root, comments=[
                {"id": 1, "user": {"login": mod.BOT}, "body": body}])
            self.assertEqual((again, posted), ([], []))

    def test_closed_or_suspended_requests_get_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture(root, merged=("A", "B"))
            self.assertEqual(self.run_notice(root, state="closed")[:2], ([], []))
            self.assertEqual(self.run_notice(root, control="SUSPENDED")[:2], ([], []))


class WorkflowWiring(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
        self.on = self.workflow[True] if True in self.workflow else self.workflow["on"]

    def test_triggers_permissions_and_caps_are_kept(self):
        self.assertEqual(self.on["schedule"], [{"cron": "13 */2 * * *"}])
        self.assertIn("pilot/runs/req-*/state.json", self.on["push"]["paths"])
        prepare, finalize = self.workflow["jobs"]["prepare"], self.workflow["jobs"]["finalize"]
        self.assertEqual(prepare["timeout-minutes"], 12)
        self.assertEqual(finalize["timeout-minutes"], 12)
        self.assertEqual(prepare["permissions"], {"contents": "read", "pull-requests": "read",
                                                  "issues": "read", "actions": "read"})
        self.assertEqual(self.workflow["concurrency"], {"group": "t9-request-finalize",
                                                        "cancel-in-progress": False})
        self.assertEqual(set(self.on["workflow_dispatch"]["inputs"]), {"retry_of", "first"})

    def test_deferred_output_and_first_requests_reach_the_preparation(self):
        prepare = self.workflow["jobs"]["prepare"]
        step = next(s for s in prepare["steps"] if s.get("name") == "Generate reports for terminal request states only")
        self.assertEqual(step["id"], "reports")
        self.assertEqual(step["env"]["T9_FIRST"], "${{ inputs.first }}")
        self.assertEqual(prepare["outputs"]["deferred"], "${{ steps.reports.outputs.deferred }}")

    def test_an_interrupted_preparation_is_said_and_retried_once(self):
        steps = self.workflow["jobs"]["finalize"]["steps"]
        names = [s.get("name") for s in steps]
        notice = steps[names.index("Say the interrupted preparation in each request it could close")]
        self.assertIn("needs.prepare.result != 'success'", notice["if"])
        self.assertTrue(notice["continue-on-error"])
        self.assertIn("--notify-interrupted", notice["run"])
        retry = steps[names.index("Run T9 once more after an interrupted or deferred preparation")]
        self.assertIn("inputs.retry_of == ''", retry["if"])
        self.assertIn("needs.prepare.outputs.deferred != ''", retry["if"])
        self.assertIn("-f retry_of=\"$GITHUB_RUN_ID\"", retry["run"])
        # The audit wake, the watchdog and the failure preservation stay, in order.
        for name in ("Wake T48 audit request after closing a request",
                     "Wake watchdog without relying on bot-triggered workflow_run",
                     "Preserve preparation failure"):
            self.assertIn(name, names)
        self.assertLess(names.index("Wake T48 audit request after closing a request"),
                        names.index("Say the interrupted preparation in each request it could close"))
        self.assertLess(names.index("Run T9 once more after an interrupted or deferred preparation"),
                        names.index("Wake watchdog without relying on bot-triggered workflow_run"))


if __name__ == "__main__":
    unittest.main()
