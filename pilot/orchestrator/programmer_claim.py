#!/usr/bin/env python3
"""CHG-1031: the programmer routine keeps a lot only if its claim was the first.

Generalizes the examiner's check (CHG-1022, ``examiner_claim.py``) to the
programmer routine "Programador LF" (continuity design CHG-1025, §1.4). The
event routine starts one run per ``lf-lot-ready`` label and one every hour as
backup; two runs that read the queue at the same time would program the same
lot. Each run posts its claim on the request issue, with its own marker so it
never competes with the examiner's:

    Programador Claude: programando <task> (intento <n>)
    <!-- LF_PROGRAMMER_CLAIM:<task>:<n> -->

and then calls this check with the id of that comment:

  CLAIM_WON           its comment is the earliest claim of that task and
                      attempt inside the window;
  CLAIM_LOST:<id>     another run's claim (comment <id>) came first: leave the
                      lot alone (no push, no comment);
  CLAIM_UNVERIFIED:<why>  the comments could not be read or its own comment
                      is not among them: do not go on with it;
  CLAIM_PASSED:<signal>  CHG-1150: the claim came first, but the lot's last
                      attempt already passed (``programmer_watchdog.passed``,
                      the queue's own rule: its integration branch, by
                      ``git ls-remote``, or the bot's S2 verdict among the
                      comments just read): leave the lot alone (no push).

A claim is per attempt, so a new attempt after a verdict starts a new round.
Only claims of the same account count (anyone can comment on a public issue),
and only those posted up to ``claim_window_minutes`` (programmer_v1.json, 90:
a session lasts 20 to 40 minutes) before this one, so a run that died never
blocks the lot for long. Earliest creation wins; the comment id breaks a tie.

API budget (LF-ROUTE-GITHUB-ACTIONS-API-QUOTA): one page of the issue's
comments since the window started (request issues can be long, so never the
whole issue), once per claim, at most two claims per run. Prints
``API_CALLS:PROGRAMMER_ROUTINE:<n>`` on stderr.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pilot.orchestrator import programmer_watchdog as wd

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "pilot/orchestrator/programmer_v1.json"
REPO = route_identity.ROUTE_REPO
MARKER = "LF_PROGRAMMER_CLAIM"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
PER_PAGE = 100
MAX_PAGES = 5


def config() -> dict:
    value = json.loads(CONFIG.read_text(encoding="utf-8"))
    if value.get("schema_version") != "LF_PROGRAMMER_ROUTINE_V1":
        raise ValueError("PROGRAMMER_CONFIG_INVALID")
    return value


def marker(task: str, attempt: int) -> str:
    if not TASK.fullmatch(task) or attempt not in (1, 2, 3):
        raise ValueError("PROGRAMMER_CLAIM_INVALID")
    return f"<!-- {MARKER}:{task}:{attempt} -->"


def body(task: str, attempt: int) -> str:
    return f"Programador Claude: programando `{task}` (intento {attempt})\n{marker(task, attempt)}"


def _when(row: dict) -> datetime:
    return datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))


def decide(comments: list, own_id: int, task: str, attempt: int, window_minutes: int) -> str:
    """CLAIM_WON, CLAIM_LOST:<id> or CLAIM_UNVERIFIED:<why> for comment own_id."""
    sign = marker(task, attempt)
    try:
        rows = sorted((r for r in comments if isinstance(r, dict)),
                      key=lambda r: (_when(r), int(r["id"])))
    except (KeyError, TypeError, ValueError):
        return "CLAIM_UNVERIFIED:COMMENTS_INVALID"
    own = next((r for r in rows if r.get("id") == own_id), None)
    if own is None:
        return "CLAIM_UNVERIFIED:OWN_CLAIM_NOT_LISTED"
    if sign not in str(own.get("body", "")):
        return "CLAIM_UNVERIFIED:NOT_A_CLAIM"
    mine = (_when(own), own_id)
    author = (own.get("user") or {}).get("login")
    earliest = _when(own) - timedelta(minutes=window_minutes)
    rivals = [r for r in rows
              if r is not own and sign in str(r.get("body", ""))
              and (r.get("user") or {}).get("login") == author
              and _when(r) >= earliest and (_when(r), int(r["id"])) < mine]
    if rivals:
        return f"CLAIM_LOST:{rivals[0]['id']}"
    return "CLAIM_WON"


def still_open(verdict: str, task: str, comments: list, git) -> str:
    """CHG-1150: a won claim of a lot whose last attempt passed is
    ``CLAIM_PASSED:<signal>``. Same rule as the queue (no REST call: the
    integration branches come from ``git ls-remote``; a git failure leaves
    only the comments to judge)."""
    try:
        refs = wd.integration_refs(git, task)
    except (subprocess.SubprocessError, OSError):
        refs = set()
    signal = wd.passed(task, refs, comments)
    return verdict if signal is None else "CLAIM_PASSED:" + signal


def _comments(repo: str, issue: int, since: str) -> tuple[list, int]:
    rows, calls = [], 0
    for page in range(1, MAX_PAGES + 1):
        calls += 1
        out = subprocess.run(
            ["gh", "api", f"repos/{repo}/issues/{issue}/comments?since={since}&per_page={PER_PAGE}&page={page}"],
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
    p.add_argument("--task", required=True)
    p.add_argument("--attempt", type=int, required=True)
    p.add_argument("--repo", default=REPO)
    a = p.parse_args(argv)
    cfg = config()
    window = int(cfg["claim_window_minutes"])
    time.sleep(max(0, min(int(cfg["claim_settle_seconds"]), 60)))
    calls = 0
    since = (datetime.now(timezone.utc) - timedelta(minutes=window + 10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        comments, calls = _comments(a.repo, a.issue, since)
        verdict = decide(comments, a.comment_id, a.task, a.attempt, window)
        if verdict == "CLAIM_WON":
            verdict = still_open(verdict, a.task, comments, lambda *args: wd._git(ROOT, *args))
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        known = str(exc) if str(exc) in ("COMMENTS_INVALID", "TOO_MANY_COMMENTS",
                                         "PROGRAMMER_CLAIM_INVALID") else None
        verdict = "CLAIM_UNVERIFIED:" + (known or ("COMMENTS_INVALID" if isinstance(exc, ValueError)
                                                   else "GITHUB_READ"))
    print(f"API_CALLS:PROGRAMMER_ROUTINE:{calls}", file=sys.stderr)
    print(json.dumps({"issue": a.issue, "comment_id": a.comment_id, "task": a.task,
                      "attempt": a.attempt, "verdict": verdict}))
    return 0 if verdict == "CLAIM_WON" else 3 if verdict.startswith(("CLAIM_LOST", "CLAIM_PASSED")) else 2


if __name__ == "__main__":
    raise SystemExit(main())
