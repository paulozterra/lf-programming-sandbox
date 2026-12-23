#!/usr/bin/env python3
"""CHG-1031: the queue of the programmer routine "Programador LF".

Continuity design CHG-1025, §1.4 step 2 and §4 (owner decisions P1, P6, P7):
the lots the owner assigned to Claude (``programmer_assignment.json``, label
``lf-programmer-claude``) that are ready for a proposal, from the main clone
and git, plus the request issue's comments:

* ``pending``: ready, attempts left, no active claim, nothing waiting for a
  verdict: the run may claim it (``programmer_claim.py``) with ``attempt``;
* ``in_progress``: another run's claim of the same attempt is younger than
  the claim window and nothing was pushed after it;
* ``waiting_verdict``: a proposal was pushed after the last verdict and the
  push guard did not refuse it: the Worker will answer (the run retires);
* ``blocked``: ``LF_NATIVE_LOT_BLOCKED`` for the task, 3 attempts spent, or an
  exhaustion draft newer than the lot (only the owner reopens it);
* ``passed`` (CHG-1150): its last attempt passed (``programmer_watchdog.passed``:
  its native integration branch exists or the bot's S2 verdict says
  ``NINGUNO``), attempt 3 with human review included. It is no longer the
  programmer's work while the implemented registry catches up (that took more
  than an hour on req-1520): never ``pending``, never ``in_progress`` and never
  one of the ``max_lots_at_once``. Its ``attempt`` is the one that passed.

Quota rules (P7): the exam always goes first (with an open ``exam-request``
issue that is not ``examiner-blocked``, nothing is pending this run; only the
count is read, never the issue); at most ``max_lots_at_once`` lots at once
(active claims included); at most ``daily_attempt_cap`` claims per UTC day
over the requests that have or had a Claude lot; when the cap is reached the
run comments ``PROGRAMADOR_SIN_CUOTA`` once per day on each request with a
pending lot (``notices``) and stops.

It never reads ``pilot/holdouts/``, ``claude_meta``, exam branches or
exam-request bodies. API budget (LF-ROUTE-GITHUB-ACTIONS-API-QUOTA): with no
Claude lot on main, 0 calls (every request today); otherwise 1 listing of
open issues and, per request with a Claude lot, the comments since its oldest
Claude lot became registered (at most 5 pages). Branch heads come from
``git ls-remote``. Prints ``API_CALLS:PROGRAMMER_ROUTINE:<n>`` on stderr.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import datetime as dt
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

from pilot.config.project_config import storage_path
from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import programmer_claim as claim
from pilot.orchestrator import programmer_watchdog as wd

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
REPO = route_identity.ROUTE_REPO
SCHEMA = "LF_PROGRAMMER_QUEUE_V1"
BOT = route_identity.ACTIONS_BOT
QUOTA_CODE = "PROGRAMADOR_SIN_CUOTA"
FEEDBACK = re.compile(r"<!-- LF_NATIVE_VISIBLE_FEEDBACK:([a-z][a-z0-9_-]{0,31}):([0-9a-f]{40}):([1-3]) -->")
LOT_BLOCKED = re.compile(r"<!-- LF_NATIVE_LOT_BLOCKED:(?:worker|precheck):([a-z][a-z0-9_-]{0,31}):[0-9a-f]{40} -->")
REJECTED = re.compile(r"<!-- LF_NATIVE_PUSH_REJECTED:([a-z][a-z0-9_-]{0,31}):([0-9a-f]{40}):[A-Z0-9_]+ -->")
CLAIM = re.compile(r"<!-- " + claim.MARKER + r":([a-z][a-z0-9_-]{0,31}):([1-3]) -->")


def quota_marker(day: str) -> str:
    return f"<!-- {QUOTA_CODE}:{day} -->"


def _stamp(text) -> int:
    return int(dt.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp())


def lot_state(lot: dict, comments: list[dict], head: tuple[str, int] | None,
              refs: dict[str, int], now: int, window_minutes: int) -> dict:
    """The state of one Claude lot from its request's comments and git."""
    task = lot["task"]
    bot = [c for c in comments if (c.get("user") or {}).get("login") == BOT]
    feedback = [(int(m.group(3)), _stamp(c["created_at"])) for c in bot
                for m in FEEDBACK.finditer(str(c.get("body", ""))) if m.group(1) == task]
    spent = max([n for n, _ in feedback] or [0])
    last_verdict = max([t for _, t in feedback] or [lot["registered"]])
    row = {"request": lot["request"], "issue": lot["issue"], "task": task, "lot": lot["lot"],
           "attempt": spent + 1}
    if any(m.group(1) == task for c in bot for m in LOT_BLOCKED.finditer(str(c.get("body", "")))):
        return dict(row, state="blocked", reason="LF_NATIVE_LOT_BLOCKED")
    signal = wd.passed(task, refs, comments)
    if signal is not None:
        return dict(row, state="passed", attempt=max(spent, 1), reason=signal)
    if spent >= 3:
        return dict(row, state="blocked", reason="ATTEMPTS_SPENT")
    blocked = max([t for ref, t in refs.items() if ref.startswith("lf/chain-blocked/" + lot["request"] + "-")]
                  or [0])
    if blocked >= lot["registered"] and blocked >= last_verdict:
        return dict(row, state="blocked", reason="CHAIN_BLOCKED_DRAFT")
    rejected = {m.group(2) for c in bot for m in REJECTED.finditer(str(c.get("body", "")))
                if m.group(1) == task}
    if head is not None and head[1] > last_verdict and head[0] not in rejected:
        return dict(row, state="waiting_verdict", head=head[0])
    pushed = head[1] if head is not None else 0
    claims = [c for c in comments for m in CLAIM.finditer(str(c.get("body", "")))
              if m.group(1) == task and int(m.group(2)) == spent + 1]
    for c in sorted(claims, key=lambda c: _stamp(c["created_at"]), reverse=True):
        at = _stamp(c["created_at"])
        if now - at < window_minutes * 60 and pushed <= at:
            return dict(row, state="in_progress", claim_id=c.get("id"))
    return dict(row, state="pending")


