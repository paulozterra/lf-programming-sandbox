"""CHG-1150: a lot whose last attempt passed is no longer the programmer's work.

req-1520 (20/12/2026): req1520backend1 and req1520frontend2 passed on
attempt 1 and were integrated (#1534, #1535), but until the implemented
registry took them out of ``candidates`` (#1539, more than an hour later) the
queue gave them back as attempt 2: the routine claimed both again, spent 4 of
the day's 12 attempts and held both "lots at once" slots.

One rule (``programmer_watchdog.passed``) for the queue, the claim check, the
watchdog and the wake step: the lot's native integration branch exists, or the
bot's canonical S2 verdict of its last attempt says NINGUNO. Rule 8: a failed
attempt still gives the next one, a block stays a block, the day's quota is
counted the same way.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))

import native_s2_signal as s2
from pilot.orchestrator import programmer_claim as pc
from pilot.orchestrator import programmer_queue as pq
from pilot.orchestrator import programmer_watchdog as wd
from pilot.orchestrator import programmer_wake as pw
from pilot.orchestrator.test_chg1031_programmer_routine import (FB, H, T0, Fake, Labels, _bot, _owner,
                                                                 _tree)

TASK = "req777backend1"
PROPOSAL = "lf/native-proposal/" + TASK
INTEGRATION = f"lf/native-integration/{TASK}-run-501"


def _verdict(attempt, defect, *, run_id=None, sha="a" * 40):
    value = {"schema_version": s2.SCHEMA, "task": TASK, "run_id": run_id or 500 + attempt,
             "proposal_sha": sha, "attempt": attempt,
             "charged": defect == "DEFECTO_PROPUESTA", "defect_type": defect,
             "route_phase": "OCULTO" if defect != "NINGUNO" else "OCULTO",
             "control_scope": "WORKER", "control_status": "PASS",
             "obligation": "REQ-SBX-R-ONE" if defect == "DEFECTO_PROPUESTA" else None,
             "receipt_sha256": "e" * 64, "author": "CLAUDE_NATIVE"}
    assert not s2.validate_projection(value)
    return s2.render_verdict(value)


def _s2(attempt, defect, t, cid=10, **kw):
    return _bot(_verdict(attempt, defect, **kw), t, cid)


# --- The rule -------------------------------------------------------------------

def test_the_integration_branch_is_a_pass():
    assert wd.passed(TASK, {INTEGRATION}) == wd.PASSED_INTEGRATION
    assert wd.passed(TASK, {INTEGRATION: T0}) == wd.PASSED_INTEGRATION
    # another task's branch, a longer name with the same prefix, a malformed run
    for ref in (f"lf/native-integration/{TASK}2-run-501", f"lf/native-integration/req777backend-run-1",
                f"lf/native-integration/{TASK}-run-x", f"lf/native-integration/{TASK}-run-0", PROPOSAL):
        assert wd.passed(TASK, {ref}) is None, ref


def test_the_s2_verdict_of_the_last_attempt_decides():
    assert wd.passed(TASK, set(), [_s2(1, "NINGUNO", T0)]) == wd.PASSED_S2
    assert wd.passed(TASK, set(), [_s2(1, "DEFECTO_PROPUESTA", T0)]) is None
    # attempt 2 passed after a failed attempt 1, and the other way round
    assert wd.passed(TASK, set(), [_s2(1, "DEFECTO_PROPUESTA", T0, 1), _s2(2, "NINGUNO", T0 + H, 2)]) == wd.PASSED_S2
    assert wd.passed(TASK, set(), [_s2(2, "DEFECTO_PROPUESTA", T0 + H, 2), _s2(1, "NINGUNO", T0, 1)]) is None


def test_only_a_canonical_bot_verdict_counts():
    body = _verdict(1, "NINGUNO")
    assert wd.passed(TASK, set(), [_owner(body, T0)]) is None                    # anyone can comment
    assert wd.passed(TASK, set(), [_bot(body + "\nextra", T0)]) is None           # not byte for byte
    assert wd.passed(TASK, set(), [_bot(body.replace(TASK, "req777backend2"), T0)]) is None
    assert wd.passed("req777backend2", set(), [_bot(body, T0)]) is None           # another task
    assert wd.passed(TASK, set(), None) is None and wd.passed(TASK, None, None) is None


# --- The queue ------------------------------------------------------------------

def test_a_passed_lot_is_never_pending_nor_in_progress(tmp_path):
    """req-1520 as it was: attempt 1 passed, integration open, registry not yet."""
    comments = [_owner(pc.body(TASK, 1), T0 + 60, 1), _bot(FB.format(n=1), T0 + H, 2),
                _s2(1, "NINGUNO", T0 + H + 7, 3)]
    heads = {PROPOSAL: ("a" * 40, T0 + 600), INTEGRATION: ("f" * 40, T0 + H + 60)}
    for name, case_heads, case_comments in (
            ("both", heads, comments),
            ("branch only", heads, comments[:2]),
            ("verdict only", {PROPOSAL: heads[PROPOSAL]}, comments)):
        fake = Fake(heads=case_heads, comments=case_comments)
        out = pq.build(_tree(tmp_path / name), now=T0 + 2 * H, git=fake.git, gh_read=fake.read)
        assert out["pending"] == [] and out["in_progress"] == [], name
        assert [(r["task"], r["attempt"], r["state"]) for r in out["passed"]] == [(TASK, 1, "passed")], name


def test_main_gave_the_passed_lot_back_as_attempt_two(tmp_path):
    """The regression, without the rule: attempt 2 pending."""
    comments = [_bot(FB.format(n=1), T0 + H, 2), _s2(1, "NINGUNO", T0 + H + 7, 3)]
    fake = Fake(heads={PROPOSAL: ("a" * 40, T0 + 600)}, comments=comments)
    root = _tree(tmp_path)
    state = pq.lot_state(wd.candidates(root, fake.git)[0], comments, (("a" * 40), T0 + 600), {},
                         T0 + 2 * H, 90)
    assert state["state"] == "passed"
    saved = wd.passed
    try:
        wd.passed = lambda *a, **k: None
        state = pq.lot_state(wd.candidates(root, fake.git)[0], comments, (("a" * 40), T0 + 600), {},
                             T0 + 2 * H, 90)
    finally:
        wd.passed = saved
    assert (state["state"], state["attempt"]) == ("pending", 2)


def test_a_passed_lot_takes_no_slot(tmp_path):
    """Two lots at once: a passed lot does not cover the next one."""
    root = _tree(tmp_path)
    other = "req777backend2"
    folder = root / "pilot/runs/req-777"
    (folder / f"proposal_requests/{other}.proposal-request.json").write_text(
        json.dumps({"task_name": other, "lot_id": "BE-002"}))
    (root / f"pilot/worker_v08/native_tasks/{other}.json").write_text("{}")
    value = json.loads((folder / "programmer_assignment.json").read_text())
    value["tasks"][other] = dict(value["tasks"][TASK], lot_id="BE-002")
    value["history"].append(dict(value["history"][0], task=other))
    (folder / "programmer_assignment.json").write_text(json.dumps(value))
    comments = [_owner(pc.body(TASK, 2), T0 + 2 * H, 1), _bot(FB.format(n=1), T0 + H, 2),
                _s2(1, "NINGUNO", T0 + H + 7, 3)]
    fake = Fake(heads={PROPOSAL: ("a" * 40, T0 + 600), INTEGRATION: ("f" * 40, T0 + H + 60)},
                comments=comments)
    cfg = dict(pc.config(), max_lots_at_once=1)
    out = pq.build(root, now=T0 + 2 * H + 60, git=fake.git, gh_read=fake.read, cfg=cfg)
    assert [r["task"] for r in out["passed"]] == [TASK]
    assert [(r["task"], r["attempt"]) for r in out["pending"]] == [(other, 1)]
    # the quota still counts every claim of the day, the passed lot's included
    assert out["quota"]["used"] == 1


def test_attempt_three_passed_with_human_review_is_passed_not_queued(tmp_path):
    comments = [_bot(FB.format(n=3), T0 + H, 2), _s2(3, "NINGUNO", T0 + H + 7, 3)]
    fake = Fake(heads={PROPOSAL: ("a" * 40, T0 + 600), INTEGRATION: ("f" * 40, T0 + H + 60)},
                comments=comments)
    out = pq.build(_tree(tmp_path), now=T0 + 2 * H, git=fake.git, gh_read=fake.read)
    assert out["pending"] == [] and [(r["attempt"], r["reason"]) for r in out["passed"]] == [
        (3, wd.PASSED_INTEGRATION)]


def test_rule8_a_failed_attempt_still_gives_the_next_one(tmp_path):
    comments = [_bot(FB.format(n=1), T0 + 2 * H, 2), _s2(1, "DEFECTO_PROPUESTA", T0 + 2 * H + 7, 3)]
    fake = Fake(heads={PROPOSAL: ("a" * 40, T0 + 600)}, comments=comments)
    out = pq.build(_tree(tmp_path), now=T0 + 3 * H, git=fake.git, gh_read=fake.read)
    assert out["passed"] == [] and [(r["task"], r["attempt"]) for r in out["pending"]] == [(TASK, 2)]


def test_rule8_a_block_stays_a_block(tmp_path):
    blocked = _bot("<!-- LF_NATIVE_LOT_BLOCKED:worker:" + TASK + ":" + "c" * 40 + " -->", T0 + H)
    fake = Fake(comments=[blocked, _bot(FB.format(n=3), T0 + H, 2)])
    out = pq.build(_tree(tmp_path), now=T0 + 2 * H, git=fake.git, gh_read=fake.read)
    assert out["passed"] == [] and out["blocked"][0]["reason"] == "LF_NATIVE_LOT_BLOCKED"


def test_the_queue_asks_the_integration_branches_in_the_same_ls_remote(tmp_path):
    fake = Fake()
    pq.build(_tree(tmp_path), now=T0 + H, git=fake.git, gh_read=fake.read)
    remotes = [args for args in fake.git_calls if args[0] == "ls-remote"]
    assert len(remotes) == 1 and f"lf/native-integration/{TASK}-run-*" in remotes[0]
    # REST calls unchanged: the issues listing and one page of comments
    assert len(fake.reads) == 2


# --- The claim check ------------------------------------------------------------

def _git_with(refs):
    def git(*args):
        assert args[0] == "ls-remote" and args[-1] == f"lf/native-integration/{TASK}-run-*"
        return "".join(f"{'f' * 40}\trefs/heads/{ref}\n" for ref in refs)
    return git


def test_a_won_claim_of_a_passed_lot_is_claim_passed():
    claim = _owner(pc.body(TASK, 2), T0 + 2 * H, 7)
    assert pc.decide([claim], 7, TASK, 2, 90) == "CLAIM_WON"
    assert pc.still_open("CLAIM_WON", TASK, [claim], _git_with([])) == "CLAIM_WON"
    assert pc.still_open("CLAIM_WON", TASK, [claim], _git_with([INTEGRATION])) == "CLAIM_PASSED:NATIVE_INTEGRATION"
    assert pc.still_open("CLAIM_WON", TASK, [claim, _s2(1, "NINGUNO", T0 + H)],
                         _git_with([])) == "CLAIM_PASSED:S2_NINGUNO"

    def broken(*args):
        raise OSError("no git")
    assert pc.still_open("CLAIM_WON", TASK, [claim], broken) == "CLAIM_WON"
    assert pc.still_open("CLAIM_WON", TASK, [claim, _s2(1, "NINGUNO", T0 + H)], broken) == "CLAIM_PASSED:S2_NINGUNO"


def test_claim_main_leaves_a_passed_lot_with_code_three(monkeypatch, capsys):
    claim = _owner(pc.body(TASK, 2), T0, 7)
    monkeypatch.setattr(pc, "_comments", lambda repo, issue, since: ([claim], 1))
    monkeypatch.setattr(pc.time, "sleep", lambda s: None)
    monkeypatch.setattr(pc.wd, "_git", lambda root, *args: f"{'f' * 40}\trefs/heads/{INTEGRATION}\n")
    code = pc.main(["--issue", "777", "--comment-id", "7", "--task", TASK, "--attempt", "2"])
    out = json.loads(capsys.readouterr().out)
    assert code == 3 and out["verdict"] == "CLAIM_PASSED:NATIVE_INTEGRATION"


# --- The watchdog and the wake --------------------------------------------------

def test_readiness_of_a_passed_lot_is_none():
    lot = {"task": TASK, "request": "req-777", "registered": T0, "programmer": "claude"}
    assert wd.readiness(lot, {}, None) == T0
    assert wd.readiness(lot, {INTEGRATION: T0 + H}, None) is None
    # before CHG-1150 a pushed lot with no runs listing was already "not waiting"; unchanged
    assert wd.readiness(lot, {PROPOSAL: T0 + 60}, None) is None


def test_the_wake_does_not_label_a_passed_lot(tmp_path):
    root = _tree(tmp_path)
    fake = Fake(heads={PROPOSAL: ("a" * 40, T0 + 600), INTEGRATION: ("f" * 40, T0 + H + 60)})
    labels = Labels()
    failed = {"workflow_runs": [{"display_title": f"lf-native-auto-{PROPOSAL}-{'a' * 7}", "status": "completed",
                                 "conclusion": "failure", "updated_at": "2026-12-20T16:25:00Z"}]}
    out = pw.step("req-777", {"number": 777, "labels": []}, root=root, now=T0 + 2 * H, git=fake.git,
                  runs_listing=lambda: failed, add_label=labels.add, remove_label=labels.remove)
    assert out == [{"request": "req-777", "status": "PROGRAMMER_WAKE_NOTHING_READY"}] and labels.calls == []
    # and it needs no Worker runs listing (one call less)
    out = pw.step("req-777", {"number": 777, "labels": []}, root=root, now=T0 + 2 * H, git=fake.git,
                  runs_listing=lambda: pytest.fail("runs listing read"), add_label=labels.add,
                  remove_label=labels.remove)
    assert out[0]["status"] == "PROGRAMMER_WAKE_NOTHING_READY"


def test_the_watchdog_sends_no_notice_for_a_passed_lot(tmp_path):
    root = _tree(tmp_path)
    posts = []
    comments = [_s2(1, "NINGUNO", T0 + H, 3)]
    fake = Fake(heads={PROPOSAL: ("a" * 40, T0 + 600)}, comments=comments)

    def read(path):
        if "worker-native.yml/runs" in path:
            return {"workflow_runs": []}
        return fake.read(path)
    out = wd.sweep(root, now=T0 + 2 * H + 60, git=fake.git, gh_read=read,
                   gh_post=lambda path, payload: posts.append(path), repo="o/r")
    assert posts == []
    # with the branch, the pushed lot needs no Worker runs listing either (one call less)
    fake2 = Fake(heads={PROPOSAL: ("a" * 40, T0 + 600), INTEGRATION: ("f" * 40, T0 + H)})
    out = wd.sweep(_tree(tmp_path / "b"), now=T0 + 2 * H + 60, git=fake2.git, gh_read=fake2.read,
                   gh_post=lambda path, payload: posts.append(path), repo="o/r")
    assert out == [f"{TASK}:WATCHDOG_PROGRAMMER_OK"] and posts == []


# --- The routine's instructions -------------------------------------------------

def test_the_procedure_names_passed_and_claim_passed():
    text = (ROOT / "pilot/orchestrator/PROGRAMADOR_AUTOMATICO.md").read_text("utf-8")
    assert "`passed`" in text and "CLAIM_PASSED" in text
    # the scheduled task's own instruction only points at the procedure: nothing to change there
    guide = (ROOT / "pilot/orchestrator/RUTINA_PROGRAMADOR.md").read_text("utf-8")
    assert "Sigue al pie de la letra\n  > `pilot/orchestrator/PROGRAMADOR_AUTOMATICO.md`" in guide
