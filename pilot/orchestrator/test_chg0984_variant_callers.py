"""CHG-0984 (owner, 15/12/2026): every caller that resolves a successor resolves a
registration variant too, with the guarantee of CHG-0982.

After CHG-0982 the examiner wrote the exam of ``req1364frontend22`` (the lot
``req1364frontend2`` of req-1364 re-planned by CHG-0979) and publish_exam
stopped with REQUEST_STATE_UNRESOLVED: ``request_lifecycle.request_for_task``
resolved a successor (lot_recovery.for_successor) but not a variant, which is
in no binding of chain_plan.json. It now binds a variant through
``lot_recovery.variant_original`` (one copy of the rule), and so do the callers
reviewed one by one (table in standards/changes/CHG-0984.json):
publish_exam.lifecycle_guard, the Train's request scope, the Worker's request
gate, blocked_lot, playwright_gate, policy C's E2 retire and CP3.6's
conflict replay.

Real requests are read at a fixed commit (CHG-0972), never from the live tree;
synthetic edits are made on a disposable checkout of that commit.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot import auto_integrate, pinned_repo
from pilot.orchestrator import blocked_lot, chain_lots as cl, lot_recovery, publish_exam
from pilot.orchestrator import request_lifecycle as rl
from pilot.worker_v08 import playwright_gate as pg

REQUESTS, REGISTRATIONS, PLANS = pinned_repo.storage_roots()
ROOT = Path(__file__).resolve().parents[2]
# main once #1382 (CHG-0982) integrated: the examiner wrote the exam of the
# variant and publish_exam stopped with REQUEST_STATE_UNRESOLVED (#1380)
MAIN_B66103D = "b66103db355f7843f240ff26719529ec8485b025"
REQUEST, LOT, LOT_TASK, VARIANT = "req-1364", "SOL-001", "req1364frontend2", "req1364frontend22"


@pytest.fixture(scope="module")
def main_tree(tmp_path_factory) -> Path:
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", MAIN_B66103D, paths=None)


@pytest.fixture
def own_tree(tmp_path) -> Path:
    return pinned_repo.checkout(tmp_path / "main", MAIN_B66103D, paths=None)


def _register(root: Path, task: str, template: str = LOT_TASK) -> None:
    (root / REGISTRATIONS / f"{task}.json").write_text(json.dumps(
        {"task_name": task, "template_path": f"{REQUESTS}/{REQUEST}/templates/{template}.task.json"}),
        "utf-8")


def _integrate(root: Path) -> None:
    implemented = root / lot_recovery.IMPLEMENTED
    doc = json.loads(implemented.read_text("utf-8"))
    doc["entries"].append({"request": REQUEST, "lot": LOT})
    implemented.write_text(json.dumps(doc), "utf-8")


def _owner(task: str, root: Path, **kw) -> str:
    try:
        return rl.request_for_task(task, root=root, **kw)
    except rl.RequestStateError as exc:
        return str(exc)


# ---------------------------------------------------------------- request_for_task

def test_main_code_left_the_variant_unresolved(main_tree):
    """The cause, on main's own code: what the examiner hit."""
    probe = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path\n"
             "from pilot.orchestrator.request_lifecycle import request_for_task, RequestStateError\n"
             "try: print(request_for_task(sys.argv[2], root=Path(sys.argv[1]), registered=False))\n"
             "except RequestStateError as exc: print(exc)\n")
    done = subprocess.run([sys.executable, "-c", probe, str(main_tree), VARIANT],
                          capture_output=True, text=True, timeout=120, check=True)
    assert done.stdout.strip() == "REQUEST_STATE_UNRESOLVED"


def test_variant_resolves_to_its_request(main_tree):
    assert _owner(VARIANT, main_tree, registered=False) == REQUEST
    # the Worker's gate (registered=True) needs its registration, as any task
    assert _owner(VARIANT, main_tree) == "REQUEST_STATE_UNRESOLVED"


