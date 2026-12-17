"""CHG-0877: the CP3.6 sweep stops spending the API quota on closed requests.

Hermetic: no network, no real gh. GitHub is a recording fake.
"""
from __future__ import annotations

import io
import json
import subprocess
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot.orchestrator import chain_lots
from pilot.orchestrator import closed_request_drafts as drafts
from pilot.orchestrator import feedback_scope
from pilot.orchestrator import request_lifecycle as life
from pilot.orchestrator import sweep_api_budget as budget
from pilot.audit import request_trigger
from pilot.worker_v08 import native_feedback_delivery as nfd

HEAD = "a" * 40
REPO = chain_lots.REPO
RUNS = "actions/workflows/worker-native.yml/runs?per_page=100"
SHA_LIVE, SHA_LIVE2, SHA_CLOSED = "1" * 40, "2" * 40, "3" * 40
ISSUES = {"livetask": 902, "closedtask": 901}


def worker_run(run_id, task, sha, *, title=None, event="workflow_run"):
    return {"id": run_id, "event": event, "head_branch": "main", "status": "completed",
            "conclusion": "failure", "run_attempt": 1,
            "path": ".github/workflows/worker-native.yml",
            "repository": {"full_name": REPO},
            "display_title": title or f"lf-native-auto-lf/native-proposal/{task}-{sha}"}


class FakeGitHub:
    """Records every read. Jobs never show a spent attempt, so the full path
    ends before downloading artifacts (it is the read count that matters)."""

    def __init__(self, runs, comments=None):
        self.runs, self.comments, self.reads = runs, comments or {}, []

    def api(self, path):
        self.reads.append(path)
        if path == RUNS:
            return {"workflow_runs": self.runs, "total_count": len(self.runs)}
        if path.endswith("/jobs?per_page=100"):
            return {"total_count": 1, "jobs": [{"name": "native", "steps": []}]}
        raise AssertionError(path)

    def run(self, *args, **kwargs):
        route = args[2]
        self.reads.append(route)
        number = int(route.split("/issues/")[1].split("/")[0])
        return json.dumps(self.comments.get(number, []))


def bot(body, login="github-actions[bot]"):
    return {"user": {"login": login}, "body": body}


@pytest.fixture
def issue_map(monkeypatch):
    def issue_for_task(root, task):
        if task not in ISSUES:
            raise nfd.FeedbackBlocked("ISSUE_FOR_TASK_7")
        return ISSUES[task]
    monkeypatch.setattr(nfd, "issue_for_task", issue_for_task)


def statuses(rows):
    return {row["run_id"]: row["status"] for row in rows}


def scoped(gh, allowed_task):
    """The T22 api the sweep builds: the Worker listing scoped, the rest as is."""
    def api(route):
        if route != RUNS:
            return gh.api(route)
        listing, _skipped = feedback_scope.scoped_history(
            gh.api(route), REPO, Path("."), gh.run, allowed_task)
        return listing
    return api


# --- T22 ----------------------------------------------------------------------

def test_t22_reads_only_runs_of_live_requests(issue_map):
    gh = FakeGitHub([worker_run(11, "closedtask", SHA_CLOSED),
                     worker_run(12, "livetask", SHA_LIVE),
                     worker_run(13, "legacytask", SHA_LIVE2)])
    live = lambda task: task == "livetask"
    rows = nfd.recover_sweep(gh.run, scoped(gh, live), REPO, Path("."))
    assert statuses(rows) == {12: "FEEDBACK_NO_SPENT_ATTEMPT", 13: "FEEDBACK_NO_SOURCE_ISSUE"}
    assert "actions/runs/11/jobs?per_page=100" not in gh.reads
    assert "actions/runs/12/jobs?per_page=100" in gh.reads
    _listing, skipped = feedback_scope.scoped_history(gh.api(RUNS), REPO, Path("."), gh.run, live)
    assert skipped == {"FEEDBACK_REQUEST_INACTIVE": 1}


