#!/usr/bin/env python3
"""CHG-1022: an examiner run keeps a task only if its claim was the first.

The event routine starts one examiner run per label added to an exam-request
issue. When several issues are opened together, several runs read the same
queue before any of them claims, and each takes the oldest pending tasks: two
runs wrote the exam of req1426contrato1 (#1431) at the same time (claims at
06:19:00 and 06:19:34 on 17/12). The label examiner-working cannot prevent
it: adding a label that is already there changes nothing and fails nothing.

After labelling and posting its "escribiendo el examen" comment, the run
calls this check with the id of its own comment. It reads the issue's
comments once and decides:

  CLAIM_WON           its comment is the earliest claim of the current round;
  CLAIM_LOST:<id>     another run's claim (comment <id>) came first: the run
                      leaves this task alone (no label, no comment, no exam);
  CLAIM_UNVERIFIED:<why>  the comments could not be read, or its own comment
                      is not among them: the run does not go on with it.

The current round starts after the last terminal comment of the examiner
(task blocked, exam published) or of the route (exam withdrawn, E2): a claim
of an earlier round never makes a new one lose. Within a round, only claims
posted up to WINDOW_SECONDS before this one compete, so a run that died long
ago without a terminal comment cannot block the task forever. Earliest
creation time wins; the comment id breaks a tie. The check waits
SETTLE_SECONDS before reading, so that a claim posted a moment earlier is
already listed. Reads only public comments, never an exam.

API budget (LF-ROUTE-GITHUB-ACTIONS-API-QUOTA): one call per 100 comments of
the issue (exam-request issues have a handful), once per claim, at most two
claims per examiner run. Prints API_CALLS:EXAMINER_CLAIM:<n> on stderr.

CHG-1045: a claim that nobody works on expires. A claim posted under this
procedure carries LIVENESS_MARKER; the examiner then posts one ALIVE comment
at the start of each round (vuelta) of the task, and checks with
``--still-holds`` that the claim is still its own before each round, before
publishing and before blocking. ``claim_status`` (shared by the queue and the
route watchdog) says whether the current claim is alive: more than
EXPIRY_MINUTES without a signal (the claim or its ALIVE comments) is EXPIRED;
the route announces it once on the issue (EXPIRED_MARK, not a terminal: the
round and its spent vueltas go on) and the queue offers the task again. After
MAX_RETAKES announced expiries in a round, the next one is EXPIRED_LIMIT: the
owner decides. A claim without LIVENESS_MARKER (posted before this procedure)
never expires, as before. Only comments of trusted accounts count (author
association OWNER, MEMBER or COLLABORATOR; the route bot for its own
comments): anyone can comment on a public issue.

CHG-1232: a rejection before the exam ran, or of the environment, does not
spend a vuelta; it has its own limit (exam_rounds.py). The ALIVE comment then
also carries both counts (SPENT_MARK), so a session that takes the task again
goes on from them: ``claim_status`` gives them, and the claim check prints
them as ``spent`` with ``--task`` (same single read). What was spent belongs
to the task, not to the claim: "examen publicado" ends the claim round, but the
T40 of that exam may still fail and the examiner corrects it within the same
limits (_task_round). Only a block (of the examiner or of the route's T40
step: the owner decides) or a withdrawal (E2) sets the count to zero.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REPO = route_identity.ROUTE_REPO
BOT = route_identity.ACTIONS_BOT
CLAIM = "Examinador automático: escribiendo el examen"
TERMINAL = ("Examinador automático: tarea bloqueada",
            "Examinador automático: examen publicado",
            "Examen retirado (E2)")
PUBLISHED = TERMINAL[1]
# CHG-1232: what sets the count of a task to zero, besides the route's T40 block.
COUNT_RESET = (TERMINAL[0], TERMINAL[2])
WINDOW_SECONDS = 1800
SETTLE_SECONDS = 10
PER_PAGE = 100
MAX_PAGES = 10

# CHG-1045: claim expiry (señal de vida).
LIVENESS_MARKER = "<!-- LF_EXAMINER_LIVENESS_V1 -->"
ALIVE = "Examinador automático: sigue trabajando"
ALIVE_MARK = re.compile(r"<!-- LF_EXAMINER_ALIVE:([a-z][a-z0-9_-]{0,31}):([1-9]) -->")
EXPIRED_MARK = re.compile(r"<!-- LF_EXAMINER_CLAIM_EXPIRED:([a-z][a-z0-9_-]{0,31}):([0-9]+) -->")
LIMIT_MARK = re.compile(r"<!-- LF_EXAMINER_CLAIM_EXPIRED_LIMIT:([a-z][a-z0-9_-]{0,31}):([0-9]+) -->")
EXPIRY_MINUTES = 90
MAX_RETAKES = 2
MAX_ROUNDS = 3
# CHG-1232: rejections that do not spend a vuelta, each with its own limit.
SPENT_MARK = re.compile(r"<!-- LF_EXAMINER_SPENT:([a-z][a-z0-9_-]{0,31}):([0-9]{1,2}):([0-9]{1,2}) -->")
MAX_PREFLIGHT = 6
MAX_ENVIRONMENT = 3
# The route's comments on a failed T40 of the exam PR (exam_t40_failure.py).
T40_FAILED_MARK = re.compile(r"<!-- LF_EXAM_T40_FAILED:([a-z][a-z0-9_-]{0,31}):([0-9a-f]{12}):")
T40_BLOCKED_MARK = re.compile(r"<!-- LF_EXAM_T40_BLOCKED:([a-z][a-z0-9_-]{0,31}):([0-9a-f]{12}):")
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")


def _when(row: dict) -> datetime:
    return datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))


def _starts(row: dict, prefixes) -> bool:
    body = row.get("body")
    return isinstance(body, str) and body.lstrip().startswith(prefixes)


def decide(comments: list, own_id: int, window: int = WINDOW_SECONDS) -> str:
    """CLAIM_WON, CLAIM_LOST:<id> or CLAIM_UNVERIFIED:<why> for comment own_id."""
    try:
        rows = sorted((r for r in comments if isinstance(r, dict)),
                      key=lambda r: (_when(r), int(r["id"])))
    except (KeyError, TypeError, ValueError):
        return "CLAIM_UNVERIFIED:COMMENTS_INVALID"
    own = next((r for r in rows if r.get("id") == own_id), None)
    if own is None:
        return "CLAIM_UNVERIFIED:OWN_CLAIM_NOT_LISTED"
    if not _starts(own, CLAIM):
        return "CLAIM_UNVERIFIED:NOT_A_CLAIM"
    mine = (_when(own), own_id)
    author = (own.get("user") or {}).get("login")
    start = None
    for row in rows:
        # A round ends only with the examiner's or the route bot's terminal comment.
        if ((_when(row), int(row["id"])) < mine and _starts(row, TERMINAL)
                and (row.get("user") or {}).get("login") in (author, BOT)):
            start = (_when(row), int(row["id"]))
    earliest = _when(own) - timedelta(seconds=window)
    rivals = [r for r in rows
              if _starts(r, CLAIM) and r is not own
              # Only the examiner's own account claims: anyone can comment on
              # a public issue, and a comment of someone else never counts.
              and (r.get("user") or {}).get("login") == author
              and (start is None or (_when(r), int(r["id"])) > start)
              and _when(r) >= earliest
              and (_when(r), int(r["id"])) < mine]
    if rivals:
        return f"CLAIM_LOST:{rivals[0]['id']}"
    return "CLAIM_WON"


def _key(row: dict) -> tuple:
    return (_when(row), int(row["id"]))


def _login(row: dict) -> str | None:
    return (row.get("user") or {}).get("login")


def _trusted(row: dict) -> bool:
    return row.get("author_association") in TRUSTED and _login(row) != BOT


def _bot(row: dict) -> bool:
    return _login(row) == BOT


def _round(rows: list) -> list:
    """The comments of the current round: after the last terminal comment of
    a trusted account (blocked, published) or of the route bot (E2)."""
    start = -1
    for index, row in enumerate(rows):
        if _starts(row, TERMINAL) and (_trusted(row) or _bot(row)):
            start = index
    return rows[start + 1:]


def _marks(row: dict, pattern, task: str) -> list:
    """The route bot's marks of `pattern` for `task` in one comment."""
    if not _bot(row):
        return []
    return [m for m in pattern.finditer(str(row.get("body") or "")) if m.group(1) == task]


