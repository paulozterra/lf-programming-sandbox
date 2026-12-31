#!/usr/bin/env python3
"""T58: work queue of the automatic independent examiner.

Lists the open ``exam-request`` issues (opened by the route bot) whose task
still has no published hidden exam on ``main`` and no exam PR in flight. Reads
only public data: issue bodies, PR head refs and whether the ciphertext path
exists. It never opens encrypted material.

Output (stdout, JSON): {"schema_version": "LF_EXAMINER_QUEUE_V1",
"pending": [{"issue", "task", "request", "lot", "write_paths", "requirement_ids"}],
"blocked": [...], "in_flight": [...], "stale": [...]}\n``stale``: the task is no longer planned (no matching template on main) or its\nrequest issue is closed; the examiner never writes exams for those.

CHG-1045: a task labelled ``examiner-working`` is no longer in flight forever.
With ``claim_comments`` (the CLI passes it), the queue reads that issue's
comments (one call, only for working tasks) and applies
``examiner_claim.claim_status``: a claim without a signal of life for more
than 90 minutes, once the route announced it (examiner_claim_watchdog), is
offered again in ``pending`` (``claim_expired``, ``expired_claim``,
``rounds_spent``); after two announced expiries in a round it goes to
``claim_expired_limit`` (the owner decides). An expiry not announced yet stays
``in_flight``: the notice is the cut that makes the old session leave. A live claim, a claim
posted before this procedure (no liveness marker) and a task without a claim
comment stay ``in_flight``. Prints ``API_CALLS:EXAMINER_QUEUE_CLAIMS:<n>`` on
stderr.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

from pilot.orchestrator.lot_recovery import public_task, template_spec_sha256, variant_original

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = _project_Path(__file__).resolve().parents[2]
REPO = route_identity.ROUTE_REPO
BOT = route_identity.ACTIONS_BOT
LABEL = "exam-request"
BLOCKED_LABEL = "examiner-blocked"
WORKING_LABEL = "examiner-working"
RETRY_LABEL = "exam-retry"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}")
SLUG = re.compile(r"req-[1-9][0-9]*")
MARKER = re.compile(r"<!-- LF_EXAM_REQUEST_TASK:([a-z][a-z0-9_-]{0,31}) -->")
KEY = re.compile(r"<!-- (LF_EXAM_REQUEST_KEY:[^<>\s]+) -->")


class QueueBlocked(ValueError):
    pass


def _field(body: str, name: str) -> str | None:
    match = re.search(r"^- " + re.escape(name) + r": `([^`]*)`\s*$", body, re.M)
    return match.group(1) if match else None


def parse_request(issue: dict) -> dict | None:
    """Public fields of one exam-request issue, or None if it is not one."""
    if not isinstance(issue, dict) or issue.get("state") != "open" or "pull_request" in issue:
        return None
    if issue.get("user", {}).get("login") != BOT:
        return None
    labels = {row.get("name") for row in issue.get("labels", []) if isinstance(row, dict)}
    if LABEL not in labels:
        return None
    body = issue.get("body") or ""
    marker = MARKER.search(body)
    task = _field(body, "Task ID")
    slug = _field(body, "Pedido")
    if (not marker or task != marker.group(1) or not TASK.fullmatch(task or "")
            or not SLUG.fullmatch(slug or "")
            or issue.get("title") != f"EXAM_REQUEST: {task}"):
        return None
    try:
        write_paths = json.loads(_field(body, "Rutas de escritura") or "null")
        requirements = json.loads(_field(body, "REQ") or "null")
    except ValueError:
        return None
    if (not isinstance(write_paths, list) or not write_paths
            or not all(isinstance(p, str) for p in write_paths)
            or not isinstance(requirements, list)
            or not all(isinstance(r, str) and r.startswith("REQ-") for r in requirements)):
        return None
    return {"issue": issue.get("number"), "task": task, "request": slug,
            "lot": _field(body, "Lote"), "write_paths": write_paths,
            "requirement_ids": requirements,
            "blocked": BLOCKED_LABEL in labels,
            "working": WORKING_LABEL in labels,
            "retry": RETRY_LABEL in labels}


def exam_published(root: Path, task: str) -> bool:
    """Existence of the ciphertext only; never its contents."""
    path = root / "pilot" / "holdouts" / f"{task}.oracle.json.age"
    return path.is_file() and not path.is_symlink()


def pr_in_flight(open_prs: list, task: str) -> bool:
    heads = {pr.get("head", {}).get("ref", "") for pr in open_prs if isinstance(pr, dict)}
    pattern = re.compile(r"(?:lf/)?exam/" + re.escape(task) + r"(?:-[a-z0-9-]+)?")
    return any(pattern.fullmatch(head) for head in heads)


def issue_key(issue: dict) -> str | None:
    """The exam request key CP3.6 stamps in the issue body (chain_lots.exam_key)."""
    keys = KEY.findall(str(issue.get("body") or "")) if isinstance(issue, dict) else []
    return keys[0] if len(keys) == 1 else None


def template_matches(root: Path, row: dict, key: str | None = None) -> bool:
    """The task must still be planned: its lot template exists on main with the
    same write paths. Requests re-planned or abandoned leave stale issues.

    CHG-0982: a registration variant reads its lot's template, and only the
    exact template that produced it: the issue key must carry that template's
    version (a later re-plan leaves the request stale)."""
    try:
        task = public_task(root, row["request"], row["task"], lot=row.get("lot"))
        path = root / "pilot" / "runs" / row["request"] / "templates" / f"{task}.task.json"
        if path.is_symlink() or not path.is_file():
            return False
        spec = json.loads(path.read_text("utf-8")).get("task_spec", {})
        if task != row["task"] and variant_original(
                root, row["request"], row["task"], lot=row.get("lot")) == task:
            wanted = f"LF_EXAM_REQUEST_KEY:{row['request']}:{row['task']}:{template_spec_sha256(spec)}"
            if key != wanted:
                return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return sorted(spec.get("write_path_patterns") or []) == sorted(row["write_paths"])


def request_number(slug: str) -> int:
    return int(slug.split("-", 1)[1])


def build_queue(issues: list, open_prs: list, root: Path = ROOT,
                open_requests: set[int] | None = None,
                suspended_requests: set[int] | None = None,
                claim_comments=None, now=None) -> dict:
    """open_requests: numbers of request issues still open (None = not checked).
    claim_comments: CHG-1045, issue number -> its comments, called only for a
    task labelled examiner-working (None: such a task stays in_flight, as
    before CHG-1045). now: an aware datetime (default: the current time)."""
    if not isinstance(issues, list) or not isinstance(open_prs, list):
        raise QueueBlocked("EXAMINER_QUEUE_UNVERIFIED")
    seen: dict[str, dict] = {}
    pending, blocked, in_flight, duplicates, stale, suspended = [], [], [], [], [], []
    expired_limit = []
    for issue in issues:
        row = parse_request(issue)
        if row is None:
            continue
        if row["task"] in seen:
            duplicates.append(row["task"])
            continue
        seen[row["task"]] = row
        if exam_published(root, row["task"]):
            continue
        retry = row.pop("retry")
        if suspended_requests is not None and request_number(row["request"]) in suspended_requests:
            row.pop("blocked"), row.pop("working")
            suspended.append(row)
            continue
        if (not template_matches(root, row, issue_key(issue))
                or (open_requests is not None
                    and request_number(row["request"]) not in open_requests)):
            row.pop("blocked"), row.pop("working")
            stale.append(row)
            continue
        working = row.pop("working")
        if row.pop("blocked"):
            blocked.append(row)
        elif working:
            claim = _claim(row, claim_comments, now)
            if claim is None or (claim["status"] == "EXPIRED" and not claim.get("announced")):
                # Live, legacy, not read, or expired but not announced yet:
                # the route's notice (every 10 min) is the cut that makes the
                # old session leave; until then nobody else takes it.
                in_flight.append(row)
            elif claim["status"] == "EXPIRED":
                # CHG-1045: the route announced the expiry; the next run takes
                # it again, going on from the vueltas already spent.
                extra = {"claim_expired": True, "expired_claim": claim.get("expired_claim"),
                         "rounds_spent": claim["rounds_spent"],
                         # CHG-1232: only when something of the kind was spent
                         **{k: claim[k] for k in ("preflight_spent", "environment_spent") if k in claim}}
                if pr_in_flight(open_prs, row["task"]):
                    extra["exam_pr_open"] = True
                pending.append(dict(row, **extra))
            else:
                expired_limit.append(dict(row, expired_claim=claim.get("expired_claim"),
                                          rounds_spent=claim["rounds_spent"]))
        elif pr_in_flight(open_prs, row["task"]):
            # CHG-1026: `exam-retry` with the exam PR still open means its T40
            # failed (the route's exam_t40_failure step, or the owner): the
            # examiner corrects it on the same branch (EXAMINADOR_AUTOMATICO.md,
            # section 5). Before, the task stayed in_flight and the event run
            # ended doing nothing (#1457, 17/12, 20:54).
            if retry:
                pending.append(dict(row, exam_pr_open=True))
            else:
                in_flight.append(row)
        else:
            pending.append(row)
    key = lambda r: (r["request"], r["issue"] or 0)
    return {"schema_version": "LF_EXAMINER_QUEUE_V1",
            "pending": sorted(pending, key=key),
            "blocked": sorted(blocked, key=key),
            "in_flight": sorted(in_flight, key=key),
            "stale": sorted(stale, key=key),
            "suspended": sorted(suspended, key=key),
            "claim_expired_limit": sorted(expired_limit, key=key),
            "duplicates": sorted(set(duplicates))}


def _claim(row: dict, claim_comments, now) -> dict | None:
    """CHG-1045: the claim status of a working task when it is EXPIRED or
    EXPIRED_LIMIT; None keeps it in_flight (live, legacy, no claim comment,
    comments not read)."""
    if claim_comments is None or type(row.get("issue")) is not int:
        return None
    from datetime import datetime, timezone
    from pilot.orchestrator.examiner_claim import claim_status
    comments = claim_comments(row["issue"])
    if not isinstance(comments, list):
        raise QueueBlocked("EXAMINER_QUEUE_UNVERIFIED")
    status = claim_status(comments, row["task"], now or datetime.now(timezone.utc))
    return status if status["status"] in ("EXPIRED", "EXPIRED_LIMIT") else None


def _gh_pages(path: str) -> list:
    out = subprocess.run(["gh", "api", "--paginate", path], check=True,
                         capture_output=True, text=True).stdout
    rows: list = []
    # --paginate concatenates JSON arrays: "[...][...]".
    decoder, index = json.JSONDecoder(), 0
    while index < len(out):
        while index < len(out) and out[index].isspace():
            index += 1
        if index >= len(out):
            break
        value, index = decoder.raw_decode(out, index)
        if not isinstance(value, list):
            raise QueueBlocked("EXAMINER_QUEUE_UNVERIFIED")
        rows.extend(value)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--root", type=Path, default=ROOT,
                        help="checkout of current main (ciphertext existence)")
    args = parser.parse_args()
    try:
        issues = _gh_pages(f"repos/{args.repo}/issues?state=open&labels={LABEL}&per_page=100")
        prs = _gh_pages(f"repos/{args.repo}/pulls?state=open&per_page=100")
        slugs = {row["request"] for row in map(parse_request, issues) if row}
        from pilot.orchestrator.request_lifecycle import request_state, OPEN, SUSPENDING, SUSPENDED
        def lifecycle_api(path):
            return json.loads(subprocess.run(
                ["gh", "api", f"repos/{args.repo}/{path}"],
                check=True, capture_output=True, text=True, timeout=30).stdout)
        open_requests, suspended_requests = set(), set()
        for slug in sorted(slugs):
            state = request_state(slug, lifecycle_api, root=args.root)
            if state == OPEN:
                open_requests.add(request_number(slug))
            elif state in (SUSPENDING, SUSPENDED):
                suspended_requests.add(request_number(slug))
        claim_calls = [0]

        def claim_comments(number):
            # CHG-1045: only for tasks labelled examiner-working.
            claim_calls[0] += 1
            return _gh_pages(f"repos/{args.repo}/issues/{number}/comments?per_page=100")
        try:
            queue = build_queue(issues, prs, args.root, open_requests, suspended_requests,
                                claim_comments=claim_comments)
        finally:
            print(f"API_CALLS:EXAMINER_QUEUE_CLAIMS:{claim_calls[0]}", file=sys.stderr)
        print(json.dumps(queue, ensure_ascii=False, indent=1))
    except (QueueBlocked, subprocess.CalledProcessError, ValueError) as exc:
        print(json.dumps({"status": "EXAMINER_QUEUE_UNVERIFIED",
                          "detail": str(exc).splitlines()[0][:200]}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
