#!/usr/bin/env python3
"""CHG-1026: the examiner waits for the T40 of the exam PR it just published.

Fact (req-1426, 17/12): the examiner published #1460 at 20:35 UTC and ended its
session; the T40 failed at 20:38 and nobody corrected it. Its procedure said
"if the T40 of the PR fails, correct it on the same branch" but never told it
to wait for that T40. Now it is a step (EXAMINADOR_AUTOMATICO.md, section 5):

    python3 pilot/orchestrator/examiner_t40_wait.py --pr <n> --task <task>

It polls the PR's ``rehearse`` check on its current head, once a minute, for at
most ``--minutes`` (30), and prints one line:

* ``T40_PASS`` (exit 0): the exam is ready for the Train;
* ``T40_FAIL:<verdict>`` (exit 3): the T40 verdict line of the task, codes
  and visible command names only (e.g. ``REHEARSAL_FAIL:VISIBLE_MAX_ATTEMPTS_
  EXHAUSTED visible_failed=backend-package visible_reason=OUTPUT_LIMIT_EXCEEDED``);
  correct on the same branch, within the 3 rounds;
* ``T40_SUPERSEDED`` (exit 5): the PR has another head (a newer push);
* ``T40_PENDING`` (exit 4): not finished in time. The route's own step
  (``exam_t40_failure.py``) wakes the examiner with ``exam-retry`` if it fails.

Reads public metadata and the public T40 verdict line only. Prints
``API_CALLS:EXAMINER_T40_WAIT:<n>`` on stderr.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import sys
import time

from pilot.orchestrator.exam_t40_failure import (REHEARSAL_PATH, GhApi, Refused, task_job,
                                                 verdict)

CHECK = "rehearse"


def rehearse_state(api, sha: str) -> str | None:
    """success/failure/... of the ``rehearse`` check on the head, None while running."""
    runs = (api.get(f"commits/{sha}/check-runs?check_name={CHECK}&per_page=100") or {}).get("check_runs")
    runs = [r for r in runs or [] if isinstance(r, dict) and r.get("name") == CHECK]
    if not runs:
        return None
    latest = max(runs, key=lambda r: str(r.get("started_at") or ""))
    if latest.get("status") != "completed" or latest.get("conclusion") in ("cancelled", "skipped"):
        return None   # still running, or replaced by a newer run of the same head
    return latest.get("conclusion")


def failed_verdict(api, sha: str, task: str) -> str:
    runs = (api.get(f"actions/runs?head_sha={sha}&event=pull_request&per_page=20") or {}).get(
        "workflow_runs") or []
    runs = [r for r in runs if isinstance(r, dict)
            and str(r.get("path") or "").split("@")[0] == REHEARSAL_PATH
            and r.get("conclusion") == "failure" and type(r.get("id")) is int]
    if not runs:
        return "REHEARSAL_FAIL"
    run = max(runs, key=lambda r: r["id"])
    try:
        job = task_job(api.get(f"actions/runs/{run['id']}/jobs?per_page=100"), task)
    except Refused:
        return "REHEARSAL_FAIL"
    return verdict(api.raw(f"actions/jobs/{job}/logs"), task) or "REHEARSAL_FAIL"


def wait(api, pr: int, task: str, minutes: int, *, sleep=time.sleep, clock=time.monotonic):
    deadline = clock() + minutes * 60
    head = None
    while True:
        current = ((api.get(f"pulls/{pr}") or {}).get("head") or {}).get("sha")
        if head is None:
            head = current
        elif current != head:
            return "T40_SUPERSEDED", 5
        state = rehearse_state(api, head) if isinstance(head, str) else None
        if state == "success":
            return "T40_PASS", 0
        if state is not None:
            return "T40_FAIL:" + failed_verdict(api, head, task), 3
        if clock() >= deadline:
            return "T40_PENDING", 4
        sleep(60)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--minutes", type=int, default=30)
    args = parser.parse_args(argv)
    api = GhApi()
    try:
        line, code = wait(api, args.pr, args.task, max(1, min(args.minutes, 45)))
    except Refused as exc:
        line, code = "T40_UNVERIFIED:" + str(exc), 2
    print(line)
    print(f"API_CALLS:EXAMINER_T40_WAIT:{api.calls}", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