def _task_round(rows: list, task: str) -> list:
    """CHG-1232: the comments that count for the limits of `task`: after its
    last block or withdrawal. A published exam does not cut it."""
    start = -1
    for index, row in enumerate(rows):
        if ((_starts(row, COUNT_RESET) and (_trusted(row) or _bot(row)))
                or _marks(row, T40_BLOCKED_MARK, task)):
            start = index
    return rows[start + 1:]


def _executions(rows: list, task: str) -> int:
    """CHG-1232: vueltas spent in `rows` (_task_round). The highest ALIVE round
    is the one in progress, so it does not count, unless its exam was already
    published: whoever reads this again does so because that exam's T40
    failed. Never less than the T40 failures the route announced."""
    top, first = 0, -1
    for index, row in enumerate(rows):
        for m in ALIVE_MARK.finditer(str(row.get("body") or "")) if _trusted(row) else ():
            if m.group(1) == task and int(m.group(2)) > top:
                top, first = int(m.group(2)), index
    published = any(_starts(r, PUBLISHED) and _trusted(r) for r in rows[first + 1:])
    failed = {m.group(2) for r in rows for m in _marks(r, T40_FAILED_MARK, task)}
    return max(max(top, 1) if published else top - 1, len(failed), 0)


def claim_status(comments: list, task: str, now: datetime,
                 expiry_minutes: int = EXPIRY_MINUTES) -> dict:
    """CHG-1045: the state of the current claim of `task` from its issue's
    public comments. status is one of:

      LIVE           the holder posted a signal less than expiry_minutes ago;
      LEGACY         the holder's claim has no LIVENESS_MARKER: never expires;
      NO_CLAIM       no claim in the round (label put by hand?): as before;
      EXPIRED        no signal for more than expiry_minutes (announced False:
                     the route has not said so yet), or announced and not
                     retaken yet (announced True, holder None);
      EXPIRED_LIMIT  it expired again after MAX_RETAKES announced expiries
                     (or its limit notice is out): the owner decides.

    The route's notices cut the round into segments: a claim before the last
    notice never holds the task again. holder: the comment id of the earliest
    trusted claim after the last notice; last_signal: ISO time of its last
    signal (the claim, or a later ALIVE or claim comment of the same
    account); rounds_spent: vueltas known to be spent since the last block or
    withdrawal of the task (_executions; the interrupted one is not
    counted); retakes: expiries announced since the owner's last decision (a
    limit notice); expired_claim: the claim an EXPIRED or EXPIRED_LIMIT
    refers to."""
    try:
        rows = sorted((r for r in comments if isinstance(r, dict)), key=_key)
    except (KeyError, TypeError, ValueError):
        return {"status": "NO_CLAIM", "reason": "COMMENTS_INVALID", "holder": None,
                "rounds_spent": 0, "retakes": 0}
    counted = _task_round(rows, task)
    rows = _round(rows)
    cuts = [r for r in rows if _marks(r, EXPIRED_MARK, task) or _marks(r, LIMIT_MARK, task)]
    last_limit = max((i for i, r in enumerate(cuts) if _marks(r, LIMIT_MARK, task)), default=-1)
    retakes = sum(1 for r in cuts[last_limit + 1:] if _marks(r, EXPIRED_MARK, task))
    out = {"rounds_spent": _executions(counted, task), "retakes": retakes}
    marks = [(int(m.group(2)), int(m.group(3))) for r in counted if _trusted(r)
             for m in SPENT_MARK.finditer(str(r.get("body") or "")) if m.group(1) == task]
    if marks:   # CHG-1232: absent when nothing of the kind was spent
        out["preflight_spent"] = max(p for p, _ in marks)
        out["environment_spent"] = max(e for _, e in marks)
    segment = [r for r in rows if not cuts or _key(r) > _key(cuts[-1])]
    claims = [r for r in segment if _trusted(r) and _starts(r, CLAIM)]
    if not claims:
        if cuts:
            limit = _marks(cuts[-1], LIMIT_MARK, task)
            mark = (limit or _marks(cuts[-1], EXPIRED_MARK, task))[-1]
            return {**out, "status": "EXPIRED_LIMIT" if limit else "EXPIRED", "holder": None,
                    "expired_claim": int(mark.group(2)), "announced": True}
        return {**out, "status": "NO_CLAIM", "holder": None}
    holder = claims[0]
    out["holder"] = int(holder["id"])
    if LIVENESS_MARKER not in str(holder.get("body") or ""):
        return {**out, "status": "LEGACY"}
    signals = [holder] + [r for r in segment if _key(r) > _key(holder) and _trusted(r)
                          and _login(r) == _login(holder) and _starts(r, (ALIVE, CLAIM))]
    last = max(_when(r) for r in signals)
    out["last_signal"] = last.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if now - last <= timedelta(minutes=expiry_minutes):
        return {**out, "status": "LIVE"}
    return {**out, "status": "EXPIRED_LIMIT" if retakes >= MAX_RETAKES else "EXPIRED",
            "expired_claim": out["holder"], "announced": False}