def test_t22_published_marker_skips_jobs_and_artifacts(issue_map):
    comments = {902: [bot(nfd.marker("livetask", SHA_LIVE, 2) + "\nFeedback"),
                      # a person's copy of a marker never counts
                      bot(nfd.marker("livetask", SHA_LIVE2, 1), login="someone")]}
    gh = FakeGitHub([worker_run(12, "livetask", SHA_LIVE),
                     worker_run(14, "livetask", SHA_LIVE2),
                     worker_run(15, "livetask", SHA_LIVE, event="workflow_dispatch",
                                title=f"lf-native-infra-retry-livetask-{SHA_LIVE}")],
                    comments)
    rows = nfd.recover_sweep(gh.run, scoped(gh, lambda task: True), REPO, Path("."))
    assert statuses(rows) == {14: "FEEDBACK_NO_SPENT_ATTEMPT"}
    assert not any(read.startswith(("actions/runs/12/", "actions/runs/15/")) for read in gh.reads)
    # One comment read per request issue and sweep.
    assert sum("/issues/902/comments" in read for read in gh.reads) == 1


def test_t22_route_replay_is_matched_by_its_own_run_id(issue_map):
    replay = f"lf-native-route-retry-livetask-{SHA_LIVE}"
    key = f"<!-- LF_NATIVE_ROUTE_REPLAY_FEEDBACK:livetask:{SHA_LIVE}:2:"
    gh = FakeGitHub([worker_run(21, "livetask", SHA_LIVE, event="workflow_dispatch", title=replay),
                     worker_run(22, "livetask", SHA_LIVE, event="workflow_dispatch", title=replay)],
                    {902: [bot(key + "21 -->")]})
    rows = nfd.recover_sweep(gh.run, scoped(gh, lambda task: True), REPO, Path("."))
    assert statuses(rows) == {22: "FEEDBACK_NO_SPENT_ATTEMPT"}


def test_t22_unverifiable_comment_page_falls_back_to_full_path(issue_map):
    full_page = [bot(nfd.marker("livetask", SHA_LIVE, 1))] * nfd.MAX
    gh = FakeGitHub([worker_run(12, "livetask", SHA_LIVE)], {902: full_page})
    rows = nfd.recover_sweep(gh.run, scoped(gh, lambda task: True), REPO, Path("."))
    assert statuses(rows) == {12: "FEEDBACK_NO_SPENT_ATTEMPT"}


def test_t22_unresolved_lifecycle_keeps_the_run_for_t22(issue_map):
    def allowed(task):
        if task == "closedtask":
            raise life.RequestStateError("REQUEST_STATE_UNRESOLVED")
        return True
    gh = FakeGitHub([worker_run(11, "closedtask", SHA_CLOSED), worker_run(12, "livetask", SHA_LIVE)])
    rows = nfd.recover_sweep(gh.run, scoped(gh, allowed), REPO, Path("."))
    assert statuses(rows) == {11: "FEEDBACK_NO_SPENT_ATTEMPT", 12: "FEEDBACK_NO_SPENT_ATTEMPT"}


def test_t22_unscoped_keeps_the_previous_behaviour(issue_map):
    gh = FakeGitHub([worker_run(11, "closedtask", SHA_CLOSED), worker_run(12, "livetask", SHA_LIVE)],
                    {902: [bot(nfd.marker("livetask", SHA_LIVE, 1))]})
    rows = nfd.recover_sweep(gh.run, gh.api, REPO, Path("."))
    assert statuses(rows) == {11: "FEEDBACK_NO_SPENT_ATTEMPT", 12: "FEEDBACK_NO_SPENT_ATTEMPT"}
    assert not any("/comments" in read for read in gh.reads)


# --- budget and quota ---------------------------------------------------------

def test_headers_give_remaining_quota_and_the_body():
    raw = ("HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n"
           "X-Ratelimit-Remaining: 321\r\n\r\n{\"a\": 1}")
    with budget.session() as active, redirect_stdout(io.StringIO()):
        assert budget.split_headers(raw) == "{\"a\": 1}"
        assert active.remaining == 321
        assert budget.split_headers("{\"b\": 2}") == "{\"b\": 2}"   # injected transport
        assert active.remaining == 321


