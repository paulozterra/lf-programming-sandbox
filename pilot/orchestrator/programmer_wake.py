#!/usr/bin/env python3
"""CHG-1031: CP3.6 wakes the programmer routine with ``lf-lot-ready``.

Continuity design CHG-1025, §1.4 (owner decision P1): the event routine
"Programador LF" starts when the label ``lf-lot-ready`` is added to a request
issue; an hourly run is only the backup. CP3.6 runs after each Train merge
(a lot's registration) and after a spent Worker failure (a new attempt is
due), so it is where a lot becomes ready. For a request with a lot the owner
assigned to Claude that is ready for a proposal (``programmer_watchdog``
readiness: registered, no push after it became ready, no run in flight, no
newer exhaustion draft):

* the label is absent: add it (1 call);
* the label is present and the lot became ready within the last
  ``FRESH_MINUTES`` (this run follows the event that made it ready): remove
  and add it again, so GitHub emits a new ``labeled`` event (2 calls);
* otherwise nothing: an older ready lot is the hourly run's.

CHG-1039: a lot whose last Worker run failed before the admission while
T21's single relaunch is still possible is not ready (no label): the
relaunch keeps the same attempt and the same claim. That check reads the
run's jobs once (``jobs``, the same route T21 reads), only for a lot whose
last run failed less than an hour ago.

The routine never labels (§1.4); the claim (``programmer_claim``) keeps two
runs from programming the same lot. With no Claude lot in the request: zero
calls and nothing else (every request today). The Worker run listing is the
one the sweep already shares (S2 cache), read only when a Claude lot was
pushed after it became ready. Counted in ``API_CALLS:CP36_PROGRAMMER:<n>``.
"""
from __future__ import annotations

import sys
from pathlib import Path

from pilot.orchestrator import programmer_watchdog as wd

LABEL = "lf-lot-ready"
FRESH_MINUTES = 30


def step(request: str, issue, *, root: Path, now: int, git, runs_listing, add_label,
         remove_label, jobs=None) -> list[dict]:
    calls = 0
    try:
        lots = [lot for lot in wd.candidates(root, git, request=request, programmer="claude")]
        if not lots or not isinstance(issue, dict) or issue.get("number") != int(request[4:]):
            return []
        commits = wd.head_commits(git, sorted({lot["task"] for lot in lots}), [request])
        refs = {ref: when for ref, (_, when) in commits.items()}
        runs = None
        if any(max(refs.get("lf/native-proposal/" + lot["task"], 0),
                   refs.get("lf/native-precheck/" + lot["task"], 0)) >= lot["registered"]
               and not wd.passed(lot["task"], refs) for lot in lots):  # CHG-1150: a passed lot needs no runs
            calls += 1
            runs = wd.runs_by_task(runs_listing() if callable(runs_listing) else runs_listing)
        def read_jobs(run_id):
            nonlocal calls
            calls += 1
            return jobs(run_id)

        ready = {lot["task"]: wd.readiness(lot, refs, runs, now=now,
                                           read_jobs=read_jobs if jobs is not None else None)
                 for lot in lots}
        ready = {task: when for task, when in ready.items() if when is not None}
        if not ready:
            return [{"request": request, "status": "PROGRAMMER_WAKE_NOTHING_READY"}]
        labels = {x.get("name") for x in issue.get("labels") or [] if isinstance(x, dict)}
        number = int(request[4:])
        if LABEL not in labels:
            calls += 1
            add_label(number, LABEL)
            return [{"request": request, "status": "PROGRAMMER_WAKE_LABELED", "tasks": sorted(ready)}]
        if now - max(ready.values()) < FRESH_MINUTES * 60:
            calls += 2
            remove_label(number, LABEL)
            add_label(number, LABEL)
            return [{"request": request, "status": "PROGRAMMER_WAKE_RELABELED", "tasks": sorted(ready)}]
        return [{"request": request, "status": "PROGRAMMER_WAKE_LEFT_TO_BACKUP", "tasks": sorted(ready)}]
    finally:
        if calls:
            print(f"API_CALLS:CP36_PROGRAMMER:{calls}", file=sys.stderr)
