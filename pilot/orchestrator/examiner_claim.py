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
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta

REPO = "paulozterra/lf-programming-sandbox"
BOT = "github-actions[bot]"
CLAIM = "Examinador automático: escribiendo el examen"
TERMINAL = ("Examinador automático: tarea bloqueada",
            "Examinador automático: examen publicado",
            "Examen retirado (E2)")
WINDOW_SECONDS = 1800
SETTLE_SECONDS = 10
PER_PAGE = 100
MAX_PAGES = 10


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
    a = p.parse_args(argv)
    time.sleep(max(0, min(a.settle, 60)))
    calls = 0
    try:
        comments, calls = _comments(a.repo, a.issue)
        verdict = decide(comments, a.comment_id)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        known = str(exc) if str(exc) in ("COMMENTS_INVALID", "TOO_MANY_COMMENTS") else None
        verdict = "CLAIM_UNVERIFIED:" + (known or ("COMMENTS_INVALID" if isinstance(exc, ValueError)
                                                   else "GITHUB_READ"))
    print(f"API_CALLS:EXAMINER_CLAIM:{calls}", file=sys.stderr)
    print(json.dumps({"issue": a.issue, "comment_id": a.comment_id, "verdict": verdict}))
    return 0 if verdict == "CLAIM_WON" else 3 if verdict.startswith("CLAIM_LOST") else 2


if __name__ == "__main__":
    raise SystemExit(main())