def test_run_asks_headers_only_for_plain_reads_inside_a_sweep():
    seen = []
    def fake(args, **kwargs):
        seen.append(tuple(args))
        out = ("HTTP/2.0 200 OK\nX-RateLimit-Remaining: 42\n\n{}"
               if "--include" in args else "{}")
        return subprocess.CompletedProcess(args, 0, out, "")
    with patch.object(chain_lots.subprocess, "run", side_effect=fake):
        assert chain_lots.run("gh", "api", "repos/x/y") == "{}"
        with budget.session() as active, redirect_stdout(io.StringIO()):
            assert chain_lots.run("gh", "api", "repos/x/y") == "{}"
            assert chain_lots.run("gh", "api", "-X", "POST", "repos/x/y") == "{}"
            assert active.remaining == 42
    assert seen == [("gh", "api", "repos/x/y"), ("gh", "api", "repos/x/y", "--include"),
                    ("gh", "api", "-X", "POST", "repos/x/y")]


def test_budget_exceeded_is_a_warning_not_a_failure(monkeypatch):
    monkeypatch.setenv("LF_SWEEP_API_BUDGET", "2")
    out = io.StringIO()
    with redirect_stdout(out):
        with budget.session() as active:
            for _ in range(3):
                active.record()
    assert "API_CALLS:TOTAL:3" in out.getvalue()
    assert "::warning::SWEEP_API_BUDGET_EXCEEDED:3:2" in out.getvalue()


def test_budget_settings_reject_invalid_values(monkeypatch):
    monkeypatch.setenv("LF_SWEEP_API_BUDGET", "-5")
    monkeypatch.setenv("LF_SWEEP_QUOTA_FLOOR", "many")
    with budget.session() as active, redirect_stdout(io.StringIO()):
        assert (active.budget, active.floor) == (budget.DEFAULT_BUDGET, budget.DEFAULT_QUOTA_FLOOR)


# --- process(): lifecycle once per closed request, quota deferral -------------

PLANS = [("req-901", {"lots": []}, {"stage": "LOTS_PLANNED"}, {"L1": {"task_name": "closedtask"}}),
         ("req-902", {"lots": []}, {"stage": "LOTS_PLANNED"}, {"L1": {"task_name": "livetask"}})]


def sweep(*, remaining=None, **overrides):
    lifecycle_reads, recovered, chain = [], [], []

    def request_state(request, api, root=None):
        lifecycle_reads.append(request)
        return life.CLOSED_FINALIZED if request == "req-901" else life.OPEN

    def recovery(name):
        def action(*args, allowed_task=None, **kwargs):
            recovered.append(name)
            for _ in range(3):           # a recovery asks per run, task and phase
                for task in ("closedtask", "livetask"):
                    if allowed_task is not None:
                        allowed_task(task)
            return []
        return action

    def one_plan(request, *args, **kwargs):
        chain.append(request)
        return [{"request": request, "status": "CHAIN_OK"}]

    def merges(request):
        chain.append("history:" + request)
        return []

    fakes = dict(check_main=lambda: HEAD, main_ci_decision=lambda head: "GREEN",
                 plans=lambda: PLANS, route_request_metadata=lambda request: True,
                 request_state=request_state,
                 retire_conflicted_generated=lambda *a, **k: [],
                 sync_implemented_registry=lambda head: {"status": "REGISTRY_CURRENT"},
                 retry_failed_bot_prs=recovery("T20_BOT_CI_RETRY"),
                 update_red_bot_prs=recovery("T20_MAIN_UPDATE"),
                 recover_pending_worker=recovery("R1_WORKER_PENDING"),
                 retry_native_infra=recovery("T20_NATIVE_INFRA"),
                 recover_native_feedback=recovery("T22_FEEDBACK"),
                 recover_s2_verdicts=recovery("S2_VERDICT"),
                 recover_route_defects=recovery("T23_ROUTE"),
                 replay_native_integration=lambda *a, **k: [],
                 recover_unstarted_integration=lambda *a, **k: [],
                 publish_missing_registered_pack=lambda request, task, head: None,
                 publish_legacy_submission_contract=lambda request, task, head: None,
                 first_parent_merges=merges, process_one_plan=one_plan,
                 closed_requests=lambda requests: {})
    fakes.update(overrides)
    with patch.multiple(chain_lots, **fakes), \
            patch("pilot.orchestrator.native_format_recovery.Recovery") as recovery_class, \
            redirect_stdout(io.StringIO()):
        recovery_class.return_value.enabled.return_value = False
        recovery_class.return_value.exhausted_tasks = set()
        with budget.session() as active:
            active.remaining = remaining
            rows = chain_lots.process(sweep=True, base_sha=HEAD)
    return rows, lifecycle_reads, recovered, chain


