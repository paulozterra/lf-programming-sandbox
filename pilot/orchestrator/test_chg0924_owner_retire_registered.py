"""CHG-0924: the owner's withdrawal of a published exam (CHG-0919) reaches a lot
that is already registered.

req1226frontend5 showed the gap: its exam charged two attempts, so the lot was
registered; without base drift ``registration_variant`` returns None and the
sweep's ``continue`` ran before the owner check. Synthetic tasks, hashes and
files only (rule 4); the real lot is covered read-only by the rehearsal.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from unittest.mock import patch

from pilot.orchestrator import chain_lots
from pilot.orchestrator import exam_withdrawal as ew

ROOT = Path(__file__).resolve().parents[2]
TASK, REQUEST, LOT = "req1frontend5", "req-1", "L1"
OLD, NEW = "a" * 64, "b" * 64
HEAD = "c" * 40
ROW = {"task": TASK, "request": REQUEST, "holdout_sha256": OLD, "cause": "EXAMEN_NO_DERIVABLE",
       "decision_chg": "CHG-0999", "approved_by": "owner", "approved_on": "2026-12-10",
       "evidence": {"t40_run": None, "ficha_gaps": ["ficha:errors/E-X/action"],
                    "summary": "Revisión del owner: la ficha no define lo que exige el examen."},
       "charged_runs": [{"run_id": 11, "proposal_commit_sha": "1" * 40,
                         "task_pack_sha256": "d" * 64}]}
LOTS = {"lots": [{"id": LOT, "area": "FRONTEND", "depends_on": []}]}
BINDINGS = {LOT: {"task_name": TASK, "lot_id": LOT,
                  "template_path": f"pilot/runs/{REQUEST}/templates/{TASK}.task.json",
                  "holdout_metadata_path": f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json"}}


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")


def _published(root: Path, sha: str = OLD, rows=(ROW,)) -> None:
    _write(root, f"pilot/holdouts/{TASK}.oracle.json.age", "synthetic ciphertext\n")
    _write(root, f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json", json.dumps({"holdout_sha256": sha}))
    _write(root, ew.REGISTRY, json.dumps({"schema_version": ew.SCHEMA, "withdrawals": list(rows)}))


def _sweep(root: Path, *, registered: bool = True, variant=None, recoveries=None,
           pending_retire_pr: bool = False, pending_integration=()):
    """One sweep of process_one_plan over a single ready lot. Returns the
    outcomes, the E2 retires asked for and whether the variant filter ran."""
    registrations = root / "registrations"
    registrations.mkdir(exist_ok=True)
    if registered:
        (registrations / (TASK + ".json")).write_text("{}", "utf-8")
    retires, variants = [], []

    def retire(request, task, head, reason=None):
        retires.append((request, task, head, reason))
        return {"status": "EXAM_RETIRE_PR_OPENED", "reason": reason}

    def variant_of(_root, task, _template, _diff):
        variants.append(task)
        return variant

    def draft(prefix):
        return pending_retire_pr and prefix == f"lf/exam-retire/{TASK}-"

    with patch.object(chain_lots, "ROOT", root), \
         patch.object(chain_lots, "request_state", return_value="OPEN"), \
         patch.object(chain_lots, "completed_lots", return_value={}), \
         patch.object(chain_lots, "lot_recoveries", return_value=recoveries or {}), \
         patch.object(chain_lots, "schedule_recovery", return_value=False), \
         patch.object(chain_lots, "s2_lot_verdicts", return_value=[]), \
         patch.object(chain_lots, "complete_registered_exam_requests", return_value=[]), \
         patch.object(chain_lots, "request_all_lot_exams", return_value=[]), \
         patch.object(chain_lots, "failed_lots", return_value={}), \
         patch.object(chain_lots, "progress", return_value={"stage": "LOTS_PLANNED",
                                                            "ready_lot_ids": [LOT]}), \
         patch.object(chain_lots, "storage_path",
                      side_effect=lambda _kind, *parts, root=None: registrations.joinpath(*parts)), \
         patch.object(chain_lots, "open_integration_branches", return_value=[]), \
         patch.object(chain_lots, "pending_lot_integrations",
                      return_value=list(pending_integration)), \
         patch.object(chain_lots, "registration_variant", side_effect=variant_of), \
         patch.object(chain_lots, "pending_draft", side_effect=draft), \
         patch.object(chain_lots, "retire_stale_exam", side_effect=retire), \
         patch.object(chain_lots, "close_failed_old_registration_drafts", return_value=[]):
        outcomes = chain_lots.process_one_plan(
            REQUEST, LOTS, {"stage": "LOTS_PLANNED"}, BINDINGS, HEAD, "TRAIN", True,
            None, None, [])
    return outcomes, retires, variants


# ------------------------------------------------------------------ the gap

def test_a_registered_lot_without_drift_gets_the_owner_retire(tmp_path):
    """req1226frontend5's case: registered, no base drift, exam still published."""
    _published(tmp_path)
    outcomes, retires, _ = _sweep(tmp_path)
    assert retires == [(REQUEST, TASK, HEAD, "OWNER_UNDERIVABLE:CHG-0999")]
    assert outcomes == [{"request": REQUEST, "lot_id": LOT, "status": "EXAM_RETIRE_PR_OPENED",
                         "reason": "OWNER_UNDERIVABLE:CHG-0999"}]