def still_holds(comments: list, own_id: int, task: str) -> str:
    """CHG-1045: HOLD while `own_id` is the claim that holds the task;
    otherwise LOST:<why> (EXPIRED: the route announced an expiry after it;
    RETAKEN: another claim holds it; CLOSED: a terminal comment ended the
    round; NOT_FOUND; COMMENTS_INVALID). The examiner runs it (CLI
    ``--still-holds``) after each ALIVE signal, before publishing and before
    blocking, and on LOST leaves the task without touching anything. The CLI
    answers UNVERIFIED:GITHUB_READ (exit 2) when it cannot read: the examiner
    repeats it once and, if it still cannot, stops without publishing."""
    try:
        rows = sorted((r for r in comments if isinstance(r, dict)), key=_key)
        own = next((r for r in rows if int(r["id"]) == own_id), None)
    except (KeyError, TypeError, ValueError):
        return "LOST:COMMENTS_INVALID"
    if own is None:
        return "LOST:NOT_FOUND"
    later = [r for r in rows if _key(r) > _key(own)]
    if any(_starts(r, TERMINAL) and (_trusted(r) or _bot(r)) for r in later):
        return "LOST:CLOSED"
    # Any expiry the route announced after this claim ends it: its own, or
    # the holder's when this claim had lost the race (it never holds again).
    if any(_marks(r, EXPIRED_MARK, task) or _marks(r, LIMIT_MARK, task) for r in later):
        return "LOST:EXPIRED"
    status = claim_status(rows, task, datetime.max.replace(tzinfo=timezone.utc) - timedelta(days=1))
    holder = status.get("holder")
    if holder is not None and holder != own_id:
        return "LOST:RETAKEN"
    return "HOLD"