def test_closed_request_lifecycle_is_read_once_per_sweep():
    rows, reads, recovered, chain = sweep()
    assert reads.count("req-901") == 1
    # OPEN is never memoized: effects keep their fresh lifecycle read.
    assert reads.count("req-902") > 1
    assert "T22_FEEDBACK" in recovered
    # Same outcome as process_one_plan for a closed request, without its history.
    assert {"request": "req-901", "status": "REQUEST_CLOSED"} in rows
    assert chain == ["history:req-902", "req-902"]
    assert {"request": "req-902", "status": "CHAIN_OK"} in rows


def test_sweep_scopes_t22_and_keeps_the_full_listing_for_s2(issue_map):
    gh = FakeGitHub([worker_run(11, "closedtask", SHA_CLOSED), worker_run(12, "livetask", SHA_LIVE)])
    seen = {}

    def t22(run, api, repo, root):
        seen["t22"] = [row["id"] for row in api(RUNS)["workflow_runs"]]
        return []

    def s2(run, api, repo, root, *, history):
        seen["s2"] = [row["id"] for row in history["workflow_runs"]]
        return []

    rows, _reads, _recovered, _chain = sweep(
        recover_native_feedback=t22, recover_s2_verdicts=s2, api=gh.api, run=gh.run)
    assert seen == {"t22": [12], "s2": [11, 12]}
    assert {"status": "FEEDBACK_RUNS_SKIPPED", "FEEDBACK_REQUEST_INACTIVE": 1} in rows
    assert gh.reads.count(RUNS) == 1        # one listing read for T22 and S2


def test_low_quota_defers_recoveries_but_the_live_request_progresses():
    rows, _reads, recovered, chain = sweep(remaining=10)
    assert recovered == []
    deferred = {row["phase"] for row in rows if row.get("status") == "SWEEP_PHASE_DEFERRED"}
    assert deferred == {"T20_BOT_CI_RETRY", "T20_MAIN_UPDATE", "R1_WORKER_PENDING",
                        "T20_NATIVE_INFRA", "T22_FEEDBACK", "S2_VERDICT",
                        "FORMAT_FEEDBACK", "T23_ROUTE"}
    assert chain == ["history:req-902", "req-902"]
    assert {"request": "req-902", "status": "CHAIN_OK"} in rows


def test_enough_quota_runs_every_recovery():
    _rows, _reads, recovered, _chain = sweep(remaining=4000)
    assert {"T20_BOT_CI_RETRY", "T20_MAIN_UPDATE", "R1_WORKER_PENDING", "T20_NATIVE_INFRA",
            "T22_FEEDBACK", "T23_ROUTE"} <= set(recovered)


# --- governed retirement of plans without an issue ----------------------------

def allowlist(tmp_path, allowed, retired=None):
    path = tmp_path / "allowlist.json"
    data = {"allowed_non_issue_requests": allowed}
    if retired is not None:
        data["retired_non_issue_requests"] = retired
    path.write_text(json.dumps(data), "utf-8")
    return path


def no_api(path):
    raise AssertionError("a plan without an issue needs no GitHub read: " + path)


def test_retired_plan_without_issue_resolves_closed_without_reads(tmp_path):
    path = allowlist(tmp_path, ["live-plan"], ["old-plan"])
    assert life.request_state("live-plan", no_api, allowlist=path) == life.OPEN
    assert life.request_state("old-plan", no_api, allowlist=path) == life.CLOSED_CANCELLED
    assert life.inactive_reason(life.CLOSED_CANCELLED) == "REQUEST_CLOSED"
    with pytest.raises(life.RequestStateError):
        life.request_state("unknown-plan", no_api, allowlist=path)
    # The list stays optional: an allowlist without it reads as before.
    assert life.request_state("live-plan", no_api,
                              allowlist=allowlist(tmp_path, ["live-plan"])) == life.OPEN


