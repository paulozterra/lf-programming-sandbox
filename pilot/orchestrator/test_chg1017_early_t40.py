"""CHG-1017: the T40 of a registration draft starts when CP3.6 creates it.

Never two complete T40s for one head: the pull_request run waiting in
action_required is deleted before the dispatch, so the Train (untouched) has
nothing to approve. Every doubt keeps the flow of before. Hermetic: real git in
a temporary repository, GitHub is a recording fake, no exam is read.
"""
from __future__ import annotations

import inspect
import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("", "pilot", "pilot/orchestrator"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

from pilot.orchestrator import chain_lots  # noqa: E402
from pilot.orchestrator import intervention_report as report  # noqa: E402
import rehearsal_retire_trigger as retire_trigger  # noqa: E402
import sandbox_train  # noqa: E402

TASK = "req9frontend2"
BRANCH = f"lf/native-registration/{TASK}-8558e7d114da"
HEAD = "d" * 40
REPO = chain_lots.REPO


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@invalid.local")
    _git(repo, "config", "user.name", "t")
    (repo / "README").write_text("base\n")
    _git(repo, "add", "README")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
        _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", "registration")
    return repo, _git(repo, "rev-parse", "HEAD")


REGISTRATION = f"pilot/worker_v08/native_tasks/{TASK}.json"


def test_only_a_registration_draft_with_only_its_registration_starts_early(tmp_path):
    repo, head = _repo(tmp_path, {REGISTRATION: "{}\n",
                                  f".lf/worker-context/{TASK}/receipt.json": "{}\n"})
    assert chain_lots.early_t40_task(repo, BRANCH, head) == TASK
    assert chain_lots.early_t40_task(
        repo, f"lf/native-registration/reanchor-{TASK}-8558e7d114da", head) == TASK
    # Not a registration branch, or another task's branch: the flow of before.
    assert chain_lots.early_t40_task(repo, f"exam/{TASK}", head) is None
    assert chain_lots.early_t40_task(repo, "lf/native-registration/req9data1-8558e7d114da",
                                     head) is None


def test_a_draft_that_also_changes_an_exam_keeps_the_pull_request_t40(tmp_path):
    repo, head = _repo(tmp_path, {REGISTRATION: "{}\n",
                                  f"pilot/holdouts/{TASK}.oracle.json.age": "x\n"})
    assert chain_lots.early_t40_task(repo, BRANCH, head) is None


def test_a_draft_without_the_registration_keeps_the_pull_request_t40(tmp_path):
    repo, head = _repo(tmp_path, {"pilot/registry/implemented.json": "{}\n"})
    assert chain_lots.early_t40_task(repo, BRANCH, head) is None


def test_paths_and_branches_are_the_trains_and_the_retire_triggers():
    assert chain_lots.EARLY_T40_PATHS.pattern == sandbox_train.REHEARSAL_PATHS.pattern
    assert chain_lots.EARLY_T40_BRANCH.pattern + r"\Z" == retire_trigger.BRANCH.pattern


def _pr_run(**over):
    row = {"id": 4242, "head_sha": HEAD, "event": "pull_request", "status": "completed",
           "conclusion": "action_required", "path": ".github/workflows/exam-rehearsal.yml",
           "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO}}
    row.update(over)
    return row


class GitHub:
    """Answers the run listing per poll and records every command."""

    def __init__(self, listings, *, fail=()):
        self.listings = list(listings)
        self.fail = set(fail)
        self.commands = []
        self.reads = 0

    def raw(self, path):
        assert path == (f"actions/workflows/exam-rehearsal.yml/runs?head_sha={HEAD}"
                        "&event=pull_request&per_page=20")
        self.reads += 1
        rows = self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]
        return json.dumps({"workflow_runs": rows})

    def run(self, *args, cwd=None, check=True):
        self.commands.append(args)
        kind = "delete" if "DELETE" in args else "dispatch" if "workflow" in args else "other"
        if kind in self.fail:
            raise subprocess.SubprocessError(kind)
        return ""


def _early(monkeypatch, github, *, open_request=True, task=TASK):
    monkeypatch.setattr(chain_lots, "early_t40_task", lambda root, branch, head: task)
    monkeypatch.setattr(chain_lots, "github_api_raw", github.raw)
    monkeypatch.setattr(chain_lots, "run", github.run)

    def require_open(request, api, root=None):
        if not open_request:
            raise chain_lots.RequestStateError("REQUEST_CLOSED")
    monkeypatch.setattr(chain_lots, "require_open", require_open)
    sleeps = []
    out = io.StringIO()
    with redirect_stdout(out):
        result = chain_lots.early_registration_rehearsal(Path("."), "req-9", BRANCH, HEAD,
                                                         sleep=sleeps.append)
    return result, sleeps, out.getvalue()


def test_the_gated_run_is_deleted_first_then_the_same_task_is_dispatched(monkeypatch):
    github = GitHub([[], [_pr_run()]])
    result, sleeps, out = _early(monkeypatch, github)
    assert result == {"status": "EARLY_T40_DISPATCHED", "task": TASK, "deleted_run": 4242}
    assert github.commands == [
        ("gh", "api", "-X", "DELETE", f"repos/{REPO}/actions/runs/4242"),
        ("gh", "workflow", "run", "exam-rehearsal.yml", "--repo", REPO, "--ref", BRANCH,
         "-f", f"task={TASK}")]
    assert sleeps == [chain_lots.EARLY_T40_POLL_SECONDS]
    assert "API_CALLS:T40_EARLY:4" in out


@pytest.mark.parametrize("listing,reason", [
    ([_pr_run(status="in_progress", conclusion=None)], "PR_RUN_NOT_GATED"),
    ([_pr_run(conclusion="success")], "PR_RUN_NOT_GATED"),
    ([_pr_run(), _pr_run(id=4243)], "PR_RUN_AMBIGUOUS"),
    ([], "PR_RUN_NOT_FOUND"),
    # Another head, a fork or another workflow is never this head's run.
    ([_pr_run(head_sha="e" * 40)], "PR_RUN_NOT_FOUND"),
    ([_pr_run(head_repository={"full_name": "someone/fork"})], "PR_RUN_NOT_FOUND"),
    ([_pr_run(path=".github/workflows/ci.yml")], "PR_RUN_NOT_FOUND"),
])
def test_any_doubt_writes_nothing_and_leaves_the_run_to_the_train(monkeypatch, listing, reason):
    github = GitHub([listing])
    result, sleeps, out = _early(monkeypatch, github)
    assert result["status"] == "EARLY_T40_SKIPPED" and result["reason"] == reason
    assert github.commands == []
    assert f"API_CALLS:T40_EARLY:{github.reads}" in out
    assert github.reads <= chain_lots.EARLY_T40_POLLS
    assert len(sleeps) <= chain_lots.EARLY_T40_POLLS - 1


def test_the_cis_pull_request_copy_is_never_deleted(monkeypatch):
    """Owner, 17/12: the CI dispatched by CP3.6 skips C9's classification step
    (pull_request only), so the CI's pull_request copy stays for the Train to
    approve. CP3.6 only reads and deletes exam-rehearsal.yml runs."""
    github = GitHub([[_pr_run(), _pr_run(id=5151, path=".github/workflows/ci.yml")]])
    result, _, _ = _early(monkeypatch, github)
    assert result["deleted_run"] == 4242
    deletes = [c for c in github.commands if "DELETE" in c]
    assert deletes == [("gh", "api", "-X", "DELETE", f"repos/{REPO}/actions/runs/4242")]
    source = Path(chain_lots.__file__).read_text("utf-8")
    body = source[source.index("def early_registration_rehearsal"):]
    body = body[:body.index("\ndef ", 1)]
    assert "ci.yml" not in body


def test_a_failed_deletion_never_dispatches(monkeypatch):
    github = GitHub([[_pr_run()]], fail={"delete"})
    result, _sleeps, _out = _early(monkeypatch, github)
    assert result["reason"] == "PR_RUN_NOT_DELETED"
    assert [c for c in github.commands if "workflow" in c] == []


def test_a_closed_request_writes_nothing(monkeypatch):
    github = GitHub([[_pr_run()]])
    result, _sleeps, _out = _early(monkeypatch, github, open_request=False)
    assert result["reason"] == "PR_RUN_NOT_DELETED" and github.commands == []


def test_a_failed_dispatch_after_the_deletion_is_reported(monkeypatch):
    github = GitHub([[_pr_run()]], fail={"dispatch"})
    result, _sleeps, out = _early(monkeypatch, github)
    assert result == {"status": "EARLY_T40_DISPATCH_FAILED", "task": TASK, "deleted_run": 4242}
    assert "API_CALLS:T40_EARLY:3" in out


def test_any_other_draft_is_untouched(monkeypatch):
    github = GitHub([[_pr_run()]])
    result, _sleeps, out = _early(monkeypatch, github, task=None)
    assert result is None and github.commands == [] and github.reads == 0 and out == ""


def test_draft_starts_it_after_the_ci_dispatch():
    source = inspect.getsource(chain_lots.draft)
    ci = source.index('"workflow", "run", "ci.yml"')
    assert ci < source.index("early_registration_rehearsal(root, request, branch, head_sha)")


# --- the Train, unchanged, after the deletion ---------------------------------

def test_the_train_has_nothing_to_approve_and_sees_the_dispatched_t40(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    dispatched = {"id": 5151, "head_sha": HEAD, "event": "workflow_dispatch",
                  "status": "in_progress", "conclusion": None}
    calls = []

    def api(method, path, *args, **kwargs):
        calls.append((method, path))
        if "status=action_required" in path:
            return {"workflow_runs": []}          # deleted by CP3.6
        if "exam-rehearsal.yml/runs?head_sha=" in path:
            return {"workflow_runs": [dispatched]}
        raise AssertionError(path)
    monkeypatch.setattr(sandbox_train, "api", api)
    sandbox_train.approve_pending_runs(HEAD)
    assert [m for m, _p in calls] == ["GET"]      # no approval POST
    # The dispatched run exists, so the Train dispatches no fallback T40.
    assert sandbox_train.rehearsal_runs_for_head(HEAD) == [dispatched]


# --- attribution (H_REPORT) ---------------------------------------------------

def test_reports_of_earlier_runs_are_unchanged_and_later_dispatches_bind():
    run = {"head_branch": BRANCH, "created_at": "2026-12-17T02:00:00Z"}
    assert report._early_t40_dispatch(run, {BRANCH})
    assert not report._early_t40_dispatch(dict(run, created_at="2026-12-11T19:51:53Z"), {BRANCH})
    assert not report._early_t40_dispatch(run, set())
    assert not report._early_t40_dispatch(dict(run, head_branch="main"), {"main"})
