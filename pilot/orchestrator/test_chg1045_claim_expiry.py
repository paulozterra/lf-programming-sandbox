"""CHG-1045: an examiner claim that nobody works on expires.

The claim (label examiner-working and the comment "escribiendo el examen")
had no expiry: a session that died left the task in flight forever. These
tests cover the signal of life, the expiry (from the last signal, 90 min), the
route's notice, the queue offering the task again, the limit for the owner,
and that nothing else changes (live, legacy, blocked, stale, closed).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pilot.orchestrator import examiner_claim as ec
from pilot.orchestrator import examiner_claim_watchdog as wd
from pilot.orchestrator import examiner_queue as eq
from pilot.orchestrator.test_t58_auto_examiner import TASK, _issue, _repo

ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
ME = "examinador"
CLAIM = ec.CLAIM + "\n" + ec.LIVENESS_MARKER


def _at(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _c(cid, minutes, body, login=ME, assoc="OWNER"):
    return {"id": cid, "created_at": _at(minutes), "body": body,
            "user": {"login": login}, "author_association": assoc}


def _bot(cid, minutes, body):
    return _c(cid, minutes, body, login=ec.BOT, assoc="NONE")


def _alive(cid, minutes, k, task=TASK):
    return _c(cid, minutes, ec.alive_body(task, k))


def _expired(cid, minutes, claim, task=TASK):
    return _bot(cid, minutes, f"<!-- LF_EXAMINER_CLAIM_EXPIRED:{task}:{claim} -->\naviso")


def _limit(cid, minutes, claim, task=TASK):
    return _bot(cid, minutes, f"<!-- LF_EXAMINER_CLAIM_EXPIRED_LIMIT:{task}:{claim} -->\naviso")


def _now(minutes):
    return T0 + timedelta(minutes=minutes)


# --- claim_status ---------------------------------------------------------------

def test_live_claim_counts_from_the_last_signal_not_from_the_claim():
    rows = [_c(1, 0, CLAIM), _alive(2, 1, 1), _alive(3, 70, 2), _alive(4, 140, 3)]
    # 200 min after the claim, but only 60 after the last signal: alive.
    status = ec.claim_status(rows, TASK, _now(200))
    assert status["status"] == "LIVE" and status["holder"] == 1
    assert status["last_signal"] == _at(140) and status["rounds_spent"] == 2


def test_no_signal_for_more_than_90_minutes_expires_not_announced():
    rows = [_c(1, 0, CLAIM), _alive(2, 1, 1), _alive(3, 40, 2)]
    assert ec.claim_status(rows, TASK, _now(130))["status"] == "LIVE"      # exactly 90
    status = ec.claim_status(rows, TASK, _now(131))
    assert status == {"status": "EXPIRED", "holder": 1, "expired_claim": 1, "announced": False,
                      "rounds_spent": 1, "retakes": 0, "last_signal": _at(40)}


def test_claim_without_liveness_marker_never_expires():
    # Posted under the procedure before CHG-1045 (rule 8: sessions in flight
    # are never cut).
    rows = [_c(1, 0, ec.CLAIM)]
    assert ec.claim_status(rows, TASK, _now(10_000))["status"] == "LEGACY"


def test_no_claim_comment_is_left_as_before():
    assert ec.claim_status([], TASK, _now(500))["status"] == "NO_CLAIM"
    assert ec.claim_status([_c(1, 0, "otra cosa")], TASK, _now(500))["status"] == "NO_CLAIM"


def test_only_trusted_accounts_count():
    rows = [_c(1, 0, CLAIM),
            _c(2, 100, ec.alive_body(TASK, 2), login="intruso", assoc="NONE"),
            _c(3, 101, CLAIM, login="intruso", assoc="CONTRIBUTOR")]
    status = ec.claim_status(rows, TASK, _now(120))
    assert status["status"] == "EXPIRED" and status["holder"] == 1 and status["rounds_spent"] == 0
    # A forged route notice from a person is not a notice.
    forged = rows + [_c(4, 121, f"<!-- LF_EXAMINER_CLAIM_EXPIRED:{TASK}:1 -->")]
    assert ec.claim_status(forged, TASK, _now(122))["announced"] is False


def test_announced_expiry_waits_for_a_retake_and_the_retake_holds():
    rows = [_c(1, 0, CLAIM), _alive(2, 1, 1), _alive(3, 30, 2), _expired(4, 125, 1)]
    status = ec.claim_status(rows, TASK, _now(130))
    assert status["status"] == "EXPIRED" and status["holder"] is None
    assert status["announced"] is True and status["expired_claim"] == 1
    assert status["rounds_spent"] == 1 and status["retakes"] == 1
    rows += [_c(5, 140, CLAIM), _alive(6, 141, 2)]
    status = ec.claim_status(rows, TASK, _now(150))
    assert status["status"] == "LIVE" and status["holder"] == 5 and status["rounds_spent"] == 1


def test_a_terminal_comment_starts_a_new_round():
    rows = [_c(1, 0, CLAIM), _alive(2, 1, 1), _expired(3, 95, 1),
            _c(4, 100, "Examinador automático: examen publicado en el PR #9."),
            _c(5, 300, CLAIM)]
    status = ec.claim_status(rows, TASK, _now(310))
    assert status["status"] == "LIVE" and status["retakes"] == 0
    # CHG-1232: publishing ends the claim round, not the count of the task: the
    # examiner is back because the T40 of that exam failed (vuelta 1 is spent).
    assert status["rounds_spent"] == 1


def test_third_expiry_in_a_round_goes_to_the_owner_and_his_decision_resets_it():
    rows = [_c(1, 0, CLAIM), _expired(2, 95, 1),
            _c(3, 100, CLAIM), _expired(4, 195, 3),
            _c(5, 200, CLAIM)]
    status = ec.claim_status(rows, TASK, _now(291))
    assert status["status"] == "EXPIRED_LIMIT" and status["expired_claim"] == 5
    assert status["announced"] is False and status["retakes"] == 2
    rows.append(_limit(6, 295, 5))
    status = ec.claim_status(rows, TASK, _now(300))
    assert status["status"] == "EXPIRED_LIMIT" and status["announced"] is True
    # The owner frees it (removes examiner-working, puts exam-retry): a new
    # claim holds, and the next expiry is retaken automatically again.
    rows += [_c(7, 400, CLAIM)]
    assert ec.claim_status(rows, TASK, _now(410))["status"] == "LIVE"
    status = ec.claim_status(rows, TASK, _now(491))
    assert status["status"] == "EXPIRED" and status["retakes"] == 0


def test_other_tasks_marks_are_ignored():
    rows = [_c(1, 0, CLAIM), _expired(2, 95, 1, task="req9frontend3")]
    status = ec.claim_status(rows, TASK, _now(96))
    assert status["status"] == "EXPIRED" and status["announced"] is False


def test_invalid_comments_never_expire_anything():
    assert ec.claim_status([{"id": 1}], TASK, _now(500))["status"] == "NO_CLAIM"


# --- still_holds ----------------------------------------------------------------

def test_still_holds_until_the_route_announces_the_expiry():
    rows = [_c(1, 0, CLAIM), _alive(2, 1, 1)]
    assert ec.still_holds(rows, 1, TASK) == "HOLD"
    assert ec.still_holds(rows + [_expired(3, 95, 1)], 1, TASK) == "LOST:EXPIRED"
    assert ec.still_holds(rows + [_limit(3, 95, 1)], 1, TASK) == "LOST:EXPIRED"


def test_the_retaking_claim_holds_and_the_old_one_never_again():
    rows = [_c(1, 0, CLAIM), _expired(2, 95, 1), _c(3, 100, CLAIM)]
    assert ec.still_holds(rows, 3, TASK) == "HOLD"
    assert ec.still_holds(rows, 1, TASK) == "LOST:EXPIRED"
    # An ALIVE that the old session posted late does not give it the task back.
    assert ec.still_holds(rows + [_alive(4, 101, 2)], 1, TASK) == "LOST:EXPIRED"


def test_a_claim_that_lost_the_race_never_holds():
    rows = [_c(1, 0, CLAIM), _c(2, 0.3, CLAIM)]
    assert ec.decide(rows, 2) == "CLAIM_LOST:1"
    assert ec.still_holds(rows, 2, TASK) == "LOST:RETAKEN"
    assert ec.still_holds(rows, 1, TASK) == "HOLD"


def test_still_holds_closed_and_not_found():
    rows = [_c(1, 0, CLAIM), _c(2, 5, "Examinador automático: tarea bloqueada (X).")]
    assert ec.still_holds(rows, 1, TASK) == "LOST:CLOSED"
    assert ec.still_holds(rows, 9, TASK) == "LOST:NOT_FOUND"
    assert ec.still_holds([{"id": "x"}], 1, TASK) == "LOST:COMMENTS_INVALID"


def test_decide_is_unchanged_for_an_expired_claim_long_ago():
    # The retake's claim wins: the expired one is outside the 30-min window.
    rows = [_c(1, 0, CLAIM), _expired(2, 95, 1), _c(3, 100, CLAIM)]
    assert ec.decide(rows, 3) == "CLAIM_WON"


def test_alive_body_has_no_content_and_bounds_the_round():
    assert ec.alive_body(TASK, 2) == (f"Examinador automático: sigue trabajando (vuelta 2/3).\n"
                                      f"<!-- LF_EXAMINER_ALIVE:{TASK}:2 -->")
    for bad in (0, 4):
        with pytest.raises(ValueError):
            ec.alive_body(TASK, bad)


def test_still_holds_cli(monkeypatch, capsys):
    rows = [_c(1, 0, CLAIM), _expired(2, 95, 1)]
    monkeypatch.setattr(ec, "_comments", lambda repo, issue: (rows, 1))
    assert ec.main(["--issue", "5", "--comment-id", "1", "--still-holds", "--task", TASK]) == 3
    out = capsys.readouterr()
    assert json.loads(out.out)["verdict"] == "LOST:EXPIRED" and "API_CALLS:EXAMINER_CLAIM:1" in out.err
    monkeypatch.setattr(ec, "_comments", lambda repo, issue: (rows[:1], 1))
    assert ec.main(["--issue", "5", "--comment-id", "1", "--still-holds", "--task", TASK]) == 0

    def boom(repo, issue):
        raise OSError("down")
    monkeypatch.setattr(ec, "_comments", boom)
    assert ec.main(["--issue", "5", "--comment-id", "1", "--still-holds", "--task", TASK]) == 2
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["verdict"] == "UNVERIFIED:GITHUB_READ"


# --- queue ----------------------------------------------------------------------

WORKING = ("exam-request", "examiner-working")


def _queue(root, comments, labels=WORKING, prs=(), now=_now(200), open_requests=frozenset({9})):
    calls = []

    def read(number):
        calls.append(number)
        return comments
    q = eq.build_queue([_issue(labels=labels)], list(prs), root, set(open_requests),
                       claim_comments=read, now=now)
    return q, calls


def test_queue_live_claim_stays_in_flight(tmp_path):
    _repo(tmp_path)
    q, calls = _queue(tmp_path, [_c(1, 0, CLAIM), _alive(2, 150, 2)])
    assert [r["task"] for r in q["in_flight"]] == [TASK] and q["pending"] == [] and calls == [50]


def test_queue_unannounced_expiry_stays_in_flight(tmp_path):
    _repo(tmp_path)
    q, _ = _queue(tmp_path, [_c(1, 0, CLAIM)])
    assert [r["task"] for r in q["in_flight"]] == [TASK] and q["pending"] == []


def test_queue_offers_an_announced_expiry_again(tmp_path):
    _repo(tmp_path)
    rows = [_c(1, 0, CLAIM), _alive(2, 1, 1), _alive(3, 30, 2), _expired(4, 125, 1)]
    q, _ = _queue(tmp_path, rows, labels=WORKING + ("exam-retry",))
    assert q["in_flight"] == []
    row = q["pending"][0]
    assert row["task"] == TASK and row["claim_expired"] is True
    assert row["expired_claim"] == 1 and row["rounds_spent"] == 1 and "exam_pr_open" not in row
    q, _ = _queue(tmp_path, rows, prs=[{"head": {"ref": f"exam/{TASK}"}}])
    assert q["pending"][0]["exam_pr_open"] is True


def test_queue_limit_goes_to_its_own_list(tmp_path):
    _repo(tmp_path)
    rows = [_c(1, 0, CLAIM), _expired(2, 95, 1), _c(3, 100, CLAIM), _expired(4, 195, 3),
            _c(5, 200, CLAIM), _limit(6, 295, 5)]
    q, _ = _queue(tmp_path, rows, now=_now(300))
    assert q["pending"] == q["in_flight"] == []
    assert q["claim_expired_limit"][0]["task"] == TASK


def test_queue_legacy_and_no_claim_stay_in_flight(tmp_path):
    _repo(tmp_path)
    for rows in ([_c(1, 0, ec.CLAIM)], []):
        q, _ = _queue(tmp_path, rows, now=_now(10_000))
        assert [r["task"] for r in q["in_flight"]] == [TASK]


def test_queue_blocked_stale_and_closed_do_not_read_comments(tmp_path):
    _repo(tmp_path)
    expired = [_c(1, 0, CLAIM), _expired(2, 95, 1)]
    q, calls = _queue(tmp_path, expired, labels=WORKING + ("examiner-blocked",))
    assert [r["task"] for r in q["blocked"]] == [TASK] and calls == []
    q, calls = _queue(tmp_path, expired, open_requests=frozenset())
    assert [r["task"] for r in q["stale"]] == [TASK] and calls == []


def test_queue_without_claim_comments_is_as_before(tmp_path):
    _repo(tmp_path)
    q = eq.build_queue([_issue(labels=WORKING)], [], tmp_path, {9})
    assert [r["task"] for r in q["in_flight"]] == [TASK] and q["claim_expired_limit"] == []


def test_queue_unreadable_comments_block_the_queue(tmp_path):
    _repo(tmp_path)
    with pytest.raises(eq.QueueBlocked):
        eq.build_queue([_issue(labels=WORKING)], [], tmp_path, {9},
                       claim_comments=lambda n: None, now=_now(1))


# --- route watchdog ---------------------------------------------------------------

class Fake:
    def __init__(self, comments, labels=WORKING):
        self.comments, self.labels = comments, labels
        self.reads, self.posts = [], []

    def read(self, path):
        self.reads.append(path)
        if "/comments" in path:
            return self.comments
        return [_issue(labels=self.labels)]

    def post(self, path, payload):
        self.posts.append((path, payload))


def _sweep(fake, now, request_open=lambda slug: True):
    return wd.sweep(now=now, gh_read=fake.read, gh_post=fake.post,
                    request_open=request_open, repo="o/r")


def test_watchdog_announces_once_and_wakes_the_examiner():
    fake = Fake([_c(1, 0, CLAIM), _alive(2, 1, 1), _alive(3, 30, 2)])
    assert _sweep(fake, _now(121)) == [f"{TASK}:EXAMINADOR_RECLAMO_VENCIDO"]
    (cpath, comment), (lpath, label) = fake.posts
    assert cpath == "repos/o/r/issues/50/comments" and lpath == "repos/o/r/issues/50/labels"
    assert label == {"labels": ["exam-retry"]}
    assert f"<!-- LF_EXAMINER_CLAIM_EXPIRED:{TASK}:1 -->" in comment["body"]
    assert "vuelta 2 de 3" in comment["body"] and "vueltas gastadas: 1" in comment["body"]
    # The notice is in the comments now: never twice.
    fake2 = Fake(fake.comments + [_bot(9, 122, comment["body"])])
    assert _sweep(fake2, _now(200)) == [f"{TASK}:EXAMINADOR_RECLAMO_VENCIDO_ALREADY_SENT"]
    assert fake2.posts == []


def test_watchdog_limit_notice_has_no_label():
    rows = [_c(1, 0, CLAIM), _expired(2, 95, 1), _c(3, 100, CLAIM), _expired(4, 195, 3),
            _c(5, 200, CLAIM)]
    fake = Fake(rows)
    assert _sweep(fake, _now(291)) == [f"{TASK}:EXAMINADOR_RECLAMO_VENCIDO_TOPE"]
    [(path, payload)] = fake.posts
    assert f"<!-- LF_EXAMINER_CLAIM_EXPIRED_LIMIT:{TASK}:5 -->" in payload["body"]


def test_watchdog_leaves_live_legacy_blocked_and_closed_alone():
    assert _sweep(Fake([_c(1, 0, CLAIM)]), _now(30)) == [f"{TASK}:CLAIM_LIVE"]
    assert _sweep(Fake([_c(1, 0, ec.CLAIM)]), _now(10_000)) == [f"{TASK}:CLAIM_LEGACY"]
    blocked = Fake([_c(1, 0, CLAIM)], labels=WORKING + ("examiner-blocked",))
    assert _sweep(blocked, _now(500)) == ["WATCHDOG_EXAMINER_CLAIM_NONE"] and blocked.posts == []
    closed = Fake([_c(1, 0, CLAIM)])
    assert _sweep(closed, _now(500), request_open=lambda s: False) == [f"{TASK}:REQUEST_NOT_OPEN"]
    assert closed.posts == []


def test_watchdog_body_has_no_exam_content():
    status = {"expired_claim": 1, "rounds_spent": 0, "last_signal": _at(0)}
    for code in (wd.CODE, wd.LIMIT_CODE):
        text = wd.body(code, {"task": TASK}, status)
        assert "holdout" not in text and ".age" not in text and "oracle" not in text


def test_watchdog_main_dry_run_never_writes(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    fake = Fake([_c(1, 0, CLAIM)])
    monkeypatch.setattr(wd, "_gh", lambda args, payload=None: (
        (_ for _ in ()).throw(AssertionError("write")) if payload is not None else fake.read(args[-1])))
    monkeypatch.setattr(wd, "_now", lambda: _now(500))
    import pilot.orchestrator.request_lifecycle as rl
    monkeypatch.setattr(rl, "request_state", lambda slug, api, root=None: rl.OPEN)
    assert wd.main(["--sweep", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "DRY_RUN_WOULD_WRITE:repos/o/r/issues/50/comments:**`EXAMINADOR_RECLAMO_VENCIDO`**" in out
    assert "DRY_RUN_WOULD_WRITE:repos/o/r/issues/50/labels" in out
    assert out.strip().endswith("API_CALLS:WATCHDOG_EXAMINER_CLAIM:2")


# --- real case: #1540 (req1520frontend3, 20/12/2026) --------------------------------

def _real_1540():
    """The four public comments of #1540, as GitHub listed them on 20/12 at
    23:56Z (ids, times, author and the code lines; no exam content exists in
    them). Both claims were posted under the procedure before CHG-1045."""
    def row(cid, when, body):
        return {"id": cid, "created_at": when, "body": body,
                "user": {"login": "paulozterra"}, "author_association": "OWNER"}
    return [row(7890938123, "2026-12-20T17:09:58Z", ec.CLAIM),
            row(7891246038, "2026-12-20T17:30:00Z",
                "Examinador automático: tarea bloqueada tras 3 vueltas."),
            row(7895844211, "2026-12-20T22:30:56Z", ec.CLAIM),
            row(7896899075, "2026-12-20T23:42:19Z",
                "Examinador automático: tarea bloqueada. Último código: "
                "EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite")]


def test_1540_as_it_is_now_nothing_changes():
    rows = _real_1540()
    now = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)
    assert ec.claim_status(rows, "req1520frontend3", now)["status"] == "NO_CLAIM"
    # While it was being written (23:00Z): a claim of the old procedure.
    during = rows[:3]
    assert ec.claim_status(during, "req1520frontend3",
                           datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc))["status"] == "LEGACY"


def test_1540_under_the_new_procedure_is_never_cut():
    # The same 71 minutes without a public sign, with the marker: N = 90
    # still covers them; with an ALIVE per vuelta it would have had signals.
    rows = _real_1540()[:3]
    rows[2] = dict(rows[2], body=CLAIM)
    status = ec.claim_status(rows, "req1520frontend3",
                             datetime(2026, 12, 20, 23, 42, 18, tzinfo=timezone.utc))
    assert status["status"] == "LIVE" and status["holder"] == 7895844211


# --- wiring -----------------------------------------------------------------------

def test_scheduled_watchdog_runs_it_without_failing_the_job():
    text = (ROOT / ".github/workflows/request-failure-watchdog.yml").read_text()
    step = text.split("Examiner claim expiry notice (CHG-1045")[1].split("- name:")[0]
    assert "if: always() && github.event_name != 'workflow_run'" in step
    assert "continue-on-error: true" in step
    assert "pilot/orchestrator/examiner_claim_watchdog.py --sweep" in step
    assert "LF_GH_READ_TOKEN" in step


def test_instructions_carry_the_signal_of_life_and_the_retake():
    text = (ROOT / "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md").read_text()
    for needle in ("<!-- LF_EXAMINER_LIVENESS_V1 -->", "--still-holds", "claim_expired",
                   "claim_expired_limit", "EXAMINADOR_RECLAMO_VENCIDO", "alive_body"):
        assert needle in text, needle
