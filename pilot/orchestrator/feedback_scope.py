"""CHG-0877: the Worker runs that T22 still has to read in a CP3.6 sweep.

T22 (native_feedback_delivery.recover_sweep) used to read the jobs and
artifacts of every run in the last 100 Worker runs on each sweep, including
runs of closed requests and runs whose feedback was published days ago. Its
publish() already refuses a closed request and an existing marker, so those
reads never produced anything. This scope removes them before T22 runs,
without changing T22 itself (its ledger role is pinned by test_s2_r1).

A run is left out only when it is certainly done:
- its request is not live, by the sweep's own task_live gate (the same one T20
  and R1 use);
- its feedback marker is already on the request issue, posted by the bot.
  A charged proposal SHA runs once per task (native_run_history rejects
  NATIVE_DUPLICATE_PROPOSAL_SHA), so task and SHA name its single attempt; a
  route replay is matched by its own run id.
Anything unverifiable (an unresolved lifecycle, a failed or full comment read)
keeps the run, and T22 decides as before.
"""
from __future__ import annotations

from collections import Counter
import importlib.util
import json
import re

from pilot.orchestrator.request_lifecycle import RequestStateError
from pilot.worker_v08 import native_feedback_delivery as nfd
from pathlib import Path

# CHG-1209 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

BOT = route_identity.ACTIONS_BOT


class PublishedMarkers:
    """One comment read per request issue and sweep."""

    def __init__(self, run, repo: str):
        self.run, self.repo, self.bodies = run, repo, {}

    def _bodies(self, number: int):
        if number not in self.bodies:
            try:
                rows = json.loads(self.run(
                    "gh", "api", f"repos/{self.repo}/issues/{number}/comments?per_page=100"))
            except (ValueError, OSError):
                rows = None
            self.bodies[number] = (
                [str(c.get("body") or "") for c in rows if isinstance(c, dict)
                 and (c.get("user") or {}).get("login") == BOT]
                if isinstance(rows, list) and len(rows) < nfd.MAX else None)
        return self.bodies[number]

    def contains(self, number: int, task: str, sha: str, replay_run_id: int | None) -> bool:
        if not nfd.TASK.fullmatch(task) or not nfd.SHA.fullmatch(sha):
            return False
        bodies = self._bodies(number)
        if bodies is None:
            return False
        if replay_run_id is not None:
            key = re.compile(r"<!-- LF_NATIVE_ROUTE_REPLAY_FEEDBACK:" + task + ":" + sha
                             + r":[123]:" + str(int(replay_run_id)) + r" -->")
        else:
            key = re.compile(r"<!-- LF_NATIVE_VISIBLE_FEEDBACK:" + task + ":" + sha
                             + r":[123] -->")
        return any(key.search(body) for body in bodies)


def scoped_history(listing, repo: str, root, run, allowed_task, published=None):
    """(listing for T22, skipped count by reason).

    Same response, with only the runs T22 must still read; any other shape is
    returned untouched so that T22 reports it itself."""
    rows = listing.get("workflow_runs") if isinstance(listing, dict) else None
    if not isinstance(rows, list):
        return listing, {}
    published = published if published is not None else PublishedMarkers(run, repo)
    kept, skipped = [], Counter()
    for item in rows:
        identity = nfd._run_identity(item, repo)
        if identity is None:
            kept.append(item)          # T22 ignores it without any read
            continue
        task, sha = identity
        try:
            number = nfd.issue_for_task(root, task)
        except nfd.FeedbackBlocked:
            kept.append(item)          # FEEDBACK_NO_SOURCE_ISSUE, without any read
            continue
        try:
            live = allowed_task(task)
        except RequestStateError:
            kept.append(item)          # unresolved: T22 decides, as before
            continue
        if not live:
            skipped["FEEDBACK_REQUEST_INACTIVE"] += 1
            continue
        replay = (item["id"] if nfd.ROUTE_REPLAY.fullmatch(item.get("display_title") or "")
                  else None)
        if published.contains(number, task, sha, replay):
            skipped["FEEDBACK_ALREADY_PUBLISHED"] += 1
            continue
        kept.append(item)
    return {**listing, "workflow_runs": kept}, dict(skipped)
