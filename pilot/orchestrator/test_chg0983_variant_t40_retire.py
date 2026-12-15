"""CHG-0983 (owner, 15/12/2026): when the registration draft of a registration
variant fails its T40 rehearsal, CP3.6 retires the variant's exam (E2) with the
same retire budget and the examiner is asked for a new one.

CHG-0979 introduced the variant of a registered lot whose plan was refreshed
(``req1364frontend22`` of req-1364's lot ``req1364frontend2``). CP3.6 applied
every E2 step (stale exam, T40 retire, draft of a retired exam, pending
retire, exam-retry signal) only when the candidate was the lot task itself: a
failed T40 of the variant's draft answered ALREADY_PREPARED forever and the
CHG-0965 watcher posted PEDIDO_ESTANCADO:REGISTRO_SIN_RETIRO. Those steps now
run on the candidate's own exam, for the lot task and its registration
variant; a recovery successor (owner-authorized) stays out of E2 as before.

The sweep scenarios run in a subprocess, once on main's code pinned at
a17f987 (CHG-0972: never the live tree) and once on this tree, with the same
stubs: what changed is shown side by side. Nothing here reads an exam.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import stale_exam

ROOT = Path(__file__).resolve().parents[2]
# main once #1383 (CHG-0984) integrated, when the examiner resumed #1380
MAIN_A17F987 = "a17f9876275a06d2d21aa662a1353cbcb8beff7f"
LOT_TASK, VARIANT, SUCCESSOR = "req1364frontend2", "req1364frontend22", "req1364frontend2r"
HEAD = "c" * 40

# One ready FRONTEND lot through process_one_plan, every GitHub and git effect
# stubbed and recorded. argv: tree, scenario (JSON).
PROBE = r'''
import contextlib, json, sys
from pathlib import Path
from unittest.mock import patch
tree, scenario = Path(sys.argv[1]), json.loads(sys.argv[2])
sys.path.insert(0, str(tree))
from pilot.orchestrator import chain_lots as cl
import importlib
se = importlib.import_module("stale_exam")
LOT, TASK = "SOL-001", scenario["lot_task"]
lots = {"lots": [{"id": LOT, "area": "FRONTEND", "depends_on": []}]}
bindings = {LOT: {"task_name": TASK, "lot_id": LOT,
                  "template_path": "t/" + TASK + ".task.json",
                  "holdout_metadata_path": "m/" + TASK + ".json"}}
registrations = Path(scenario["registrations"])
registrations.mkdir(parents=True, exist_ok=True)
if scenario["kind"] == "variant":
    (registrations / (TASK + ".json")).write_text("{}", "utf-8")
recoveries = ({LOT: {"successor_task": scenario["successor"]}}
              if scenario["kind"] == "successor" else {})
calls = []
pending = scenario.get("pending", [])
stubs = [
    patch.object(cl, "request_state", return_value=cl.OPEN),
    patch.object(cl, "completed_lots", return_value={}),
    patch.object(cl, "lot_recoveries", return_value=recoveries),
    patch.object(cl, "schedule_recovery", return_value=False),
    patch.object(cl, "s2_lot_verdicts", return_value=[]),
    patch.object(cl, "complete_registered_exam_requests", return_value=[]),
    patch.object(cl, "request_all_lot_exams", return_value=[]),
    patch.object(cl, "failed_lots", return_value={}),
    patch.object(cl, "progress", return_value={"stage": "LOTS_PLANNED", "ready_lot_ids": [LOT]}),
    patch.object(cl, "storage_path",
                  side_effect=lambda _kind, *parts, root=None: registrations.joinpath(*parts)),
    patch.object(cl, "open_integration_branches", return_value=[]),
    patch.object(cl, "pending_lot_integrations", return_value=[]),
    patch.object(cl, "registration_variant", return_value=scenario.get("variant")),
    patch.object(cl, "owner_withdrawal_step", return_value=None),
    patch.object(cl, "publish_registered_page_refresh", return_value=None),
    patch.object(cl, "close_failed_old_registration_drafts", return_value=[]),
    patch.object(cl, "pending_draft", side_effect=lambda prefix: any(prefix == p for p in pending)),
    patch.object(se, "is_stale", side_effect=lambda _r, task, _d, *a: task in scenario.get("stale", [])),
    patch.object(se, "exam_retired", side_effect=lambda _r, task, *a: task in scenario.get("retired", [])),
    patch.object(cl, "rehearsal_retire_step", side_effect=lambda request, task, head, deps: (
         calls.append(["rehearsal_retire_step", task]) or scenario.get("step"))),
    patch.object(cl, "retire_stale_exam", side_effect=lambda request, task, head, reason=None: (
         calls.append(["retire_stale_exam", task]) or {"status": "EXAM_STALE_RETIRE_PROPOSED"})),
    patch.object(cl, "close_registration_drafts", side_effect=lambda task, body, request: (
         calls.append(["close_registration_drafts", task]) or [7])),
    patch.object(cl, "signal_exam_retry", side_effect=lambda task, request: (
         calls.append(["signal_exam_retry", task]) or "SIGNALLED")),
    patch.object(cl, "admit_registration", return_value=scenario.get("admission")),
    patch.object(cl, "prepare_successor", side_effect=lambda request, chosen, completed, head: (
         calls.append(["prepare_successor", chosen["task_name"]]) or {"status": "DRAFT_PREPARED"})),
]
with contextlib.ExitStack() as stack:
    for stub in stubs:
        stack.enter_context(stub)
    outcomes = cl.process_one_plan("req-1364", lots, {"stage": "LOTS_PLANNED"}, bindings,
                                   "c" * 40, "TRAIN", True, None, None, [])
print(json.dumps({"statuses": [o.get("status") for o in outcomes],
                  "outcomes": outcomes, "calls": calls}))
'''


@pytest.fixture(scope="module")
def main_tree(tmp_path_factory) -> Path:
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", MAIN_A17F987, paths=None)


def _sweep(tree: Path, tmp_path: Path, kind: str, **scenario) -> dict:
    scenario = {"kind": kind, "lot_task": LOT_TASK,
                "registrations": str(tmp_path / f"registrations-{tree.name}"), **scenario}
    if kind == "variant":
        scenario.setdefault("variant", VARIANT)
    if kind == "successor":
        scenario["successor"] = SUCCESSOR
    done = subprocess.run([sys.executable, "-c", PROBE, str(tree), json.dumps(scenario)],
                          capture_output=True, text=True, timeout=300, cwd=tree)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _both(main_tree, tmp_path, kind, **scenario):
    return (_sweep(main_tree, tmp_path, kind, **scenario),
            _sweep(ROOT, tmp_path, kind, **scenario))


FAILED_T40 = {"status": "EXAM_STALE_RETIRE_PROPOSED", "retire_pr": "url", "closed_registrations": [1]}


# ------------------------------------------------- the finding, then the fix

def test_failed_t40_of_the_variant_draft_retires_the_variants_exam(main_tree, tmp_path):
    """#1380: on main the variant's failed draft stayed ALREADY_PREPARED and the
    retire step was never called; now it runs on the variant's own exam."""
    before, after = _both(main_tree, tmp_path, "variant",
                          pending=[f"lf/native-registration/{VARIANT}-"], step=FAILED_T40)
    assert before["statuses"] == ["ALREADY_PREPARED"] and before["calls"] == []
    assert after["statuses"] == ["EXAM_STALE_RETIRE_PROPOSED"]
    assert after["calls"] == [["rehearsal_retire_step", VARIANT]]


