#!/usr/bin/env python3
"""CHG-1029: the owner's label lf-programmer-claude assigns lots to Claude.

Continuity design CHG-1025, section 3 (P2: only the owner decides). The owner
puts ``lf-programmer-claude`` on the request issue; CP3.6 (sweep) then:

1. reads the label from the issue ``request_state`` already read for this
   sweep (no extra call); with no label and no lot of the request on Claude,
   it stops here: zero calls, nothing written (every request today);
2. accepts the label only if a repository admin, never the bot, put it (same
   check as Policy C's ``_admin_ready_label`` for ready-to-merge): the last
   labeled/unlabeled event of the label, then that actor's permission;
3. computes the wanted assignment: every lot of the plan not yet integrated
   goes to Claude (or back to GPT when the label was removed), except a lot
   whose Worker run is queued or in progress: it changes at the next sweep,
   once that attempt ends (design: "en el siguiente borde de intento");
4. writes ``pilot/runs/<request>/programmer_assignment.json`` in a draft
   ``lf/chain-programmer/<request>-<sha12>``, like ``lf/chain-blocked``: the
   owner confirms it with ready-to-merge and the Train merges it. Policy C
   never labels it (it is not one of its families), so the assignment on main
   is always the owner's, twice: the label and the merge.

The route never changes the programmer by itself (P2: no automatic switch);
it only reads the label. ``LOTE_SIN_PROPUESTA`` (CHG-1030) is only a notice.

API budget (LF-ROUTE-GITHUB-ACTIONS-API-QUOTA): 0 calls when the label is
absent and no lot is Claude's. Otherwise, while the assignment differs from
the label: 1 page of issue events, 1 permission read and, only for a new
draft, the draft's own calls (open PR, as every CP3.6 draft); the Worker run
listing is shared with the S2 cache of the sweep (counted here as 1, an upper
bound: 0 when S2 already read it). Prints ``API_CALLS:CP36_PROGRAMMER:<n>`` on
stderr.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

from pilot.orchestrator import programmer_assignment as pa

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

BRANCH_PREFIX = "lf/chain-programmer/"
BOT = route_identity.ACTIONS_BOT
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\Z")
STAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:[.][0-9]+)?Z\Z")
RUN_TASK = re.compile(
    r"lf-native-(?:(?:pending|route|infra)-retry-)?([a-z][a-z0-9_-]{0,31}?)(?:-a[1-3])?-[0-9a-f]{40}\Z")
AUTO_TASK = re.compile(r"lf-native-auto-lf/native-proposal/([a-z][a-z0-9_-]{0,31})-[0-9a-f]{40}\Z")


def labels_of(issue) -> set[str] | None:
    if not isinstance(issue, dict) or not isinstance(issue.get("labels"), list):
        return None
    return {row.get("name") for row in issue["labels"] if isinstance(row, dict)}


def running_tasks(runs_listing) -> set[str]:
    """Tasks with a Worker run queued or in progress, from the run listing
    the sweep already read (``actions/workflows/worker-native.yml/runs``)."""
    found = set()
    rows = runs_listing.get("workflow_runs") if isinstance(runs_listing, dict) else None
    for row in rows or []:
        if not isinstance(row, dict) or row.get("status") not in ("queued", "in_progress", "waiting",
                                                                    "requested", "pending"):
            continue
        title = str(row.get("display_title") or row.get("name") or "")
        match = RUN_TASK.fullmatch(title) or AUTO_TASK.fullmatch(title)
        if match:
            found.add(match.group(1))
    return found


def open_tasks(lots: dict, bindings: dict, recoveries: dict, completed: dict) -> dict[str, str]:
    """{task: lot_id} of every lot of the plan not yet integrated (its owner
    successor task when the lot has one)."""
    tasks = {}
    for lot in lots.get("lots", []):
        lot_id = lot.get("id")
        if lot_id in completed or lot_id not in bindings:
            continue
        task = (recoveries[lot_id]["successor_task"] if lot_id in recoveries
                else bindings[lot_id]["task_name"])
        tasks[task] = lot_id
    return tasks


def owner_event(api, api_list, number: int, wanted: str) -> dict | None:
    """The last labeled/unlabeled event of the owner label, when it matches
    ``wanted`` and a repository admin (never the bot) made it."""
    events = api_list(f"issues/{number}/events")
    rows = [e for e in events if isinstance(e, dict) and e.get("event") in ("labeled", "unlabeled")
            and (e.get("label") or {}).get("name") == pa.OWNER_LABEL]
    if not rows:
        return None
    last = rows[-1]
    if last["event"] != ("labeled" if wanted == "claude" else "unlabeled"):
        return None
    actor = (last.get("actor") or {}).get("login", "")
    stamp = STAMP.fullmatch(str(last.get("created_at") or ""))
    if actor == BOT or not LOGIN.fullmatch(actor) or stamp is None:
        return None
    permission = api(f"collaborators/{actor}/permission")
    if not isinstance(permission, dict) or permission.get("permission") != "admin":
        return None
    return {"actor": actor, "at": stamp.group(1) + "Z"}


def wanted_value(request: str, current: dict | None, changes: dict[str, str],
                 wanted: str, event: dict) -> dict:
    """The new file: ``changes`` ({task: lot_id}) move to ``wanted``; history grows."""
    value = (json.loads(json.dumps(current)) if current is not None else
             {"schema_version": pa.SCHEMA, "request_id": request, "tasks": {}, "history": []})
    source = ("OWNER_LABEL:" if wanted == "claude" else "OWNER_LABEL_REMOVED:") + pa.OWNER_LABEL
    for task in sorted(changes):
        before = value["tasks"].get(task, {}).get("programmer", pa.DEFAULT)
        if wanted == "claude":
            value["tasks"][task] = {"programmer": "claude", "lot_id": changes[task],
                                    "since": event["at"], "requested_by": event["actor"],
                                    "source": source}
        else:
            value["tasks"].pop(task, None)
        value["history"].append({"task": task, "from": before, "to": wanted, "at": event["at"],
                                 "requested_by": event["actor"], "source": source})
    return pa.validate(value, request)


def step(request: str, lots: dict, bindings: dict, recoveries: dict, completed: dict,
         head: str, issue, *, api, api_list, runs_listing, pending_draft, remote_branch,
         write_draft, root: Path) -> list[dict]:
    """One request of a CP3.6 sweep. Returns outcomes; never raises for a
    missing or foreign label (only for an unreadable assignment)."""
    calls = 0

    def counted_api(path):
        nonlocal calls
        calls += 1
        return api(path)

    def counted_list(path):
        nonlocal calls
        calls += 1
        return api_list(path)

    try:
        labels = labels_of(issue)
        current = pa.read(request, root=root)
        on_claude = {t for t, e in (current or {}).get("tasks", {}).items() if e["programmer"] == "claude"}
        if labels is None:
            return []
        wanted = "claude" if pa.OWNER_LABEL in labels else "gpt"
        if wanted == "gpt" and not on_claude:
            return []
        tasks = open_tasks(lots, bindings, recoveries, completed)
        differ = {t: lot for t, lot in tasks.items()
                  if (t in on_claude) != (wanted == "claude")}
        running = set()
        if differ:
            if callable(runs_listing):
                calls += 1
                runs_listing = runs_listing()
            running = running_tasks(runs_listing)
        waiting = sorted(t for t in differ if t in running)
        changes = {t: lot for t, lot in differ.items() if t not in running}
        base = {"request": request, "programmer": wanted}
        if waiting:
            base["waiting_running_tasks"] = waiting
        if not changes:
            return [dict(base, status="PROGRAMMER_ASSIGNMENT_CURRENT")]
        prefix = f"{BRANCH_PREFIX}{request}-"
        branch = prefix + head[:12]
        if pending_draft(prefix) or remote_branch(branch):
            return [dict(base, status="PROGRAMMER_ASSIGNMENT_DRAFT_PENDING")]
        event = owner_event(counted_api, counted_list, int(request[4:]), wanted)
        if event is None:
            return [dict(base, status="PROGRAMMER_LABEL_NOT_OWNER")]
        value = wanted_value(request, current, changes, wanted, event)
        review = write_draft(branch, request, value, sorted(changes))
        return [dict(base, status="PROGRAMMER_ASSIGNMENT_DRAFT", tasks=sorted(changes), **review)]
    finally:
        if calls:
            print(f"API_CALLS:CP36_PROGRAMMER:{calls}", file=sys.stderr)
