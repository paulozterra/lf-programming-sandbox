"""CHG-0919 (part D of "ficha lista para programar"): owner withdrawal of an
exam that is not derivable from the ficha and restitution of its attempts,
through E2 and T32. Synthetic tasks, hashes and files only (rule 4)."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from pilot.orchestrator import exam_withdrawal as ew
from pilot.orchestrator import stale_exam

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
from native_examiner_defect import verified_examiner_defects  # noqa: E402

TASK, REQUEST = "req1frontend5", "req-1"
OLD, NEW = "a" * 64, "b" * 64
RUNS = [{"run_id": 11, "proposal_commit_sha": "1" * 40, "task_pack_sha256": "c" * 64},
        {"run_id": 12, "proposal_commit_sha": "2" * 40, "task_pack_sha256": "d" * 64}]
ROW = {"task": TASK, "request": REQUEST, "holdout_sha256": OLD, "cause": "EXAMEN_NO_DERIVABLE",
       "decision_chg": "CHG-0999", "approved_by": "owner", "approved_on": "2026-12-10",
       "evidence": {"t40_run": None, "ficha_gaps": ["ficha:errors/E-X/action"],
                    "summary": "Revisión del owner: 3 de 4 casos exigen lo que la ficha no define."},
       "charged_runs": RUNS}


def _registry(rows):
    return json.dumps({"schema_version": ew.SCHEMA, "withdrawals": rows})


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")


def _meta(root: Path, sha: str):
    _write(root, f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json", json.dumps({"holdout_sha256": sha}))


def _exam(root: Path, sha=OLD, rows=(ROW,)):
    _write(root, f"pilot/holdouts/{TASK}.oracle.json.age", "synthetic ciphertext\n")
    _meta(root, sha)
    _write(root, ew.REGISTRY, _registry(list(rows)))


# ------------------------------------------------------------------ registry

def test_the_repository_registry_is_valid_and_owner_only():
    # It started empty (CHG-0919); owner rows are added later, each by its own CHG
    # (CHG-0923: req1226frontend5). load() is strict, so any invalid row fails here.
    rows = ew.load(ROOT)
    assert isinstance(rows, list)
    assert all(r["approved_by"] == "owner" and r["cause"] == ew.CAUSE for r in rows)


def test_a_valid_row_parses():
    assert ew.parse(_registry([ROW])) == [ROW]


@pytest.mark.parametrize("change", [
    {"cause": "OTRA"}, {"approved_by": "coordinator"}, {"decision_chg": "CHG-12"},
    {"holdout_sha256": "x"}, {"approved_on": "2026-13-01"}, {"request": "req-0"},
    {"charged_runs": []}, {"charged_runs": RUNS + RUNS[:1]}, {"charged_runs": [dict(RUNS[0], run_id=0)]},
    {"evidence": dict(ROW["evidence"], summary="ver https://example.invalid")},
    {"evidence": dict(ROW["evidence"], ficha_gaps=["errors/x"])},
    {"evidence": dict(ROW["evidence"], extra=1)}, {"extra": 1}])
def test_a_malformed_row_is_invalid(change):
    with pytest.raises(ValueError, match=ew.INVALID):
        ew.parse(_registry([{**ROW, **change}]))


def test_the_same_exam_twice_is_invalid_and_the_registry_is_append_only():
    with pytest.raises(ValueError, match=ew.INVALID):
        ew.parse(_registry([ROW, ROW]))
    other = {**ROW, "holdout_sha256": NEW}
    assert ew.append_only([ROW], [ROW, other])
    assert not ew.append_only([ROW, other], [ROW])
    assert not ew.append_only([ROW], [dict(ROW, approved_on="2026-12-11")])


# ------------------------------------------------------------------ retire (E2)

def test_the_owner_reason_is_a_recorded_e2_cause():
    assert stale_exam.REASON.fullmatch("OWNER_UNDERIVABLE:CHG-0999")
    assert not stale_exam.REASON.fullmatch("OWNER_UNDERIVABLE:anything")
    assert stale_exam.REASON.fullmatch("REHEARSAL_FAIL:EXAM_CASE_UNDERIVABLE:exit=64:SIN_DERIVACION")


def test_cp36_retires_only_the_withdrawn_exam_while_it_is_published(tmp_path):
    _exam(tmp_path)
    assert ew.pending_retire(tmp_path, REQUEST, TASK) == "OWNER_UNDERIVABLE:CHG-0999"
    _meta(tmp_path, NEW)                                   # another exam is published now
    assert ew.pending_retire(tmp_path, REQUEST, TASK) is None
    _meta(tmp_path, OLD)
    assert ew.pending_retire(tmp_path, "req-2", TASK) is None
    (tmp_path / f"pilot/holdouts/{TASK}.oracle.json.age").unlink()   # already retired
    assert ew.pending_retire(tmp_path, REQUEST, TASK) is None


def test_policy_c_needs_the_owner_row_for_that_exam_and_cause(tmp_path):
    _exam(tmp_path)
    ok = ["[E2] retiro\n\nLF-E2-Reason: OWNER_UNDERIVABLE:CHG-0999\n"]
    assert ew.owner_retire_allowed(tmp_path, REQUEST, TASK, ok)
    assert not ew.owner_retire_allowed(tmp_path, REQUEST, TASK, ["LF-E2-Reason: OWNER_UNDERIVABLE:CHG-0998"])
    assert not ew.owner_retire_allowed(tmp_path, REQUEST, TASK, ["LF-E2-Reason: REHEARSAL_FAIL:X"])
    assert not ew.owner_retire_allowed(tmp_path, REQUEST, TASK, ok + ["LF-E2-Reason: OWNER_UNDERIVABLE:CHG-0998"])
    _meta(tmp_path, NEW)
    assert not ew.owner_retire_allowed(tmp_path, REQUEST, TASK, ok)
    _meta(tmp_path, OLD)
    _write(tmp_path, ew.REGISTRY, "{")
    assert not ew.owner_retire_allowed(tmp_path, REQUEST, TASK, ok)


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _commit(repo, message):
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
         "--allow-empty", "-m", message)


def test_an_owner_withdrawal_does_not_spend_the_rehearsal_retire_budget(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _exam(tmp_path)
    _commit(tmp_path, "publish")
    (tmp_path / f"pilot/holdouts/{TASK}.oracle.json.age").unlink()
    _commit(tmp_path, "[E2] retiro\n\nLF-E2-Reason: OWNER_UNDERIVABLE:CHG-0999")
    assert stale_exam.rehearsal_retirements(tmp_path, TASK, []) == []
    _write(tmp_path, f"pilot/holdouts/{TASK}.oracle.json.age", "synthetic ciphertext 2\n")
    _commit(tmp_path, "publish again")
    (tmp_path / f"pilot/holdouts/{TASK}.oracle.json.age").unlink()
    _commit(tmp_path, "[E2] retiro\n\nLF-E2-Reason: REHEARSAL_FAIL:X")
    assert len(stale_exam.rehearsal_retirements(tmp_path, TASK, [])) == 1


# ------------------------------------------------------------------ forgive (T32)

def _registration(root: Path, sha: str):
    from pilot.config.project_config import storage_path
    file = storage_path("registrations_root", root=root) / (TASK + ".json")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"holdout_sha256": sha}), "utf-8")
    return {"holdout_sha256": sha}


def test_forgive_waits_for_the_new_exam_and_t32_honours_it_only_then(tmp_path):
    _exam(tmp_path)
    _registration(tmp_path, OLD)
    with pytest.raises(ValueError, match=ew.NOT_REANCHORED):
        ew.forgive_record(tmp_path, TASK)
    _meta(tmp_path, NEW)
    record = _registration(tmp_path, NEW)
    out = ew.forgive_record(tmp_path, TASK)
    assert out["superseded_holdout_sha256"] == OLD and out["current_holdout_sha256"] == NEW
    assert out["reason"].startswith("EXAMEN_NO_DERIVABLE:CHG-0999: ")
    _write(tmp_path, f"pilot/worker_v08/examiner_defects/{TASK}.json", json.dumps(out))
    assert sorted(verified_examiner_defects(tmp_path, TASK, record)) == [11, 12]
    assert verified_examiner_defects(tmp_path, TASK, {"holdout_sha256": OLD}) == {}


def test_forgive_needs_a_row_and_a_matching_published_exam(tmp_path):
    _write(tmp_path, ew.REGISTRY, _registry([]))
    with pytest.raises(ValueError, match=ew.NOT_FOUND):
        ew.forgive_record(tmp_path, TASK)
    _exam(tmp_path, sha=OLD)
    _registration(tmp_path, NEW)          # registration moved, but meta still names the old exam
    with pytest.raises(ValueError, match=ew.NOT_REANCHORED):
        ew.forgive_record(tmp_path, TASK)


def test_the_record_fits_t32_and_copies_only_the_charged_runs(tmp_path):
    _exam(tmp_path, sha=NEW, rows=[ROW])
    _registration(tmp_path, NEW)
    out = ew.forgive_record(tmp_path, TASK)
    assert set(out) == {"schema_version", "task", "superseded_holdout_sha256", "current_holdout_sha256",
                        "forgiven", "reason"}
    assert out["forgiven"] == RUNS and out["forgiven"] is not RUNS
    assert len(json.dumps(out, ensure_ascii=False, indent=2).encode()) <= 4096
    assert copy.deepcopy(ROW)["charged_runs"] == RUNS


def test_policy_c_and_cp36_use_the_owner_path():
    import inspect
    sys.path.insert(0, str(ROOT / "pilot"))
    import auto_integrate as ai
    assert "owner_retire_allowed" in inspect.getsource(ai.verify_exam_retire)
    text = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    assert "pending_retire(ROOT, request, task)" in text