def test_a_variant_draft_without_a_failure_waits_as_before(main_tree, tmp_path):
    before, after = _both(main_tree, tmp_path, "variant",
                          pending=[f"lf/native-registration/{VARIANT}-"], step=None)
    assert before["statuses"] == after["statuses"] == ["ALREADY_PREPARED"]
    assert after["calls"] == [["rehearsal_retire_step", VARIANT]]


def test_the_loop_stop_reaches_the_variant(main_tree, tmp_path):
    stopped = {"status": stale_exam.LOOP_STOPPED, "reason": "REHEARSAL_FAIL:X"}
    before, after = _both(main_tree, tmp_path, "variant",
                          pending=[f"lf/native-registration/{VARIANT}-"], step=stopped)
    assert before["statuses"] == ["ALREADY_PREPARED"]
    assert after["statuses"] == [stale_exam.LOOP_STOPPED]


def test_a_draft_left_on_the_retired_variant_exam_is_closed(main_tree, tmp_path):
    before, after = _both(main_tree, tmp_path, "variant",
                          pending=[f"lf/native-registration/{VARIANT}-"], retired=[VARIANT])
    assert before["statuses"] == ["ALREADY_PREPARED"]
    assert after["statuses"] == ["REGISTRATION_WITHOUT_EXAM_CLOSED"]
    assert ["close_registration_drafts", VARIANT] in after["calls"]


