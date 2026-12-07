"""CHG-0809 (H1): governed update from main of a red bot PR, offline."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from pilot.orchestrator import bot_main_update as upd
from pilot.orchestrator import bot_ci_retry as retry
from pilot.sandbox_train_merge import BranchConflict

ROOT = Path(__file__).resolve().parents[2]
REPO = "paulozterra/lf-programming-sandbox"
MAIN = "d" * 40
HEAD = "a" * 40
NEW = "e" * 40
BRANCH = "lf/native-registration/envelope-req901contract-aabbccddeeff"
EMAIL = upd.BOT_EMAIL


class World:
    """One open bot PR whose CI failed, T20 spent, main two commits ahead."""

    def __init__(self, *, branch=BRANCH, login="app/github-actions", t20=True,
                 retry_done=True, behind=2, commit_email=EMAIL, files=(), ledger=()):
        self.branch, self.login = branch, login
        self.comments = []
        if t20:
            self.comments.append({"user": {"login": "github-actions[bot]"},
                                  "body": f"<!-- LF_T20_CI_RETRY:901:{HEAD}:100 -->"})
        for old, main in ledger:
            self.comments.append({"user": {"login": "github-actions[bot]"},
                                  "body": f"<!-- LF_T20_MAIN_UPDATE:901:{old}:{main}:99 -->"})
        self.runs = [{"id": 100, "status": "completed", "conclusion": "failure"}]
        if retry_done:
            self.runs.append({"id": 200, "status": "completed", "conclusion": "failure"})
        self.behind, self.commit_email, self.files = behind, commit_email, list(files)
        self.head = HEAD
        self.calls, self.updates = [], []
        self.trains = []          # sandbox-train.yml runs (Train retry pass)

    def listed(self):
        return [{"number": 901, "headRefName": self.branch, "headRefOid": HEAD,
                 "author": {"login": self.login}}]

    def run(self, *args):
        self.calls.append(args)
        if args[:3] == ("gh", "pr", "comment"):
            self.comments.append({"user": {"login": "github-actions[bot]"}, "body": args[-1]})
        return ""

    def api(self, path):
        if path == "pulls/901":
            return {"number": 901, "state": "open", "user": {"login": "github-actions[bot]"},
                    "head": {"sha": self.head, "ref": self.branch, "repo": {"full_name": REPO}},
                    "base": {"ref": "main", "repo": {"full_name": REPO}}}
        if path == f"actions/workflows/ci.yml/runs?head_sha={HEAD}&per_page=100":
            rows = [dict(r, head_sha=HEAD, head_branch=self.branch, event="workflow_dispatch",
                         path=".github/workflows/ci.yml", run_started_at="2026-12-05T00:00:00Z")
                    for r in self.runs]
            return {"workflow_runs": rows, "total_count": len(rows)}
        if path.startswith("actions/runs/") and path.endswith("/jobs?per_page=100"):
            # A green run of the current ci.yml: the C9 baseline step ran and passed.
            job = {"name": "estándares (catálogo y checks)", "head_sha": HEAD,
                   "status": "completed", "conclusion": "success",
                   "steps": [{"name": "Circuito C9: baseline D11 (PR y CI despachado de "
                                      "una rama de PR)", "conclusion": "success"}]}
            return {"jobs": [job], "total_count": 1}
        if path == "actions/workflows/sandbox-train.yml/runs?per_page=100":
            return {"workflow_runs": self.trains}
        if path == f"compare/{MAIN}...{HEAD}":
            return {"behind_by": self.behind, "commits": [
                {"commit": {"author": {"email": self.commit_email},
                            "committer": {"email": EMAIL}}}]}
        raise AssertionError(path)

    def api_list(self, path):
        if path == "pulls/901/files":
            return [{"filename": f} for f in self.files]
        raise AssertionError(path)

    def updater(self, branch, head, main, repo):
        self.updates.append((branch, head, main, repo))
        return NEW

    def sweep(self, **kw):
        with patch.object(upd, "_listed", return_value=self.listed()), \
             patch.object(upd, "_comment_rows", side_effect=lambda *_a: self.comments):
            return upd.update_red_bot_prs(MAIN, self.run, self.api, REPO, self.api_list,
                                          updater=kw.pop("updater", self.updater), **kw)

    def writes(self):
        return [c[:3] for c in self.calls]


def test_spent_t20_and_moved_main_update_the_branch_and_reverify_the_new_head():
    w = World(files=["pilot/worker_v08/native_tasks/req901contract.json"])
    out = w.sweep()
    assert out == [{"pr": 901, "head_sha": HEAD, "new_head": NEW, "main": MAIN,
                    "status": "MAIN_UPDATE_DISPATCHED", "rehearsal": True}]
    assert w.updates == [(BRANCH, HEAD, MAIN, REPO)]
    # Ledger first (durable even if the push is uncertain), then CI, then T40.
    assert w.writes() == [("gh", "pr", "comment"), ("gh", "workflow", "run"),
                          ("gh", "workflow", "run")]
    assert f"<!-- LF_T20_MAIN_UPDATE:901:{HEAD}:{MAIN}:200 -->" in w.comments[-1]["body"]
    assert w.calls[1] == ("gh", "workflow", "run", "ci.yml", "--repo", REPO, "--ref", BRANCH,
                          "-f", "pr_number=901", "-f", f"pr_sha={NEW}")
    assert w.calls[2][3] == "exam-rehearsal.yml"


def test_no_rehearsal_dispatch_when_the_pr_touches_no_exam_or_lot():
    w = World(files=["standards/changes/CHG-0900.json"])
    assert w.sweep()[0]["rehearsal"] is False
    assert [c[3] for c in w.calls if c[:3] == ("gh", "workflow", "run")] == ["ci.yml"]


@pytest.mark.parametrize("world", [
    dict(t20=False),                 # T20 has not retried this HEAD yet
    dict(retry_done=False),          # T20's retry has not failed yet
    dict(behind=0),                  # main brings nothing new
    dict(ledger=[(HEAD, MAIN)]),     # this main was already tried for this PR
    dict(login="a-human"),           # not a bot PR
    dict(branch="lf/generated-t7/" + "a" * 12),   # base-pinned: regenerated instead
    dict(branch="lf/exam/req901backend1"),        # exam: off until the rehearsal proves it
    dict(branch="feat/anything"),                 # not a bot family
])
def test_no_action_outside_the_trust_rules(world):
    w = World(**world)
    assert w.sweep() == []
    assert w.calls == [] and w.updates == []


def test_the_three_bot_spellings_are_accepted():
    for login in ("app/github-actions", "github-actions[bot]", "github-actions"):
        assert World(login=login).sweep()[0]["status"] == "MAIN_UPDATE_DISPATCHED"


def test_a_human_commit_on_the_branch_is_never_merged_over():
    w = World(commit_email="someone@example.com")
    assert w.sweep() == [{"pr": 901, "head_sha": HEAD,
                          "status": "MAIN_UPDATE_SKIPPED_NON_BOT_COMMITS"}]
    assert w.calls == [] and w.updates == []


def test_at_most_three_updates_per_pr_then_exhausted():
    w = World(ledger=[("1" * 40, "2" * 40), ("3" * 40, "4" * 40), ("5" * 40, "6" * 40)])
    assert w.sweep() == [{"pr": 901, "head_sha": HEAD, "status": "MAIN_UPDATE_EXHAUSTED"}]
    assert w.calls == []


def test_exam_family_follows_the_owner_switch(monkeypatch):
    monkeypatch.setattr(upd, "EXAM_UPDATE_ENABLED", True)
    assert World(branch="lf/exam/req901backend1").sweep()[0]["status"] == "MAIN_UPDATE_DISPATCHED"


@pytest.mark.parametrize("reason,status", [
    ("MAIN_MOVED_RETRY", "MAIN_UPDATE_REF_MOVED"),
    ("HEAD_MOVED_RETRY", "MAIN_UPDATE_REF_MOVED"),
    ("BRANCH_CONFLICT MERGE_FAILED x", "MAIN_UPDATE_CONFLICT"),
])
def test_updater_refusals_dispatch_nothing_but_the_attempt_is_counted(reason, status):
    w = World()

    def refuse(*_a):
        raise BranchConflict(reason)
    out = w.sweep(updater=refuse)
    assert out[0]["status"] == status
    assert w.writes() == [("gh", "pr", "comment")]      # ledger only
    assert len(upd.ledger(w.comments, 901)) == 1


def test_head_moved_before_the_ledger_writes_nothing():
    w = World()
    original, seen = w.api, []

    def api(path):
        if path == "pulls/901":
            seen.append(path)
            if len(seen) == 2:          # the recheck right before the ledger
                w.head = "f" * 40
        return original(path)
    w.api = api
    out = w.sweep()
    assert out == [{"pr": 901, "status": "MAIN_UPDATE_HEAD_MOVED"}]
    assert w.calls == []


def test_inactive_request_is_never_touched():
    w = World()
    assert w.sweep(allow_pr=lambda number, branch: False) == []
    assert w.calls == [] and w.updates == []


def test_loop_is_bounded_by_new_main_shas_and_the_cap():
    """Same red PR over many sweeps: one update per main SHA, three in total."""
    w = World()
    mains = []
    for i in range(6):
        main = f"{i + 1:x}" * 40
        mains.append(main)
        with patch.object(upd, "_listed", return_value=w.listed()), \
             patch.object(upd, "_comment_rows", side_effect=lambda *_a: w.comments):
            api = lambda path, main=main: (w.api(path.replace(main, MAIN)))
            for _ in range(2):          # two sweeps per main SHA
                upd.update_red_bot_prs(main, w.run, api, REPO, w.api_list, updater=w.updater)
    assert [m for _, _, m, _ in w.updates] == mains[:3]
    assert len(upd.ledger(w.comments, 901)) == 3


def test_cp36_runs_the_update_right_after_t20_with_the_same_liveness_guard():
    text = (ROOT / "pilot/orchestrator/chain_lots.py").read_text(encoding="utf-8")
    t20 = text.index('("T20_BOT_CI_RETRY",')
    update = text.index('("T20_MAIN_UPDATE",')
    nxt = text.index('("R1_WORKER_PENDING",')
    assert t20 < update < nxt
    assert "allow_pr=bot_pr_live" in text[t20:update]
    assert "allow_pr=bot_pr_live" in text[update:nxt]


def test_no_route_module_compares_a_listing_author_with_one_bot_spelling():
    """B0, globally: `gh pr list --json author` says app/github-actions."""
    import re
    strict = re.compile(r'get\("author"\)[^\n]*get\("login"\)[^\n]*(?:!=|==)\s*BOT\b')
    offenders = []
    for path in (ROOT / "pilot").rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        if (path.name.startswith("test_") or "__pycache__" in rel
                or rel.startswith(("pilot/lf_producers_pinned/", "pilot/lf_profiles_pinned/"))):
            continue
        if strict.search(path.read_text(encoding="utf-8", errors="replace")):
            offenders.append(rel)
    assert offenders == []


def test_t20_listing_with_the_gh_cli_bot_spelling_now_dispatches():
    """B0: T20's own listing filter (the real gh shape)."""
    calls, ledger = [], []

    def run(*args):
        calls.append(args)
        if args[:3] == ("gh", "pr", "comment"):
            ledger.append({"user": {"login": "github-actions[bot]"}, "body": args[-1]})
        return ""

    def api(path):
        if path == "pulls/901":
            return {"number": 901, "state": "open", "user": {"login": "github-actions[bot]"},
                    "head": {"sha": HEAD, "ref": BRANCH, "repo": {"full_name": REPO}},
                    "base": {"ref": "main", "repo": {"full_name": REPO}}}
        if path.startswith("actions/workflows/ci.yml/runs?head_sha="):
            rows = [{"id": 100, "status": "completed", "conclusion": "failure",
                     "head_sha": HEAD, "head_branch": BRANCH, "event": "pull_request",
                     "path": ".github/workflows/ci.yml",
                     "run_started_at": "2026-12-05T00:00:00Z"}]
            return {"workflow_runs": rows, "total_count": 1}
        raise AssertionError(path)
    listed = [{"number": 901, "headRefName": BRANCH, "headRefOid": HEAD,
               "author": {"login": "app/github-actions", "is_bot": True}}]
    with patch.object(retry, "_listed", return_value=listed), \
         patch.object(retry, "_comment_rows", side_effect=lambda *_: ledger):
        out = retry.retry_failed_bot_prs(MAIN, run, api, REPO, [], lambda _: True)
    assert out[0]["status"] == "CI_RETRY_DISPATCHED"
    assert [c[:3] for c in calls] == [("gh", "pr", "comment"), ("gh", "workflow", "run")]


