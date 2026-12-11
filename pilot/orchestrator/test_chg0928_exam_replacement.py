"""CHG-0928: replacing the exam of a registered lot is one governed operation.

The only authorization is an owner row on trusted main (the control checkout)
for the exam the registration binds, once the E2 removed it from main. The
T40 of the PR that publishes the new exam rehearses it with the registration
the re-anchor draft will write (``replacement_registration``); the draft and
Policy C compute the same bytes (strict parity, checked here in the CI). H2:
the route never adds ``exam-retry`` to a blocked request or while the
examiner's exam PR is open. H3: the draft is not opened, and Policy C does not
accept one, until the attempt proofs of the runs it gives back match the row.

Synthetic tasks, hashes and files only (rule 4): no exam is read or written.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot import auto_integrate as ai
from pilot.orchestrator import chain_lots
from pilot.orchestrator import exam_withdrawal as ew
from pilot.orchestrator.test_chg0925_owner_reanchor import (
    DEFECT_PATH, NEW, OLD, REF, REG_PATH, REGISTRATION, REQUEST, ROW, TASK, _Api, _pr, _write)

META = f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json"
REFERENCE = f"pilot/holdouts/{TASK}.reference.json.age"
FAKE = dict(ROW, decision_chg="CHG-0998")


def _main(root: Path, *, rows=(ROW,), exam: str | None = None, registered: str = OLD) -> Path:
    """Trusted main (the control checkout) after the E2: the owner row, the
    registration bound to the withdrawn exam, and no exam (unless ``exam``)."""
    _write(root, ew.REGISTRY, json.dumps({"schema_version": ew.SCHEMA, "withdrawals": list(rows)}))
    _write(root, REG_PATH, ew._canonical(dict(REGISTRATION, holdout_sha256=registered)))
    if exam is not None:
        _publish(root, exam)
    return root


def _publish(root: Path, sha: str, *, skip: str | None = None) -> None:
    """The examiner's exam PR: ciphertext, reference and public metadata
    (synthetic files; the metadata names the new exam's hash)."""
    for rel in (REF, REFERENCE):
        if rel != skip:
            _write(root, rel, "synthetic ciphertext\n")
    if skip != META:
        _write(root, META, json.dumps({"holdout_sha256": sha, "holdout_ref": REF}))


def _pr_tree(main: Path, tmp: Path, **kw) -> Path:
    """The PR tree: main plus the published exam (``kw`` for variants)."""
    data = tmp / "data"
    shutil.copytree(main, data)
    _publish(data, kw.pop("sha", NEW), **kw)
    return data


# ------------------------------------------------------------------ authorization

def test_main_authorizes_the_replacement_the_draft_will_write(tmp_path):
    main = _main(tmp_path / "main")
    data = _pr_tree(main, tmp_path)
    simulated = ew.replacement_registration(main, data, TASK)
    assert simulated is not None
    record = json.loads(simulated)
    assert record == dict(REGISTRATION, holdout_sha256=NEW)
    assert simulated == ew._canonical(record)


def test_strict_parity_t40_draft_and_policy_c(tmp_path):
    """The registration T40 rehearses == the draft's == what Policy C
    recomputes on main once the exam is merged."""
    main = _main(tmp_path / "main")
    data = _pr_tree(main, tmp_path)
    simulated = ew.replacement_registration(main, data, TASK)
    merged = data                                     # main once the exam PR is merged
    files = ew.reanchor_files(merged, REQUEST, TASK)
    assert files[REG_PATH] == simulated
    ew.verify_reanchor(merged, TASK, files)            # Policy C's recomputation
    paths = sorted(files) + ["standards/changes/CHG-0999.json", "standards/CAMBIOS.md"]
    with patch.object(ai, "_content", side_effect=lambda api, path, head: files[path]), \
         patch("pilot.orchestrator.exam_withdrawal.charged_proofs_for"), \
         patch.object(ai, "__file__", str(merged / "pilot" / "auto_integrate.py")):
        ai.verify_exam_reanchor(_Api({}), _pr(), paths)          # trusted root = merged main


def test_a_row_only_in_the_pr_tree_never_authorizes(tmp_path):
    """Condition 1: authorization is read from main, never from the PR tree."""
    main = _main(tmp_path / "main", rows=())
    data = _pr_tree(main, tmp_path)
    _write(data, ew.REGISTRY, json.dumps({"schema_version": ew.SCHEMA, "withdrawals": [ROW]}))
    assert [r["task"] for r in ew.load(data)] == [TASK]                # the PR brings a row
    assert ew.replacement_registration(main, data, TASK) is None       # main has none


def test_a_row_modified_in_the_pr_tree_never_authorizes(tmp_path):
    other = dict(ROW, holdout_sha256="9" * 64)          # main withdraws another exam
    main = _main(tmp_path / "main", rows=(other,))
    data = _pr_tree(main, tmp_path)
    _write(data, ew.REGISTRY, json.dumps({"schema_version": ew.SCHEMA, "withdrawals": [ROW]}))
    assert ew.replacement_registration(main, data, TASK) is None


@pytest.mark.parametrize("variant", ["exam_still_on_main", "registration_changed", "no_reference",
                                     "no_ciphertext", "no_meta", "same_exam", "other_task",
                                     "already_reanchored"])
def test_every_other_case_keeps_the_registration_as_it_is(tmp_path, variant):
    main = _main(tmp_path / "main", exam=OLD if variant == "exam_still_on_main" else None,
                 registered=NEW if variant == "already_reanchored" else OLD)
    kw = {"no_reference": {"skip": REFERENCE}, "no_ciphertext": {"skip": REF},
          "no_meta": {"skip": META}, "same_exam": {"sha": OLD}}.get(variant, {})
    data = _pr_tree(main, tmp_path, **kw)
    if variant == "registration_changed":
        _write(data, REG_PATH, ew._canonical(dict(REGISTRATION, objective_note="x")))
    task = "req1frontend6" if variant == "other_task" else TASK
    assert ew.replacement_registration(main, data, task) is None


def test_t40_uses_the_authorized_registration_and_marks_it():
    from pilot.worker_v08 import exam_rehearsal as rh
    source = Path(rh.__file__).read_text("utf-8")
    body = source[source.index("def rehearse("):]
    assert "simulated = replacement_registration(control, data, task)" in body
    # the simulation is decided before any decrypt and only with control's view
    assert body.index("replacement_registration(control, data, task)") < body.index("decrypt_private(")
    assert rh.REANCHOR_NOTE == " reanchor=simulado"


# ------------------------------------------------------------------ H2

def _signal(labels, exam_pr=False):
    calls = []
    rows = [{"number": 7, "state": "open", "title": "EXAM_REQUEST: " + TASK,
             "labels": [{"name": n} for n in labels]}]

    def run(*argv, **_kw):
        calls.append(argv)
        if argv[:3] == ("gh", "pr", "list"):
            return json.dumps([{"headRefName": f"exam/{TASK}"}] if exam_pr else [])
        return ""
    with patch.object(chain_lots, "listed_exam_requests", return_value=rows), \
         patch.object(chain_lots, "require_open", return_value=None), \
         patch.object(chain_lots, "run", side_effect=run):
        result = chain_lots.signal_exam_retry(TASK, REQUEST)
    return result, [c for c in calls if c[:3] == ("gh", "issue", "edit")]


def test_h2_never_labels_a_blocked_request_or_while_the_exam_pr_is_open():
    assert _signal(["exam-request", "examiner-blocked"]) == ("EXAM_RETRY_EXAMINER_BLOCKED", [])
    assert _signal(["exam-request"], exam_pr=True) == ("EXAM_RETRY_EXAM_PR_OPEN", [])
    result, edits = _signal(["exam-request"])
    assert result == "EXAM_RETRY_SIGNALED" and len(edits) == 1


# ------------------------------------------------------------------ H3

def _proof(run_id, pack, task=TASK):
    return {"task_id": task, "attempt": 1, "task_pack_sha256": pack, "run_id": run_id}


def test_h3_proofs_must_match_the_row():
    ok = {r["run_id"]: _proof(r["run_id"], r["task_pack_sha256"]) for r in ROW["charged_runs"]}
    ew.verify_charged_proofs(ROW, ok.__getitem__)
    bad = {**ok, 12: _proof(12, "0" * 64)}
    with pytest.raises(ValueError, match="EXAM_REANCHOR_PROOF_MISMATCH:12"):
        ew.verify_charged_proofs(ROW, bad.__getitem__)
    other = {**ok, 11: _proof(11, "d" * 64, task="req1frontend6")}
    with pytest.raises(ValueError, match="EXAM_REANCHOR_PROOF_UNVERIFIED:11"):
        ew.verify_charged_proofs(ROW, other.__getitem__)
    with pytest.raises(ValueError, match="EXAM_REANCHOR_PROOF_UNVERIFIED:11"):
        ew.verify_charged_proofs(ROW, lambda run_id: None)

    def unreadable(run_id):
        raise OSError("storage")
    with pytest.raises(ValueError, match="EXAM_REANCHOR_PROOF_UNVERIFIED:11"):
        ew.verify_charged_proofs(ROW, unreadable)
    with pytest.raises(ValueError, match="EXAM_REANCHOR_PROOF_UNVERIFIED:11"):
        ew.verify_charged_proofs(ROW, ew.github_proof_fetch("x/y", None))


def test_h3_blocks_the_draft_before_it_is_opened(tmp_path):
    main = _main(tmp_path / "main", exam=NEW)
    opened = []
    with patch.object(chain_lots, "ROOT", main), \
         patch.object(chain_lots, "run", return_value=""), \
         patch.object(chain_lots, "worktree", side_effect=lambda *a: opened.append(a) or {}), \
         patch("pilot.orchestrator.exam_withdrawal.github_proof_fetch",
               return_value=lambda run_id: _proof(run_id, "0" * 64)):
        outcome = chain_lots.publish_reanchor_draft(REQUEST, TASK, "c" * 40)
    assert outcome == {"status": "EXAM_REANCHOR_PROOF_MISMATCH:11", "task": TASK} and not opened


def test_h3_also_blocks_in_policy_c():
    source = Path(ai.__file__).read_text("utf-8")
    body = source[source.index("def verify_exam_reanchor("):]
    body = body[:body.index("\ndef ")]
    assert "charged_proofs_for(root, task, github_proof_fetch(REPOSITORY" in body
    assert body.index("verify_reanchor(root, task, files)") < body.index("charged_proofs_for(")
