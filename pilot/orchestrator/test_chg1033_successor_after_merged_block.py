"""CHG-1033: owner recovery of a lot whose BLOCKED state was already merged.

req-1426 (req1426backend2, SOL-K248c4ac37bd7) spent its three attempts; the
bot's block draft #1465 was labeled and merged, so main says BLOCKED. The
owner's PR adds the successor (lot_recovery.json), restores main's state.json
to LOTS_PLANNED and enrolls the successor's Spotless prevalidation. CP3.6 then
finds the block PR already merged: nothing to close, accepted only when main's
state is no longer BLOCKED and the PR is exactly the bot's block draft.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from pilot.orchestrator import chain_lots as cl
from pilot.orchestrator import lot_recovery as lr
ChainBlocked = cl.deny.__globals__["ChainBlocked"]   # the class chain_lots raises

ROOT = Path(__file__).resolve().parents[2]
REQ = "req-1426"
HEAD = "6c04298afb4b78629ddda9ea33d4221d301fa515"
ROW = {"blocked_pr": 1465, "blocked_pr_head": HEAD, "lot_id": "SOL-K248c4ac37bd7"}
PLANNED = {"stage": "LOTS_PLANNED", "request_id": REQ}
BLOCKED = {"stage": "BLOCKED", "request_id": REQ, "reason_code": cl.BLOCK_CODE}


def _pr(**changes):
    value = {"number": 1465, "merged": True, "state": "closed", "draft": False,
             "user": {"login": "github-actions[bot]"}, "base": {"ref": "main"},
             "head": {"sha": HEAD, "ref": "lf/chain-blocked/req-1426-da8822947737"},
             "title": "[DRAFT][CP3.6][CHG-1067] BLOCKED req-1426 (" + cl.BLOCK_CODE + ")"}
    value.update(changes)
    return value


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(cl, "run", lambda *args, **kw: seen.append(args))
    monkeypatch.setattr(cl, "require_open", lambda *a, **k: seen.append(("require_open",)))
    return seen


def test_merged_block_with_main_restored_closes_nothing(monkeypatch, calls):
    monkeypatch.setattr(cl, "api", lambda path: _pr() if path == "pulls/1465" else None)
    assert cl.retire_recovery_block(REQ, ROW, PLANNED) is None
    assert calls == []


@pytest.mark.parametrize("state", [BLOCKED, None, {}, {"stage": "CHAIN_COMPLETE_CANDIDATE"}])
def test_merged_block_needs_main_out_of_blocked(monkeypatch, calls, state):
    monkeypatch.setattr(cl, "api", lambda path: _pr())
    with pytest.raises(ChainBlocked, match="LOT_RECOVERY_BLOCK_DRAFT_UNVERIFIED"):
        cl.retire_recovery_block(REQ, ROW, state)
    assert calls == []


def test_the_old_call_without_state_still_refuses_a_merged_block(monkeypatch, calls):
    monkeypatch.setattr(cl, "api", lambda path: _pr())
    with pytest.raises(ChainBlocked, match="LOT_RECOVERY_BLOCK_DRAFT_UNVERIFIED"):
        cl.retire_recovery_block(REQ, ROW)


@pytest.mark.parametrize("changes", [
    {"head": {"sha": "b" * 40, "ref": "lf/chain-blocked/req-1426-da8822947737"}},
    {"head": {"sha": HEAD, "ref": "lf/chain-blocked/req-1338-da8822947737"}},
    {"user": {"login": "paulozterra"}},
    {"base": {"ref": "dev"}},
    {"title": "BLOCKED req-1426"},
    {"number": 1464},
    {"merged": None},
    {"merged": 1},
    {"state": "open"},
])
def test_merged_block_keeps_every_identity_check(monkeypatch, calls, changes):
    monkeypatch.setattr(cl, "api", lambda path: _pr(**changes))
    with pytest.raises(ChainBlocked, match="LOT_RECOVERY_BLOCK_DRAFT_UNVERIFIED"):
        cl.retire_recovery_block(REQ, ROW, PLANNED)
    assert calls == []


def test_an_open_block_draft_is_still_closed(monkeypatch, calls):
    monkeypatch.setattr(cl, "api", lambda path: _pr(merged=False, state="open", draft=True))
    cl.retire_recovery_block(REQ, ROW, PLANNED)
    assert calls[0] == ("require_open",)
    assert calls[1][:4] == ("gh", "pr", "close", "1465")


def test_an_unmerged_closed_block_draft_is_left_alone(monkeypatch, calls):
    monkeypatch.setattr(cl, "api", lambda path: _pr(merged=False, state="closed"))
    cl.retire_recovery_block(REQ, ROW, PLANNED)
    assert calls == []


def test_cp36_passes_mains_state_to_the_retirement():
    source = inspect.getsource(cl.process_one_plan)
    assert "retire_recovery_block(request, row, state)" in source
    # The BLOCKED early return still comes first: a recovery never reactivates
    # a request whose main state says BLOCKED.
    assert source.index('"ALREADY_BLOCKED"') < source.index("retire_recovery_block(")


def test_the_owner_policy_row_for_req1426():
    rows = lr.parse((ROOT / lr.POLICY).read_bytes())
    row = rows[(REQ, "SOL-K248c4ac37bd7")]
    assert row == {"request_id": REQ, "lot_id": "SOL-K248c4ac37bd7",
                   "original_task": "req1426backend2", "successor_task": "req1426backend22",
                   "original_run_ids": [50177626618, 50179329436, 50181148915],
                   "forgiven_run_ids": [], "max_additional_attempts": 3,
                   "blocked_pr": 1465, "blocked_pr_head": HEAD}
    # The earlier authorizations are untouched (append-only).
    assert {k for k in rows} >= {("req-652", "SOL-002"), ("req-1005", "SOL-001")}


def test_the_policy_admits_the_owner_budget_of_three():
    """CHG-1035: the owner enrolled 3 additional attempts. The policy admits
    1 to 3 per row and refuses anything else for the whole authorization."""
    data = json.loads((ROOT / lr.POLICY).read_text("utf-8"))
    for budget in (1, 2, 3):
        changed = json.loads(json.dumps(data))
        changed["recoveries"][-1]["max_additional_attempts"] = budget
        assert lr.parse(json.dumps(changed).encode())[(REQ, "SOL-K248c4ac37bd7")][
            "max_additional_attempts"] == budget
    for budget in (0, 4, "3", True):
        changed = json.loads(json.dumps(data))
        changed["recoveries"][-1]["max_additional_attempts"] = budget
        with pytest.raises(ValueError, match="LOT_RECOVERY_AUTHORIZATION_INVALID"):
            lr.parse(json.dumps(changed).encode())


def test_the_successor_gets_three_attempts_and_never_a_fourth():
    """The Worker (require_available) admits attempts 1 to 3 of
    req1426backend22 and refuses the fourth; CP3.6 schedules while the
    successor has budget left. The earlier rows keep exactly one."""
    rows = lr.parse((ROOT / lr.POLICY).read_bytes())
    row = rows[(REQ, "SOL-K248c4ac37bd7")]
    original = row["original_run_ids"]
    assert lr.budget(row) == 3
    for spent in ([], [1], [1, 2]):
        lr.require_available(row, spent)
        assert lr.schedule_recovery(row, original, spent) is True
    with pytest.raises(ValueError, match="LOT_RECOVERY_ATTEMPT_EXHAUSTED"):
        lr.require_available(row, [1, 2, 3])
    assert lr.schedule_recovery(row, original, [1, 2, 3]) is False
    for key in (("req-652", "SOL-002"), ("req-1005", "SOL-001")):
        assert lr.budget(rows[key]) == 1


def test_the_successor_has_its_format_prevalidation_enrolled():
    from pilot.worker_v08.native_format_activation import POLICY, parse_policy
    tasks = parse_policy((ROOT / POLICY).read_text("utf-8"))
    assert "req1426backend22" in tasks and tasks["req1426backend22"] > 1465
    assert tasks["req652backend22"] == 911 and tasks["req825backend1"] == 851
