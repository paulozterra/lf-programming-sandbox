"""CHG-0827: a verified PASS waiting for integration is never superseded, and a
completed lot retires the exam requests of its unregistered variants.

Real case (req-1095, 06/12/2026): the contract lot's attempt-3 PASS waited for
human review in #1119 (lf/native-integration/req1095contrato2-run-47601222845)
when the DATA merge touched a protected path of the contract; CP3.6 created
the variant req1095contrato22 and its exam request #1123, which stayed open
after #1119 completed the lot. Offline: no GitHub, no ciphertext.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chain_lots  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REQUEST = "req-1095"
BINDINGS = {
    "SOL-DATA": {"task_name": "req1095data"},
    "SOL-C33204acff3fb": {"task_name": "req1095contrato2"},
    "SOL-BACK": {"task_name": "req1095backend3"},
}
CONTRACT = "SOL-C33204acff3fb"
PASS_BRANCH = "lf/native-integration/req1095contrato2-run-47601222845"


def pending(lot=CONTRACT, branches=(), recoveries=None, bindings=BINDINGS):
    return chain_lots.pending_lot_integrations(lot, bindings, recoveries or {}, list(branches))


def test_pass_waiting_for_human_review_blocks_a_new_variant():
    assert pending(branches=[PASS_BRANCH]) == [PASS_BRANCH]


def test_any_attempt_or_variant_of_the_lot_counts():
    for branch in ("lf/native-integration/req1095contrato2-run-1",
                   "lf/native-integration/req1095contrato22-run-9",
                   "lf/native-integration/req1095contrato210-run-9"):
        assert pending(branches=[branch]) == [branch]


def test_recovery_successor_family_counts():
    recoveries = {CONTRACT: {"successor_task": "req1095contratox"}}
    branch = "lf/native-integration/req1095contratox2-run-5"
    assert pending(branches=[branch], recoveries=recoveries) == [branch]


def test_other_lots_and_non_integration_branches_do_not_count():
    """Rule 8: without a PASS of this lot, the variant logic runs as before."""
    for branch in ("lf/native-integration/req1095data-run-3",
                   "lf/native-integration/req1095contrato-run-3",
                   "lf/native-integration/req1095contrato21x-run-3",
                   "lf/native-registration/req1095contrato2-abc",
                   "lf/native-integration/req1095contrato2-run-0",
                   "lf/native-integration/req1095contrato2"):
        assert pending(branches=[branch]) == []
    assert pending(branches=[]) == []


def test_a_sibling_task_that_looks_like_a_variant_is_not_this_lot():
    bindings = {"A": {"task_name": "req7x"}, "B": {"task_name": "req7x2"}}
    branch = "lf/native-integration/req7x2-run-4"
    assert pending("A", [branch], bindings=bindings) == []
    assert pending("B", [branch], bindings=bindings) == [branch]


def test_guard_runs_before_any_variant_successor_or_exam_request():
    source = (ROOT / "pilot/orchestrator/chain_lots.py").read_text(encoding="utf-8")
    loop = source[source.index('    for lot_id in result["ready_lot_ids"]:'):]
    branch = loop.index("elif registered.exists() or registered.is_symlink():")
    guard = loop.index("LOT_PASS_PENDING_INTEGRATION")
    assert branch < guard
    for later in ("registration_variant(", "admit_registration(", "prepare_successor("):
        assert guard < loop.index(later), later
    assert "open_integration_branches()" in loop[branch:guard]


def test_open_integration_branches_uses_the_pending_draft_listing(monkeypatch):
    calls = []

    def run(*args, **_):
        calls.append(args)
        return ('[{"headRefName": "%s"}, {"headRefName": "lf/native-registration/x-1"},'
                ' {"headRefName": 7}, "junk"]' % PASS_BRANCH)
    monkeypatch.setattr(chain_lots, "run", run)
    assert chain_lots.open_integration_branches() == [PASS_BRANCH]
    assert calls == [("gh", "pr", "list", "--repo", chain_lots.REPO, "--state", "open",
                      "--limit", "100", "--json", "headRefName")]
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: "{}")
    with pytest.raises(chain_lots.ChainBlocked, match="PENDING_DRAFT_LIST_INVALID"):
        chain_lots.open_integration_branches()


# --- orphan exam requests of a completed lot --------------------------------

def issue(number, task, state="open", request=REQUEST):
    body = (f"Solicitud automática de examen independiente (T4).\n- Task ID: `{task}`\n"
            f"- Pedido: `{request}`\n\n" + chain_lots.exam_issue_marker(task))
    return {"number": number, "title": "EXAM_REQUEST: " + task, "body": body,
            "state": state, "state_reason": None}


@pytest.fixture
def world(tmp_path, monkeypatch):
    registrations = tmp_path / "native_tasks"
    registrations.mkdir()
    state = {"issues": [], "closed": [], "open_checks": 0}

    def storage_path(key, *parts, root=None):
        assert key == "registrations_root"
        return registrations.joinpath(*parts)

    def run(*args, **_):
        assert args[:3] == ("gh", "issue", "close"), args
        state["closed"].append(args)
        return ""

    def require_open(request, _api, root=None):
        state["open_checks"] += 1
        assert request == REQUEST

    monkeypatch.setattr(chain_lots, "storage_path", storage_path)
    monkeypatch.setattr(chain_lots, "listed_exam_requests", lambda: state["issues"])
    monkeypatch.setattr(chain_lots, "run", run)
    monkeypatch.setattr(chain_lots, "require_open", require_open)
    monkeypatch.setattr(chain_lots, "_ORPHAN_LISTING", {})
    state["registrations"] = registrations
    return state


COMPLETED = {CONTRACT: {"task_name": "req1095contrato2", "merge_sha": "12edb405" + "0" * 32}}


def close(world, completed=COMPLETED, recoveries=None):
    return chain_lots.close_orphan_variant_exam_requests(
        REQUEST, completed, BINDINGS, recoveries or {})


def test_real_case_closes_the_orphan_variant_request_once(world):
    (world["registrations"] / "req1095contrato2.json").write_text("{}")
    world["issues"] = [issue(1100, "req1095contrato2", state="closed"),
                       issue(1123, "req1095contrato22")]
    assert close(world) == [{"lot_id": CONTRACT, "task": "req1095contrato22", "exam_issue": 1123}]
    (args,) = world["closed"]
    assert args[3] == "1123" and "--reason" in args and args[args.index("--reason") + 1] == "not planned"
    comment = args[args.index("--comment") + 1]
    assert "req1095contrato2" in comment and "12edb405" in comment
    assert world["open_checks"] == 1
    chain_lots._ORPHAN_LISTING.clear()  # next sweep process lists again
    world["issues"] = [issue(1123, "req1095contrato22", state="closed")]
    world["closed"].clear()
    assert close(world) == [] and world["closed"] == []


def test_winner_registered_variant_other_lot_and_other_request_are_untouched(world):
    (world["registrations"] / "req1095contrato23.json").write_text("{}")
    world["issues"] = [issue(1, "req1095contrato2"),        # the integrating task
                       issue(2, "req1095contrato23"),       # registered: other path
                       issue(3, "req1095data2"),            # lot not completed
                       issue(4, "req1095backend3")]         # other lot
    assert close(world) == [] and world["closed"] == []


def test_incomplete_lot_or_nothing_completed_reads_nothing(world):
    world["issues"] = None  # any listing would fail
    assert close(world, completed={}) == []


def test_same_title_from_another_request_fails_closed(world):
    world["issues"] = [issue(9, "req1095contrato22", request="req-2000")]
    with pytest.raises(chain_lots.ChainBlocked, match="EXAM_REQUEST_IDENTITY_CONFLICT"):
        close(world)
    assert world["closed"] == []


def test_recovery_successor_variant_of_a_completed_lot_is_closed(world):
    recoveries = {CONTRACT: {"successor_task": "req1095contratox"}}
    completed = {CONTRACT: {"task_name": "req1095contratox", "merge_sha": "a" * 40}}
    world["issues"] = [issue(7, "req1095contratox2")]
    assert [row["exam_issue"] for row in close(world, completed, recoveries)] == [7]


def test_orphan_close_is_isolated_from_chain_progress():
    source = (ROOT / "pilot/orchestrator/chain_lots.py").read_text(encoding="utf-8")
    block = source[source.index("orphans = close_orphan_variant_exam_requests"):]
    block = block[:block.index("if len(completed) == len(lots[\"lots\"]):")]
    assert "ORPHAN_EXAM_REQUEST_CLOSE_BLOCKED" in block
    assert re.search(r"except \(ChainBlocked, RequestStateError, ValueError, OSError\)",
                     source[source.index("if sweep and completed and len(completed) < len(lots[\"lots\"]):"):])


def test_one_listing_per_sweep_process(world):
    calls = []
    world["issues"] = [issue(1123, "req1095contrato22")]
    original = chain_lots.listed_exam_requests

    def counted():
        calls.append(1)
        return original()
    chain_lots.listed_exam_requests = counted
    try:
        close(world)
        close(world)
    finally:
        chain_lots.listed_exam_requests = original
    assert len(calls) == 1
