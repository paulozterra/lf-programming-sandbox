"""CHG-0925: after an owner withdrawal (CHG-0919/0924) of the exam a registered
lot binds, CP3.6 asks for the new exam and, once it is published, re-anchors
the registration to it in one governed draft together with the T32 record
that gives back the charged runs. Policy C recomputes both on trusted main.

Synthetic tasks, hashes and files only (rule 4): no exam is read or written.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot import auto_integrate as ai
from pilot.native_registration_family import registration_family
from pilot.orchestrator import chain_lots
from pilot.orchestrator import exam_withdrawal as ew
from pilot.orchestrator import stale_exam
from pilot.worker_v08.native_examiner_defect import verified_examiner_defects

TASK, REQUEST, LOT = "req1frontend5", "req-1", "L1"
OLD, NEW = "a" * 64, "b" * 64
HEAD = "c" * 40
REF = f"pilot/holdouts/{TASK}.oracle.json.age"
ROW = {"task": TASK, "request": REQUEST, "holdout_sha256": OLD, "cause": "EXAMEN_NO_DERIVABLE",
       "decision_chg": "CHG-0999", "approved_by": "owner", "approved_on": "2026-12-10",
       "evidence": {"t40_run": None, "ficha_gaps": ["ficha:errors/E-X/action"],
                    "summary": "Revisión del owner: la ficha no define lo que exige el examen."},
       "charged_runs": [{"run_id": 11, "proposal_commit_sha": "1" * 40, "task_pack_sha256": "d" * 64},
                        {"run_id": 12, "proposal_commit_sha": "2" * 40, "task_pack_sha256": "d" * 64}]}
SPEC = {"task_id": "SBX-T", "max_attempts": 1, "base_head_sha": "e" * 40,
        "write_path_patterns": ["frontend/src/x.tsx"]}
REGISTRATION = {"task_spec": SPEC, "holdout_sha256": OLD, "holdout_ref": REF,
                "template_path": f"pilot/runs/{REQUEST}/templates/{TASK}.task.json",
                "template_sha256": "f" * 64}
REG_PATH = f"pilot/worker_v08/native_tasks/{TASK}.json"
DEFECT_PATH = f"pilot/worker_v08/examiner_defects/{TASK}.json"
LOT_ROW = {"id": LOT, "area": "FRONTEND", "depends_on": []}
BINDING = {"task_name": TASK, "lot_id": LOT,
           "template_path": f"pilot/runs/{REQUEST}/templates/{TASK}.task.json",
           "holdout_metadata_path": f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json"}


def _write(root: Path, rel: str, data) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def _state(root: Path, *, published: str | None, rows=(ROW,), registered: str = OLD) -> None:
    """Main as CP3.6 sees it: the owner row, the registration (bound to
    ``registered``) and, if ``published``, a synthetic exam with that hash."""
    _write(root, ew.REGISTRY, json.dumps({"schema_version": ew.SCHEMA, "withdrawals": list(rows)}))
    _write(root, REG_PATH, ew._canonical(dict(REGISTRATION, holdout_sha256=registered)))
    if published is not None:
        _write(root, REF, "synthetic ciphertext\n")
        _write(root, f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json",
               json.dumps({"holdout_sha256": published, "holdout_ref": REF}))


# ------------------------------------------------------------------ states

def test_the_three_states_after_an_owner_withdrawal(tmp_path):
    _state(tmp_path, published=OLD)
    assert ew.reanchor_state(tmp_path, REQUEST, TASK) == ("RETIRE", ROW)
    _state(tmp_path, published=NEW)
    assert ew.reanchor_state(tmp_path, REQUEST, TASK) == ("REANCHOR", ROW)
    (tmp_path / REF).unlink()                                           # E2 merged
    assert ew.reanchor_state(tmp_path, REQUEST, TASK) == ("REQUEST_EXAM", ROW)


def test_no_state_without_a_row_for_the_exam_the_registration_binds(tmp_path):
    _state(tmp_path, published=NEW, rows=())
    assert ew.reanchor_state(tmp_path, REQUEST, TASK) is None
    _state(tmp_path, published=NEW, registered=NEW)                     # already re-anchored
    assert ew.reanchor_state(tmp_path, REQUEST, TASK) is None
    _state(tmp_path, published=NEW, rows=(dict(ROW, request="req-2"),))
    assert ew.reanchor_state(tmp_path, REQUEST, TASK) is None


# ------------------------------------------------------------------ the draft's files

def test_the_registration_moves_only_its_exam_and_t32_gives_back_the_runs(tmp_path):
    _state(tmp_path, published=NEW)
    files = ew.reanchor_files(tmp_path, REQUEST, TASK)
    assert sorted(files) == [DEFECT_PATH, REG_PATH]
    new = json.loads(files[REG_PATH])
    assert set(new) == set(REGISTRATION)
    assert {k for k in new if new[k] != REGISTRATION[k]} == {"holdout_sha256"}
    assert new["holdout_sha256"] == NEW and new["task_spec"] == SPEC
    for path, raw in files.items():
        _write(tmp_path, path, raw)
    # Same bytes as forgive --write, and T32 honours them with the new registration.
    assert files[DEFECT_PATH] == ew.defect_bytes(ew.forgive_record(tmp_path, TASK))
    assert sorted(verified_examiner_defects(tmp_path, TASK, new)) == [11, 12]


def test_an_existing_t32_record_stops_the_draft(tmp_path):
    _state(tmp_path, published=NEW)
    _write(tmp_path, DEFECT_PATH, "{}\n")
    with pytest.raises(ValueError, match="EXAM_REANCHOR_DEFECT_RECORD_EXISTS"):
        ew.reanchor_files(tmp_path, REQUEST, TASK)


# ------------------------------------------------------------------ Policy C (whole record)

def _verify(root: Path, files: dict) -> str | None:
    try:
        ew.verify_reanchor(root, TASK, files)
    except ValueError as exc:
        return str(exc)
    return None


def test_policy_c_accepts_exactly_the_recomputed_files(tmp_path):
    _state(tmp_path, published=NEW)
    assert _verify(tmp_path, ew.reanchor_files(tmp_path, REQUEST, TASK)) is None


@pytest.mark.parametrize("change, code", [
    (lambda r: dict(r, added_field="x"), "REGISTRATION_KEYS"),                  # new field
    (lambda r: {k: v for k, v in r.items() if k != "template_sha256"}, "REGISTRATION_KEYS"),
    (lambda r: dict(r, task_spec=dict(SPEC, max_attempts=2)), "REGISTRATION_DIFF"),
    (lambda r: dict(r, template_sha256="0" * 64), "REGISTRATION_DIFF"),
    (lambda r: dict(r, holdout_sha256="9" * 64), "REGISTRATION_NOT_PUBLISHED_EXAM"),
    (lambda r: dict(r, holdout_sha256=OLD), "REGISTRATION_DIFF"),                # nothing moved
])
def test_policy_c_compares_the_whole_registration(tmp_path, change, code):
    _state(tmp_path, published=NEW)
    files = ew.reanchor_files(tmp_path, REQUEST, TASK)
    files[REG_PATH] = ew._canonical(change(json.loads(files[REG_PATH])))
    assert _verify(tmp_path, files) == f"{ew.REANCHOR_UNVERIFIED}:{code}"


def test_policy_c_rejects_another_t32_record_or_other_paths(tmp_path):
    _state(tmp_path, published=NEW)
    files = ew.reanchor_files(tmp_path, REQUEST, TASK)
    record = json.loads(files[DEFECT_PATH])
    record["forgiven"].append({"run_id": 99, "proposal_commit_sha": "3" * 40, "task_pack_sha256": "d" * 64})
    assert _verify(tmp_path, dict(files, **{DEFECT_PATH: ew.defect_bytes(record)})).endswith("DEFECT_RECORD")
    assert _verify(tmp_path, {REG_PATH: files[REG_PATH]}).endswith(":PATHS")
    assert _verify(tmp_path, dict(files, **{"pilot/x.json": b"{}"})).endswith(":PATHS")


def test_policy_c_needs_the_owner_row_and_the_new_exam_published(tmp_path):
    _state(tmp_path, published=NEW)
    files = ew.reanchor_files(tmp_path, REQUEST, TASK)
    _state(tmp_path, published=NEW, rows=())
    assert _verify(tmp_path, files).endswith(":OWNER_ROW")
    _state(tmp_path, published=NEW)
    (tmp_path / REF).unlink()
    assert _verify(tmp_path, files).endswith(":STATE")


class _Api:
    def __init__(self, contents):
        self.contents = contents

    def request(self, method, path, body=None):
        import base64
        name = path.removeprefix("/contents/").split("?", 1)[0]
        raw = self.contents[name]
        return {"type": "file", "encoding": "base64", "size": len(raw),
                "content": base64.b64encode(raw).decode()}


def _pr(task=TASK):
    return {"head": {"ref": f"lf/native-registration/reanchor-{task}-{HEAD[:12]}", "sha": HEAD}}


def test_the_reanchor_branch_is_a_registration_family_checked_by_policy_c():
    branch = _pr()["head"]["ref"]
    assert registration_family(branch) == ("auxiliary", TASK)
    assert ai.accepted_branch_kind(branch) == "registration"
    paths = [REG_PATH, DEFECT_PATH, "standards/changes/CHG-0999.json", "standards/CAMBIOS.md"]
    seen = []
    with patch("pilot.orchestrator.exam_withdrawal.verify_reanchor",
               side_effect=lambda root, task, files: seen.append((task, sorted(files)))), \
         patch("pilot.orchestrator.exam_withdrawal.charged_proofs_for"):   # CHG-0928 (H3)
        ai.verify_exam_reanchor(_Api({REG_PATH: b"r", DEFECT_PATH: b"d"}), _pr(), paths)
    assert seen == [(TASK, [DEFECT_PATH, REG_PATH])]
    for bad in (paths[:1] + paths[2:], paths + ["pilot/holdouts/x.oracle.json.age"],
                paths[:3], paths[:2] + ["standards/CAMBIOS.md"]):
        with pytest.raises(ai.PolicyBlocked, match="EXAM_REANCHOR_UNVERIFIED:PATHS"):
            ai.verify_exam_reanchor(_Api({}), _pr(), bad)


def test_policy_c_runs_the_check_for_reanchor_drafts_only():
    source = Path(ai.__file__).read_text("utf-8")
    assert ('if kind == "registration" and pr["head"].get("ref", "").startswith(REANCHOR_PREFIX):\n'
            '        verify_exam_reanchor(api, pr, paths)') in source


# ------------------------------------------------------------------ CP3.6 step

def _step(root: Path, *, issues=(), drafts=(), rehearsal=None):
    created, published, rehearsed = [], [], []

    def run(*argv, **_kw):
        if argv[:3] == ("gh", "issue", "create"):
            created.append(argv)
            return "https://github.com/x/y/issues/700\n"
        if argv[:3] == ("gh", "label", "list"):
            return json.dumps([{"name": "exam-request"}])
        return ""

    chain_lots._EXAM_RUN_CACHE.clear()
    with patch.object(chain_lots, "ROOT", root), \
         patch.object(chain_lots, "pending_draft", side_effect=lambda p: any(p and d.startswith(p) for d in drafts)), \
         patch.object(chain_lots, "require_open", return_value=None), \
         patch.object(chain_lots, "public_exam_request", return_value=("EXAM_REQUEST: " + TASK, "body")), \
         patch.object(chain_lots, "exam_key", return_value="LF_EXAM_REQUEST_KEY:" + TASK + ":v1"), \
         patch.object(chain_lots, "listed_exam_requests", return_value=list(issues)), \
         patch.object(chain_lots, "exam_notice", return_value=None), \
         patch.object(chain_lots, "signal_exam_retry", return_value="EXAM_RETRY_SIGNALED"), \
         patch.object(chain_lots, "run", side_effect=run), \
         patch.object(chain_lots, "retire_stale_exam",
                      side_effect=lambda *a, **k: {"status": "RETIRE", "reason": k.get("reason")}), \
         patch.object(chain_lots, "publish_reanchor_draft",
                      side_effect=lambda r, t, h: published.append(t) or {"status": "EXAM_REANCHOR_DRAFT"}), \
         patch.object(chain_lots, "rehearsal_retire_step",
                      side_effect=lambda r, t, h, d: rehearsed.append(t) or rehearsal):
        outcome = chain_lots.owner_withdrawal_step(REQUEST, LOT, TASK, HEAD, BINDING, LOT_ROW, [])
    return outcome, created, published, rehearsed


def _issue(number, state="open", reason=None, key=None):
    body = (f"- Task ID: `{TASK}`\n- Pedido: `{REQUEST}`\n" + chain_lots.exam_issue_marker(TASK)
            + (f"\n<!-- {key} -->\n" if key else "\n"))
    return {"number": number, "title": "EXAM_REQUEST: " + TASK, "body": body,
            "state": state, "state_reason": reason}


OWNER_KEY = "LF_EXAM_REQUEST_KEY:" + TASK + ":v1:owner-" + OLD[:16]


def test_after_the_e2_the_new_exam_is_requested_although_the_task_is_registered(tmp_path):
    _state(tmp_path, published=None)
    old_issue = _issue(5, "closed", "completed", key="LF_EXAM_REQUEST_KEY:" + TASK + ":v1")
    outcome, created, published, _ = _step(tmp_path, issues=[old_issue])
    assert len(created) == 1 and published == []
    body = created[0][created[0].index("--body") + 1]
    assert f"<!-- {OWNER_KEY} -->" in body and "OWNER_UNDERIVABLE:CHG-0999" in body
    assert "Un caso sin cita exacta de la ficha no se escribe." in body
    assert outcome["reason_code"] == "EXAMEN_PENDIENTE" and outcome["exam_issue"] == 700
    assert outcome["owner_withdrawal"] == "CHG-0999"


@pytest.mark.parametrize("open_issue", [
    _issue(6, key="LF_EXAM_REQUEST_KEY:" + TASK + ":v1"),     # an earlier request still open
    _issue(7, key=OWNER_KEY),                                  # this withdrawal's own request
    _issue(8),                                                  # a legacy request without key
])
def test_an_open_exam_request_of_the_task_is_never_duplicated(tmp_path, open_issue):
    _state(tmp_path, published=None)
    outcome, created, _, _ = _step(tmp_path, issues=[open_issue])
    assert created == []
    assert outcome["reason_code"] == "EXAMEN_PENDIENTE" and outcome["exam_issue"] == open_issue["number"]


def test_a_request_already_served_for_this_withdrawal_is_not_opened_again(tmp_path):
    _state(tmp_path, published=None)
    outcome, created, _, _ = _step(tmp_path, issues=[_issue(9, "closed", "completed", key=OWNER_KEY)])
    assert created == [] and outcome["reason_code"] == "EXAM_REQUEST_OWNER_ALREADY_SERVED"


def test_without_an_owner_row_a_registered_task_gets_no_request_as_today(tmp_path):
    _state(tmp_path, published=None, rows=())
    assert _step(tmp_path)[0] is None


def test_once_the_new_exam_is_published_the_reanchor_draft_is_opened_once(tmp_path):
    _state(tmp_path, published=NEW)
    outcome, created, published, rehearsed = _step(tmp_path)
    assert (created, published, rehearsed) == ([], [TASK], [])
    assert outcome["status"] == "EXAM_REANCHOR_DRAFT"
    draft = f"lf/native-registration/reanchor-{TASK}-{HEAD[:12]}"
    outcome, _, published, rehearsed = _step(tmp_path, drafts=[draft])
    assert published == [] and rehearsed == [TASK] and outcome["status"] == "EXAM_REANCHOR_PENDING"


def test_a_reanchor_draft_that_failed_t40_gets_todays_rehearsal_retire(tmp_path):
    _state(tmp_path, published=NEW)
    draft = f"lf/native-registration/reanchor-{TASK}-{HEAD[:12]}"
    retire = {"status": "EXAM_STALE_RETIRE_PROPOSED", "reason": "REHEARSAL_FAIL:X"}
    outcome, _, published, rehearsed = _step(tmp_path, drafts=[draft], rehearsal=retire)
    assert published == [] and rehearsed == [TASK]
    assert outcome == {"request": REQUEST, "lot_id": LOT, **retire}


def test_t40_failure_lookup_sees_the_reanchor_draft():
    pulls = [{"number": 3, "created_at": "2026-12-10T00:00:00Z",
              "head": {"ref": f"lf/native-registration/reanchor-{TASK}-{HEAD[:12]}", "sha": HEAD}}]
    checks = [{"name": "rehearse", "status": "completed", "conclusion": "failure", "id": 5,
               "started_at": "2026-12-10T00:01:00Z"}]
    found = stale_exam.rehearsal_failure(lambda: pulls, lambda sha: checks, TASK)
    assert found == {"pr": 3, "head_sha": HEAD, "job_id": 5}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _commit(repo, message):
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
         "--allow-empty", "-m", message)


def test_the_owner_retirement_never_spends_the_rehearsal_budget_of_the_new_exam(tmp_path):
    """Condition 3: the new exam failing T40 gets today's rehearsal retire with
    its budget; the owner's own retirement is not counted in it."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, REF, "synthetic 1\n")
    _commit(tmp_path, "publish")
    (tmp_path / REF).unlink()
    _commit(tmp_path, "[E2] retiro\n\nLF-E2-Reason: OWNER_UNDERIVABLE:CHG-0999")
    _write(tmp_path, REF, "synthetic 2\n")
    _commit(tmp_path, "publish the derived exam")
    assert stale_exam.retire_decision(tmp_path, TASK, [], "REHEARSAL_FAIL:X") == "RETIRE"
    for n in range(stale_exam.MAX_REHEARSAL_RETIRES):
        (tmp_path / REF).unlink()
        _commit(tmp_path, f"[E2] retiro\n\nLF-E2-Reason: REHEARSAL_FAIL:C{n}")
        _write(tmp_path, REF, f"synthetic {n + 3}\n")
        _commit(tmp_path, "publish again")
    assert len(stale_exam.rehearsal_retirements(tmp_path, TASK, [])) == stale_exam.MAX_REHEARSAL_RETIRES
    assert stale_exam.retire_decision(tmp_path, TASK, [], "REHEARSAL_FAIL:Y") == stale_exam.LOOP_STOPPED


# ------------------------------------------------------------------ exam issue completion

def test_the_owner_exam_request_stays_open_until_the_reanchor_merges(tmp_path):
    _state(tmp_path, published=NEW)                    # new exam published, registration still OLD
    closed = []
    with patch.object(chain_lots, "ROOT", tmp_path), \
         patch.object(chain_lots, "listed_exam_requests", return_value=[_issue(7, key=OWNER_KEY)]), \
         patch.object(chain_lots, "require_open", return_value=None), \
         patch.object(chain_lots, "run", side_effect=lambda *a, **k: closed.append(a) or ""):
        assert chain_lots.complete_registered_exam_requests(REQUEST, {LOT: BINDING}) == []
        _state(tmp_path, published=NEW, registered=NEW)                # re-anchor merged
        assert chain_lots.complete_registered_exam_requests(REQUEST, {LOT: BINDING}) == [7]
