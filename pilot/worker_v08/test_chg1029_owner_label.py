"""CHG-1029: the owner's label assigns lots to Claude, and the push guard
refuses the other programmer (continuity design CHG-1025, PR 2).

Rule 8: with no label on the issue and no lot on Claude (every request on
main) the step returns nothing, makes zero calls and writes nothing; the push
guard keeps every path it had (no author, GPT_NATIVE with no assignment file,
any non-admitted author).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))

import native_proposal_push_guard as guard
from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import programmer_label as pl
from pilot.orchestrator import closed_request_drafts
from pilot.orchestrator import request_lifecycle

REQ = "req-777"
HEAD = "0123456789ab" + "c" * 28
LOTS = {"lots": [{"id": "BE-001"}, {"id": "FE-001"}, {"id": "DB-001"}]}
BINDINGS = {"BE-001": {"task_name": "req777backend1"},
            "FE-001": {"task_name": "req777frontend1"},
            "DB-001": {"task_name": "req777database1"}}


def _root(tmp_path: Path, value: dict | None = None) -> Path:
    """A checkout with the project config and, optionally, an assignment."""
    root = tmp_path / "root"
    (root / "pilot/config").mkdir(parents=True)
    for name in (ROOT / "pilot/config").iterdir():
        if name.is_file():
            (root / "pilot/config" / name.name).write_bytes(name.read_bytes())
    (root / "pilot/runs" / REQ).mkdir(parents=True)
    if value is not None:
        (root / "pilot/runs" / REQ / pa.FILE).write_text(json.dumps(value))
    return root


def _issue(*labels):
    return {"number": 777, "labels": [{"name": n} for n in labels]}


class Calls:
    def __init__(self, events=(), permission="admin"):
        self.events = list(events)
        self.permission = permission
        self.seen = []
        self.drafts = []

    def api(self, path):
        self.seen.append(path)
        if path.startswith("collaborators/"):
            return {"permission": self.permission}
        raise AssertionError(path)

    def api_list(self, path):
        self.seen.append(path)
        assert path == "issues/777/events"
        return self.events

    def write_draft(self, branch, request, value, tasks):
        self.drafts.append((branch, request, value, tasks))
        return {"pr_number": 9, "branch": branch}


def _event(kind, actor="owner", at="2026-12-17T20:00:00Z"):
    return {"event": kind, "label": {"name": pa.OWNER_LABEL}, "actor": {"login": actor},
            "created_at": at}


def _step(root, issue, calls, *, completed=None, recoveries=None, runs=None,
          pending=False, remote=False):
    return pl.step(REQ, LOTS, BINDINGS, recoveries or {}, completed or {}, HEAD, issue,
                   api=calls.api, api_list=calls.api_list,
                   runs_listing=lambda: runs or {"workflow_runs": []},
                   pending_draft=lambda prefix: pending, remote_branch=lambda b: remote,
                   write_draft=calls.write_draft, root=root)


def _claude_value(*tasks):
    value = {"schema_version": pa.SCHEMA, "request_id": REQ, "tasks": {}, "history": []}
    for task in tasks:
        lot = next(k for k, v in BINDINGS.items() if v["task_name"] == task)
        value["tasks"][task] = {"programmer": "claude", "lot_id": lot, "since": "2026-12-17T19:00:00Z",
                                "requested_by": "owner", "source": "OWNER_LABEL:" + pa.OWNER_LABEL}
        value["history"].append({"task": task, "from": "gpt", "to": "claude", "at": "2026-12-17T19:00:00Z",
                                 "requested_by": "owner", "source": "OWNER_LABEL:" + pa.OWNER_LABEL})
    return pa.validate(value, REQ)


# --- Rule 8: today's requests ------------------------------------------------

def test_no_label_no_claude_is_zero_calls_and_nothing(tmp_path, capsys):
    calls = Calls()
    assert _step(_root(tmp_path), _issue("lf-request"), calls) == []
    assert calls.seen == [] and calls.drafts == []
    assert "API_CALLS" not in capsys.readouterr().err


def test_unreadable_issue_is_nothing(tmp_path):
    calls = Calls()
    assert _step(_root(tmp_path), None, calls) == []
    assert calls.seen == []


# --- Label put -----------------------------------------------------------------

def test_admin_label_assigns_open_lots_in_a_draft(tmp_path, capsys):
    calls = Calls([_event("labeled")])
    out = _step(_root(tmp_path), _issue(pa.OWNER_LABEL), calls, completed={"DB-001": "x"})
    assert out[0]["status"] == "PROGRAMMER_ASSIGNMENT_DRAFT"
    assert out[0]["tasks"] == ["req777backend1", "req777frontend1"]
    branch, request, value, tasks = calls.drafts[0]
    assert branch == "lf/chain-programmer/req-777-0123456789ab" and request == REQ
    assert set(value["tasks"]) == {"req777backend1", "req777frontend1"}
    assert value["tasks"]["req777backend1"] == {
        "programmer": "claude", "lot_id": "BE-001", "since": "2026-12-17T20:00:00Z",
        "requested_by": "owner", "source": "OWNER_LABEL:lf-programmer-claude"}
    assert [r["to"] for r in value["history"]] == ["claude", "claude"]
    assert pa.validate(value, REQ) == value
    assert calls.seen == ["issues/777/events", "collaborators/owner/permission"]
    assert "API_CALLS:CP36_PROGRAMMER:3" in capsys.readouterr().err


def test_recovery_successor_is_the_assigned_task(tmp_path):
    calls = Calls([_event("labeled")])
    recoveries = {"BE-001": {"successor_task": "req777backend12"}}
    _step(_root(tmp_path), _issue(pa.OWNER_LABEL), calls, recoveries=recoveries,
          completed={"FE-001": "x", "DB-001": "y"})
    assert list(calls.drafts[0][2]["tasks"]) == ["req777backend12"]


@pytest.mark.parametrize("events,permission", [
    ([_event("labeled", actor="github-actions[bot]")], "admin"),
    ([_event("labeled", actor="someone")], "write"),
    ([], "admin"),
    ([_event("labeled"), _event("unlabeled")], "admin"),
])
def test_label_not_from_admin_writes_nothing(tmp_path, events, permission):
    calls = Calls(events, permission)
    out = _step(_root(tmp_path), _issue(pa.OWNER_LABEL), calls)
    assert out[0]["status"] == "PROGRAMMER_LABEL_NOT_OWNER"
    assert calls.drafts == []


def test_running_attempt_changes_at_the_next_edge(tmp_path):
    calls = Calls([_event("labeled")])
    runs = {"workflow_runs": [
        {"status": "in_progress", "display_title": "lf-native-req777backend1-a2-" + "f" * 40},
        {"status": "completed", "display_title": "lf-native-req777frontend1-a1-" + "e" * 40}]}
    out = _step(_root(tmp_path), _issue(pa.OWNER_LABEL), calls, runs=runs,
                completed={"DB-001": "x"})
    assert out[0]["waiting_running_tasks"] == ["req777backend1"]
    assert out[0]["tasks"] == ["req777frontend1"]


def test_only_running_tasks_is_current_without_events(tmp_path):
    calls = Calls([_event("labeled")])
    runs = {"workflow_runs": [{"status": "queued",
                               "display_title": "lf-native-auto-lf/native-proposal/req777backend1-" + "a" * 40}]}
    out = _step(_root(tmp_path), _issue(pa.OWNER_LABEL), calls, runs=runs,
                completed={"DB-001": "x", "FE-001": "y"})
    assert out == [{"request": REQ, "programmer": "claude",
                    "waiting_running_tasks": ["req777backend1"],
                    "status": "PROGRAMMER_ASSIGNMENT_CURRENT"}]
    assert calls.seen == []


def test_pending_draft_is_not_repeated(tmp_path):
    calls = Calls([_event("labeled")])
    out = _step(_root(tmp_path), _issue(pa.OWNER_LABEL), calls, pending=True)
    assert out[0]["status"] == "PROGRAMMER_ASSIGNMENT_DRAFT_PENDING"
    assert calls.seen == [] and calls.drafts == []


def test_assignment_already_on_main_is_current(tmp_path):
    calls = Calls([_event("labeled")])
    root = _root(tmp_path, _claude_value("req777backend1", "req777frontend1", "req777database1"))
    out = _step(root, _issue(pa.OWNER_LABEL), calls)
    assert out[0]["status"] == "PROGRAMMER_ASSIGNMENT_CURRENT"
    assert calls.seen == []


# --- Label removed -------------------------------------------------------------

def test_label_removed_returns_lots_to_gpt_with_history(tmp_path):
    calls = Calls([_event("labeled", at="2026-12-17T19:00:00Z"),
                   _event("unlabeled", at="2026-12-17T21:00:00Z")])
    root = _root(tmp_path, _claude_value("req777backend1"))
    out = _step(root, _issue("lf-request"), calls)
    assert out[0]["status"] == "PROGRAMMER_ASSIGNMENT_DRAFT" and out[0]["programmer"] == "gpt"
    value = calls.drafts[0][2]
    assert value["tasks"] == {}
    assert value["history"][-1] == {"task": "req777backend1", "from": "claude", "to": "gpt",
                                    "at": "2026-12-17T21:00:00Z", "requested_by": "owner",
                                    "source": "OWNER_LABEL_REMOVED:lf-programmer-claude"}
    # P6: the lot keeps its spent attempts; only the programmer changes.
    assert pa.any_claude(REQ, value=value)


def test_integrated_lot_keeps_its_programmer(tmp_path):
    calls = Calls([_event("unlabeled")])
    root = _root(tmp_path, _claude_value("req777backend1"))
    out = _step(root, _issue(), calls, completed={"BE-001": "x"})
    assert out[0]["status"] == "PROGRAMMER_ASSIGNMENT_CURRENT"
    assert calls.drafts == []


# --- Families: the draft belongs to its request ------------------------------

def test_chain_programmer_branch_is_a_request_draft():
    branch = "lf/chain-programmer/req-777-0123456789ab"
    assert closed_request_drafts.BRANCH.fullmatch(branch)
    assert request_lifecycle.request_ids_for_pr(
        branch, ["pilot/runs/req-777/programmer_assignment.json"]) == {"req-777"}


def test_chain_lots_wires_the_step_only_in_sweeps():
    text = (ROOT / "pilot/orchestrator/chain_lots.py").read_text()
    assert "if sweep:\n" in text.split("programmer_assignment_step(\n")[0][-400:]
    assert "PROGRAMMER_ASSIGNMENT_BLOCKED" in text


# --- Push guard ----------------------------------------------------------------

def _git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def _proposal_repo(tmp_path, author):
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.invalid")
    registry = repo / "pilot/worker_v08/native_tasks/ex6.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"task_spec": {"write_path_patterns": ["apps/x/Sample.java"]},
                                    "holdout_sha256": "pin"}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "main")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-qb", "lf/native-proposal/ex6")
    proposal = repo / "pilot/native_proposals/ex6.json"
    proposal.parent.mkdir(parents=True)
    body = {"proposal": "safe"}
    if author is not None:
        body["author"] = author
    proposal.write_text(json.dumps(body))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "proposal")
    return repo, base, _git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("author", [None, "GPT_NATIVE", "SOMETHING_ELSE"])
def test_push_guard_keeps_todays_paths(tmp_path, author):
    repo, base, head = _proposal_repo(tmp_path, author)
    assert guard.validate_proposal_only(repo, head, main_sha=base)["scope_valid"]


def test_push_guard_refuses_claude_on_a_gpt_lot(tmp_path):
    repo, base, head = _proposal_repo(tmp_path, "CLAUDE_NATIVE")
    with pytest.raises(guard.ProposalPushBlocked, match="^NATIVE_AUTHOR_MISMATCH$"):
        guard.validate_proposal_only(repo, head, main_sha=base)


def test_push_guard_follows_the_assignment(tmp_path, monkeypatch):
    repo, base, head = _proposal_repo(tmp_path, "GPT_NATIVE")
    monkeypatch.setattr(guard, "_assigned_author", lambda control, task: "CLAUDE_NATIVE")
    with pytest.raises(guard.ProposalPushBlocked, match="^NATIVE_AUTHOR_MISMATCH$"):
        guard.validate_proposal_only(repo, head, main_sha=base)
    repo2, base2, head2 = _proposal_repo(tmp_path / "b", "CLAUDE_NATIVE")
    assert guard.validate_proposal_only(repo2, head2, main_sha=base2)["scope_valid"]


def test_push_guard_unresolved_assignment_is_a_code(tmp_path, monkeypatch):
    def boom(task, root):
        raise pa.AssignmentError("PROGRAMMER_ASSIGNMENT_INVALID:SHAPE")
    monkeypatch.setattr(pa, "assigned_author", boom)
    with pytest.raises(guard.ProposalPushBlocked, match="^NATIVE_AUTHOR_ASSIGNMENT_UNRESOLVED$"):
        guard._assigned_author(tmp_path, "ex6")


def test_mismatch_notice_says_no_charge(monkeypatch):
    from test_t38_1_push_notice import _run
    out, posted = _run(monkeypatch, "NATIVE_AUTHOR_MISMATCH", [])
    body = posted[0][-1]
    assert out == "NATIVE_PUSH_ALERT_COMMENTED"
    assert body.startswith("<!-- LF_NATIVE_PUSH_REJECTED:req286backend2:" + "a" * 40 + ":NATIVE_AUTHOR_MISMATCH -->")
    assert "NO se cobró intento" in body and "lf-programmer-claude" in body
    assert "pilot/runs/req-286/programmer_assignment.json" in body


def test_other_codes_keep_the_generic_notice(monkeypatch):
    from test_t38_1_push_notice import _run
    _, posted = _run(monkeypatch, "NATIVE_PUSH_GUARD_FAILED", [])
    assert "lf-programmer-claude" not in posted[0][-1]
