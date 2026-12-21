#!/usr/bin/env python3
"""CHG-1201 rehearsal: an owner's ready-to-merge label on a PR that is clean
now but started no Train, replayed on real PRs with the side's own Policy C.

    clean_label_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own pilot/auto_integrate.py
decides (evaluate_human_labeled). GitHub is read with the job's read-only
GITHUB_TOKEN (GH_TOKEN) as it was at each real moment: label events and
sandbox-train runs created later are left out, and a run finished later is
seen queued or in progress. The PR is seen open and clean (its mergeability
at that moment, stated per case); every write is recorded, none is sent, and
a recorded Train dispatch appears as a queued run in the next moment of the
same case, as on GitHub.

Cases (real PRs, real label events and Train runs):
  pr1567   labeled 20:33:25Z on 21/12/2026 while in conflict with main (#1566
           had entered at 20:33:02Z); a push at 20:33:59Z resolved it. Policy C
           ran at 20:34:05Z, 20:42:45Z and 20:45:19Z; the Train was dispatched
           by hand at 20:52:51Z. Expected: main answers
           HUMAN_CLEAN_TRAIN_BY_EVENT three times with no dispatch; CHG-1201
           waits at 20:34:05Z (40 s, inside the grace), dispatches once at
           20:42:45Z and sees that Train queued at 20:45:19Z.
  pr1566   labeled clean 20:32:36Z, its own pull_request Train started at
           20:32:39Z; at 20:32:58Z no side dispatches.
  pr1548   a bot label (Policy C's own, 05:34:55Z): R4 owns it; replayed as if
           still open at 05:40:00Z, no side dispatches from this path.

Facts: <case>_decisions, <case>_dispatches, writes_sent (always 0), api_calls.
"""
from __future__ import annotations

import copy
import io
import json
import os
import re
import sys
import traceback
from contextlib import redirect_stderr
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, quote, urlencode

TRAIN_RUNS = "/actions/workflows/sandbox-train.yml/runs"
DISPATCH = "/actions/workflows/sandbox-train.yml/dispatches"

CASES = (
    ("pr1567", 1567, ("2026-12-21T20:34:05Z", "2026-12-21T20:42:45Z", "2026-12-21T20:45:19Z")),
    ("pr1566", 1566, ("2026-12-21T20:32:58Z",)),
    ("pr1548", 1548, ("2026-12-21T05:40:00Z",)),
)


def when(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class Replay:
    """Policy C's GitHub interface (request/pages) as of a past moment."""

    def __init__(self, real, number: int, as_of: str, queued: list[dict], cache: dict):
        self.real, self.number, self.as_of = real, number, when(as_of)
        self.stamp, self.queued, self.cache = as_of, queued, cache
        self.writes: list[dict] = []

    def _get(self, path):
        if path not in self.cache:
            self.cache[path] = self.real.request("GET", path)
        return copy.deepcopy(self.cache[path])

    def _later(self, value) -> bool:
        moment = when(value)
        return moment is not None and moment > self.as_of

    def _run_view(self, run):
        if run.get("status") == "completed" and self._later(run.get("updated_at")):
            started = when(run.get("run_started_at"))
            run = dict(run, conclusion=None,
                       status="in_progress" if started and started <= self.as_of else "queued")
        return run

    def request(self, method, path, data=None, *, raw=False):
        if method != "GET":
            self.writes.append({"method": method, "path": path, "body": data})
            if path == DISPATCH:
                self.queued.append({
                    "id": 10 ** 12 + len(self.queued), "event": "workflow_dispatch",
                    "status": "queued", "conclusion": None, "created_at": self.stamp,
                    "updated_at": self.stamp, "head_branch": "main",
                    "head_repository": {"full_name": self.real.repository},
                    "display_title": f"sandbox-train PR #{data['inputs']['pr_number']}"})
            return {}
        if path == f"/pulls/{self.number}":
            pr = self._get(path)
            return dict(pr, state="open", merged=False, mergeable=True, draft=False)
        match = re.fullmatch(re.escape(TRAIN_RUNS) + r"\?(.*)", path)
        if match:
            query = dict(parse_qsl(match.group(1)))
            query.update(per_page="100", created="<=" + self.stamp)
            rows = self._get(TRAIN_RUNS + "?" + urlencode(query, quote_via=quote, safe=":<="))
            runs = [self._run_view(r) for r in rows.get("workflow_runs", [])
                    if not self._later(r.get("created_at"))]
            runs += [copy.deepcopy(r) for r in self.queued if r["event"] == query.get("event")]
            return {"total_count": len(runs), "workflow_runs": runs}
        return self._get(path)

    def pages(self, path, field):
        key = "pages:" + path
        if key not in self.cache:
            self.cache[key] = self.real.pages(path, field)
        rows = copy.deepcopy(self.cache[key])
        if path == f"/issues/{self.number}/events":
            rows = [r for r in rows if not self._later(r.get("created_at"))]
        return rows


class Counter:
    def __init__(self, real):
        self.real, self.calls, self.repository = real, 0, real.repository

    def request(self, *a, **k):
        self.calls += 1
        return self.real.request(*a, **k)

    def pages(self, path, field):
        rows = self.real.pages(path, field)
        self.calls += len(rows) // 100 + 1
        return rows


def load_side(tree: Path) -> None:
    if str(tree) not in sys.path:
        sys.path.insert(0, str(tree))


def decide(policy, replay, number):
    seconds = getattr(policy, "_seconds_since", None)
    stderr = io.StringIO()
    with redirect_stderr(stderr):
        try:
            if seconds is not None:   # the side measures the label's age at that moment
                with patch.object(policy, "_seconds_since",
                                  lambda stamp, now=None: seconds(stamp, replay.as_of)):
                    return policy.evaluate_human_labeled(replay, number), stderr.getvalue()
            return policy.evaluate_human_labeled(replay, number), stderr.getvalue()
        except policy.PolicyBlocked as exc:
            return "BLOCKED:" + str(exc), stderr.getvalue()


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    facts: dict = {"writes_sent": 0}
    status = "REHEARSAL_CLEAN_LABEL_DONE"
    try:
        token = os.environ.get("GH_TOKEN", "")
        if not token:
            raise RuntimeError("REHEARSAL_CLEAN_LABEL_TOKEN_MISSING")
        os.chdir(tree)
        load_side(tree)
        from pilot import auto_integrate as policy
        real = Counter(policy.GitHub(token))
        cache: dict = {}
        lines = []
        for name, number, moments in CASES:
            queued: list[dict] = []
            decisions, dispatches = [], 0
            for moment in moments:
                replay = Replay(real, number, moment, queued, cache)
                decision, err = decide(policy, replay, number)
                decisions.append(f"{moment[11:19]} {decision}")
                dispatches += sum(1 for w in replay.writes if w["path"] == DISPATCH)
                lines += [x for x in err.splitlines() if x.startswith("API_CALLS:")]
                if any(w["path"] != DISPATCH for w in replay.writes):
                    facts.setdefault("other_writes", []).extend(replay.writes)
            facts[f"{name}_decisions"] = decisions
            facts[f"{name}_dispatches"] = dispatches
        facts["api_calls"] = real.calls
        facts["api_lines"] = lines
    except Exception as exc:
        status = "REHEARSAL_CLEAN_LABEL_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-2000:]
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1, default=str) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
