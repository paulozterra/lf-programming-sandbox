#!/usr/bin/env python3
"""CHG-0965: a lot registration whose T40 rehearsal failed opens the E2 retire by itself.

Facts (req-1338, 14/12): the registration draft #1349 of req1338backend2 failed
its ``rehearse`` check at 19:55; nothing ran the CP3.6 sweep that retires the
exam (``chain_lots.rehearsal_retire_step``) until the owner dispatched it by
hand at 20:14. The sweep is only woken by Train, ci and the native Worker
(CP3.6 and R1 ``workflow_run``) and by R1's schedule, which GitHub delivers
every 8 to 12 hours: the rehearsal workflow wakes nothing.

This step runs from ``exam-rehearsal-retire.yml`` (``workflow_run`` of the
rehearsal, trusted main code). For a failed rehearsal of a registration draft
it:

1. checks the run is the rehearsal of a registration draft and that the
   sweep's own rule (``stale_exam.rehearsal_failure``) sees that failure;
2. dispatches one CP3.6 sweep on current main, unless one is already queued
   (a queued sweep starts after the failure and sees it); the sweep keeps
   every rule it has today (retire budget, loop stop, open request);
3. watches, bounded, for the retire: a ``lf/exam-retire/<task>-`` PR opened
   after the failure, the sweep's loop-stop notice, the failure superseded,
   or the request no longer open. After ``NO_RETIRE_MINUTES`` without any of
   them it notifies the request issue once (``PEDIDO_ESTANCADO:REGISTRO_SIN_RETIRO``).

CHG-1042 (P1): before 2, a first attempt that failed before the rehearsal
itself (checkouts, runtime setup, lifecycle check: t40_infra_rerun) is
relaunched once instead (rerun-failed-jobs), with one line on the request
issue; no sweep, no retire, no budget. A relaunch that fails again comes back
here as attempt 2 and follows 1 to 3 as before.

Public GitHub metadata only: nothing here reads, decrypts or infers an exam.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parent))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[1]))

import argparse
import importlib.util
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# CHG-1211 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REPO = route_identity.ROUTE_REPO
REHEARSAL_PATH = ".github/workflows/exam-rehearsal.yml"
REHEARSAL_NAME = "LF exam rehearsal (reference through the real Worker, T40)"
BRANCH = re.compile(r"lf/native-registration/(?:reanchor-)?([a-z][a-z0-9_-]{0,31})-[0-9a-f]{12}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
NO_RETIRE_MINUTES = 20
POLL_SECONDS = 60
CODE = "PEDIDO_ESTANCADO:REGISTRO_SIN_RETIRO"
LOOP_STOPPED = "EXAM_REHEARSAL_LOOP_STOPPED"


class TriggerRefused(ValueError):
    """A fixed machine code; never untrusted text."""


def _when(value) -> datetime:
    if not isinstance(value, str):
        raise TriggerRefused("RETIRE_TRIGGER_TIMESTAMP_INVALID")
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise TriggerRefused("RETIRE_TRIGGER_TIMESTAMP_INVALID")
    return moment


def failed_registration(run: dict) -> str:
    """The task of a failed rehearsal run of a registration draft, or refuse."""
    if not isinstance(run, dict):
        raise TriggerRefused("RETIRE_TRIGGER_RUN_INVALID")
    head = run.get("head_repository") or {}
    if (str(run.get("path") or "").split("@")[0] != REHEARSAL_PATH
            or (run.get("repository") or {}).get("full_name") != REPO
            or not isinstance(head, dict) or head.get("full_name") != REPO
            or run.get("event") != "pull_request"
            or run.get("status") != "completed"
            or not SHA.fullmatch(str(run.get("head_sha") or ""))
            or type(run.get("id")) is not int):
        raise TriggerRefused("RETIRE_TRIGGER_RUN_UNTRUSTED")
    if run.get("conclusion") != "failure":
        raise TriggerRefused("RETIRE_TRIGGER_NOT_A_FAILURE")
    match = BRANCH.fullmatch(str(run.get("head_branch") or ""))
    if match is None:
        raise TriggerRefused("RETIRE_TRIGGER_NOT_A_REGISTRATION")
    return match.group(1)


def request_of(task: str) -> str:
    from request_failure_notify import request_for_task
    slugs = sorted(request_for_task(task))
    if len(slugs) != 1:
        raise TriggerRefused("RETIRE_TRIGGER_REQUEST_UNRESOLVED")
    return slugs[0]


def _pulls(api) -> list:
    rows = api.api("GET", "/pulls?state=all&sort=created&direction=desc&per_page=100")
    if not isinstance(rows, list):
        raise TriggerRefused("RETIRE_TRIGGER_PULLS_UNREADABLE")
    return rows


def _check_runs(api, sha: str) -> list:
    return (api.api("GET", f"/commits/{sha}/check-runs?per_page=100") or {}).get("check_runs", [])


def sweep_sees_failure(api, task: str, run: dict) -> dict | None:
    """The sweep's own rule: the latest registration draft of the task has a
    failed ``rehearse``, on this run's head."""
    from stale_exam import rehearsal_failure
    found = rehearsal_failure(lambda: _pulls(api), lambda sha: _check_runs(api, sha), task)
    if found is None or found.get("head_sha") != run.get("head_sha"):
        return None
    return found


