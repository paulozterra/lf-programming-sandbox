"""E2: a hidden exam published before one of its lot's dependencies was
integrated was written against a base that dependency later changed (req-652:
the BACKEND reference predates the CONTRATO lot and fails the T40 rehearsal).

Shared by CP3.6 (detects and opens a retire PR) and policy C (re-verifies the
same condition on trusted main before labelling). Git history only: nothing
here reads, decrypts or infers an exam. Exams written after every dependency
was integrated are never stale, so a retired exam cannot loop.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SLUG = re.compile(r"req-[1-9][0-9]{0,6}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=60)


def exam_paths(request: str, task: str) -> list[str]:
    if not SLUG.fullmatch(request) or not TASK.fullmatch(task):
        raise ValueError("STALE_EXAM_IDENTITY_INVALID")
    return [f"pilot/holdouts/{task}.oracle.json.age",
            f"pilot/holdouts/{task}.reference.json.age",
            f"pilot/runs/{request}/claude_meta/{task}.json"]


def exam_commit(root: Path, task: str, rev: str = "HEAD") -> str | None:
    """First-parent main commit that last published the task's ciphertext."""
    out = _git(root, "log", "-1", "--first-parent", "--format=%H", rev, "--",
               f"pilot/holdouts/{task}.oracle.json.age")
    sha = out.stdout.strip() if out.returncode == 0 else ""
    return sha if SHA.fullmatch(sha) else None


def integration_commit(root: Path, task: str, rev: str = "HEAD") -> str | None:
    """First-parent CP3.5 merge that integrated a lot's verified native task."""
    out = _git(root, "log", "-1", "--first-parent", "--format=%H",
               "--grep", rf"\[CP3\.5\].*Verified native {re.escape(task)} run [0-9]", rev)
    sha = out.stdout.strip() if out.returncode == 0 else ""
    return sha if SHA.fullmatch(sha) else None


# CHG-1010: a lot is integrated by its bound task or by a task of its family,
# the bound task plus a numeric suffix: a registration variant (CHG-0982,
# req1364frontend22) or an owner-enrolled recovery successor (req652backend22).
# The same naming rule chain_lots.completed_lots and lot_recovery.VARIANT_SUFFIX
# accept for a lot's integration branch.
FAMILY_SUFFIX = r"(?:[2-9]|[1-9][0-9]+)"
# git log --grep -E (POSIX ERE): no non-capturing groups.
_GIT_FAMILY_SUFFIX = r"([2-9]|[1-9][0-9]+)"


def dependency_integration(root: Path, task: str, rev: str = "HEAD") -> str | None:
    """CHG-1010: first-parent CP3.5 merge that integrated the lot bound to
    ``task``, by that task or by its variant or successor (newest first)."""
    if not isinstance(task, str) or not TASK.fullmatch(task):
        return None
    out = _git(root, "log", "-1", "--first-parent", "--extended-regexp", "--format=%H",
               "--grep", r"\[CP3\.5\].*Verified native " + re.escape(task)
               + _GIT_FAMILY_SUFFIX + r"? run [0-9]", rev)
    sha = out.stdout.strip() if out.returncode == 0 else ""
    return sha if SHA.fullmatch(sha) else None


def is_stale(root: Path, task: str, dependency_tasks: list[str], rev: str = "HEAD") -> bool:
    """True when the exam exists and some dependency was integrated after it.

    CHG-1010: a dependency integrated by its variant or successor counts
    (dependency_integration); before, only its bound task name was seen."""
    if not TASK.fullmatch(task) or not dependency_tasks:
        return False
    published = exam_commit(root, task, rev)
    if published is None:
        return False
    for dep in dependency_tasks:
        if not isinstance(dep, str) or not TASK.fullmatch(dep):
            return False
        merged = dependency_integration(root, dep, rev)
        if merged is None:
            continue
        if _git(root, "merge-base", "--is-ancestor", merged, published).returncode != 0:
            return True
    return False


