"""CHG-0932: a second (and third) owner withdrawal of the same task's exam.

The T32 record becomes a chain of replacements (LF_NATIVE_EXAMINER_DEFECT_V2):
the runs an earlier replacement gave back stay given back, the chain is
built in the re-anchor draft and Policy C recomputes it byte for byte, and a
fourth replacement stops for the owner (EXAM_REPLACEMENT_LIMIT).

Synthetic tasks, hashes and files only (rule 4), except one test that reads
the real T32 record, registration and registry of the sandbox (read-only)
and writes nothing outside tmp_path: no exam is read or written.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot.orchestrator import exam_withdrawal as ew
from pilot.worker_v08 import native_examiner_defect as ned

ROOT = Path(__file__).resolve().parents[2]
TASK, REQUEST = "req1frontend5", "req-1"
H1, H2, H3, H4, H5 = ("1" * 64, "2" * 64, "3" * 64, "4" * 64, "5" * 64)
REF = f"pilot/holdouts/{TASK}.oracle.json.age"
REG_PATH = f"pilot/worker_v08/native_tasks/{TASK}.json"
DEFECT_PATH = f"pilot/worker_v08/examiner_defects/{TASK}.json"
REGISTRATION = {"task_spec": {"task_id": "SBX-T", "max_attempts": 1, "base_head_sha": "e" * 40,
                              "write_path_patterns": ["frontend/src/x.tsx"]},
                "holdout_ref": REF, "template_path": f"pilot/runs/{REQUEST}/templates/{TASK}.task.json",
                "template_sha256": "f" * 64}


def _row(holdout: str, chg: str, runs: list[int], task: str = TASK, request: str = REQUEST) -> dict:
    return {"task": task, "request": request, "holdout_sha256": holdout, "cause": "EXAMEN_NO_DERIVABLE",
            "decision_chg": chg, "approved_by": "owner", "approved_on": "2026-12-11",
            "evidence": {"t40_run": None, "ficha_gaps": ["ficha:errors/E-X/action"],
                         "summary": "Ensayo sintético: la ficha no sostiene un caso."},
            "charged_runs": [{"run_id": r, "proposal_commit_sha": f"{r % 10}" * 40,
                              "task_pack_sha256": "d" * 64} for r in runs]}


ROW1 = _row(H1, "CHG-0991", [11, 12])
ROW2 = _row(H2, "CHG-0992", [21, 22])
ROW3 = _row(H3, "CHG-0993", [31])
ROW4 = _row(H4, "CHG-0994", [41])


def _write(root: Path, rel: str, data) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def _state(root: Path, rows, registered: str, published: str, defect: dict | None) -> None:
    """Main as CP3.6 sees it before a re-anchor: the owner rows, the
    registration bound to ``registered``, a synthetic exam ``published`` and
    the T32 record already on main (if any)."""
    _write(root, ew.REGISTRY, json.dumps({"schema_version": ew.SCHEMA, "withdrawals": list(rows)}))
    _write(root, REG_PATH, ew._canonical(dict(REGISTRATION, holdout_sha256=registered)))
    _write(root, REF, "synthetic ciphertext\n")
    _write(root, f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json",
           json.dumps({"holdout_sha256": published, "holdout_ref": REF}))
    if defect is not None:
        _write(root, DEFECT_PATH, ew.defect_bytes(defect))


def _chain(*links) -> dict:
    return {"schema_version": ew.DEFECT_SCHEMA_V2, "task": TASK, "replacements": list(links)}


# ---------------------------------------------------------------- the Worker reads the chain

def _forgiven(root: Path, record: dict, registered: str) -> dict:
    _write(root, DEFECT_PATH, ew.defect_bytes(record))
    return ned.verified_examiner_defects(root, TASK, {"holdout_sha256": registered})


def test_a_chain_forgives_every_run_while_its_end_is_registered(tmp_path):
    chain = _chain(ew._link(ROW1, H2), ew._link(ROW2, H3))
    assert sorted(_forgiven(tmp_path, chain, H3)) == [11, 12, 21, 22]
    assert _forgiven(tmp_path, chain, H2) == {}           # not the end of the chain
    assert _forgiven(tmp_path, chain, H1) == {}


@pytest.mark.parametrize("links", [
    [ew._link(ROW1, H2), ew._link(ROW3, H4)],                           # broken: 2 -> 3
    [ew._link(ROW1, H2), ew._link(_row(H2, "CHG-0992", [12]), H3)],     # run 12 twice
    [ew._link(ROW1, H2), ew._link(ROW2, H1)],                           # back to an old exam
    [ew._link(ROW1, H2), ew._link(ROW2, H3), ew._link(ROW3, H4), ew._link(ROW4, H5)],  # 4 links
    [],
])
def test_a_malformed_chain_forgives_nothing(tmp_path, links):
    end = links[-1]["current_holdout_sha256"] if links else H2
    assert _forgiven(tmp_path, _chain(*links), end) == {}


def test_a_v1_record_is_read_as_before(tmp_path):
    assert sorted(_forgiven(tmp_path, ew._defect(ROW1, H2), H2)) == [11, 12]
    assert _forgiven(tmp_path, ew._defect(ROW1, H2), H1) == {}


def test_the_attempt_gate_counts_runs_of_every_replacement(tmp_path):
    """Four charged runs (two replacements) are all given back: the next
    attempt of the task is the first one."""
    sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
    import native_run_history as history
    _write(tmp_path, DEFECT_PATH, ew.defect_bytes(_chain(ew._link(ROW1, H2), ew._link(ROW2, H3))))
    real = ned.verified_examiner_defects
    runs = [{"id": i, "event": "workflow_run", "head_branch": "main", "run_attempt": 1, "status": "completed",
             "conclusion": "failure", "display_title": f"lf-native-auto-lf/native-proposal/{TASK}-{str(i % 10) * 40}"}
            for i in (11, 12, 21, 22)]
    runs.append({"id": 400, "event": "workflow_run", "head_branch": "main", "run_attempt": 1,
                 "status": "in_progress", "conclusion": None,
                 "display_title": f"lf-native-auto-lf/native-proposal/{TASK}-{'f' * 40}"})
    proof = lambda base, token, run_id: {"task_id": TASK, "attempt": 1, "run_id": run_id,
                                         "task_pack_sha256": "d" * 64}
    with patch.object(history, "_api", return_value={"total_count": len(runs), "workflow_runs": runs}), \
         patch.object(history, "_artifact_json", side_effect=proof), \
         patch("native_route_defect.verified_migration", return_value=None), \
         patch("native_examiner_defect.verified_examiner_defects",
               side_effect=lambda control, task, record: real(tmp_path, task, {"holdout_sha256": H3})):
        attempt = history.admit_attempt(
            repository="paulozterra/lf-programming-sandbox", token="offline", task=TASK, attempt=None,
            run_id=400, run_attempt=1, sha="f" * 40, output=tmp_path / "h.json", event="workflow_run",
            proposal_branch="lf/native-proposal/" + TASK)
    assert attempt == 1


# ------------------------------------------------- the re-anchor draft builds it, Policy C checks it

def test_the_first_replacement_keeps_the_v1_record_byte_for_byte(tmp_path):
    _state(tmp_path, [ROW1], registered=H1, published=H2, defect=None)
    files = ew.reanchor_files(tmp_path, REQUEST, TASK)
    assert files[DEFECT_PATH] == ew.defect_bytes(ew._defect(ROW1, H2))
    assert json.loads(files[DEFECT_PATH])["schema_version"] == ew.DEFECT_SCHEMA


def test_the_second_replacement_converts_v1_into_the_first_link(tmp_path):
    _state(tmp_path, [ROW1, ROW2], registered=H2, published=H3, defect=ew._defect(ROW1, H2))
    files = ew.reanchor_files(tmp_path, REQUEST, TASK)
    record = json.loads(files[DEFECT_PATH])
    assert record == _chain(ew._link(ROW1, H2), ew._link(ROW2, H3))
    assert json.loads(files[REG_PATH])["holdout_sha256"] == H3
    ew.verify_reanchor(tmp_path, TASK, files)                      # Policy C: same bytes
    for wrong in (ew.defect_bytes(ew._defect(ROW2, H3)),          # V1 overwritten: runs 11/12 lost
                  ew.defect_bytes(_chain(ew._link(ROW2, H3))),     # first link dropped
                  files[DEFECT_PATH].replace(b"  ", b"   ", 1)):   # not the computed bytes
        with pytest.raises(ValueError, match="EXAM_REANCHOR_UNVERIFIED:DEFECT_RECORD"):
            ew.verify_reanchor(tmp_path, TASK, dict(files, **{DEFECT_PATH: wrong}))


def test_the_third_replacement_extends_the_chain(tmp_path):
    _state(tmp_path, [ROW1, ROW2, ROW3], registered=H3, published=H4,
           defect=_chain(ew._link(ROW1, H2), ew._link(ROW2, H3)))
    files = ew.reanchor_files(tmp_path, REQUEST, TASK)
    assert json.loads(files[DEFECT_PATH]) == _chain(ew._link(ROW1, H2), ew._link(ROW2, H3), ew._link(ROW3, H4))
    ew.verify_reanchor(tmp_path, TASK, files)


def test_a_fourth_replacement_stops_for_the_owner(tmp_path):
    _state(tmp_path, [ROW1, ROW2, ROW3, ROW4], registered=H4, published=H5,
           defect=_chain(ew._link(ROW1, H2), ew._link(ROW2, H3), ew._link(ROW3, H4)))
    with pytest.raises(ValueError, match=f"^{ew.REPLACEMENT_LIMIT}$"):
        ew.reanchor_files(tmp_path, REQUEST, TASK)
    files = {REG_PATH: ew._canonical(dict(REGISTRATION, holdout_sha256=H5)),
             DEFECT_PATH: ew.defect_bytes(_chain(ew._link(ROW2, H3), ew._link(ROW3, H4), ew._link(ROW4, H5)))}
    with pytest.raises(ValueError, match="EXAM_REANCHOR_UNVERIFIED:EXAM_REPLACEMENT_LIMIT"):
        ew.verify_reanchor(tmp_path, TASK, files)


@pytest.mark.parametrize("defect", [
    dict(ew._defect(ROW1, H2), reason="otro motivo"),                     # not what the owner row computes
    dict(ew._defect(ROW1, H2), forgiven=[ROW1["charged_runs"][0]]),       # not the row's runs
    ew._defect(_row(H5, "CHG-0995", [51]), H2),                            # no owner row for it
    ew._defect(ROW1, H4),                                                  # ends elsewhere
    {"schema_version": ew.DEFECT_SCHEMA, "task": TASK},                    # malformed
])
def test_any_other_existing_record_still_stops_for_the_owner(tmp_path, defect):
    _state(tmp_path, [ROW1, ROW2], registered=H2, published=H3, defect=defect)
    with pytest.raises(ValueError, match=f"^{ew.DEFECT_EXISTS}$"):
        ew.reanchor_files(tmp_path, REQUEST, TASK)


def test_a_link_from_another_requests_row_stops_for_the_owner(tmp_path):
    other = _row(H1, "CHG-0991", [11, 12], request="req-2")
    _state(tmp_path, [other, ROW2], registered=H2, published=H3, defect=ew._defect(other, H2))
    with pytest.raises(ValueError, match=f"^{ew.DEFECT_EXISTS}$"):
        ew.reanchor_files(tmp_path, REQUEST, TASK)


def test_the_new_exam_cannot_be_an_exam_of_the_chain(tmp_path):
    _state(tmp_path, [ROW1, ROW2], registered=H2, published=H1, defect=ew._defect(ROW1, H2))
    with pytest.raises(ValueError, match="EXAM_REANCHOR_UNVERIFIED:CHAIN"):
        ew.reanchor_files(tmp_path, REQUEST, TASK)


def test_worker_and_withdrawal_share_the_limit_and_schemas():
    assert ew.MAX_REPLACEMENTS == ned.MAX_REPLACEMENTS == 3
    assert (ew.DEFECT_SCHEMA, ew.DEFECT_SCHEMA_V2) == (ned.SCHEMA, ned.SCHEMA_V2)


def test_a_full_three_link_chain_fits_the_worker_size_limit(tmp_path):
    big = lambda h, chg, base: dict(_row(h, chg, [base + 1, base + 2, base + 3]),
                                    evidence={"t40_run": None, "ficha_gaps": ["ficha:x"], "summary": "x" * 400})
    chain = _chain(ew._link(big(H1, "CHG-0991", 10), H2), ew._link(big(H2, "CHG-0992", 20), H3),
                   ew._link(big(H3, "CHG-0993", 30), H4))
    assert len(ew.defect_bytes(chain)) <= ned.MAX_BYTES[ned.SCHEMA_V2]
    assert len(_forgiven(tmp_path, chain, H4)) == 9


# ------------------------------------------------- the real sandbox state, read-only

REAL_TASK, REAL_REQUEST = "req1226frontend5", "req-1226"


def test_the_real_v1_record_becomes_the_first_link_and_policy_c_agrees(tmp_path):
    """The real T32 record of the first replacement, its owner row and the
    registration, copied read-only into tmp_path; a synthetic second owner
    row for the exam the registration binds and a synthetic new exam. The
    re-anchor draft converts the real V1 record into the first link, Policy
    C recomputes the same bytes, and every run of both rows is forgiven."""
    real = {rel: (ROOT / rel).read_bytes() for rel in (
        ew.REGISTRY, ew.registration_path(ROOT, REAL_TASK), f"{ew.DEFECTS}/{REAL_TASK}.json")}
    v1 = json.loads(real[f"{ew.DEFECTS}/{REAL_TASK}.json"])
    if v1.get("schema_version") != ew.DEFECT_SCHEMA:
        pytest.skip("the real record is no longer the V1 of the first replacement")
    registered = json.loads(real[ew.registration_path(ROOT, REAL_TASK)])["holdout_sha256"]
    rows = [r for r in json.loads(real[ew.REGISTRY])["withdrawals"] if r["task"] == REAL_TASK]
    owned = [r for r in rows if r["holdout_sha256"] == registered]
    # The real second owner row once it is on main (CHG-0933); a synthetic one before.
    second = owned[-1] if owned else dict(_row(registered, "CHG-0998", [990000001, 990000002],
                                                 task=REAL_TASK, request=REAL_REQUEST))
    second_runs = [r["run_id"] for r in second["charged_runs"]]
    new_exam = "9" * 64
    for rel, raw in real.items():
        _write(tmp_path, rel, raw)
    registry = json.loads(real[ew.REGISTRY])
    if not owned:
        registry["withdrawals"].append(second)
    _write(tmp_path, ew.REGISTRY, json.dumps(registry))
    ref = f"pilot/holdouts/{REAL_TASK}.oracle.json.age"
    _write(tmp_path, ref, "synthetic ciphertext, not an exam\n")
    _write(tmp_path, f"pilot/runs/{REAL_REQUEST}/claude_meta/{REAL_TASK}.json",
           json.dumps({"holdout_sha256": new_exam, "holdout_ref": ref}))

    files = ew.reanchor_files(tmp_path, REAL_REQUEST, REAL_TASK)
    defect_rel = f"{ew.DEFECTS}/{REAL_TASK}.json"
    record = json.loads(files[defect_rel])
    first = {k: v1[k] for k in ("superseded_holdout_sha256", "current_holdout_sha256", "forgiven", "reason")}
    assert record["schema_version"] == ew.DEFECT_SCHEMA_V2
    assert record["replacements"] == [first, ew._link(second, new_exam)]
    ew.verify_reanchor(tmp_path, REAL_TASK, files)
    with pytest.raises(ValueError, match="DEFECT_RECORD"):
        ew.verify_reanchor(tmp_path, REAL_TASK, dict(files, **{defect_rel: ew.defect_bytes(ew._defect(second, new_exam))}))
    _write(tmp_path, defect_rel, files[defect_rel])
    forgiven = ned.verified_examiner_defects(tmp_path, REAL_TASK, json.loads(files[ew.registration_path(ROOT, REAL_TASK)]))
    assert sorted(forgiven) == sorted([r["run_id"] for r in v1["forgiven"]] + second_runs)
    assert {rel: (ROOT / rel).read_bytes() for rel in real} == real          # read-only