@pytest.mark.parametrize("retired", [["live-plan"], ["req-12"], ["dup", "dup"], "old-plan"])
def test_invalid_retirement_fails_closed(tmp_path, retired):
    path = allowlist(tmp_path, ["live-plan"], retired)
    with pytest.raises(life.RequestStateError):
        life.request_state("live-plan", no_api, allowlist=path)


def test_repository_retires_p4_prioridad():
    assert life.request_state("p4-prioridad", no_api) == life.CLOSED_CANCELLED
    assert request_trigger._non_issue_request("p4-prioridad")


def test_drafts_of_a_retired_plan_qualify_and_others_do_not(tmp_path, monkeypatch):
    monkeypatch.setattr(life, "ALLOWLIST", allowlist(tmp_path, ["live-plan"], ["old-plan"]))

    def of(ref):
        return drafts.request_of(number=7, ref=ref, login="github-actions[bot]",
                                 draft=True, same_repository=True)
    sha12 = "0123456789ab"
    assert of(f"lf/evidence/old-plan-{sha12}") == "old-plan"
    assert of(f"lf/chain-complete/old-plan-{sha12}") == "old-plan"
    assert of(f"lf/evidence/live-plan-{sha12}") is None
    assert of(f"lf/evidence/unknown-plan-{sha12}") is None
    assert of(f"lf/evidence/req-12-{sha12}") == "req-12"
    assert of(f"lf/native-registration/old-plan-{sha12}") is None


# --- CHG-1013 (P1): closed requests from one listing ----------------------------


def test_chg1013_a_listed_closed_request_is_never_resolved_one_by_one():
    rows, reads, _recovered, chain = sweep(
        closed_requests=lambda requests: {"req-901": life.CLOSED_CANCELLED}
        if "req-901" in requests else {})
    assert "req-901" not in reads
    assert {"request": "req-901", "status": "REQUEST_CLOSED"} in rows
    assert chain == ["history:req-902", "req-902"]
    assert reads.count("req-902") > 1          # OPEN stays live, as before


def test_chg1013_closed_requests_reads_only_closed_labeled_issues():
    rows = [{"number": 901, "state": "closed", "labels": [{"name": "lf-request"}]},
            {"number": 903, "state": "closed", "labels": [{"name": "other"}]},
            {"number": 904, "state": "closed", "labels": [{"name": "lf-request"}],
             "pull_request": {}},
            {"number": 905, "state": "open", "labels": [{"name": "lf-request"}]}]
    seen = []

    def listing(path):
        seen.append(path)
        return rows
    with patch.object(chain_lots, "api_list", side_effect=listing):
        found = chain_lots.closed_requests(["req-901", "req-902", "req-903", "req-904",
                                            "req-905", "p4-prioridad"])
        assert chain_lots.closed_requests(["p4-prioridad"]) == {}
    assert found == {"req-901": life.CLOSED_CANCELLED}
    assert seen == ["issues?state=closed&labels=lf-request"]   # no request, no listing
    with patch.object(chain_lots, "api_list", side_effect=ValueError("GITHUB_TRANSITORIO:API")):
        assert chain_lots.closed_requests(["req-901"]) == {}    # failure: as before


# --- CHG-1013 (P3): the closed-PR listing only when the registry may change -------

def _git(root, *args):
    import subprocess
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@e", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def _train_merge(root, number, subjects):
    """A Train merge of a branch made of commits with these subjects."""
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "-b", f"b{number}")
    for i, subject in enumerate(subjects):
        (root / f"f{number}_{i}.txt").write_text(subject)
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", subject)
    _git(root, "checkout", "-q", base)
    _git(root, "merge", "-q", "--no-ff", f"b{number}", "-m", f"Merge PR #{number} via sandbox-train")
    return _git(root, "rev-parse", "HEAD")