def alive_body(task: str, round_number: int, preflight: int = 0, environment: int = 0) -> str:
    """The examiner's signal at the start of round `round_number` (no exam
    content). CHG-1232: with what was spent without running the exam, if any."""
    if not (1 <= round_number <= MAX_ROUNDS):
        raise ValueError("ROUND_INVALID")
    if not (0 <= preflight <= MAX_PREFLIGHT and 0 <= environment <= MAX_ENVIRONMENT):
        raise ValueError("SPENT_INVALID")
    body = (f"{ALIVE} (vuelta {round_number}/{MAX_ROUNDS}).\n"
            f"<!-- LF_EXAMINER_ALIVE:{task}:{round_number} -->")
    if preflight or environment:
        body += (f"\nSin gastar vuelta: controles previos {preflight}/{MAX_PREFLIGHT}, "
                 f"fallos de entorno {environment}/{MAX_ENVIRONMENT}.\n"
                 f"<!-- LF_EXAMINER_SPENT:{task}:{preflight}:{environment} -->")
    return body


def spent(comments: list, task: str) -> dict:
    """CHG-1232: what `task` has already spent since its last block or withdrawal."""
    status = claim_status(comments, task, datetime.now(timezone.utc))
    return {"execution": status["rounds_spent"], "preflight": status.get("preflight_spent", 0),
            "environment": status.get("environment_spent", 0)}