def dispatch_sweep(api) -> str:
    """One CP3.6 sweep on current main, unless one is already queued."""
    queued = api.api("GET", "/actions/workflows/chain-lots.yml/runs?status=queued&per_page=1")
    count = queued.get("total_count") if isinstance(queued, dict) else None
    if type(count) is not int:
        raise TriggerRefused("RETIRE_TRIGGER_QUEUE_UNREADABLE")
    if count > 0:
        return "SWEEP_ALREADY_QUEUED"
    main = (api.api("GET", "/git/ref/heads/main") or {}).get("object", {}).get("sha")
    if not isinstance(main, str) or not SHA.fullmatch(main):
        raise TriggerRefused("RETIRE_TRIGGER_MAIN_UNREADABLE")
    api.api("POST", "/actions/workflows/chain-lots.yml/dispatches",
            {"ref": "main", "inputs": {"sweep": "true", "base_sha": main}})
    return "SWEEP_DISPATCHED"


def resolution(api, task: str, request: str, run: dict, since: datetime) -> str | None:
    """What resolved this failed registration, or None while nothing did."""
    from pilot.orchestrator.request_lifecycle import OPEN, RequestStateError, request_state
    try:
        state = request_state(request, lambda path: api.api("GET", "/" + path))
    except RequestStateError:
        state = None
    if state is not None and state != OPEN:
        return "REQUEST_NOT_OPEN"
    for pr in _pulls(api):
        ref = str(((pr or {}).get("head") or {}).get("ref") or "")
        created = (pr or {}).get("created_at")
        if (ref.startswith(f"lf/exam-retire/{task}-") and isinstance(created, str)
                and _when(created) >= since and type(pr.get("number")) is int):
            return f"RETIRE_OPENED:{pr['number']}"
    comments = api.pages(f"/issues/{int(request[4:])}/comments")
    marker = f"<!-- LF_EXAM_NOTICE:{task}:{LOOP_STOPPED}"
    if any(marker in str(c.get("body") or "") for c in comments if isinstance(c, dict)
           and (c.get("user") or {}).get("login") == route_identity.ACTIONS_BOT):
        return "LOOP_STOPPED_NOTIFIED"
    if sweep_sees_failure(api, task, run) is None:
        return "REHEARSAL_FAILURE_SUPERSEDED"
    return None


def notify(api, request: str, run: dict) -> str:
    """One notice on the request issue for this failed rehearsal run."""
    from request_failure_notify import emit
    synthetic = {
        "id": run["id"], "name": "ci", "conclusion": "failure",
        "repository": {"full_name": REPO},
        "head_branch": f"lf/request/{request}",
        "failure_code": CODE,
        "html_url": f"https://github.com/{REPO}/actions/runs/{run['id']}",
    }
    return emit(api, synthetic, [])