def test_an_unregistered_lot_still_gets_the_owner_retire(tmp_path):
    """What CHG-0919 already covered keeps working."""
    _published(tmp_path)
    _, retires, variants = _sweep(tmp_path, registered=False)
    assert retires == [(REQUEST, TASK, HEAD, "OWNER_UNDERIVABLE:CHG-0999")]
    assert variants == []


# ------------------------------------------------------------------ (a) idempotent

def test_after_the_e2_merges_the_sweep_never_proposes_it_again(tmp_path):
    _published(tmp_path)
    (tmp_path / f"pilot/holdouts/{TASK}.oracle.json.age").unlink()      # E2 integrated
    outcomes, retires, variants = _sweep(tmp_path)
    assert retires == [] and outcomes == [] and variants == [TASK]


def test_once_the_new_exam_is_published_the_sweep_never_retires_it(tmp_path):
    _published(tmp_path, sha=NEW)                                       # derived exam
    outcomes, retires, _ = _sweep(tmp_path)
    assert retires == [] and outcomes == []


def test_an_open_retire_pr_is_not_opened_twice(tmp_path):
    _published(tmp_path)
    outcomes, retires, _ = _sweep(tmp_path, pending_retire_pr=True)
    assert retires == [] and outcomes == []


# ------------------------------------------------------------------ (b) no effect elsewhere

def test_a_registered_lot_without_a_row_leaves_by_the_variant_filter_as_today(tmp_path):
    _published(tmp_path, rows=())
    outcomes, retires, variants = _sweep(tmp_path)
    assert (outcomes, retires, variants) == ([], [], [TASK])


def test_a_row_for_another_exam_or_request_changes_nothing(tmp_path):
    other = dict(ROW, holdout_sha256=NEW)
    _published(tmp_path, rows=(other,))
    assert _sweep(tmp_path)[:2] == ([], [])
    _published(tmp_path, rows=(dict(ROW, request="req-2"),))
    assert _sweep(tmp_path)[:2] == ([], [])


def test_a_lot_in_recovery_is_left_to_its_successor(tmp_path):
    _published(tmp_path)
    registrations = tmp_path / "registrations"
    registrations.mkdir()
    (registrations / "req1frontend52.json").write_text("{}", "utf-8")    # successor registered
    _, retires, _ = _sweep(tmp_path, recoveries={LOT: {"successor_task": "req1frontend52"}})
    assert retires == []          # the successor has its own exam; the row names the original


def test_a_pass_waiting_for_integration_is_never_retired(tmp_path):
    _published(tmp_path)
    outcomes, retires, variants = _sweep(tmp_path, pending_integration=["lf/native-integration/x"])
    assert retires == [] and variants == []
    assert outcomes[0]["status"] == "LOT_PASS_PENDING_INTEGRATION"


def test_an_invalid_registry_is_reported_not_retired(tmp_path):
    _published(tmp_path)
    _write(tmp_path, ew.REGISTRY, "{not json")
    outcomes, retires, _ = _sweep(tmp_path)
    assert retires == []
    assert outcomes == [{"request": REQUEST, "lot_id": LOT, "status": ew.INVALID}]


# ------------------------------------------------------------------ (c) structure

def _ready_loop() -> list[ast.stmt]:
    tree = ast.parse((ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8"))
    plan = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "process_one_plan")
    return next(n for n in ast.walk(plan) if isinstance(n, ast.For)
                and ast.unparse(n.iter) == "result['ready_lot_ids']").body


def test_the_owner_check_runs_before_the_variant_filter():
    """Fails if the owner check goes back behind ``if candidate is None: continue``."""
    body = _ready_loop()
    owner = [i for i, n in enumerate(body) if "owner_withdrawal_step(" in ast.unparse(n)]
    variant_filter = [i for i, n in enumerate(body) if isinstance(n, ast.If)
                      and ast.unparse(n.test) == "candidate is None"
                      and any(isinstance(s, ast.Continue) for s in n.body)]
    assert len(owner) == 1 and len(variant_filter) == 1
    assert owner[0] < variant_filter[0]
    # Nothing between the start of the loop body and the owner check skips the lot
    # except the recovery/registered branches that already end in their own continue.
    assert not any("pending_retire(" in ast.unparse(n) for n in body)


def test_the_step_is_the_only_place_the_sweep_reads_the_owner_registry():
    source = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    assert source.count("pending_retire(ROOT, request, task)") == 1
    tree = ast.parse(source)
    step = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "owner_withdrawal_step")
    assert "pending_retire(ROOT, request, task)" in ast.unparse(step)