def _comments(repo: str, issue: int) -> tuple[list, int]:
    rows, calls = [], 0
    for page in range(1, MAX_PAGES + 1):
        calls += 1
        out = subprocess.run(
            ["gh", "api", f"repos/{repo}/issues/{issue}/comments?per_page={PER_PAGE}&page={page}"],
            check=True, capture_output=True, text=True, timeout=60).stdout
        batch = json.loads(out)
        if not isinstance(batch, list):
            raise ValueError("COMMENTS_INVALID")
        rows.extend(batch)
        if len(batch) < PER_PAGE:
            return rows, calls
    raise ValueError("TOO_MANY_COMMENTS")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--comment-id", type=int, required=True)
    p.add_argument("--repo", default=REPO)
    p.add_argument("--settle", type=int, default=SETTLE_SECONDS)
    p.add_argument("--still-holds", action="store_true",
                   help="CHG-1045: is --comment-id (own claim) still the holder? (needs --task)")
    p.add_argument("--task", help="with a claim check: also print what the task already spent")
    a = p.parse_args(argv)
    if a.still_holds:
        if not a.task or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", a.task):
            p.error("--still-holds needs --task")
        calls = 0
        try:
            comments, calls = _comments(a.repo, a.issue)
            verdict = still_holds(comments, a.comment_id, a.task)
        except (subprocess.SubprocessError, OSError, ValueError):
            verdict = "UNVERIFIED:GITHUB_READ"
        print(f"API_CALLS:EXAMINER_CLAIM:{calls}", file=sys.stderr)
        print(json.dumps({"issue": a.issue, "comment_id": a.comment_id, "verdict": verdict}))
        return 0 if verdict == "HOLD" else 3 if verdict.startswith("LOST") else 2
    time.sleep(max(0, min(a.settle, 60)))
    calls, extra = 0, {}
    try:
        comments, calls = _comments(a.repo, a.issue)
        verdict = decide(comments, a.comment_id)
        if a.task:
            extra = {"spent": spent(comments, a.task)}
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        known = str(exc) if str(exc) in ("COMMENTS_INVALID", "TOO_MANY_COMMENTS") else None
        verdict = "CLAIM_UNVERIFIED:" + (known or ("COMMENTS_INVALID" if isinstance(exc, ValueError)
                                                   else "GITHUB_READ"))
    print(f"API_CALLS:EXAMINER_CLAIM:{calls}", file=sys.stderr)
    print(json.dumps({"issue": a.issue, "comment_id": a.comment_id, "verdict": verdict, **extra}))
    return 0 if verdict == "CLAIM_WON" else 3 if verdict.startswith("CLAIM_LOST") else 2


if __name__ == "__main__":
    raise SystemExit(main())