def infra_rerun(api, task: str, request: str, run: dict, *, now) -> dict | None:
    """CHG-1042 (P1): a first attempt that failed before the rehearsal gets
    one relaunch (rerun-failed-jobs) instead of the sweep and its retire;
    one line on the request issue. None: today's path (sweep, watch)."""
    from t40_infra_rerun import RERUN, already_announced, evaluate, line, rerun_path
    try:
        decision, step = evaluate(lambda path: api.api("GET", "/" + path), run, now())
    except (OSError, ValueError):
        return None  # Unreadable: today's path; the sweep decides again.
    if decision != RERUN:
        return None
    from pilot.orchestrator.request_lifecycle import OPEN, RequestStateError, request_state
    try:
        state = request_state(request, lambda path: api.api("GET", "/" + path))
    except RequestStateError:
        state = None
    if state != OPEN:
        return {"status": "T40_INFRA_RERUN_REQUEST_NOT_OPEN", "failed_step": step}
    try:
        api.api("POST", "/" + rerun_path(run), {})
    except (OSError, ValueError):
        # Not dispatched: the sweep (its own CHG-1042 rule) relaunches it, or
        # after the window acts as today. No watch: the run may be relaunched.
        return {"status": "T40_INFRA_RERUN_NOT_DISPATCHED", "failed_step": step,
                "sweep": dispatch_sweep(api)}
    outcome = {"status": "T40_INFRA_RERUN_DISPATCHED", "failed_step": step}
    try:
        if not already_announced(api.pages(f"/issues/{int(request[4:])}/comments"), task, run["id"]):
            api.api("POST", f"/issues/{int(request[4:])}/comments", {"body": line(
                repo=REPO, task=task, run_id=run["id"], step=step, where="registro", attempt=run["run_attempt"])})
            outcome["notice"] = "POSTED"
    except (OSError, ValueError):
        outcome["notice"] = "NOT_POSTED"  # Visibility only; the relaunch is dispatched.
    return outcome


def handle(api, run: dict, *, now=lambda: datetime.now(timezone.utc),
           sleep=time.sleep, minutes: int = NO_RETIRE_MINUTES) -> dict:
    """Dispatch the sweep, then watch for the retire; notify once if none."""
    task = failed_registration(run)
    request = request_of(task)
    since = _when(run.get("updated_at"))
    outcome = {"task": task, "request": request, "run_id": run["id"]}
    if sweep_sees_failure(api, task, run) is None:
        return dict(outcome, status="RETIRE_TRIGGER_FAILURE_NOT_CURRENT")
    relaunched = infra_rerun(api, task, request, run, now=now)
    if relaunched is not None:
        return dict(outcome, **relaunched)
    outcome["sweep"] = dispatch_sweep(api)
    while True:
        found = resolution(api, task, request, run, since)
        if found is not None:
            return dict(outcome, status="RETIRE_TRIGGER_RESOLVED", resolution=found)
        waited = (now() - since).total_seconds() / 60
        if waited >= minutes:
            return dict(outcome, status="RETIRE_TRIGGER_NO_RETIRE_NOTIFIED",
                        minutes=round(waited, 1), notice=notify(api, request, run))
        sleep(min(POLL_SECONDS, max(5, (minutes - waited) * 60)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", type=int, required=True)
    args = parser.parse_args(argv)
    if os.environ.get("GITHUB_REPOSITORY") != REPO:
        print("RETIRE_TRIGGER_REPOSITORY_INVALID", file=sys.stderr)
        return 1
    from request_failure_notify import Github
    api = Github(os.environ.get("GH_TOKEN", ""))
    try:
        # The run is read from GitHub, never taken from the event payload.
        result = handle(api, api.api("GET", f"/actions/runs/{args.run_id}"))
    except TriggerRefused as exc:
        result = {"run_id": args.run_id, "status": str(exc)}
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