def test_chg1013_registry_listing_skipped_only_with_a_git_proof(tmp_path):
    from pilot.orchestrator import implemented_registry as ir
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "pilot/orchestrator").mkdir(parents=True)
    (root / "pilot/orchestrator/implemented_registry.py").write_text("v1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    source = _git(root, "rev-parse", "HEAD")
    (root / "pilot/registry").mkdir(parents=True)
    (root / ir.REGISTRY_FILE).write_text(json.dumps({"source_main_sha": source, "entries": []}))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "registry")
    head = _train_merge(root, 10, ["docs: unrelated change"])
    assert ir.unchanged_since_source(root, head) is True
    integrated = _train_merge(root, 11, ["[CP3.5][CHG-0986] Verified native req9backend1 run 4",
                                         "[CP3.5][CHG-0986] record PR evidence"])
    assert ir.unchanged_since_source(root, integrated) is False      # a new integration
    _git(root, "reset", "-q", "--hard", head)
    (root / "pilot/orchestrator/implemented_registry.py").write_text("v2\n")
    _git(root, "commit", "-qam", "registry code")
    assert ir.unchanged_since_source(root, _git(root, "rev-parse", "HEAD")) is False
    assert ir.unchanged_since_source(root, "f" * 40) is False         # unknown head
    _git(root, "reset", "-q", "--hard", head)
    (root / ir.REGISTRY_FILE).write_text(json.dumps({"source_main_sha": "e" * 40, "entries": []}))
    _git(root, "commit", "-qam", "foreign source")
    assert ir.unchanged_since_source(root, _git(root, "rev-parse", "HEAD")) is False


def test_chg1013_registry_code_is_the_import_closure_of_the_registry():
    import re as _re
    from pilot.orchestrator import implemented_registry as ir
    root = Path(__file__).resolve().parents[2]
    seen, todo = set(), ["pilot/orchestrator/implemented_registry.py"]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        source = (root / name).read_text("utf-8")
        for m in _re.finditer(r"^\s*(?:from (pilot(?:\.\w+)+) import ([\w, ]+)|import (pilot(?:\.\w+)+))",
                              source, _re.M):
            module = m.group(1) or m.group(3)
            for cand in [module] + [module + "." + n.strip() for n in (m.group(2) or "").split(",") if n.strip()]:
                if (root / (cand.replace(".", "/") + ".py")).is_file():
                    todo.append(cand.replace(".", "/") + ".py")
        for m in _re.finditer(r"^\s*(?:from|import) (\w+) ", source, _re.M):
            flat = str(Path(name).parent / (m.group(1) + ".py"))
            if (root / flat).is_file():
                todo.append(flat)
    covered = lambda f: any(f == c or (c.endswith("/") and f.startswith(c)) for c in ir.REGISTRY_CODE)  # noqa: E731
    assert sorted(f for f in seen if not covered(f)) == []


def test_chg1013_sync_registry_skips_the_listing_with_the_proof():
    with patch("implemented_registry.unchanged_since_source", return_value=True), \
            patch.object(chain_lots, "api_list", side_effect=AssertionError("listing")):
        assert chain_lots.sync_implemented_registry(HEAD) == {"status": "REGISTRY_CURRENT"}



# --- CHG-1014 (P2, shadow): the filter asks live and only counts ---------------

def test_chg1014_p2_shadow_changes_nothing_and_counts_the_repeats():
    notes = []

    def r1(*args, allowed_task=None, filter_task=None, **kwargs):
        for _ in range(3):                  # one ask per proposal ref, repeated
            filter_task("livetask")
            filter_task("closedtask")
        allowed_task("livetask")            # the live check before a write
        return []
    with patch.object(budget, "note", side_effect=notes.append):
        rows, reads, recovered, chain = sweep(recover_pending_worker=r1)
    base_rows, base_reads, _r, base_chain = sweep(recover_pending_worker=lambda *a, **k: [])
    # Shadow: every filter call still reads live (OPEN is never memoized).
    assert reads.count("req-902") - base_reads.count("req-902") == 4
    assert chain == base_chain and {"request": "req-902", "status": "CHAIN_OK"} in rows
    (line,) = [n for n in notes if n.startswith("P2_SHADOW:R1_WORKER_PENDING:")]
    assert line.startswith("P2_SHADOW:R1_WORKER_PENDING:checks=6:repeats=4:diffs=0:calls_saved=")
