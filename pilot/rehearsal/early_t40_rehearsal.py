#!/usr/bin/env python3
"""CHG-1018: rehearse, on req-1364's real registration draft, the early T40 of
CHG-1017 (option A of CHG-1016) and the pieces around it.

    early_t40_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides (CP3.6's
early T40, the Train's approval and fallback, the E2 retire trigger and the
H_REPORT attribution). GitHub is read with the job's read-only token
(GH_TOKEN) and replayed AS OF a moment of the past: runs created later are
hidden, a run that finished later is seen queued or running, and a run that
was approved later is seen as its first attempt (action_required, no job).
Nothing is written: every gh write of the side is recorded instead of sent.
req-1364 is replayed as OPEN, as it was on 15/12. No exam, reference or
holdout is read (rule 4): only public metadata and git history.

Real events (15/12/2026, UTC):

* 15:08:49 CP3.6 creates the registration draft #1375 of req1364frontend2
  (head d8ba2d33, from main 8558e7d1) and dispatches ci.yml;
* 15:09:02 the draft's T40 pull_request run 49571995290 waits in
  action_required, without a job;
* 15:15:08 the Train starts; 15:15:44 it approves the T40 (T52);
* 15:15:53-15:21:04 the T40 runs; 15:21:24 #1375 is merged.

Facts:

  early                    PRESENT / ABSENT: the side's early T40 in CP3.6
  early_status, early_reason, early_task, early_deleted_run
                           what the side's CP3.6 does right after the draft
  early_writes             the gh writes it records, in order (none is sent)
  early_api_calls          its API_CALLS:T40_EARLY line
  early_polls              run listings it read before deciding
  delete_refused_*         the same with the deletion refused: never a dispatch
  train_t40_approved       whether the Train (side code) approves the T40 run
  train_approvals          the runs the Train approves (workflow file names)
  train_sees_t40           T40 runs the Train counts for the head (no fallback if >0)
  complete_t40_for_head    T40 runs that run to the end for this head: never 2
  retire_wakes_on_dispatch whether the side's E2 retire workflow wakes on a
                           dispatched T40 of a registration branch
  retire_trigger_dispatch  the side's failed_registration on that failed run
  attribution_*            the side's H_REPORT attribution of the dispatched T40
                           (after its cutoff) and of the real earlier
                           registration-branch dispatches (must stay unattributed)
  train_ci_approved        whether the Train also approves the CI's pull_request run
                           (its newer checks are the ones it then waits for)
  ci_pull_request_only     jobs and steps of the side's ci.yml whose condition
                           admits pull_request and not workflow_dispatch (static)
  ci_copy_only_runs        jobs and steps the real pull_request copy ran and the
                           CI dispatched by CP3.6 skipped or lacked, on req-1364's head
  ci_copy_deletable        both lists empty: only then could the copy be deleted
                           (owner, 17/12); otherwise it stays as today
  early_deletes_ci_copy    whether the side's CP3.6 deletes the CI's copy (must not)
  timing_*                 real times and the projected merge with the early T40,
                           as integrated and without the CI approval
  writes_sent              always 0
"""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)
from unittest.mock import patch
from urllib.parse import parse_qsl, quote, urlencode

REPO = route_identity.ROUTE_REPO
REQUEST = "req-1364"
TASK = "req1364frontend2"
PR = 1375
BRANCH = f"lf/native-registration/{TASK}-8558e7d114da"
HEAD = "d8ba2d33c9355d8da689d07d937fab652188fed1"
SOURCE_MAIN = "8558e7d114daf1d0db6d63eba8d72cc3ac619fc9"
PR_T40_RUN = 49571995290
CI_DISPATCH_RUN = 49571978526         # ci.yml dispatched by CP3.6 for the draft
CI_PR_RUN = 49571995403               # ci.yml pull_request copy (approved by the Train)
TRAIN_RUN = 49573339515
T40 = ".github/workflows/exam-rehearsal.yml"
SYNTHETIC_RUN = 1                     # id of the recorded dispatch (never sent)