# CHG-0838: a green bot PR whose CI never ran the C9 baseline step ------------------
OLD_STEP = "Circuito C9: baseline D11 (solo PR)"     # ci.yml before CHG-0838


class GreenWorld(World):
    """CI passed on HEAD, T20 never acted (green), standards job as given."""

    def __init__(self, *, step=("skipped", OLD_STEP), job_head=HEAD, job="success",
                 jobs_total=None, standards=True, **kw):
        kw.setdefault("t20", False)
        super().__init__(**kw)
        self.runs = [{"id": 300, "status": "completed", "conclusion": "success"}]
        steps = [{"name": "Run python3 standards/tools/changes.py check", "conclusion": "success"}]
        if step is not None:
            steps.append({"name": step[1], "status": "completed", "conclusion": step[0]})
        rows = [{"name": "pilot (pruebas)", "head_sha": HEAD, "status": "completed",
                 "conclusion": "success", "steps": []}]
        if standards:
            rows.append({"name": "estándares (catálogo y checks)", "head_sha": job_head,
                         "status": "completed", "conclusion": job, "steps": steps})
        self.jobs = {"jobs": rows, "total_count": len(rows) if jobs_total is None else jobs_total}

    def api(self, path):
        if path == "actions/runs/300/jobs?per_page=100":
            return self.jobs
        return super().api(path)