def test_no_registration_while_the_variant_retire_is_pending(main_tree, tmp_path):
    before, after = _both(main_tree, tmp_path, "variant",
                          pending=[f"lf/exam-retire/{VARIANT}-"], admission=None)
    assert before["statuses"] == ["DRAFT_PREPARED"]
    assert after["statuses"] == ["EXAM_STALE_RETIRING"]
    assert ["prepare_successor", VARIANT] not in after["calls"]


def test_the_retired_variant_exam_is_asked_again(main_tree, tmp_path):
    """After the retire merges, admission finds no exam (EXAMEN_PENDIENTE) and
    the open request of the variant gets exam-retry."""
    admission = {"status": "BLOCKED", "reason_code": "EXAMEN_PENDIENTE"}
    before, after = _both(main_tree, tmp_path, "variant", retired=[VARIANT], admission=admission)
    assert "exam_retry" not in before["outcomes"][0]
    assert after["outcomes"][0]["exam_retry"] == "SIGNALLED"
    assert after["calls"] == [["signal_exam_retry", VARIANT]]


def test_a_stale_variant_exam_is_retired(main_tree, tmp_path):
    before, after = _both(main_tree, tmp_path, "variant", stale=[VARIANT])
    assert before["statuses"] == ["DRAFT_PREPARED"]
    assert after["calls"] == [["retire_stale_exam", VARIANT]]


def test_the_lot_tasks_own_exam_is_never_touched_for_its_variant(tmp_path):
    """Only the candidate's exam: the lot task's (already charged or registered)
    exam is never the one retired, closed or re-requested."""
    for scenario in ({"pending": [f"lf/native-registration/{VARIANT}-"], "step": FAILED_T40},
                     {"stale": [LOT_TASK]}, {"retired": [LOT_TASK],
                                             "admission": {"status": "BLOCKED"}}):
        after = _sweep(ROOT, tmp_path, "variant", **scenario)
        assert not any(LOT_TASK in call[1:] for call in after["calls"]), after


# ------------------------------------------------- unchanged

@pytest.mark.parametrize("scenario", [
    {"pending": [f"lf/native-registration/{LOT_TASK}-"], "step": FAILED_T40},
    {"pending": [f"lf/native-registration/{LOT_TASK}-"], "step": None},
    {"pending": [f"lf/native-registration/{LOT_TASK}-"], "retired": [LOT_TASK]},
    {"pending": [f"lf/exam-retire/{LOT_TASK}-"]},
    {"retired": [LOT_TASK], "admission": {"status": "BLOCKED"}},
    {"stale": [LOT_TASK]},
    {},
])
def test_the_lot_task_flow_is_unchanged(main_tree, tmp_path, scenario):
    before, after = _both(main_tree, tmp_path, "lot", **scenario)
    assert before == after