def split_after_exam(root: Path, request: str, task: str, rev: str = "HEAD") -> str | None:
    """CHG-1048: the part id when the task's lot is a split part (lot_split)
    whose split reached main AFTER the task's exam was published: that exam
    was written for the whole lot (its rules and visual suite), so it is
    retired (E2) and the examiner writes one per part. Git history and the
    plan only (lots.json, chain plan): nothing here reads an exam. A split
    made before the exam (T7, or CP3.6 before its request) is never stale."""
    if not SLUG.fullmatch(request) or not TASK.fullmatch(task):
        return None
    import json
    lots_rel = f"pilot/runs/{request}/lots.json"
    plan_rel = f"pilot/runs/{request}/chain_plan.json"
    try:
        lots = json.loads(_git(root, "show", f"{rev}:{lots_rel}").stdout)
        plan = json.loads(_git(root, "show", f"{rev}:{plan_rel}").stdout)
        lot_ids = [b["lot_id"] for b in plan["bindings"] if b.get("task_name") == task]
        lot = next(x for x in lots["lots"] if len(lot_ids) == 1 and x.get("id") == lot_ids[0])
    except (ValueError, KeyError, TypeError, StopIteration):
        return None
    if not isinstance(lot.get("split_of"), str):
        return None
    published = exam_commit(root, task, rev)
    if published is None:
        return None
    history = _git(root, "log", "--first-parent", "--diff-merges=first-parent", "--reverse",
                   "--format=%H", "-S", json.dumps(lot["id"]), rev, "--", lots_rel)
    first = history.stdout.split()[0] if history.returncode == 0 and history.stdout.split() else None
    if first is None or not SHA.fullmatch(first) or first == published:
        return None
    before = _git(root, "merge-base", "--is-ancestor", published, first)
    return lot["id"] if before.returncode == 0 else None


MAX_REHEARSAL_RETIRES = 2


def rehearsal_failure(list_pulls, check_runs, task: str) -> dict | None:
    """Latest registration PR of the task whose T40 'rehearse' check failed.

    list_pulls() -> GitHub pulls (state=all); check_runs(sha) -> check runs.
    Returns {"pr", "head_sha", "job_id"} or None. Public metadata only."""
    # CHG-0925: a re-anchor draft (registration bound to the exam written
    # after an owner withdrawal) is a registration of the task too.
    prefix = (f"lf/native-registration/{task}-", f"lf/native-registration/reanchor-{task}-")
    rows = [p for p in list_pulls() if isinstance(p, dict)
            and str((p.get("head") or {}).get("ref", "")).startswith(prefix)]
    if not rows:
        return None
    latest = max(rows, key=lambda p: (str(p.get("created_at") or ""), int(p.get("number") or 0)))
    sha = (latest.get("head") or {}).get("sha")
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        return None
    rows = [c for c in check_runs(sha) if isinstance(c, dict) and c.get("status") == "completed"]
    newest = lambda runs: max(runs, key=lambda c: (str(c.get("started_at") or ""),  # noqa: E731
                                                   int(c.get("id") or 0)))
    runs = [c for c in rows if c.get("name") == "rehearse"]
    if not runs:
        return None
    last = newest(runs)
    if last.get("conclusion") != "failure":
        return None
    found = {"pr": int(latest["number"]), "head_sha": sha, "job_id": int(last["id"])}
    # CHG-0897: "rehearse" only aggregates the matrix; the task's verdict line
    # (REHEARSAL_FAIL:<code>) is in the log of its own job, "rehearse_task (<task>)".
    own = [c for c in rows if c.get("name") == f"rehearse_task ({task})"]
    if own:
        found["task_job_id"] = int(newest(own)["id"])
    return found


def retire_count(root: Path, task: str, dependency_tasks: list[str]) -> int:
    """Count rehearsal-budget retirements using immutable first-parent history.

    A deletion proven stale at its immediate main parent is not a rehearsal
    failure. Unknown deletions consume budget; incomplete history blocks E2.
    Neither PR descriptions nor a recent-PR window can reset this budget.
    """
    return len(rehearsal_retirements(root, task, dependency_tasks))


# CHG-0897: the cause of a rehearsal retirement travels in its commit (the
# retire PR's own commit, second parent of the Train merge), never in a PR
# description. A retirement before CHG-0897 has no recorded cause (None).
REASON_TRAILER = "LF-E2-Reason: "
REASON = re.compile(r"REHEARSAL_FAIL(?::[\w ./:=,-]{1,300})?|OWNER_UNDERIVABLE:CHG-[0-9]{4}"
                    r"|LOT_SPLIT:SOL-[A-Za-z0-9]{1,40}")
# CHG-0919: an owner withdrawal (pilot/registry/exam_withdrawals.json) is
# recorded with this cause; it is a decision, not a rehearsal failure, so it
# never consumes the rehearsal-retire budget.
OWNER_REASON_PREFIX = "OWNER_UNDERIVABLE:"
# CHG-1048: an exam retired because its lot was split after it was published
# (split_after_exam) is a plan change, not a rehearsal failure: no budget.
SPLIT_REASON_PREFIX = "LOT_SPLIT:"
LOOP_STOPPED = "EXAM_REHEARSAL_LOOP_STOPPED"