def test_registered_variant_resolves_for_the_worker(own_tree):
    _register(own_tree, VARIANT)
    assert _owner(VARIANT, own_tree) == REQUEST
    # ... and stays resolved once its lot is integrated (its runs, its retire)
    _integrate(own_tree)
    assert _owner(VARIANT, own_tree) == REQUEST
    assert lot_recovery.variant_binding(own_tree, REQUEST, VARIANT)["lot_id"] == LOT


def test_registered_variant_of_another_template_is_not_resolved(own_tree):
    _register(own_tree, VARIANT, template="req1364backend1")
    assert _owner(VARIANT, own_tree) == "REQUEST_STATE_UNRESOLVED"


@pytest.mark.parametrize("task", ["req1364frontend23", "req1364backend12", "req1364frontend3",
                                  "p4be2", "p4be3"])
def test_anything_else_stays_as_on_main(main_tree, task):
    assert _owner(task, main_tree, registered=False) == "REQUEST_STATE_UNRESOLVED"


def test_prospective_variant_of_an_integrated_lot_is_not_resolved(own_tree):
    _integrate(own_tree)
    assert _owner(VARIANT, own_tree, registered=False) == "REQUEST_STATE_UNRESOLVED"


@pytest.mark.parametrize("task,request_id", [(LOT_TASK, REQUEST), ("req1364backend1", REQUEST),
                                             ("req1005frontend22", "req-1005")])
def test_lot_tasks_and_successors_unchanged(main_tree, task, request_id):
    assert _owner(task, main_tree) == request_id
    assert _owner(task, main_tree, registered=False) == request_id


def test_worker_request_gate_accepts_the_registered_variant(own_tree):
    _register(own_tree, VARIANT)
    asked = []
    with patch.object(rl, "require_open", side_effect=lambda request, api, root: asked.append(request)):
        assert rl.require_task_open(VARIANT, root=own_tree) == REQUEST
    assert asked == [REQUEST]        # the open check is on the variant's request


def test_train_scope_of_the_variant_exam(main_tree):
    paths = [f"pilot/holdouts/{VARIANT}.oracle.json.age", f"pilot/holdouts/{VARIANT}.reference.json.age",
             f"{REQUESTS}/{REQUEST}/claude_meta/{VARIANT}.json"]
    assert rl.request_ids_for_pr(f"exam/{VARIANT}", paths, root=main_tree) == {REQUEST}


# ---------------------------------------------------------------- publish_exam.lifecycle_guard

def _publish(root: Path, tmp_path: Path, task: str) -> str:
    argv = ["publish_exam.py", "--task", task, "--request", REQUEST, "--script", str(tmp_path / "x.py"),
            "--family", "frontend", "--version", "v1", "--worktree", str(tmp_path / "scratch"),
            "--reference", str(tmp_path / "ref"), "--mutants", str(tmp_path / "mut"),
            "--derived-from", "x", "--trace", str(tmp_path / "t.json")]
    printed = []
    with patch.object(sys, "argv", argv), patch.object(publish_exam, "ROOT", root), \
            patch.object(rl, "require_open", return_value=None), \
            patch.object(publish_exam, "rehearse", side_effect=publish_exam.ExamBlocked("PAST_THE_GUARD")), \
            patch("builtins.print", side_effect=lambda *a, **k: printed.append(" ".join(map(str, a)))):
        assert publish_exam.main() == 1
    return printed[-1]


def test_publish_exam_lifecycle_guard_passes_the_variant(main_tree, tmp_path):
    assert _publish(main_tree, tmp_path, VARIANT) == "PAST_THE_GUARD"
    assert _publish(main_tree, tmp_path, "req1364frontend23") == "REQUEST_STATE_UNRESOLVED"


# ---------------------------------------------------------------- blocked_lot (Worker, CP3.6)