@pytest.mark.parametrize("scenario", [
    {"pending": [f"lf/native-registration/{SUCCESSOR}-"], "step": FAILED_T40},
    {"pending": [f"lf/native-registration/{SUCCESSOR}-"], "retired": [SUCCESSOR, LOT_TASK]},
    {"pending": [f"lf/exam-retire/{LOT_TASK}-"]},
    {"retired": [SUCCESSOR, LOT_TASK], "admission": {"status": "BLOCKED"}},
    {"stale": [SUCCESSOR, LOT_TASK]},
])
def test_a_recovery_successor_stays_out_of_e2(main_tree, tmp_path, scenario):
    """Outside this change: no E2 step for a successor, before or after."""
    before, after = _both(main_tree, tmp_path, "successor", **scenario)
    assert before == after
    assert not any(call[0] in ("rehearsal_retire_step", "retire_stale_exam", "signal_exam_retry")
                   for call in after["calls"])


def test_a_registered_lot_without_a_new_variant_is_skipped_as_before(main_tree, tmp_path):
    before, after = _both(main_tree, tmp_path, "variant", variant=None,
                          pending=[f"lf/native-registration/{VARIANT}-"], step=FAILED_T40)
    assert before == after == {"statuses": [], "outcomes": [], "calls": []}


# ------------------------------------------------- the variant's own budget

def _repo(tmp_path: Path):
    root = tmp_path / "r"
    root.mkdir()
    def git(*args):
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                              text=True).stdout.strip()
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (root / "seed").write_text("0")
    git("add", ".")
    git("commit", "-qm", "seed")
    return root, git


def _publish(root, git, task, n):
    path = root / "pilot" / "holdouts" / f"{task}.oracle.json.age"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(n))
    git("add", ".")
    git("commit", "-qm", f"exam {task} {n}")


def _retire(root, git, task, reason):
    git("checkout", "-qb", f"retire-{task}-{reason[-1]}")
    git("rm", "-q", f"pilot/holdouts/{task}.oracle.json.age")
    git("commit", "-qm", f"[E2] retiro {task}", "-m", stale_exam.REASON_TRAILER + reason)
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", f"retire-{task}-{reason[-1]}", "-m", "train")


def test_the_variant_spends_its_own_budget_with_the_same_rules(tmp_path):
    """Same MAX_REHEARSAL_RETIRES and same-cause stop, counted on the variant's
    exam path; the lot task's budget is a different one."""
    root, git = _repo(tmp_path)
    _publish(root, git, LOT_TASK, 1)
    _retire(root, git, LOT_TASK, "REHEARSAL_FAIL:A")
    _publish(root, git, LOT_TASK, 2)
    _retire(root, git, LOT_TASK, "REHEARSAL_FAIL:B")
    assert stale_exam.retire_decision(root, LOT_TASK, [], "REHEARSAL_FAIL:C") == stale_exam.LOOP_STOPPED
    _publish(root, git, VARIANT, 1)
    assert stale_exam.retire_decision(root, VARIANT, [], "REHEARSAL_FAIL:A") == "RETIRE"
    _retire(root, git, VARIANT, "REHEARSAL_FAIL:A")
    _publish(root, git, VARIANT, 2)
    assert stale_exam.retire_decision(root, VARIANT, [], "REHEARSAL_FAIL:A") == stale_exam.LOOP_STOPPED
    assert stale_exam.retire_decision(root, VARIANT, [], "REHEARSAL_FAIL:B") == "RETIRE"
    _retire(root, git, VARIANT, "REHEARSAL_FAIL:B")
    _publish(root, git, VARIANT, 3)
    assert stale_exam.retire_count(root, VARIANT, []) == stale_exam.MAX_REHEARSAL_RETIRES
    assert stale_exam.retire_decision(root, VARIANT, [], "REHEARSAL_FAIL:C") == stale_exam.LOOP_STOPPED


def test_branch_prefixes_of_lot_and_variant_never_overlap():
    for kind in ("native-registration", "exam-retire"):
        assert not f"lf/{kind}/{VARIANT}-0123456789ab".startswith(f"lf/{kind}/{LOT_TASK}-")
        assert not f"lf/{kind}/{LOT_TASK}-0123456789ab".startswith(f"lf/{kind}/{VARIANT}-")
