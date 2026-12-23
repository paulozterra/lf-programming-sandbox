#!/usr/bin/env python3
"""CHG-0966: rehearse, on real requests, that a blocked lot of a stage BLOCKED
request receives no attempt (Worker and sweep recoveries).

    blocked_lot_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Real
tasks, read from the side's main files: req1323contrato1 (req-1323, BLOCKED by
the owner's decision, OWNER_DECISION_BLOCKED, CHG-0957), req1306contrato2
(req-1306, BLOCKED, CP36_MAX_VERIFIED_ATTEMPTS_EXCEEDED) and req1338backend2
(req-1338, LOTS_PLANNED, 2 of 3 attempts: must stay open). GitHub is read
with the job's read-only token; nothing is written: the notice and the
Worker dispatch are recorded, never sent. No exam, reference or holdout is
read (rule 4): only public metadata and the proposal commits.

Facts, per task (``<t>`` = owner / spent / open):

  worker_<t>_lifecycle   the side's Worker request gate (request_lifecycle_gate)
  worker_<t>_lot_gate    the side's blocked-lot gate (ABSENT when the side has none)
  worker_<t>_notice      what that gate's notice would be (recorded)
  worker_<t>_reaches_attempt_accounting  both gates pass, so the Worker would
                         go on to count an attempt
  worker_gate_before_history  the side's worker-native.yml refuses before the
                         attempt history step (and rechecks before execution)
  precheck_gate          the side's precheck workflow has the same gate (None
                         when the side has no precheck)
  sweep_<t>_attempt_live what the side's sweep gives the recoveries that start
                         a Worker attempt (R1, T20, T23) for the task
  r1_outcomes            the side's R1 pending recovery with the REAL proposal
                         refs of the three tasks and a Worker history with no
                         delivered run (the case R1 exists for): its outcomes,
                         with the dispatch recorded
  r1_dispatches          the tasks R1 would dispatch a new Worker run for
  r1_blocked_dispatches  those of them whose lot is blocked (req-1323, req-1306)
  writes_sent            always 0
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REPO = route_identity.ROUTE_REPO
TASKS = {"owner": "req1323contrato1", "spent": "req1306contrato2", "open": "req1338backend2"}
FAKE_SHA = "f" * 40


def load_side(tree: Path) -> None:
    for sub in ("pilot/orchestrator", "pilot/worker_v08", "pilot", ""):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)


def git(tree: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(tree), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout


class Recorder:
    """Issue API for the gate's notice: real reads are not needed, the issue is
    taken as open and without the notice (the first refusal)."""

    def __init__(self):
        self.posts = []

    def api(self, method, path, body=None):
        if method == "GET":
            return {"number": int(path.rsplit("/", 1)[1]), "state": "open"}
        self.posts.append(body.get("body", "") if isinstance(body, dict) else "")
        return {}

    def pages(self, path):
        return []


def worker_facts(tree: Path, facts: dict) -> None:
    import request_lifecycle_gate
    gate = tree / "pilot/orchestrator/blocked_lot.py"
    for key, task in TASKS.items():
        try:
            request_lifecycle_gate.recheck(tree, task)
            lifecycle = "REQUEST_OPEN_VERIFIED"
        except Exception as exc:
            lifecycle = str(exc)[:120] or type(exc).__name__
        facts[f"worker_{key}_lifecycle"] = lifecycle
        lot, notice = "ABSENT", None
        if gate.is_file():
            import blocked_lot
            recorder = Recorder()
            import io
            from contextlib import redirect_stderr, redirect_stdout
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = blocked_lot.main(["--control", str(tree), "--task", task, "--sha", FAKE_SHA,
                                       "--notify", "worker"], api=recorder)
            lot = "REQUEST_LOT_OPEN_VERIFIED" if rc == 0 else (err.getvalue().strip().splitlines() or ["?"])[-1]
            if rc != 0:
                result = json.loads(out.getvalue().strip().splitlines()[-1])
                notice = result.get("notice")
                facts[f"worker_{key}_charged"] = result.get("charged")
                facts[f"worker_{key}_notice_has_code"] = any(lot in body for body in recorder.posts)
        facts[f"worker_{key}_lot_gate"] = lot
        facts[f"worker_{key}_notice"] = notice
        facts[f"worker_{key}_reaches_attempt_accounting"] = (
            lifecycle == "REQUEST_OPEN_VERIFIED" and lot in ("ABSENT", "REQUEST_LOT_OPEN_VERIFIED"))


def workflow_facts(tree: Path, facts: dict) -> None:
    import yaml

    def steps(name):
        path = tree / ".github/workflows" / name
        if not path.is_file():
            return None
        (job,) = yaml.safe_load(path.read_text("utf-8"))["jobs"].values()
        return job["steps"]

    def index(rows, prefix):
        return next((i for i, s in enumerate(rows) if str(s.get("name", "")).startswith(prefix)), None)

    worker = steps("worker-native.yml")
    gates = [i for i, s in enumerate(worker) if "blocked_lot.py" in str(s.get("run", ""))]
    history = index(worker, "Determine and gate attempt from trusted GitHub history")
    execute = index(worker, "Execute original run_verified_worker")
    facts["worker_gate_before_history"] = bool(gates) and gates[0] < history and gates[-1] < execute
    precheck = steps("worker-native-precheck.yml")
    facts["precheck_gate"] = (None if precheck is None else
                              any("blocked_lot.py" in str(s.get("run", "")) for s in precheck))


def sweep_facts(tree: Path, facts: dict) -> None:
    import chain_lots
    from pilot.orchestrator.request_lifecycle import (OPEN, github_issue_api, request_for_task,
                                                      request_state)

    def task_live(task):  # the sweep's own liveness: the request's lifecycle
        return request_state(request_for_task(task, root=tree), github_issue_api, root=tree) == OPEN

    live = getattr(chain_lots, "attempt_live", None)
    attempt = (lambda task: live(task, task_live, root=tree)) if live else task_live
    for key, task in TASKS.items():
        try:
            facts[f"sweep_{key}_attempt_live"] = attempt(task)
        except Exception as exc:
            facts[f"sweep_{key}_attempt_live"] = f"EXCEPTION:{type(exc).__name__}"

    from pilot.orchestrator.native_pending_recovery import recover
    heads = git(tree, "ls-remote", "--heads", "origin", "refs/heads/lf/native-proposal/*").splitlines()
    wanted = {f"refs/heads/lf/native-proposal/{t}" for t in TASKS.values()}
    lines = [line for line in heads if line.split()[-1] in wanted]
    facts["r1_real_proposal_refs"] = sorted(line.split()[-1].rsplit("/", 1)[1] for line in lines)
    dispatched = []

    def run(*args):
        args = [str(a) for a in args]
        if args[:2] == ["git", "ls-remote"]:
            return "\n".join(lines) + "\n"
        if args[:2] == ["git", "fetch"]:
            return git(tree, *args[1:])
        if args[:3] == ["gh", "workflow", "run"]:
            dispatched.append(next(a.split("=", 1)[1] for a in args if a.startswith("task=")))
            return ""
        raise RuntimeError("REHEARSAL_UNEXPECTED_COMMAND")

    def api(path):  # a Worker history with no delivered run for these HEADs
        return {"workflow_runs": [], "total_count": 0}

    head = git(tree, "rev-parse", "HEAD").strip()
    outcomes = recover(head, run, api, REPO, tree, allowed_task=attempt)
    facts["r1_outcomes"] = sorted(f"{o.get('status')}:{o.get('task')}:{o.get('reason', '')}".rstrip(":")
                                  for o in outcomes)
    facts["r1_dispatches"] = sorted(dispatched)
    facts["r1_blocked_dispatches"] = sorted(set(dispatched) & {TASKS["owner"], TASKS["spent"]})


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    facts: dict = {"writes_sent": 0}
    status = "REHEARSAL_BLOCKED_LOT_DONE"
    try:
        if not os.environ.get("GH_TOKEN"):
            raise RuntimeError("REHEARSAL_BLOCKED_LOT_TOKEN_MISSING")
        os.environ.setdefault("GITHUB_REPOSITORY", REPO)  # the request gate reads this repository
        os.chdir(tree)
        load_side(tree)
        facts["lot_gate"] = "PRESENT" if (tree / "pilot/orchestrator/blocked_lot.py").is_file() else "ABSENT"
        worker_facts(tree, facts)
        workflow_facts(tree, facts)
        sweep_facts(tree, facts)
    except Exception as exc:
        status = "REHEARSAL_BLOCKED_LOT_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-2000:]
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False, sort_keys=True,
                              indent=1, default=str) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
