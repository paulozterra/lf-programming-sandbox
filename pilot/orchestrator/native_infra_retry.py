"""T21: one trusted-main redispatch of pre-admission native infrastructure failures.

No proposal branch is updated. The workflow_dispatch run records the exact
SHA in its GitHub run-name, so a subsequent serialized CP3.6 sweep observes
an existing retry and never submits the same SHA again.

CHG-1038 (owner, 18/12/2026): a failure in ANY step before the admission
("Admit task and registered base ...") is infrastructure and gets the same
single redispatch per proposal SHA. The failure is classified by the position
of the step, never by the log text: up to that point nothing of the proposal
was read or executed and no attempt was counted. ``PRE_ADMISSION_STEPS`` is
the single source of that list; a test compares it with worker-native.yml so
a new step cannot be added there without being classified here. After the
admission nothing changes (the attempt can already count). The original T13
check is kept as it was (rule 8).
"""
from __future__ import annotations

from pilot.orchestrator.request_lifecycle import RequestStateError

import importlib.util
import re

from pilot.worker_v08.native_proposal_push_guard import (
    ProposalPushBlocked, validate_proposal_only,
)
from pathlib import Path

# CHG-1209 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SHA = re.compile(r"[0-9a-f]{40}\Z")
AUTO = re.compile(r"lf-native-auto-lf/native-proposal/([a-z][a-z0-9_-]{0,31})-([0-9a-f]{40})\Z")
INFRA_STEP = "Install pinned shared Python acceptance runtime (T13)"
ADMISSION_STEP = "Admit task and registered base (fail closed until Claude registers ex6)"
# Steps GitHub adds before the workflow's own steps (runner and services).
RUNNER_STEPS = ("Set up job", "Initialize containers")
# CHG-1038: the steps of worker-native.yml before ADMISSION_STEP, in order.
# Single source; test_t21_native_infra_retry compares it with the workflow.
PRE_ADMISSION_STEPS = (
    "Checkout trusted main control code",
    "Independently attest source workflow and exact proposal-only commit",
    "Set up Python",
    INFRA_STEP,
    "Set up Java 21 for EX6 (SHA pinned)",
    "Maven Central mirror with Central fallback (T57)",
    "Link JDK 21 and Maven into the vendored Worker's fixed PATH (EX6)",
    "Verify isolated Worker command environment uses Java 21 and Maven (EX6)",
    "Set up Node 22 for isolated Worker",
    "Expose Node, npm and PostgreSQL client in Worker fixed PATH",
    "Smoke-test isolated Node, npm, Java and disposable PostgreSQL",
    "Install fixed Playwright Chromium headless for FRONTEND acceptance",
    "Check vendored source integrity before execution",
    "Compose the workspace of a product in another repository",      # CHG-1142: reads the product by network
)
MAX = 100


def workflow_pre_admission_steps(text: str) -> list[str]:
    """The names of the native job's steps before ADMISSION_STEP in a
    worker-native.yml text (for the alignment test and the rehearsal)."""
    import yaml
    steps = yaml.safe_load(text)["jobs"]["native"]["steps"]
    names = [str(step.get("name") or step.get("uses") or "") for step in steps]
    if names.count(ADMISSION_STEP) != 1:
        raise ValueError("NATIVE_ADMISSION_STEP_NOT_UNIQUE")
    return names[:names.index(ADMISSION_STEP)]


def _legacy_t13_failure(job) -> bool:
    """T21 before CHG-1038, unchanged: the T13 step failed and the admission
    step, if listed, was skipped."""
    steps = job.get("steps", [])
    return (job.get("name") == "native" and isinstance(steps, list)
            and any(s.get("name") == INFRA_STEP and s.get("conclusion") == "failure"
                    for s in steps if isinstance(s, dict))
            and not any(s.get("name") == ADMISSION_STEP and s.get("conclusion") != "skipped"
                        for s in steps if isinstance(s, dict)))


