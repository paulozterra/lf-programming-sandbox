"""CHG-1028: the envelope author tells the truth (continuity design CHG-1025, PR 1).

Rule 8: with no programmer_assignment.json (every request on main) the route
behaves exactly as before: GPT_NATIVE, contract V1 byte for byte, the same
receipt labels, the same S2 verdict and H_REPORT.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))

from programming_agent_runner.hashutil import canonical_json_bytes
from programming_agent_runner.model_client import ModelError

import native_proposal_client as npc
import native_s2_signal as s2
from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import native_submission_contract as nsc
from pilot.orchestrator import pg37_evidence
from pilot.orchestrator import intervention_report
from pilot import pinned_repo


PROPOSAL = {"schema_version": 1, "summary": "s", "patch": "diff --git a/x b/x\n",
            "changed_paths": ["x"]}


def _envelope(tmp_path: Path, author: str) -> Path:
    value = {"task_pack_sha256": "a" * 64,
             "proposal_sha256": hashlib.sha256(canonical_json_bytes(PROPOSAL)).hexdigest(),
             "proposal": PROPOSAL, "author": author}
    path = tmp_path / "envelope.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def _assignment(root: Path, request: str, task: str, programmer: str = "claude") -> Path:
    folder = root / "pilot/runs" / request
    folder.mkdir(parents=True, exist_ok=True)
    value = {"schema_version": pa.SCHEMA, "request_id": request,
             "tasks": {task: {"programmer": programmer, "lot_id": "SOL-002",
                              "since": "2026-12-17T20:00:00Z", "requested_by": "paulozterra",
                              "source": "OWNER_LABEL:lf-programmer-claude"}},
             "history": [{"task": task, "from": "gpt", "to": programmer,
                          "at": "2026-12-17T20:00:00Z", "requested_by": "paulozterra",
                          "source": "OWNER_LABEL:lf-programmer-claude"}]
             if programmer != "gpt" else []}
    path = folder / pa.FILE
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


# --- assignment -----------------------------------------------------------------

# Main when CHG-1028 was written (CHG-0972: real request data is read pinned).
MAIN_DA88229 = "da8822947737fc0bd0c133397e5d17e041ae744e"


def test_no_assignment_file_on_main_means_gpt_for_every_request(tmp_path):
    assert not [f for f in pinned_repo.files("pilot/runs", MAIN_DA88229) if f.endswith("/" + pa.FILE)]
    # A checkout without any assignment file resolves nothing and answers GPT.
    assert pa.assigned_author("req1426contrato1", root=tmp_path) == "GPT_NATIVE"
    assert pa.programmer("req-1426", "req1426contrato1", root=tmp_path) == "gpt"
    # Run folders that are not issue requests never carry an assignment.
    assert pa.author_for("f5-login", "f5task", root=tmp_path) == "GPT_NATIVE"


def test_assignment_is_per_task_and_defaults_to_gpt(tmp_path):
    _assignment(tmp_path, "req-77", "req77backend2")
    assert pa.author_for("req-77", "req77backend2", root=tmp_path) == "CLAUDE_NATIVE"
    assert pa.author_for("req-77", "req77frontend3", root=tmp_path) == "GPT_NATIVE"
    assert pa.author_for("req-78", "req78backend1", root=tmp_path) == "GPT_NATIVE"
    assert pa.any_claude("req-77", root=tmp_path) and not pa.any_claude("req-78", root=tmp_path)


@pytest.mark.parametrize("mutate", [
    lambda v: v.update(schema_version="X"),
    lambda v: v.update(request_id="req-9"),
    lambda v: v["tasks"]["req77backend2"].update(programmer="api"),
    lambda v: v["tasks"]["req77backend2"].update(extra=1),
    lambda v: v["history"][0].update(to="gpt"),
    lambda v: v.update(more=1),
])
def test_an_invalid_assignment_fails_closed(tmp_path, mutate):
    path = _assignment(tmp_path, "req-77", "req77backend2")
    value = json.loads(path.read_text())
    mutate(value)
    path.write_text(json.dumps(value))
    with pytest.raises(pa.AssignmentError):
        pa.author_for("req-77", "req77backend2", root=tmp_path)


def test_worker_constants_match_the_assignment_module():
    assert npc.ADMITTED_AUTHORS == pa.ADMITTED_AUTHORS
    assert {a: tuple(v.values()) for a, v in pa.RECEIPT_LABELS.items()} == npc.RECEIPT_LABELS


# --- envelope reader and receipt labels -------------------------------------------

def test_gpt_envelope_is_read_as_before_and_keeps_its_receipt_labels(tmp_path):
    path = _envelope(tmp_path, "GPT_NATIVE")
    assert npc.read_proposal_envelope(path)["author"] == "GPT_NATIVE"
    client = npc.NativeProposalClient(path)
    assert (client.provider, client.model, client.resolved_model) == (
        "native-subscription", "gpt-native", "gpt-native:chat-subscription")


def test_claude_envelope_is_admitted_and_its_receipt_says_so(tmp_path):
    path = _envelope(tmp_path, "CLAUDE_NATIVE")
    assert npc.read_proposal_envelope(path, expected_author="CLAUDE_NATIVE")["author"] == "CLAUDE_NATIVE"
    client = npc.NativeProposalClient(path, author="CLAUDE_NATIVE")
    assert (client.model, client.resolved_model) == ("claude-native", "claude-native:owner-subscription")


@pytest.mark.parametrize("author", ["API_ANTHROPIC", "WORKER_API", "gpt_native", ""])
def test_any_other_author_is_still_invalid(tmp_path, author):
    with pytest.raises(ModelError, match="NATIVE_AUTHOR_INVALID"):
        npc.read_proposal_envelope(_envelope(tmp_path, author))


def test_an_author_other_than_the_assigned_one_is_a_mismatch(tmp_path):
    with pytest.raises(ModelError, match="NATIVE_AUTHOR_MISMATCH"):
        npc.read_proposal_envelope(_envelope(tmp_path, "CLAUDE_NATIVE"), expected_author="GPT_NATIVE")
    with pytest.raises(ModelError, match="NATIVE_AUTHOR_MISMATCH"):
        npc.NativeProposalClient(_envelope(tmp_path, "GPT_NATIVE"), author="CLAUDE_NATIVE").generate("", {})


def test_worker_and_precheck_compare_with_the_assignment_from_main():
    run = (ROOT / "pilot/worker_v08/native_run.py").read_text("utf-8")
    precheck = (ROOT / "pilot/worker_v08/native_precheck.py").read_text("utf-8")
    for source in (run, precheck):
        assert "assigned_author(task, root=control)" in source
        assert 'raise ModelError("NATIVE_AUTHOR_MISMATCH")' in source
    # The attempt author is written apart from the proof, and only for Claude.
    assert 'if submitted.get("author", "GPT_NATIVE") != "GPT_NATIVE":' in run
    workflow = (ROOT / ".github/workflows/worker-native.yml").read_text("utf-8")
    assert "name: native-attempt-author" in workflow


def test_t23_and_t37_accept_any_admitted_author_and_nothing_else():
    for rel in ("pilot/orchestrator/route_tool_defect.py", "pilot/orchestrator/native_route_recovery.py"):
        source = (ROOT / rel).read_text("utf-8")
        assert "not in ADMITTED_AUTHORS" in source and '!= "GPT_NATIVE"' not in source, rel


# --- submission contract -----------------------------------------------------------

SPEC = {"write_path_patterns": ["apps/x.java"], "max_changed_files": 3, "max_patch_bytes": 9000,
        "protected_path_patterns": []}


def test_gpt_contract_is_v1_byte_for_byte_and_published_requests_stay_current():
    contract = nsc.proposal_submission_contract("t1", SPEC)
    assert contract == nsc.proposal_submission_contract("t1", SPEC, "GPT_NATIVE")
    assert contract["schema_version"] == "LF_NATIVE_PROPOSAL_SUBMISSION_V1"
    assert contract["author_literal"] == "GPT_NATIVE"
    assert "author='GPT_NATIVE'" in contract["steps"][3]
    checked = 0
    records = set(pinned_repo.files("pilot/worker_v08/native_tasks", MAIN_DA88229))
    for path in pinned_repo.files("pilot/runs", MAIN_DA88229):
        if not path.endswith(".proposal-request.json"):
            continue
        published = pinned_repo.read_json(path, MAIN_DA88229)
        record = "pilot/worker_v08/native_tasks/" + published["task_name"] + ".json"
        if "submission" not in published or record not in records:
            continue
        spec = pinned_repo.read_json(record, MAIN_DA88229)["task_spec"]
        if nsc.is_current(published, spec):
            checked += 1
            assert nsc.matches_any_author(published["submission"], published["task_name"], spec)
            assert published["submission"]["author_literal"] == "GPT_NATIVE"
    assert checked > 0


def test_claude_contract_differs_only_in_version_and_author():
    gpt = nsc.proposal_submission_contract("t1", SPEC)
    claude = nsc.proposal_submission_contract("t1", SPEC, "CLAUDE_NATIVE")
    differing = {k for k in gpt if gpt[k] != claude[k]}
    assert differing == {"schema_version", "author_literal", "steps"}
    assert claude["schema_version"] == "LF_NATIVE_PROPOSAL_SUBMISSION_V2"
    assert claude["author_literal"] == "CLAUDE_NATIVE"
    assert [i for i, (a, b) in enumerate(zip(gpt["steps"], claude["steps"])) if a != b] == [3]
    assert nsc.matches_any_author(claude, "t1", SPEC)
    assert not nsc.is_current({"task_name": "t1", "submission": claude}, SPEC)
    assert nsc.is_current({"task_name": "t1", "submission": claude}, SPEC, "CLAUDE_NATIVE")
    with pytest.raises(ValueError, match="NATIVE_SUBMISSION_AUTHOR_INVALID"):
        nsc.proposal_submission_contract("t1", SPEC, "API_ANTHROPIC")


def test_modo_continuo_names_the_assigned_author():
    text = (ROOT / "pilot/orchestrator/MODO_CONTINUO.md").read_text("utf-8")
    assert "`author` es el programador asignado al lote" in text
    assert "`submission.author_literal`" in text and "programmer_assignment.json" in text
    assert "`author` es `\"GPT_NATIVE\"`." not in text


# --- S2 verdict ---------------------------------------------------------------------

def _projection(**extra):
    value = {"schema_version": s2.SCHEMA, "task": "req77backend2", "run_id": 5,
             "proposal_sha": "b" * 40, "attempt": 2, "charged": True,
             "defect_type": "DEFECTO_PROPUESTA", "route_phase": "VISIBLE",
             "control_scope": "WORKER", "control_status": "PASS", "obligation": None,
             "receipt_sha256": "c" * 64}
    value.update(extra)
    return value


def test_s2_verdict_of_gpt_is_unchanged_and_claude_adds_one_line():
    gpt = _projection()
    assert s2.validate_projection(gpt) == []
    assert "Programador" not in s2.render_verdict(gpt)
    claude = _projection(author="CLAUDE_NATIVE")
    assert s2.validate_projection(claude) == []
    body = s2.render_verdict(claude)
    assert "**Programador:** Claude\n" in body and '"author":"CLAUDE_NATIVE"' in body
    comment = {"user": {"login": s2.TRUSTED}, "id": 1, "body": body}
    assert s2.parse_verdict(comment) == claude
    # GPT is the absence of the field, never an explicit value.
    assert s2.validate_projection(_projection(author="GPT_NATIVE")) == ["S2_AUTHOR"]


def test_s2_reads_the_attempt_author_only_for_its_own_attempt(tmp_path):
    expected = ("req77backend2", 5, 2)
    assert s2.attempt_author(tmp_path, expected) is None
    row = {"schema_version": "LF_NATIVE_ATTEMPT_AUTHOR_V1", "task_id": "req77backend2",
           "attempt": 2, "run_id": 5, "author": "CLAUDE_NATIVE"}
    (tmp_path / s2.AUTHOR_FILE).write_text(json.dumps(row))
    assert s2.attempt_author(tmp_path, expected) == "CLAUDE_NATIVE"
    assert s2.attempt_author(tmp_path, ("req77backend2", 5, 3)) is None


# --- H_REPORT and intervention report -----------------------------------------------

def test_h_report_without_claude_is_byte_for_byte_and_with_claude_has_a_section(tmp_path):
    assert pg37_evidence.render("req-77", []) == pg37_evidence.render("req-77", [], None, None, None)
    from pilot.orchestrator.pg37_publish import closure_programmers
    folder = tmp_path / "pilot/runs/req-77"
    folder.mkdir(parents=True)
    assert closure_programmers(folder) is None
    _assignment(tmp_path, "req-77", "req77backend2")
    programmers = closure_programmers(folder)
    text = pg37_evidence.render("req-77", [], None, None, programmers)
    assert "## Programador por lote" in text
    assert "| `req77backend2` | SOL-002 | Claude | 2026-12-17T20:00:00Z |" in text
    assert "gpt→claude (paulozterra)" in text


def test_programmer_claude_is_its_own_actor_distinct_from_the_examiner():
    assert intervention_report.actor("programador-claude@lf-sandbox.invalid",
                                     "LF Programador Claude") == "PROGRAMADOR_CLAUDE"
    assert intervention_report.actor("noreply@anthropic.com", "Claude") == "CLAUDE"
    assert intervention_report.actor("someone@example.com", "x") == "PAULO_O_GPT"
    # Its proposals are classified like GPT's: expected constructor material.
    assert intervention_report.classify("pilot/native_proposals/req77backend2.json",
                                        "PROGRAMADOR_CLAUDE", "req-77")[0] == "CONSTRUCTOR_EXPECTED"