def _when(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Replay:
    """GitHub as of a moment of the past, read-only (writes are recorded)."""

    def __init__(self, real, as_of: datetime):
        self.real, self.as_of = real, as_of
        self.cache: dict[str, object] = {}
        self.writes: list[dict] = []
        self.deleted: set[int] = set()
        self.reads = 0

    def get(self, path: str):
        if path not in self.cache:
            self.reads += 1
            self.cache[path] = self.real.api("GET", path)
        return copy.deepcopy(self.cache[path])

    def _later(self, value) -> bool:
        moment = _when(value)
        return moment is not None and moment > self.as_of

    def run_view(self, run: dict) -> dict:
        """A run as it was then: an attempt approved later is its first attempt."""
        if type(run.get("run_attempt")) is int and run["run_attempt"] > 1 \
                and self._later(run.get("run_started_at")):
            run = dict(self.get(f"/actions/runs/{run['id']}/attempts/1"),
                       pull_requests=run.get("pull_requests", []))
        if self._later(run.get("updated_at")) and run.get("status") == "completed":
            started = _when(run.get("run_started_at"))
            run = dict(run, conclusion=None,
                       status="in_progress" if started and started <= self.as_of else "queued")
        return run

    def runs(self, path: str, query: dict) -> list[dict]:
        status = query.pop("status", None)
        query.update(per_page="100", created="<=" + _stamp(self.as_of))
        data = self.get(path + "?" + urlencode(query, quote_via=quote, safe=":"))
        rows = [self.run_view(r) for r in data.get("workflow_runs", [])
                if (_when(r.get("created_at")) or self.as_of) <= self.as_of
                and r.get("id") not in self.deleted]
        if status:   # GitHub's status filter also matches a conclusion
            rows = [r for r in rows if status in (r.get("status"), r.get("conclusion"))]
        return rows

    def api(self, method: str, path: str, body=None):
        if method != "GET":
            self.writes.append({"method": method, "path": path.split("?")[0], "body": body})
            return {}
        match = re.fullmatch(r"(/actions(?:/workflows/[A-Za-z0-9_.-]+)?/runs)(?:\?(.*))?", path)
        if match:
            rows = self.runs(match.group(1), dict(parse_qsl(match.group(2) or "")))
            return {"total_count": len(rows), "workflow_runs": rows}
        return self.get(path)


def load_side(tree: Path) -> None:
    for sub in ("pilot/worker_v08", "pilot/orchestrator", "pilot", ""):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def _clone_as_of(tree: Path, folder: Path) -> Path:
    """A disposable clone where origin/main is main as it was when the draft was made."""
    clone = folder / "clone"
    _git("clone", "-q", "--no-checkout", str(tree), str(clone), cwd=folder)
    _git("update-ref", "refs/remotes/origin/main", SOURCE_MAIN, cwd=clone)
    return clone


def early(real, facts: dict, tree: Path, folder: Path, *, refuse_delete: bool = False):
    """The side's CP3.6 right after creating the draft. Returns the replay."""
    from pilot.orchestrator import chain_lots as cl
    if not hasattr(cl, "early_registration_rehearsal"):
        facts["early"] = "ABSENT"
        return None
    facts["early"] = "PRESENT"
    pr = real.api("GET", f"/pulls/{PR}")
    replay = Replay(real, _when(pr["created_at"]))
    clone = _clone_as_of(tree, folder / ("refused" if refuse_delete else "early"))
    real_run = cl.run
    polls = []

    def fake_run(*args, cwd=None, check=True):
        if args and args[0] == "gh":
            if refuse_delete and "DELETE" in args:
                raise subprocess.SubprocessError("DELETE_REFUSED")
            replay.writes.append({"method": "gh", "args": list(args[1:]), "at": _stamp(replay.as_of)})
            if "DELETE" in args:
                replay.deleted.add(int(args[-1].rsplit("/", 1)[1]))
            return ""
        return real_run(*args, cwd=clone if cwd is None else cwd, check=check)

    def raw(path):
        polls.append(_stamp(replay.as_of))
        return json.dumps(replay.api("GET", "/" + path))

    def sleep(seconds):
        replay.as_of += timedelta(seconds=seconds)

    out = io.StringIO()
    with patch.object(cl, "run", side_effect=fake_run), \
            patch.object(cl, "github_api_raw", side_effect=raw), \
            patch.object(cl, "require_open", lambda *a, **k: None), \
            contextlib.redirect_stdout(out):
        result = cl.early_registration_rehearsal(clone, REQUEST, BRANCH, HEAD, sleep=sleep) or {}
    calls = re.findall(r"API_CALLS:T40_EARLY:([0-9]+)", out.getvalue())
    prefix = "delete_refused" if refuse_delete else "early"
    facts.update({
        f"{prefix}_status": result.get("status"),
        f"{prefix}_reason": result.get("reason"),
        f"{prefix}_writes": [" ".join(w["args"][:3]) + " … " + w["args"][-1] for w in replay.writes],
    })
    if not refuse_delete:
        facts.update({
            "early_task": result.get("task"),
            "early_deleted_run": result.get("deleted_run"),
            "early_api_calls": int(calls[-1]) if calls else None,
            "early_polls": len(polls),
            "early_decided_at": _stamp(replay.as_of),
        })
    return replay


def train(real, facts: dict, replay) -> None:
    """The side's Train, unchanged, when it starts (before its real approval)."""
    import sandbox_train as st
    started = _when(real.api("GET", f"/actions/runs/{TRAIN_RUN}")["run_started_at"])
    view = Replay(real, started + timedelta(seconds=10))
    dispatched = []
    if replay is not None:
        view.deleted = set(replay.deleted)
        for write in replay.writes:
            if write["args"][:2] == ["workflow", "run"] and "exam-rehearsal.yml" in write["args"]:
                dispatched.append({"id": SYNTHETIC_RUN, "head_sha": HEAD, "event": "workflow_dispatch",
                                   "status": "in_progress", "conclusion": None, "path": T40,
                                   "created_at": write["at"]})

    def api(method, path, payload=None, expected=(200,)):
        if method != "GET":
            view.writes.append({"method": method, "path": path, "body": payload})
            return {}
        data = view.api("GET", path)
        if path.startswith("/actions/workflows/exam-rehearsal.yml/runs"):
            data = dict(data, workflow_runs=data["workflow_runs"] + dispatched)
        return data

    os.environ["GITHUB_REPOSITORY"] = REPO
    with patch.object(st, "api", side_effect=api):
        st.approve_pending_runs(HEAD)
        seen = st.rehearsal_runs_for_head(HEAD)
    approved = [int(w["path"].split("/")[3]) for w in view.writes if w["path"].endswith("/approve")]
    names = {r["id"]: str(r.get("path") or "").split("@")[0].rsplit("/", 1)[-1]
             for r in view.get(f"/actions/runs?head_sha={HEAD}&per_page=100").get("workflow_runs", [])}
    t40_approved = PR_T40_RUN in approved
    fallback = not seen and not t40_approved
    facts.update({
        "train_ci_approved": any(names.get(i) == "ci.yml" for i in approved),
        "train_t40_approved": t40_approved,
        "train_approvals": sorted(names.get(i, str(i)) for i in approved),
        "train_sees_t40": len(seen),
        "train_fallback_dispatch": fallback,
        "complete_t40_for_head": int(t40_approved) + len(dispatched) + int(fallback),
    })


def retire(facts: dict, tree: Path) -> None:
    import yaml
    import rehearsal_retire_trigger as trigger
    doc = yaml.safe_load((tree / ".github/workflows/exam-rehearsal-retire.yml").read_text("utf-8"))
    condition = str(doc["jobs"]["retire"]["if"])
    facts["retire_wakes_on_dispatch"] = "'workflow_dispatch'" in condition
    failed = {"id": SYNTHETIC_RUN, "path": T40, "repository": {"full_name": REPO},
              "head_repository": {"full_name": REPO}, "event": "workflow_dispatch",
              "status": "completed", "conclusion": "failure", "head_sha": HEAD,
              "head_branch": BRANCH}
    try:
        facts["retire_trigger_dispatch"] = trigger.failed_registration(failed)
    except trigger.TriggerRefused as exc:
        facts["retire_trigger_dispatch"] = str(exc)


def attribution(real, facts: dict) -> None:
    from pilot.orchestrator import intervention_report as report
    if not hasattr(report, "_early_t40_dispatch"):
        facts["attribution"] = "ABSENT"
        return
    facts["attribution"] = "PRESENT"
    since = _when(report.EARLY_T40_SINCE)
    later = {"head_branch": BRANCH, "created_at": _stamp(since + timedelta(hours=1))}
    facts["attribution_after_cutoff"] = report._early_t40_dispatch(later, {BRANCH})
    runs = real.api("GET", "/actions/workflows/exam-rehearsal.yml/runs?event=workflow_dispatch"
                    f"&created=<{quote(report.EARLY_T40_SINCE)}&per_page=100")
    earlier = [r for r in runs.get("workflow_runs", [])
               if str(r.get("head_branch") or "").startswith("lf/native-registration/")]
    facts["attribution_earlier_dispatches"] = len(earlier)
    facts["attribution_earlier_bound"] = sum(
        report._early_t40_dispatch(r, {r.get("head_branch")}) for r in earlier)


def pull_request_only(workflow: dict) -> list[str]:
    """Jobs and steps whose `if` admits pull_request but never workflow_dispatch."""
    def only(condition) -> bool:
        text = str(condition or "")
        return "'pull_request'" in text and "'workflow_dispatch'" not in text
    found = []
    for job_id, job in (workflow.get("jobs") or {}).items():
        name = job.get("name") or job_id
        if only(job.get("if")):
            found.append(name)
            continue
        found += [f"{name} › {step.get('name') or step.get('run') or step.get('uses')}"
                  for step in job.get("steps") or [] if only(step.get("if"))]
    return sorted(found)


def ci_copy(real, facts: dict, tree: Path, replay) -> None:
    """Owner, 17/12: the CI's pull_request copy may go only if the CI that
    CP3.6 dispatches runs every job and step the copy would run."""
    import yaml
    workflow = yaml.safe_load((tree / ".github/workflows/ci.yml").read_text("utf-8"))
    facts["ci_pull_request_only"] = pull_request_only(workflow)

    def ran(run_id: int) -> dict:
        jobs = real.api("GET", f"/actions/runs/{run_id}/jobs?per_page=100&filter=latest")
        return {j["name"]: (j.get("conclusion"), {s["name"]: s.get("conclusion")
                                                  for s in j.get("steps") or []})
                for j in jobs.get("jobs", [])}
    dispatched, copy_ = ran(CI_DISPATCH_RUN), ran(CI_PR_RUN)
    missing = []
    for name, (conclusion, steps) in sorted(copy_.items()):
        if conclusion in (None, "skipped"):
            continue
        other = dispatched.get(name)
        if other is None or other[0] in (None, "skipped"):
            missing.append(name)
            continue
        missing += [f"{name} › {step}" for step, result in sorted(steps.items())
                    if result not in (None, "skipped") and other[1].get(step) in (None, "skipped")]
    facts["ci_copy_only_runs"] = missing
    facts["ci_copy_deletable"] = not missing and not facts["ci_pull_request_only"]
    writes = replay.writes if replay is not None else []
    facts["early_deletes_ci_copy"] = any(
        "DELETE" in w.get("args", []) and str(w["args"][-1]).endswith(f"/{CI_PR_RUN}")
        for w in writes)


def timing(real, facts: dict) -> None:
    pr = real.api("GET", f"/pulls/{PR}")
    started = _when(real.api("GET", f"/actions/runs/{TRAIN_RUN}")["run_started_at"])
    jobs = real.api("GET", f"/actions/runs/{PR_T40_RUN}/jobs?per_page=100").get("jobs", [])
    begin = min(_when(j["started_at"]) for j in jobs)
    end = max(_when(j["completed_at"]) for j in jobs)
    approved = _when(real.api("GET", f"/actions/runs/{PR_T40_RUN}")["run_started_at"])
    merged = _when(pr["merged_at"])
    facts.update({
        "timing_draft": pr["created_at"], "timing_train_start": _stamp(started),
        "timing_t40_approved": _stamp(approved), "timing_t40_jobs": [_stamp(begin), _stamp(end)],
        "timing_merged": pr["merged_at"],
        "timing_wait_seconds": int((approved - _when(pr["created_at"])).total_seconds()),
        "timing_work_seconds": int((end - approved).total_seconds()),
    })
    # The CI: CP3.6's own dispatch (green before the Train) and the pull_request
    # run the Train also approves; its newer checks are the ones it waits for.
    import sandbox_train as st
    ci_runs = real.api("GET", f"/actions/workflows/ci.yml/runs?head_sha={HEAD}&per_page=100")
    finished = {}
    for row in ci_runs.get("workflow_runs", []):
        rows = real.api("GET", f"/actions/runs/{row['id']}/jobs?per_page=100").get("jobs", [])
        done = [_when(j["completed_at"]) for j in rows if j.get("name") in st.REQUIRED
                and j.get("completed_at")]
        if done:
            finished[row["event"]] = max(done)
    ci_dispatch, ci_pr = finished.get("workflow_dispatch"), finished.get("pull_request")
    facts.update({"timing_ci_dispatch_done": ci_dispatch and _stamp(ci_dispatch),
                  "timing_ci_pull_request_done": ci_pr and _stamp(ci_pr)})
    decided = _when(facts.get("early_decided_at"))
    if facts.get("early_status") == "EARLY_T40_DISPATCHED" and decided:
        done = decided + (end - approved)
        tail = merged - end
        # As integrated: the Train still approves the CI's pull_request run.
        waits = [done, started] + ([ci_pr] if facts.get("train_ci_approved") and ci_pr else [])
        merge = max(waits) + tail
        # If the CI's pull_request run were not approved either (not in CHG-1017).
        both = max(x for x in (done, started, ci_dispatch) if x) + tail
        facts.update({"timing_projected_t40_done": _stamp(done),
                      "timing_t40_done_before_train": done <= started,
                      "timing_projected_merge": _stamp(merge),
                      "timing_saved_seconds": int((merged - merge).total_seconds()),
                      "timing_projected_merge_without_ci_approval": _stamp(both),
                      "timing_saved_seconds_without_ci_approval": int((merged - both).total_seconds())})


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    facts: dict = {"writes_sent": 0, "early": "ABSENT", "attribution": "ABSENT"}
    status = "REHEARSAL_EARLY_T40_DONE"
    try:
        token = os.environ.get("GH_TOKEN", "")
        if not token:
            raise RuntimeError("REHEARSAL_EARLY_T40_TOKEN_MISSING")
        os.chdir(tree)
        load_side(tree)
        from request_failure_notify import Github
        real = Github(token, token)
        facts["request_state"] = "OPEN_AS_OF_2026-12-15"
        with tempfile.TemporaryDirectory(prefix="early-t40-") as folder:
            Path(folder, "early").mkdir()
            Path(folder, "refused").mkdir()
            replay = early(real, facts, tree, Path(folder))
            if replay is not None:
                early(real, facts, tree, Path(folder), refuse_delete=True)
            train(real, facts, replay)
            ci_copy(real, facts, tree, replay)
        retire(facts, tree)
        attribution(real, facts)
        timing(real, facts)
    except Exception as exc:
        status = "REHEARSAL_EARLY_T40_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-2000:]
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1, default=str) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