def pre_admission_failure(job) -> str | None:
    """CHG-1038: the name of the failed step when the native job failed
    before the admission, else None. By position only: the FIRST failed step
    (by number) is a runner step or one of PRE_ADMISSION_STEPS and comes
    before the admission step, which is listed exactly once and skipped."""
    if not isinstance(job, dict):
        return None
    if _legacy_t13_failure(job):
        return INFRA_STEP
    steps = job.get("steps")
    if job.get("name") != "native" or not isinstance(steps, list):
        return None
    rows = [s for s in steps if isinstance(s, dict)]
    if any(type(s.get("number")) is not int for s in rows):
        return None
    admission = [s for s in rows if s.get("name") == ADMISSION_STEP]
    if len(admission) != 1 or admission[0].get("conclusion") != "skipped":
        return None
    failed = sorted((s for s in rows if s.get("conclusion") == "failure"), key=lambda s: s["number"])
    if not failed:
        return None
    first = failed[0]
    name = first.get("name")
    if first["number"] < admission[0]["number"] and (name in RUNNER_STEPS or name in PRE_ADMISSION_STEPS):
        return name
    return None


# CHG-1039: how long a pre-admission failure is held as "retry possible"
# without a retry being dispatched. Not more than the programmer watchdog's
# first threshold (LOT_HOURS), so its notices are never delayed; after it, the
# lot is ready again exactly as before (the notice is the one of always).
RETRY_GRACE_SECONDS = 3600


def retry_pending(task: str, last: dict, rows: list[dict], *, now: int, ended: int | None,
                  read_jobs) -> bool:
    """CHG-1039: True while T21's single relaunch of the task's last Worker
    result is still possible: the last completed run is the automatic run of
    a proposal SHA, it failed before the admission, no infra retry was
    dispatched for that SHA yet, no later run exists for it, and it ended
    less than RETRY_GRACE_SECONDS ago. A retry already queued or running is
    a run in flight (the callers already wait for it); a retry that ended is
    the last result (ready, notified as always). One jobs read, only for a
    candidate inside the grace window."""
    title = str(last.get("display_title") or "")
    match = AUTO.fullmatch(title)
    if (match is None or match.group(1) != task or last.get("event") != "workflow_run"
            or last.get("conclusion") != "failure" or type(last.get("id")) is not int):
        return False
    if ended is None or not 0 <= now - ended < RETRY_GRACE_SECONDS:
        return False
    sha = match.group(2)
    for row in rows:
        other = str(row.get("display_title") or "")
        if other == f"lf-native-infra-retry-{task}-{sha}":
            return False
        if other.endswith(sha) and type(row.get("id")) is int and row["id"] > last["id"]:
            return False
    jobs = read_jobs(last["id"])
    rows_ = jobs.get("jobs") if isinstance(jobs, dict) else None
    if not isinstance(rows_, list) or len(rows_) != 1:
        return False
    return pre_admission_failure(rows_[0]) is not None


