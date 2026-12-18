"""CHG-1035 (owner, 18/12/2026): the successor of an exhausted lot has a
budget of 1 to 3 attempts, read from its row of lot_recovery.json.

Budget 1 behaves exactly as before; an enrolled row can never be raised
(append-only); nothing ever goes past 3.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from pilot.orchestrator import lot_recovery
from pilot.orchestrator.lot_recovery import (
    POLICY, append_only, budget, parse, require_available, require_unused, schedule_recovery)

ROOT = Path(__file__).resolve().parents[2]


def authorization(limit=3):
    return {"schema_version": "LF_LOT_RECOVERY_V1", "recoveries": [{
        "request_id": "req-12", "lot_id": "SOL-001", "original_task": "req12backend1",
        "successor_task": "req12backend12", "original_run_ids": [10, 11, 13],
        "forgiven_run_ids": [12], "max_additional_attempts": limit, "blocked_pr": 17,
        "blocked_pr_head": "a" * 40}]}


def row(limit=3):
    return next(iter(parse(json.dumps(authorization(limit))).values()))


# --- the policy -----------------------------------------------------------------

@pytest.mark.parametrize("limit", [1, 2, 3])
def test_the_policy_admits_a_budget_of_one_to_three(limit):
    assert row(limit)["max_additional_attempts"] == budget(row(limit)) == limit


@pytest.mark.parametrize("limit", [0, 4, -1, True, False, "3", 3.0, None])
def test_any_other_budget_invalidates_the_authorization(limit):
    with pytest.raises(ValueError, match="LOT_RECOVERY_AUTHORIZATION_INVALID"):
        parse(json.dumps(authorization(limit)))


def test_an_enrolled_budget_can_never_be_raised_or_lowered():
    """Regla 8: req652backend22 and req1005frontend22 keep budget 1."""
    for before, after in ((1, 3), (1, 2), (3, 1)):
        rows = parse(json.dumps(authorization(before)))
        with pytest.raises(ValueError):
            append_only(rows, parse(json.dumps(authorization(after))))


def test_the_rows_on_main_keep_their_budget_of_one():
    """The recoveries enrolled before CHG-1035 keep 1; only the owner's
    req1426backend22 row (CHG-1033) carries 3."""
    rows = parse((ROOT / POLICY).read_bytes())
    earlier = {key: r for key, r in rows.items() if key != ("req-1426", "SOL-K248c4ac37bd7")}
    assert earlier and all(r["max_additional_attempts"] == 1 for r in earlier.values())
    assert {r["max_additional_attempts"] for key, r in rows.items() if key not in earlier} <= {3}


# --- CP3.6 scheduling ------------------------------------------------------------

def test_budget_one_schedules_exactly_as_before():
    one = row(1)
    spent = [10, 11, 13]
    assert schedule_recovery(one, spent, []) is True
    assert schedule_recovery(one, spent, [14]) is False
    with pytest.raises(ValueError):
        schedule_recovery(one, spent, [14, 15])
    require_available(one, [])
    for prior in ([{"attempt": 1}], [{"attempt": 1}, {"attempt": 2}]):
        with pytest.raises(ValueError, match="LOT_RECOVERY_ATTEMPT_EXHAUSTED"):
            require_available(one, prior)
        with pytest.raises(ValueError, match="LOT_RECOVERY_ATTEMPT_EXHAUSTED"):
            require_unused(prior)


def test_budget_three_schedules_until_the_third_failure_and_never_past_it():
    three = row(3)
    spent = [10, 11, 13]
    assert [schedule_recovery(three, spent, s) for s in ([], [20], [20, 21])] == [True] * 3
    assert schedule_recovery(three, spent, [20, 21, 22]) is False
    with pytest.raises(ValueError):
        schedule_recovery(three, spent, [20, 21, 22, 23])
    with pytest.raises(ValueError):
        schedule_recovery(three, [10, 11], [])           # the original ledger is still exact
    for prior in ([], [1], [1, 2]):
        require_available(three, prior)
    with pytest.raises(ValueError, match="LOT_RECOVERY_ATTEMPT_EXHAUSTED"):
        require_available(three, [1, 2, 3])
    with pytest.raises(ValueError):
        require_available(three, None)
    with pytest.raises(ValueError):
        budget({"max_additional_attempts": 4})


@pytest.mark.parametrize("limit,spent,outcome", [
    (1, [], "STILL"), (1, [20], 1),
    (3, [], "STILL"), (3, [20], "STILL"), (3, [20, 21], "STILL"), (3, [20, 21, 22], 3),
])
def test_cp36_terminal_exhaustion_reads_the_budget_of_the_row(monkeypatch, limit, spent, outcome):
    from pilot.orchestrator import chain_lots as cl
    recovery = row(limit)
    bindings = {"SOL-001": {"task_name": "req12backend1"}}

    def failed(binds, strict=False):
        lot, binding = next(iter(binds.items()))
        if binding["task_name"] == recovery["successor_task"]:
            assert strict is True                      # the successor is never forgiven
            return {lot: list(spent)}
        return {lot: [10, 11, 13]}
    monkeypatch.setattr(cl, "failed_lots", failed)
    monkeypatch.setattr(cl, "lot_recoveries", lambda root, request, binds: {"SOL-001": recovery})
    ChainBlocked = cl.deny.__globals__["ChainBlocked"]
    if outcome == "STILL":
        with pytest.raises(ChainBlocked, match="TERMINAL_RECOVERY_STILL_AVAILABLE"):
            cl.effective_terminal_exhaustion("req-12", {"lots": []}, bindings, {})
        return
    exhausted = cl.effective_terminal_exhaustion("req-12", {"lots": []}, bindings, {})
    assert exhausted == {"SOL-001": {"task": "req12backend12", "max_attempts": outcome,
                                     "run_ids": spent, "original_run_ids": [10, 11, 13]}}


@pytest.mark.parametrize("rows,ok", [
    ({"SOL-001": {"task": "t", "max_attempts": 3, "run_ids": [1, 2, 3], "original_run_ids": []}}, True),
    ({"SOL-001": {"task": "t", "max_attempts": 1, "run_ids": [4], "original_run_ids": [1, 2, 3]}}, True),
    ({"SOL-001": {"task": "t", "max_attempts": 2, "run_ids": [4, 5], "original_run_ids": [1, 2, 3]}}, True),
    ({"SOL-001": {"task": "t", "max_attempts": 3, "run_ids": [4, 5, 6], "original_run_ids": [1, 2, 3]}}, True),
    ({"SOL-001": {"task": "t", "max_attempts": 1, "run_ids": [4], "original_run_ids": []}}, False),
    ({"SOL-001": {"task": "t", "max_attempts": 2, "run_ids": [4, 5], "original_run_ids": []}}, False),
    ({"SOL-001": {"task": "t", "max_attempts": 4, "run_ids": [4, 5, 6, 7], "original_run_ids": [1, 2, 3]}}, False),
    ({"SOL-001": {"task": "t", "max_attempts": 3, "run_ids": [4, 5], "original_run_ids": [1, 2, 3]}}, False),
    ({"SOL-001": {"task": "t", "max_attempts": 3, "run_ids": [3, 5, 6], "original_run_ids": [1, 2, 3]}}, False),
    ({"SOL-001": {"task": "t", "max_attempts": 1, "run_ids": [4], "original_run_ids": [1, 2]}}, False),
])
def test_the_terminal_projection_admits_the_successor_budget_and_the_old_shapes(rows, ok):
    from pilot.orchestrator import request_finalize as rf
    if ok:
        rf.validate_exhaustion(rows, {"SOL-001"})
    else:
        with pytest.raises(Exception):
            rf.validate_exhaustion(rows, {"SOL-001"})


# --- the Worker admission (native_run_history.admit_attempt, real code) ---------

def _admission(tmp_path, monkeypatch, recovery, successor_runs):
    monkeypatch.syspath_prepend(str(ROOT / "pilot/worker_v08"))
    import native_run_history as history
    import native_route_defect
    import native_examiner_defect
    import native_route_tool_defect
    import native_intake_defect
    old, new = recovery["original_task"], recovery["successor_task"]
    pack = "a" * 64

    def run(n, task, sha, status="completed"):
        return {"id": n, "head_branch": "main", "run_attempt": 1, "event": "workflow_run",
                "status": status, "conclusion": "failure" if status == "completed" else None,
                "display_title": "lf-native-auto-lf/native-proposal/" + task + "-" + sha}
    runs = [run(n, old, "c" * 40) for n in [10, 11, 12, 13]]
    proofs = {n: {"run_id": n, "task_id": old, "attempt": a, "task_pack_sha256": pack}
              for n, a in [(10, 1), (11, 2), (12, 3), (13, 3)]}
    for position, n in enumerate(successor_runs, 1):
        runs.append(run(n, new, format(position, "x") * 40))
        proofs[n] = {"run_id": n, "task_id": new, "attempt": position, "task_pack_sha256": pack}
    current_sha = "e" * 40
    runs.append(run(90, new, current_sha, "in_progress"))
    monkeypatch.setattr(lot_recovery, "for_successor",
                        lambda root, task: recovery if task == new else None)
    monkeypatch.setattr(history, "_api", lambda *a: {"total_count": len(runs), "workflow_runs": runs})
    monkeypatch.setattr(history, "_artifact_json", lambda repo, token, n: proofs.get(n))
    monkeypatch.setattr(native_route_defect, "verified_migration", lambda *a: None)
    monkeypatch.setattr(native_examiner_defect, "verified_examiner_defects", lambda *a: {})
    monkeypatch.setattr(native_intake_defect, "verified_intake_defects", lambda *a: {})
    monkeypatch.setattr(native_route_tool_defect, "verified_route_tool_defects",
                        lambda root, task, record: {12: {"task_pack_sha256": pack,
                                                         "proposal_commit_sha": "c" * 40}}
                        if task == old else {})
    return history.admit_attempt(
        repository="paulozterra/lf-programming-sandbox", token="test", task=new, attempt=None,
        run_id=90, run_attempt=1, sha=current_sha, output=tmp_path / "admission.json",
        event="workflow_run", proposal_branch="lf/native-proposal/" + new)


@pytest.mark.parametrize("spent,expected", [([], 1), ([20], 2), ([20, 21], 3)])
def test_worker_admits_the_successor_up_to_its_budget_of_three(tmp_path, monkeypatch, spent,
                                                                 expected):
    assert _admission(tmp_path, monkeypatch, row(3), spent) == expected
    admitted = json.loads((tmp_path / "admission.json").read_text())
    assert admitted["attempt"] == expected and admitted["prior_run_ids"] == spent


def test_worker_refuses_the_successor_past_its_budget(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="LOT_RECOVERY_ATTEMPT_EXHAUSTED"):
        _admission(tmp_path, monkeypatch, row(3), [20, 21, 22])
    with pytest.raises(ValueError, match="LOT_RECOVERY_ATTEMPT_EXHAUSTED"):
        _admission(tmp_path, monkeypatch, row(2), [20, 21])


def test_worker_with_budget_one_is_exactly_as_before(tmp_path, monkeypatch):
    assert _admission(tmp_path, monkeypatch, row(1), []) == 1
    with pytest.raises(ValueError, match="LOT_RECOVERY_ATTEMPT_EXHAUSTED"):
        _admission(tmp_path, monkeypatch, row(1), [20])


def test_worker_reads_the_budget_from_the_row_and_keeps_its_global_limit():
    source = (ROOT / "pilot/worker_v08/native_run_history.py").read_text("utf-8")
    assert "require_available(recovery, prior)" in source
    assert "require_unused(" not in source
    assert "if computed > 3:" in source
    assert "migration, examiner_defects = None, {}" in source   # still no forgiveness