@pytest.mark.parametrize("step", [("skipped", OLD_STEP), None])
def test_green_ci_without_the_c9_step_is_updated_from_main_once(step):
    w = GreenWorld(step=step)
    out = w.sweep()
    assert out == [{"pr": 901, "head_sha": HEAD, "new_head": NEW, "main": MAIN,
                    "status": "MAIN_UPDATE_DISPATCHED", "rehearsal": False,
                    "reason": "C9_BASELINE_NOT_RUN"}]
    assert w.updates == [(BRANCH, HEAD, MAIN, REPO)]
    assert w.writes() == [("gh", "pr", "comment"), ("gh", "workflow", "run")]
    body = w.comments[-1]["body"]
    assert f"<!-- LF_T20_MAIN_UPDATE:901:{HEAD}:{MAIN}:300 -->" in body
    assert "C9_BASELINE_NOT_RUN" in body and "reintento T20" not in body
    # Same main on the next sweep: the ledger stops a second update.
    assert w.sweep() == [] and len(w.updates) == 1


@pytest.mark.parametrize("world", [
    dict(step=("success", "Circuito C9: baseline D11 (PR y CI despachado de una rama de PR)")),
    dict(step=("failure", OLD_STEP), job="failure"),  # red job: the T20/H1 red path owns it
    dict(job_head="f" * 40),          # job of another HEAD
    dict(jobs_total=7),               # incomplete jobs page
    dict(standards=False),            # no standards job at all
    dict(behind=0),                   # main brings nothing new
    dict(ledger=[(HEAD, MAIN)]),      # this main was already tried
    dict(login="a-human"),            # not a bot PR
    dict(branch="lf/generated-t7/" + "a" * 12),   # regenerated instead
])
def test_green_ci_is_left_alone_outside_the_c9_case(world):
    w = GreenWorld(**world)
    assert w.sweep() == []
    assert w.calls == [] and w.updates == []


@pytest.mark.parametrize("branch", [
    "lf/native-integration/req901backend1-run-123",
    "lf/request/req-901",
    "lf/implemented-registry/" + "a" * 12,
    "lf/exam-retire/req901backend1-" + "a" * 12,
])
def test_every_non_regenerated_family_is_covered(branch):
    assert GreenWorld(branch=branch).sweep()[0]["reason"] == "C9_BASELINE_NOT_RUN"


def test_green_c9_update_respects_the_cap():
    w = GreenWorld(ledger=[("1" * 40, "2" * 40), ("3" * 40, "4" * 40), ("5" * 40, "6" * 40)])
    assert w.sweep() == [{"pr": 901, "head_sha": HEAD, "status": "MAIN_UPDATE_EXHAUSTED"}]
    assert w.calls == []