def retry_native_infra(head, run, api, repo, control, *, allowed_task=None, format_decision=None,
                       filter_task=None):
    # CHG-1014: filter_task only decides which candidates are looked at; the
    # check right before the dispatch keeps allowed_task (live).
    filter_task = filter_task or allowed_task
    response = api("actions/workflows/worker-native.yml/runs?per_page=100")
    rows = response.get("workflow_runs")
    if (not isinstance(rows, list) or type(response.get("total_count")) is not int
            or len(rows) > MAX):
        return [{"status": "NATIVE_INFRA_RETRY_HISTORY_INCOMPLETE"}]
    # GitHub's run-name is a durable dispatch ledger: manual retry titles
    # include the exact proposal SHA. Check every run, not just failures.
    done = set()
    candidates = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        title = str(item.get("display_title") or "")
        manual = re.fullmatch(
            r"lf-native-infra-retry-([a-z][a-z0-9_-]{0,31})-([0-9a-f]{40})", title)
        if manual and item.get("event") == "workflow_dispatch":
            done.add((manual.group(1), manual.group(2)))
        match = AUTO.fullmatch(title)
        if (match and item.get("event") == "workflow_run"
                and item.get("status") == "completed"
                and item.get("conclusion") == "failure"
                and type(item.get("id")) is int):
            key = (match.group(1), match.group(2))
            candidates.setdefault(key, []).append(item)
    outcomes = []
    for (task, sha), originals in sorted(candidates.items()):
        try:
            live = filter_task(task) if filter_task is not None else True
        except RequestStateError:
            outcomes.append({"task": task, "status": "BLOCKED",
                             "reason": "REQUEST_STATE_UNRESOLVED"})
            continue
        if not live:
            outcomes.append({"task": task, "status": "REQUEST_CLOSED"})
            continue
        if (task, sha) in done or not SHA.fullmatch(sha):
            continue
        try:
            format_state = format_decision(task, sha) if format_decision is not None else "CONTINUE"
        except (ValueError, OSError, KeyError, TypeError):
            outcomes.append({"task": task, "status": "BLOCKED", "reason": "FORMAT_HISTORY_UNRESOLVED"})
            continue
        if format_state not in ("CONTINUE", "FORMAT_INFRA_RETRY"):
            outcomes.append({"task": task, "status": format_state, "proposal_sha": sha})
            continue
        # Only one initial failure, never a later Worker result for the same
        # proposal HEAD. Even a successful run supersedes the candidate.
        matching = [x for x in rows if isinstance(x, dict)
                    and x.get("display_title", "").endswith(sha)]
        latest = max(matching, key=lambda x: x.get("id", 0))
        original = max(originals, key=lambda x: x["id"])
        if latest.get("id") != original["id"]:
            continue
        jobs = api(f"actions/runs/{original['id']}/jobs?per_page=100")
        jobrows = jobs.get("jobs")
        if (not isinstance(jobrows, list) or len(jobrows) != 1
                or type(jobs.get("total_count")) is not int
                or jobs["total_count"] != 1):
            continue
        job = jobrows[0]
        failed_step = pre_admission_failure(job)
        if format_state != "FORMAT_INFRA_RETRY" and failed_step is None:
            continue
        branch = "lf/native-proposal/" + task
        remote = run("git", "ls-remote", "origin", "refs/heads/" + branch).split()
        if len(remote) != 2 or remote[0] != sha or remote[1] != "refs/heads/" + branch:
            continue
        # Verify SHA, branch, historical trusted base and registered task,
        # without executing any proposal code.
        run("git", "fetch", "--no-tags", "origin", sha)
        try:
            check = validate_proposal_only(control, sha, main_sha=head, branch=branch,
                                           allow_historical_base=True)
        except ProposalPushBlocked:
            continue
        if check["task"] != task:
            continue
        if allowed_task is not None and not allowed_task(task):
            continue
        run("gh", "workflow", "run", "worker-native.yml", "--repo", repo,
            "--ref", "main", "-f", "task=" + task,
            "-f", "proposal_commit_sha=" + sha, "-f", "attempt=1",
            "-f", "infra_retry=true")
        outcomes.append({"status": "NATIVE_INFRA_RETRY_DISPATCHED",
                         "task": task, "proposal_sha": sha,
                         "source_run_id": original["id"],
                         "failed_step": failed_step or "FORMAT_INFRA_RETRY"})
    return outcomes


def rehearse(argv=None) -> int:
    """CHG-1038 dry rehearsal (rule 8) against the REAL run history: reads
    only (gh api, git ls-remote/fetch), never dispatches. ``--before-run``
    replays the history as it was before a given run (for example, before a
    manual relaunch). Prints one JSON line per outcome and the would-be
    dispatches as DRY_RUN_WOULD_DISPATCH."""
    import argparse
    import json
    import subprocess
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--before-run", type=int)
    parser.add_argument("--repo", default=route_identity.ROUTE_REPO)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    calls = [0]

    def api(path):
        calls[0] += 1
        out = subprocess.run(["gh", "api", f"repos/{args.repo}/{path}"], check=True,
                             capture_output=True, text=True, timeout=120).stdout
        data = json.loads(out)
        if args.before_run and isinstance(data.get("workflow_runs"), list):
            data["workflow_runs"] = [r for r in data["workflow_runs"] if r.get("id", 0) < args.before_run]
            data["total_count"] = len(data["workflow_runs"])
        return data

    def run(*argv):
        if argv[:3] == ("gh", "workflow", "run"):
            print("DRY_RUN_WOULD_DISPATCH:" + " ".join(argv[3:]))
            return ""
        if argv[:2] not in (("git", "ls-remote"), ("git", "fetch")):
            raise RuntimeError("DRY_RUN_REFUSED:" + " ".join(argv[:3]))
        return subprocess.run(list(argv), cwd=root, check=True, capture_output=True, text=True,
                              timeout=300).stdout

    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    only = lambda task: task == args.task
    for row in retry_native_infra(head, run, api, args.repo, root, allowed_task=only):
        if row.get("task") == args.task:  # other tasks read as REQUEST_CLOSED here
            print(json.dumps(row, sort_keys=True))
    print(f"API_CALLS:T21_REHEARSAL:{calls[0]}")
    return 0


if __name__ == "__main__":  # python3 -m pilot.orchestrator.native_infra_retry --dry-run ...
    raise SystemExit(rehearse())
