"""T42: an owner's ready-to-merge label on a bot integration PR dispatches the
Train once. CHG-0824: the label does start the Train by pull_request unless the
PR has conflicts (#1119, 06/12/2026); a running or merged pull_request Train
for the same label is not doubled, a failed one keeps the dispatch."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_integrate as ai  # noqa: E402

LABEL_AT = "2026-11-17T22:03:29Z"


class Api:
    def __init__(self, actor="paulozterra", permission="admin", runs=(), pr_runs=()):
        self.actor, self.permission, self.runs, self.posted = actor, permission, list(runs), []
        self.pr_runs = list(pr_runs)

    def pages(self, path, field):
        assert path == "/issues/319/events"
        return [{"event": "labeled", "label": {"name": "ready-to-merge"},
                 "actor": {"login": self.actor}, "created_at": LABEL_AT}]

    def request(self, method, path, data=None, **_):
        if path.startswith("/collaborators/"):
            return {"permission": self.permission}
        if path.startswith("/actions/workflows/sandbox-train.yml/runs?event=pull_request"):
            return {"workflow_runs": self.pr_runs}
        if path.startswith("/actions/workflows/sandbox-train.yml/runs"):
            return {"workflow_runs": self.runs}
        if method == "POST":
            self.posted.append((path, data))
            return {}
        raise AssertionError(path)


def test_owner_label_is_dispatched():
    assert ai.owner_labeled_after_last_train(Api(), 319) is True


def test_bot_or_non_admin_label_is_not():
    assert ai.owner_labeled_after_last_train(Api(actor=ai.BOT), 319) is False
    assert ai.owner_labeled_after_last_train(Api(permission="write"), 319) is False


def test_only_once_per_label():
    done = [{"created_at": "2026-11-17T22:10:00Z", "display_title": "sandbox-train PR #319"}]
    assert ai.owner_labeled_after_last_train(Api(runs=done), 319) is False
    older = [{"created_at": "2026-11-17T21:00:00Z", "display_title": "sandbox-train PR #319"}]
    assert ai.owner_labeled_after_last_train(Api(runs=older), 319) is True
    other = [{"created_at": "2026-11-17T22:10:00Z", "display_title": "sandbox-train PR #3190"}]
    assert ai.owner_labeled_after_last_train(Api(runs=other), 319) is True


def test_train_run_name_carries_pr_number():
    wf = (Path(__file__).resolve().parents[1] / ".github/workflows/sandbox-train.yml").read_text()
    assert "format('sandbox-train PR #{0}', inputs.pr_number)" in wf


BRANCH = "lf/native-integration/req319contract-run-77"
REPO = "paulozterra/lf-programming-sandbox"


def labeled_train(created="2026-11-17T22:03:31Z", status="completed", conclusion="success",
                  branch=BRANCH, repo=REPO):
    return {"event": "pull_request", "created_at": created, "status": status,
            "conclusion": conclusion, "head_branch": branch,
            "head_repository": {"full_name": repo}, "pull_requests": []}


def test_chg0824_a_train_started_by_the_same_label_is_not_doubled():
    """The owner's label also runs sandbox-train by pull_request; while it runs
    or after it merged, Policy C must not dispatch a second Train."""
    for run in (labeled_train(status="in_progress", conclusion=None),
                labeled_train(status="queued", conclusion=None),
                labeled_train()):
        assert ai.owner_labeled_after_last_train(Api(pr_runs=[run]), 319, BRANCH) is False


def test_chg0824_a_failed_labeled_train_keeps_the_single_dispatch():
    """Rule 8: #1055 (pull_request Train failed, dispatched Train merged it)."""
    for conclusion in ("failure", "cancelled", "timed_out", "skipped", "startup_failure"):
        run = labeled_train(conclusion=conclusion)
        assert ai.owner_labeled_after_last_train(Api(pr_runs=[run]), 319, BRANCH) is True


def test_chg0824_only_this_prs_branch_after_this_label_counts():
    for run in (labeled_train(branch=BRANCH + "0"), labeled_train(repo="someone/fork"),
                labeled_train(created="2026-11-17T22:00:00Z")):
        assert ai.owner_labeled_after_last_train(Api(pr_runs=[run]), 319, BRANCH) is True
    assert ai.owner_labeled_after_last_train(Api(pr_runs=[labeled_train()]), 319) is True