def test_blocked_lot_closes_the_variant_with_its_lot(own_tree):
    _register(own_tree, VARIANT)
    assert blocked_lot.lot_of_task(VARIANT, root=own_tree) == (REQUEST, LOT)
    assert blocked_lot.blocked_lot(VARIANT, root=own_tree) is None
    state_path = own_tree / REQUESTS / REQUEST / "state.json"
    state = json.loads(state_path.read_text("utf-8"))
    state.update(stage="BLOCKED", reason_code="OWNER_DECISION_BLOCKED", blocked_lot_ids=[LOT])
    state_path.write_text(json.dumps(state), "utf-8")
    found = blocked_lot.blocked_lot(VARIANT, root=own_tree)
    assert found is not None and found["lot_id"] == LOT
    state.update(blocked_lot_ids=["SOL-002"])
    state_path.write_text(json.dumps(state), "utf-8")
    assert blocked_lot.blocked_lot(VARIANT, root=own_tree) is None


# ---------------------------------------------------------------- playwright_gate (Worker suite)

def test_playwright_gate_treats_the_variant_as_its_lot(main_tree):
    assert pg.lot_of_task(main_tree, VARIANT) == (REQUEST, LOT)
    assert pg.lot_of_task(main_tree, LOT_TASK) == (REQUEST, LOT)
    assert pg.variant_of(main_tree, VARIANT, LOT_TASK)
    assert not pg.variant_of(main_tree, LOT_TASK, VARIANT)            # never the other way round
    assert not pg.variant_of(main_tree, VARIANT, "req1364backend1")
    assert not pg.variant_of(main_tree, "req1005frontend22", "req1005frontend2")  # a successor: as before
    case = {"id": "lot-case", "pending_lot": LOT_TASK}
    assert pg.pending_reason(case, ("task", VARIANT), main_tree) is None
    assert pg.pending_reason(case, ("task", LOT_TASK), main_tree) is None
    assert pg.pending_reason(case, ("task", "req1364backend1"), main_tree) is not None
    assert pg.pending_reason(case, ("main", None), main_tree) is not None
    assert pg.lot_of_task(main_tree, "req1364frontend23") is None


# ---------------------------------------------------------------- policy C (E2 retire)

class _API:
    def pages(self, path, field):
        return [{"status": "removed"}] * 3 if path.endswith("/files") else []

    def request(self, method, path):
        return []


def _retire(root: Path, task: str) -> str:
    paths = [f"pilot/holdouts/{task}.oracle.json.age", f"pilot/holdouts/{task}.reference.json.age",
             f"{REQUESTS}/{REQUEST}/claude_meta/{task}.json"]
    pr = {"head": {"ref": f"lf/exam-retire/{task}-" + "a" * 12}}
    try:
        # verify_exam_retire puts its root on sys.path (a namespace package
        # would then import later modules from the pinned tree): restore it.
        with patch.object(auto_integrate, "__file__", str(root / "pilot/auto_integrate.py")), \
                patch.object(sys, "path", list(sys.path)):
            auto_integrate.verify_exam_retire(_API(), 1, pr, paths)
    except auto_integrate.PolicyBlocked as exc:
        return str(exc)
    return "ACCEPTED"


def test_policy_c_resolves_the_lot_of_a_variant_exam(main_tree):
    assert _retire(main_tree, VARIANT) != "EXAM_RETIRE_LOT_UNRESOLVED"
    assert _retire(main_tree, VARIANT) == _retire(main_tree, LOT_TASK)
    assert _retire(main_tree, "req1364frontend23") == "EXAM_RETIRE_LOT_UNRESOLVED"


# ---------------------------------------------------------------- CP3.6 conflict replay

def test_conflict_replay_finds_the_request_of_a_variant_registration(main_tree):
    with patch.object(cl, "ROOT", main_tree):
        plans = [row for row in cl.plans() if row[0] == REQUEST]
        row = {"kind": "registration", "branch": f"lf/native-registration/{VARIANT}-" + "a" * 12}
        assert cl.conflicted_request(row, plans) == REQUEST
        row["branch"] = "lf/native-registration/req1364frontend23-" + "a" * 12
        assert cl.conflicted_request(row, plans) is None