def retirement_reason(root: Path, sha: str) -> str | None:
    """The recorded cause of one first-parent retirement commit, or None."""
    merged = _git(root, "rev-parse", "--verify", "-q", sha + "^2")
    own = merged.stdout.strip() if merged.returncode == 0 and SHA.fullmatch(merged.stdout.strip()) else sha
    body = _git(root, "log", "-1", "--format=%B", own)
    if body.returncode:
        raise ValueError("EXAM_RETIRE_HISTORY_INCOMPLETE")
    for line in body.stdout.splitlines():
        if line.startswith(REASON_TRAILER):
            value = line[len(REASON_TRAILER):].strip()
            return value if REASON.fullmatch(value) else None
    return None


def retire_decision(root: Path, task: str, dependency_tasks: list[str], reason: str) -> str:
    """CHG-0897: "RETIRE", or LOOP_STOPPED when the task already spent its
    budget or a previous rehearsal retirement had this same cause: rewriting
    the same kind of exam again would only repeat the loop (req-1226)."""
    retirements = rehearsal_retirements(root, task, dependency_tasks)
    if len(retirements) >= MAX_REHEARSAL_RETIRES:
        return LOOP_STOPPED
    if any(retirement_reason(root, sha) == reason for sha in retirements):
        return LOOP_STOPPED
    return "RETIRE"


def rehearsal_retirements(root: Path, task: str, dependency_tasks: list[str]) -> list[str]:
    """First-parent commits that retired the task's exam for a rehearsal
    failure (not proven stale at their parent), newest first."""
    if not TASK.fullmatch(task) or any(not TASK.fullmatch(dep)
                                      for dep in dependency_tasks):
        raise ValueError("EXAM_RETIRE_HISTORY_INVALID")
    shallow = _git(root, "rev-parse", "--is-shallow-repository")
    if shallow.returncode or shallow.stdout.strip() != "false":
        raise ValueError("EXAM_RETIRE_HISTORY_INCOMPLETE")
    path = f"pilot/holdouts/{task}.oracle.json.age"
    history = _git(root, "log", "--first-parent", "--diff-merges=first-parent",
                   "--no-patch", "--diff-filter=D", "--format=%H", "HEAD", "--", path)
    if history.returncode:
        raise ValueError("EXAM_RETIRE_HISTORY_INCOMPLETE")
    found = []
    for sha in history.stdout.splitlines():
        if not SHA.fullmatch(sha):
            raise ValueError("EXAM_RETIRE_HISTORY_INVALID")
        parent = sha + "^1"
        published = exam_commit(root, task, parent)
        stale = False
        if published is not None:
            for dep in dependency_tasks:
                merged = dependency_integration(root, dep, parent)
                if merged is not None:
                    relation = _git(root, "merge-base", "--is-ancestor", merged, published)
                    if relation.returncode not in (0, 1):
                        raise ValueError("EXAM_RETIRE_HISTORY_INCOMPLETE")
                    if relation.returncode == 1:
                        stale = True
                        break
        if not stale and not (retirement_reason(root, sha) or "").startswith(
                (OWNER_REASON_PREFIX, SPLIT_REASON_PREFIX)):
            found.append(sha)
    return found


def exam_retired(root: Path, task: str, rev: str = "HEAD") -> bool:
    """True when the task's ciphertext existed and its last change deleted it."""
    if not TASK.fullmatch(task):
        return False
    path = f"pilot/holdouts/{task}.oracle.json.age"
    if (root / path).exists():
        return False
    out = _git(root, "log", "-1", "--format=%H", "--diff-filter=D", rev, "--", path)
    return out.returncode == 0 and bool(SHA.fullmatch(out.stdout.strip()))


def pending_retire_pr(list_pulls, task: str) -> int | None:
    """Return an open retirement from a complete state=open collection."""
    if not isinstance(task, str) or not TASK.fullmatch(task):
        raise ValueError("STALE_EXAM_IDENTITY_INVALID")
    rows = list_pulls()
    if not isinstance(rows, list):
        raise ValueError("RETIRE_PR_LIST_INVALID")
    pending = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("RETIRE_PR_LIST_INVALID")
        head, number = row.get("head"), row.get("number")
        if (row.get("state") != "open" or not isinstance(head, dict)
                or not isinstance(head.get("ref"), str)
                or type(number) is not int or number <= 0):
            raise ValueError("RETIRE_PR_LIST_INVALID")
        if head["ref"].startswith(f"lf/exam-retire/{task}-"):
            pending.append(number)
    return min(pending) if pending else None
