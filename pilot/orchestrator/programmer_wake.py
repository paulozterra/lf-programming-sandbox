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
* the label is present: CHG-1154, one notice per lot and attempt, whatever
  the minutes. ``available`` is when the lot became ready **on main**: its
  registration's integration (the first-parent commit of main that brought
  the registration, i.e. the Train merge, never the registration commit
  itself) or the end of its last failed Worker run (attempts 2 and 3; the
  Worker publishes the visible feedback, the format fix and the S2 verdict
  in steps of that same run, so the run ends after both are on the issue).
  The last ``labeled`` event of ``lf-lot-ready`` (1 page of issue events per
  100 events) older than the newest ``available``: remove the label, read
  the issue again (1 call) and add it only if it is really gone (2 calls),
  so GitHub emits a new ``labeled`` event; still there (a failed removal):
  ``PROGRAMMER_WAKE_RELABEL_PENDING`` and the next sweep retries, because
  the last event is still older. The last event newer: nothing
  (``PROGRAMMER_WAKE_ALREADY_SIGNALED``): the lot was already announced.

  Until CHG-1154 the relabel only happened within ``FRESH_MINUTES`` (30) of
  the registration commit, and the PR, its CI, the Train and main's CI took
  longer for every lot but a request's first (req1571frontend4, 22/12:
  ``PROGRAMMER_WAKE_LEFT_TO_BACKUP``, 41 minutes to the hourly run).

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


def available(root: Path, git, lot: dict) -> int:
    """CHG-1154: when the lot's registration reached main (the Train merge:
    first-parent history of the trusted checkout, git only). Falls back to
    the registration commit (``registered``) when git cannot say."""
    from pilot.config.project_config import storage_path
    path = storage_path("registrations_root", lot["task"] + ".json", root=root).relative_to(root).as_posix()
    stamp = git("log", "--first-parent", "-1", "--format=%ct", "--", path).strip()
    return max(lot["registered"], int(stamp)) if stamp.isdigit() else lot["registered"]


def last_labeled(events) -> int | None:
    """The time of the last ``labeled`` event of ``lf-lot-ready``, or None."""
    times = [wd._stamp(e.get("created_at")) for e in events or []
             if isinstance(e, dict) and e.get("event") == "labeled"
             and isinstance(e.get("label"), dict) and e["label"].get("name") == LABEL]
    times = [t for t in times if t is not None]
    return max(times) if times else None


def step(request: str, issue, *, root: Path, now: int, git, runs_listing, add_label,
         remove_label, jobs=None, label_events=None, issue_labels=None) -> list[dict]:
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
        # CHG-1154: one notice per lot and attempt, by the label's own events.
        if label_events is None or issue_labels is None:
            raise ValueError("PROGRAMMER_WAKE_EVENTS_UNAVAILABLE")
        by_lot = {lot["task"]: lot for lot in lots}
        since = max(max(when, available(root, git, by_lot[task])) for task, when in ready.items())
        events = label_events(number)
        calls += len(events) // 100 + 1
        signaled = last_labeled(events)
        row = {"request": request, "tasks": sorted(ready), "ready_at": since, "signaled_at": signaled}
        if signaled is not None and signaled >= since:
            return [{**row, "status": "PROGRAMMER_WAKE_ALREADY_SIGNALED"}]
        calls += 2
        try:
            remove_label(number, LABEL)
        except Exception as exc:  # noqa: BLE001 - the read below decides; add_label re-checks the request is open
            row["remove_error"] = str(exc)[:200]
        if LABEL in set(issue_labels(number)):
            return [{**row, "status": "PROGRAMMER_WAKE_RELABEL_PENDING"}]  # the next sweep retries
        calls += 1
        add_label(number, LABEL)
        return [{**row, "status": "PROGRAMMER_WAKE_RELABELED"}]
    finally:
        if calls:
            print(f"API_CALLS:CP36_PROGRAMMER:{calls}", file=sys.stderr)
