#!/usr/bin/env python3
"""CHG-1026: a failed T40 of an exam PR (``exam/<task>``) gets its way out by itself.

Facts (req-1426, 17/12): the examiner published the exam of req1426backend2
(PR #1460, request #1457) at 20:35 UTC. Its T40 failed twice, both with
``REHEARSAL_FAIL:VISIBLE_MAX_ATTEMPTS_EXHAUSTED visible_failed=backend-package``;
the Train stopped with ``TRAIN_BLOCKED CHECK_FAILED`` and nothing else
happened: the E2 retire (``exam-rehearsal-retire.yml``, CHG-0965) only acts on
registration drafts (``lf/native-registration/*``), the examiner's session had
already ended and its queue skips a task while its exam PR is open. The
coordinator took ``ready-to-merge`` off by hand and put ``exam-retry``.

This step runs from the same workflow (``workflow_run`` of the T40, trusted
main code, never the PR's tree) next to the E2 job, which is unchanged. For a
failed T40 of an open exam PR, on the PR's current head:

1. it reads the verdict line the T40 printed for the task (codes and visible
   command names only, the same line ``chain_lots.rehearsal_reason`` reads);
2. it takes ``ready-to-merge`` off the PR, so the Train does not pick a red PR
   again; the PR stays open and the examiner corrects it on the same branch
   (EXAMINADOR_AUTOMATICO.md, section 5): the next push replaces the head and
   reruns the T40;
3. it comments on the exam request the code and the failed visible command
   (name and fixed reason, never output or exam content) with a marker per
   head, and puts ``exam-retry`` so the examiner routine wakes up;
4. at the third failure of the task, or at the second in a row with the same
   cause (the CHG-0897 rule for registrations: rewriting the same way only
   repeats the loop), it puts ``examiner-blocked`` instead and notices the
   request issue once; if the request already carries the E2 loop stop
   (``EXAM_REHEARSAL_LOOP_STOPPED``) for the task it does not ask for a retry.

CHG-1042 (P2): before 1, a first attempt that failed before the rehearsal
itself (an infrastructure step; ``t40_infra_rerun``) is relaunched once
(``rerun-failed-jobs``), with one line on the request issue; nothing else is
touched. If the relaunch fails again (attempt 2), 1 to 4 as before.

Causes that are not the examiner's (a dependency not yet on main, CHG-1010; a
registration the route cannot simulate) write nothing: the T40 passes once
main changes, or the owner decides, as before. Nothing here reads, decrypts or
infers an exam: GitHub metadata and the public T40 verdict line only.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import importlib.util
import json
import os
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

REPO = route_identity.ROUTE_REPO
REHEARSAL_PATH = ".github/workflows/exam-rehearsal.yml"
BOT = route_identity.ACTIONS_BOT
BRANCH = re.compile(r"exam/([a-z][a-z0-9_-]{0,31})\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
# The verdict line exam_rehearsal.py prints (the same pattern CP3.6 reads).
VERDICT = r": (REHEARSAL_FAIL:[\w ./:=,-]{1,300})"
CODE = re.compile(r"REHEARSAL_FAIL:([A-Z0-9_:]{1,160})")
VISIBLE = re.compile(r"(?:^| )visible_failed=([a-z0-9_,-]{1,200})(?= |$)")
REASONS = re.compile(r"(?:^| )visible_reason=([A-Z_,]{1,200})(?= |$)")
FAILED_MARK = "LF_EXAM_T40_FAILED"
BLOCKED_MARK = "LF_EXAM_T40_BLOCKED"
NOTICE = "EXAM_T40_REPEATED_FAILURE"
LOOP_STOPPED = "EXAM_REHEARSAL_LOOP_STOPPED"
MAX_FAILURES = 3
READY = "ready-to-merge"
RETRY = "exam-retry"
BLOCKED = "examiner-blocked"
WORKING = "examiner-working"
# Not the examiner's to correct: the T40 passes once main has the dependency
# (CHG-1010) or the route can simulate the registration again.
# CHG-1202: the Worker refuses the source tree (main plus the simulated
# registration) before the reference is applied: the route's paths, never
# the exam (VISIBLE_TRACKED_SOURCE_UNIVERSE_MISMATCH, req1571frontend4).
NOT_EXAMINER = ("EXAM_DEPENDENCY_NOT_INTEGRATED", "EXAM_DEPENDENCY_UNVERIFIED",
                "EXAM_REFERENCE_GATE:SPEC_UNRESOLVED", "REHEARSAL_EXAM_BRANCH_BASE_UNRESOLVED",
                "VISIBLE_TRACKED_SOURCE_UNIVERSE_MISMATCH")


class Refused(ValueError):
    """A fixed machine code; never untrusted text."""


class GhApi:
    """``gh api`` with the job's token; counts every call (API_CALLS)."""

    def __init__(self):
        self.calls = 0

    def _gh(self, args: list[str], body: dict | None = None) -> str:
        self.calls += 1
        done = subprocess.run(["gh", "api", *args], input=None if body is None else json.dumps(body),
                              capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise Refused("EXAM_T40_GITHUB_UNREADABLE")
        return done.stdout

    def get(self, path: str):
        try:
            return json.loads(self._gh([f"repos/{REPO}/{path}"]) or "null")
        except ValueError:
            raise Refused("EXAM_T40_GITHUB_UNREADABLE") from None

    def raw(self, path: str) -> str:
        return self._gh([f"repos/{REPO}/{path}"])

    def pages(self, path: str) -> list:
        rows: list = []
        for page in range(1, 11):
            sep = "&" if "?" in path else "?"
            part = self.get(f"{path}{sep}per_page=100&page={page}")
            if not isinstance(part, list):
                raise Refused("EXAM_T40_GITHUB_UNREADABLE")
            rows.extend(part)
            if len(part) < 100:
                return rows
        raise Refused("EXAM_T40_GITHUB_UNREADABLE")

    def post(self, path: str, body: dict) -> None:
        self._gh(["--method", "POST", f"repos/{REPO}/{path}", "--input", "-"], body)

    def delete(self, path: str) -> None:
        self._gh(["--method", "DELETE", f"repos/{REPO}/{path}"])


def failed_exam_run(run) -> str:
    """The task of a failed T40 run of an exam PR, or refuse."""
    if not isinstance(run, dict):
        raise Refused("EXAM_T40_RUN_INVALID")
    head = run.get("head_repository") or {}
    if (str(run.get("path") or "").split("@")[0] != REHEARSAL_PATH
            or (run.get("repository") or {}).get("full_name") != REPO
            or not isinstance(head, dict) or head.get("full_name") != REPO
            or run.get("event") != "pull_request" or run.get("status") != "completed"
            or not SHA.fullmatch(str(run.get("head_sha") or "")) or type(run.get("id")) is not int):
        raise Refused("EXAM_T40_RUN_UNTRUSTED")
    if run.get("conclusion") != "failure":
        raise Refused("EXAM_T40_NOT_A_FAILURE")
    match = BRANCH.fullmatch(str(run.get("head_branch") or ""))
    if match is None:
        raise Refused("EXAM_T40_NOT_AN_EXAM_PR")
    return match.group(1)


def verdict(log: str, task: str) -> str | None:
    """The last T40 verdict line of the task (codes and names only)."""
    found = re.findall(re.escape(task) + VERDICT, log)
    return found[-1].strip() if found else None


def cause(line: str) -> dict:
    """Code, failed visible commands and their fixed reasons of a verdict."""
    code = CODE.match(line)
    visible = VISIBLE.search(line)
    reasons = REASONS.search(line)
    return {"code": code.group(1) if code else "REHEARSAL_FAIL",
            "visible_failed": visible.group(1).split(",") if visible else [],
            "visible_reason": reasons.group(1).split(",") if reasons else []}


def cause_key(found: dict) -> str:
    return "|".join([found["code"], ",".join(found["visible_failed"]),
                     ",".join(found["visible_reason"])])


def not_examiner(found: dict) -> bool:
    return found["code"].startswith(NOT_EXAMINER)


def task_job(jobs, task: str) -> int:
    """The failed ``rehearse_task (<task>)`` job of the run (latest attempt)."""
    rows = jobs.get("jobs") if isinstance(jobs, dict) else None
    if not isinstance(rows, list):
        raise Refused("EXAM_T40_GITHUB_UNREADABLE")
    for job in rows:
        if (isinstance(job, dict) and job.get("name") == f"rehearse_task ({task})"
                and job.get("conclusion") == "failure" and type(job.get("id")) is int):
            return job["id"]
    raise Refused("EXAM_T40_NO_TASK_FAILURE")


def exam_pr(api, task: str, head_sha: str) -> dict:
    branch = f"exam/{task}"
    rows = api.get(f"pulls?state=open&head={route_identity.head_filter(branch)}&per_page=10")
    rows = [r for r in rows if isinstance(r, dict) and (r.get("head") or {}).get("ref") == branch
            and ((r.get("head") or {}).get("repo") or {}).get("full_name") == REPO] \
        if isinstance(rows, list) else []
    if len(rows) != 1 or type(rows[0].get("number")) is not int:
        raise Refused("EXAM_T40_PR_NOT_OPEN")
    if rows[0]["head"].get("sha") != head_sha:
        raise Refused("EXAM_T40_FAILURE_SUPERSEDED")
    return rows[0]


def exam_request(api, task: str) -> dict:
    """The one open exam request of the task, with its request slug."""
    from pilot.orchestrator.examiner_queue import parse_request
    rows = [r for r in api.get("issues?state=open&labels=exam-request&per_page=100") or []
            if isinstance(r, dict) and r.get("title") == f"EXAM_REQUEST: {task}"]
    parsed = [(issue, parse_request(issue)) for issue in rows]
    parsed = [(issue, row) for issue, row in parsed if row is not None and row["task"] == task]
    if len(parsed) != 1:
        raise Refused("EXAM_T40_REQUEST_UNRESOLVED")
    issue, row = parsed[0]
    labels = {str(l.get("name")) for l in issue.get("labels", []) if isinstance(l, dict)}
    return {"number": issue["number"], "request": row["request"], "labels": labels}


def request_open(api, request: str) -> bool:
    from pilot.orchestrator.request_lifecycle import OPEN, RequestStateError, request_state
    try:
        return request_state(request, api.get) == OPEN
    except RequestStateError:
        return False


def history(comments: list, task: str) -> list[dict]:
    """Route failures of the task since the last block (owner unblock resets)."""
    rows: list[dict] = []
    pattern = re.compile(r"<!-- (" + FAILED_MARK + "|" + BLOCKED_MARK + r"):" + re.escape(task)
                         + r":([0-9a-f]{12}):([^ ]{1,400}) -->")
    for comment in comments:
        if not isinstance(comment, dict) or (comment.get("user") or {}).get("login") != BOT:
            continue
        match = pattern.search(str(comment.get("body") or ""))
        if match is None:
            continue
        if match.group(1) == BLOCKED_MARK:
            rows = []
        else:
            rows.append({"head": match.group(2), "cause": match.group(3)})
    return rows


def decide(previous: list[dict], head: str, key: str, labels: set[str], loop_stopped: bool) -> str:
    if any(row["head"] == head for row in previous):
        return "ALREADY_HANDLED"
    if BLOCKED in labels:
        return "EXAMINER_BLOCKED"
    failures = previous + [{"head": head, "cause": key}]
    if len(failures) >= MAX_FAILURES or (len(failures) >= 2 and failures[-2]["cause"] == key):
        return "BLOCK"
    if loop_stopped:
        return "LOOP_STOPPED"
    return "RETRY"


def comment_body(marker: str, task: str, pr: int, head: str, found: dict, outcome: str,
                 count: int) -> str:
    visible = ", ".join(f"`{name}`" + (f" (`{found['visible_reason'][i]}`)"
                                       if i < len(found["visible_reason"]) else "")
                        for i, name in enumerate(found["visible_failed"])) or "ninguno"
    what = {
        "RETRY": "Se quitó `ready-to-merge` del PR y se pidió al examinador que lo corrija en la misma "
                 "rama (`exam-retry`).",
        "BLOCK": "Es la falla número " + str(count) + " de la tarea, o la segunda seguida con la misma "
                 "causa: la tarea queda `examiner-blocked` y decide el owner.",
        "LOOP_STOPPED": "La ruta ya detuvo el ciclo de esta tarea (`EXAM_REHEARSAL_LOOP_STOPPED`): "
                        "no se pide otra vuelta; decide el owner.",
        "EXAMINER_BLOCKED": "La tarea ya está `examiner-blocked`: no se pide otra vuelta.",
    }[outcome]
    return (f"<!-- {marker}:{task}:{head[:12]}:{key_text(found)} -->\n"
            f"Ensayo T40 del examen fallido (CHG-1026): PR #{pr}, commit `{head[:12]}`.\n"
            f"- Código: `REHEARSAL_FAIL:{found['code']}`\n"
            f"- Comando visible que falló: {visible}\n\n{what}")


def key_text(found: dict) -> str:
    return re.sub(r"[^A-Za-z0-9_:,|.=-]", "", cause_key(found))[:400]


def infra_rerun(api, task: str, run: dict, now=None) -> dict | None:
    """CHG-1042 (P2): the first attempt failed before the rehearsal itself
    (checkouts, runtime setup, lifecycle check; t40_infra_rerun): relaunch its
    failed jobs once, leave ``ready-to-merge`` and the examiner alone, and
    write one line on the request issue. None: today's path (verdict, retry,
    block). A relaunch that fails again comes back as attempt 2: today's path."""
    from pilot.orchestrator.t40_infra_rerun import RERUN, already_announced, evaluate, line, rerun_path
    decision, step = evaluate(api.get, run, now)
    if decision != RERUN:
        return None
    pr = exam_pr(api, task, run["head_sha"])
    issue = exam_request(api, task)
    found = {"pr": pr["number"], "issue": issue["number"], "request": issue["request"],
             "failed_step": step}
    if not request_open(api, issue["request"]):
        return dict(found, status="EXAM_T40_REQUEST_NOT_OPEN")
    api.post(rerun_path(run), {})
    number = issue["request"][4:]
    try:
        if not already_announced(api.pages(f"issues/{number}/comments"), task, run["id"]):
            api.post(f"issues/{number}/comments", {"body": line(
                repo=REPO, task=task, run_id=run["id"], step=step, where=f"examen, PR #{pr['number']}",
                attempt=run["run_attempt"])})
    except Refused:
        pass  # Visibility only; the relaunch is already dispatched.
    return dict(found, status="EXAM_T40_INFRA_RERUN")


def handle(api, run: dict) -> dict:
    task = failed_exam_run(run)
    head = run["head_sha"]
    outcome = {"task": task, "run_id": run["id"], "head": head[:12]}
    relaunched = infra_rerun(api, task, run)
    if relaunched is not None:
        return dict(outcome, **relaunched)
    log = api.raw(f"actions/jobs/{task_job(api.get(f'actions/runs/{run['id']}/jobs?per_page=100'), task)}/logs")
    line = verdict(log, task)
    if line is None:
        return dict(outcome, status="EXAM_T40_FAILURE_WITHOUT_VERDICT")
    found = cause(line)
    outcome["code"] = found["code"]
    if not_examiner(found):
        return dict(outcome, status="EXAM_T40_NOT_EXAMINER_CAUSE")
    pr = exam_pr(api, task, head)
    issue = exam_request(api, task)
    outcome.update(pr=pr["number"], issue=issue["number"], request=issue["request"])
    # task_live: a cheap look (1 read) before reading comments; the full
    # lifecycle check (about 8 reads) runs once, right before the first write.
    if (api.get(f"issues/{issue['request'][4:]}") or {}).get("state") != "open":
        return dict(outcome, status="EXAM_T40_REQUEST_NOT_OPEN")
    previous = history(api.pages(f"issues/{issue['number']}/comments"), task)
    key = key_text(found)
    loop_stopped = False
    if not any(row["head"] == head[:12] for row in previous) and BLOCKED not in issue["labels"]:
        loop_stopped = any(f"<!-- LF_EXAM_NOTICE:{task}:{LOOP_STOPPED}" in str(c.get("body") or "")
                           for c in api.pages(f"issues/{issue['request'][4:]}/comments")
                           if isinstance(c, dict) and (c.get("user") or {}).get("login") == BOT)
    decision = decide(previous, head[:12], key, issue["labels"], loop_stopped)
    if decision == "ALREADY_HANDLED":
        return dict(outcome, status="EXAM_T40_ALREADY_HANDLED")
    # D22: the request is checked again right before the first effect.
    if not request_open(api, issue["request"]):
        return dict(outcome, status="EXAM_T40_REQUEST_NOT_OPEN")
    labels = {str(l.get("name")) for l in pr.get("labels", []) if isinstance(l, dict)}
    if READY in labels:
        api.delete(f"issues/{pr['number']}/labels/{READY}")
    marker = BLOCKED_MARK if decision == "BLOCK" else FAILED_MARK
    count = len(previous) + 1
    api.post(f"issues/{issue['number']}/comments",
             {"body": comment_body(marker, task, pr["number"], head, found, decision, count)})
    if decision == "RETRY" and RETRY not in issue["labels"] and WORKING not in issue["labels"]:
        api.post(f"issues/{issue['number']}/labels", {"labels": [RETRY]})
    if decision == "BLOCK":
        api.post(f"issues/{issue['number']}/labels", {"labels": [BLOCKED]})
        notice = f"<!-- LF_EXAM_NOTICE:{task}:{NOTICE} -->"
        comments = api.pages(f"issues/{issue['request'][4:]}/comments")
        if not any(notice in str(c.get("body") or "") for c in comments if isinstance(c, dict)):
            api.post(f"issues/{issue['request'][4:]}/comments", {"body": (
                f"{notice}\nEXAMEN BLOQUEADO: el ensayo T40 del examen de `{task}` falló {count} veces "
                f"(última: `REHEARSAL_FAIL:{found['code']}`, PR #{pr['number']}); la solicitud "
                f"#{issue['number']} quedó `examiner-blocked`. Decide el owner.")})
    return dict(outcome, status="EXAM_T40_" + decision, failures=count)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", type=int, required=True)
    args = parser.parse_args(argv)
    if os.environ.get("GITHUB_REPOSITORY") != REPO:
        print(json.dumps({"status": "EXAM_T40_REPOSITORY_INVALID"}))
        return 1
    api = GhApi()
    try:
        # The run is read from GitHub, never taken from the event payload.
        result = handle(api, api.get(f"actions/runs/{args.run_id}"))
    except Refused as exc:
        result = {"run_id": args.run_id, "status": str(exc)}
    print(json.dumps(result, sort_keys=True))
    print(f"API_CALLS:EXAM_T40_FAILURE:{api.calls}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