def build(root: Path, *, now: int, git, gh_read, request: str | None = None, cfg: dict | None = None) -> dict:
    cfg = cfg or claim.config()
    lots = wd.candidates(root, git, programmer="claude")
    if request is not None:
        if not pa.REQUEST.fullmatch(request):
            raise ValueError("PROGRAMMER_QUEUE_REQUEST_INVALID")
    out = {"schema_version": SCHEMA, "pending": [], "in_progress": [], "waiting_verdict": [],
           "blocked": [], "passed": [], "notices": [], "quota": {"cap": cfg["daily_attempt_cap"], "used": 0,
                                                   "exhausted": False},
           "exam_first": {"pending_exams": 0}}
    # Requests that have or had a Claude lot carry today's claims (quota).
    history = sorted({folder.parent.name for folder in
                      storage_path("requests_root", root=root).glob("req-*/" + pa.FILE)
                      if pa.any_claude(folder.parent.name, root=root)})
    if not lots and not history:
        return out
    issues = gh_read(f"repos/{REPO}/issues?state=open&per_page=100") or []
    open_issues = {}
    for row in issues:
        if not isinstance(row, dict) or row.get("pull_request"):
            continue
        labels = {x.get("name") for x in row.get("labels") or [] if isinstance(x, dict)}
        open_issues[row.get("number")] = labels
        if "exam-request" in labels and "examiner-blocked" not in labels:
            out["exam_first"]["pending_exams"] += 1
    lots = [lot for lot in lots if lot["issue"] in open_issues]
    day = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d")
    day_start = _stamp(day + "T00:00:00Z")
    requests = sorted({lot["request"] for lot in lots} | {r for r in history if int(r[4:]) in open_issues})
    commits = wd.head_commits(git, sorted({lot["task"] for lot in lots}),
                              sorted({lot["request"] for lot in lots}))
    refs = {ref: when for ref, (_, when) in commits.items()}
    comments_by_request = {}
    for req in requests:
        since_at = min([lot["registered"] for lot in lots if lot["request"] == req] + [day_start])
        since = dt.datetime.fromtimestamp(since_at, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = []
        for page in range(1, 6):
            batch = gh_read(f"repos/{REPO}/issues/{int(req[4:])}/comments?since={since}&per_page=100&page={page}")
            if not isinstance(batch, list):
                raise ValueError("PROGRAMMER_QUEUE_COMMENTS_INVALID")
            rows.extend(b for b in batch if isinstance(b, dict))
            if len(batch) < 100:
                break
        comments_by_request[req] = rows
    used = 0
    for rows in comments_by_request.values():
        used += sum(1 for c in rows if CLAIM.search(str(c.get("body", "")))
                    and _stamp(c["created_at"]) >= day_start)
    out["quota"]["used"] = used
    states = []
    for lot in lots:
        head = commits.get("lf/native-proposal/" + lot["task"])
        states.append(lot_state(lot, comments_by_request.get(lot["request"], []), head, refs, now,
                                int(cfg["claim_window_minutes"])))
    for row in states:
        if row["state"] != "pending":
            out[row["state"]].append(row)
    candidates = [row for row in states if row["state"] == "pending"
                  and (request is None or row["request"] == request)]
    if used >= cfg["daily_attempt_cap"]:
        out["quota"]["exhausted"] = True
        for issue in sorted({row["issue"] for row in candidates}):
            rows = comments_by_request.get(f"req-{issue}", [])
            if not any(quota_marker(day) in str(c.get("body", "")) for c in rows):
                out["notices"].append({"issue": issue, "code": QUOTA_CODE, "body": quota_body(day, cfg)})
        return out
    if cfg.get("exam_first") and out["exam_first"]["pending_exams"]:
        return out
    room = max(0, min(int(cfg["max_lots_at_once"]) - len(out["in_progress"]), cfg["daily_attempt_cap"] - used))
    out["pending"] = candidates[:room]
    return out


def quota_body(day: str, cfg: dict) -> str:
    return "\n".join([
        quota_marker(day),
        f"**`{QUOTA_CODE}`**: la rutina «Programador LF» llegó hoy ({day}, UTC) a su tope de "
        f"{cfg['daily_attempt_cap']} intentos de Claude (`pilot/orchestrator/programmer_v1.json`). "
        "Deja los lotes de este pedido hasta mañana; nada se pierde y ningún intento se cobra. "
        f"El owner decide si los devuelve a GPT quitando la etiqueta `{pa.OWNER_LABEL}`."])


def _gh(path: str):
    done = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("PROGRAMMER_QUEUE_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--request", default=None, help="only this request's lots (event run)")
    args = parser.parse_args(argv)
    calls = [0]

    def read(path):
        calls[0] += 1
        return _gh(path)

    try:
        value = build(ROOT, now=int(dt.datetime.now(dt.timezone.utc).timestamp()),
                      git=lambda *a: wd._git(ROOT, *a), gh_read=read, request=args.request)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"API_CALLS:PROGRAMMER_ROUTINE:{calls[0]}", file=sys.stderr)
        print(json.dumps({"schema_version": SCHEMA, "error": "PROGRAMMER_QUEUE_FAILED:" + type(exc).__name__}))
        return 1
    print(f"API_CALLS:PROGRAMMER_ROUTINE:{calls[0]}", file=sys.stderr)
    print(json.dumps(value, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
