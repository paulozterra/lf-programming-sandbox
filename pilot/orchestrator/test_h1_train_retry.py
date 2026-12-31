"""CHG-0809 (H1, extension): a labeled bot PR whose Train stopped only because
it could not observe a consistent state gets the Train again, bounded; and a
harmless comment on the request no longer reads as a request state change."""
from __future__ import annotations

import pytest

from pilot.orchestrator import bot_main_update as upd
from pilot.orchestrator import request_lifecycle as rl
from pilot.orchestrator.test_t20_main_update import BRANCH, HEAD, MAIN, REPO, World

TRAIN = ".github/workflows/sandbox-train.yml"
LOG_1105 = ("merge\tUNKNOWN STEP\t2026-12-05T00:53:46.9Z {\"event\": \"local_merge_and_render\", "
            "\"pr\": 901}\nmerge\tUNKNOWN STEP\t2026-12-05T00:54:03.9Z "
            "TRAIN_BLOCKED REQUEST_STATE_UNRESOLVED\n##[error]Process completed with exit code 1.\n")


def train(id_, *, status="completed", conclusion="failure", pr=901):
    return {"id": id_, "status": status, "conclusion": conclusion, "path": TRAIN,
            "event": "workflow_dispatch", "head_branch": "main",
            "display_title": f"sandbox-train PR #{pr}"}


class Labeled(World):
    """PR #901 (native registration), CI green, ready-to-merge, Train failed."""

    def __init__(self, *, log=LOG_1105, trains=None, labels=("ready-to-merge",),
                 retries=(), **kw):
        super().__init__(t20=False, retry_done=False, **kw)
        self.runs = [{"id": 100, "status": "completed", "conclusion": "success"}]
        self.trains = [train(500)] if trains is None else trains
        self.log, self.labels = log, list(labels)
        for failed in retries:
            self.comments.append({"user": {"login": "github-actions[bot]"},
                                  "body": f"<!-- LF_TRAIN_RETRY:901:{failed} -->"})

    def run(self, *args):
        if args[:3] == ("gh", "run", "view"):
            self.calls.append(args[:4])
            return self.log
        return super().run(*args)

    def api(self, path):
        if path == "pulls/901":
            return dict(super().api(path), labels=[{"name": n} for n in self.labels])
        return super().api(path)


def test_transient_train_block_redispatches_the_train_once_with_a_ledger():
    w = Labeled()
    out = w.sweep()
    assert out == [{"pr": 901, "head_sha": HEAD, "status": "TRAIN_REDISPATCHED",
                    "failed_train": 500, "reason": "REQUEST_STATE_UNRESOLVED"}]
    assert [c[:4] for c in w.calls] == [("gh", "run", "view", "500"),
                                        ("gh", "pr", "comment", "901"),
                                        ("gh", "workflow", "run", "sandbox-train.yml")]
    assert w.calls[-1] == ("gh", "workflow", "run", "sandbox-train.yml", "--repo", REPO,
                           "--ref", "main", "-f", "pr_number=901")
    assert "<!-- LF_TRAIN_RETRY:901:500 -->" in w.comments[-1]["body"]
    assert w.updates == []        # the Train updates the branch itself
    # Same failed run again: no second dispatch.
    w.calls.clear()
    assert w.sweep() == [] and w.writes() == []


@pytest.mark.parametrize("log", [
    LOG_1105.replace("REQUEST_STATE_UNRESOLVED", "CHECK_FAILED"),        # verdict
    LOG_1105.replace("REQUEST_STATE_UNRESOLVED", "BRANCH_CONFLICT"),     # verdict
    LOG_1105 + "TRAIN_BLOCKED CHECK_FAILED\n",                           # ambiguous
    "no block line at all",
])
def test_a_verdict_or_an_unreadable_log_keeps_policy_c_human_review(log):
    w = Labeled(log=log)
    assert w.sweep() == []
    assert [c[:3] for c in w.calls] == [("gh", "run", "view")]


@pytest.mark.parametrize("world", [
    dict(labels=()),                                         # not labeled
    dict(trains=[]),                                         # never reached the Train
    dict(trains=[train(500), train(600, conclusion="success")]),   # latest succeeded
    dict(trains=[train(500, conclusion="cancelled")]),       # Policy C R4 owns cancelled
    dict(trains=[train(500), train(700, status="queued", pr=902)]),  # a run is pending
    dict(trains=[train(500, pr=902)]),                       # another PR's Train
    dict(login="a-human"),
    dict(branch="lf/generated-t7/" + "a" * 12),
    dict(branch="lf/exam/req901backend1"),
])
def test_no_train_retry_outside_the_trust_rules(world):
    w = Labeled(**world)
    # CHG-1235: another PR's Train log may be read; nothing is written.
    assert w.sweep() == [] and set(w.writes()) <= {("gh", "run", "view")}


def test_train_retries_are_bounded_per_pr():
    w = Labeled(retries=(300, 400, 450))
    assert w.sweep() == [{"pr": 901, "head_sha": HEAD, "status": "TRAIN_RETRY_EXHAUSTED",
                          "reason": "REQUEST_STATE_UNRESOLVED"}]
    assert ("gh", "workflow", "run") not in w.writes()


def test_live_pr_gate_is_respected():
    w = Labeled()
    assert w.sweep(allow_pr=lambda number, branch: False) == [] and w.writes() == []


def test_registration_branches_are_an_updatable_family():
    from pilot.auto_integrate import accepted_branch_kind
    branch = "lf/native-registration/req1095contrato2-d6d0b04540f4"
    assert accepted_branch_kind(branch) == "registration"
    assert upd.updatable("registration") and upd.updatable(accepted_branch_kind(BRANCH))


ISSUE = {"number": 1095, "state": "open", "state_reason": None, "closed_at": None,
         "locked": False, "title": "t", "body": "b", "user": {"login": "owner"},
         "labels": [{"name": "lf-request"}], "comments": 7,
         "updated_at": "2026-12-05T00:53:40Z", "reactions": {"total_count": 0}}


def _decide(monkeypatch, second):
    reads = iter([second])         # the one re-read inside the decision
    monkeypatch.setattr(rl, "_issue", lambda request, api: next(reads))
    monkeypatch.setattr(rl, "control_state", lambda request, api: rl.OPEN)
    monkeypatch.setattr(rl, "current_view", lambda api, root: type("V", (), {"revision": MAIN})())
    rl._revalidate_observations("req-1095", None, None,
                                type("V", (), {"revision": MAIN})(), ISSUE, rl.OPEN)


def test_a_harmless_comment_during_a_decision_is_not_a_state_change(monkeypatch):
    _decide(monkeypatch, dict(ISSUE, comments=8, updated_at="2026-12-05T00:54:03Z",
                              reactions={"total_count": 1}))


@pytest.mark.parametrize("change", [
    dict(state="closed"), dict(state_reason="completed"), dict(closed_at="x"),
    dict(labels=[{"name": "lf-request"}, {"name": "lf-request-blocked"}]),
    dict(locked=True), dict(title="other"), dict(body="other"),
    dict(user={"login": "someone"}),
])
def test_a_real_issue_change_during_a_decision_still_blocks(monkeypatch, change):
    with pytest.raises(rl.RequestStateError) as info:
        _decide(monkeypatch, dict(ISSUE, **change))
    assert info.value.cause == rl.STATE_CHANGED
