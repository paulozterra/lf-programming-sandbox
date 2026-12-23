#!/usr/bin/env python3
"""CHG-1154 rehearsal: the side's programmer wake step (lf-lot-ready) on the
real req1571frontend4, as GitHub was at the CP3.6 runs of 22/12/2026.

    wake_ready_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own
pilot/orchestrator/programmer_wake.py decides. The request's data are main at
35a37cd0 (Merge PR #1607, the registration of req1571frontend4: the commit
both real CP3.6 runs ran on), in a throwaway worktree, with its real git
history (first parents) and the real remote heads, leaving out heads whose
commit is later than the moment. GitHub is read with the job's read-only
token (GH_TOKEN, through ``gh api``): issue events and Worker runs created
later are left out, and a run finished later is seen in progress. Every label
write is recorded and applied to the replayed issue (a ``labeled`` event at
that moment, as on GitHub); none is sent.

Moments (UTC; Lima -5): 03:51:30 (CP3.6 run 51241401100, after main's CI),
03:54:00 (the sweep 51241434213) and 04:20:00 (a later sweep, before the
programmer's hourly run at 04:31). Cases:
  real          as it happened: main says PROGRAMMER_WAKE_LEFT_TO_BACKUP three
                times; CHG-1154 relabels once and then sees it signaled.
  remove_fails  the same, but the first label removal fails (as the coordinator
                saw on #1599): CHG-1154 adds nothing then and relabels at the
                next sweep.

Facts: <case>_statuses, <case>_adds, <case>_writes, real_ready_at,
writes_sent (always 0), api_calls, api_lines, data_commit.
"""
from __future__ import annotations

import importlib.util
import inspect
import io
import json
import os
import subprocess
import sys
import tempfile
import traceback
from contextlib import redirect_stderr
from datetime import datetime, timezone
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REPO = route_identity.ROUTE_REPO
DATA = "35a37cd0734ecf9eb1a08141e8180d0741da523b"
REQUEST, ISSUE = "req-1571", 1571
LABEL = "lf-lot-ready"
RUNS = "actions/workflows/worker-native.yml/runs"
MOMENTS = ("2026-12-23T03:51:30Z", "2026-12-23T03:54:00Z", "2026-12-23T04:20:00Z")
CASES = (("real", 0), ("remove_fails", 1))


def when(value) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


def iso(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GitHub:
    """Read-only GETs with the job's token (gh api), cached, counted."""

    def __init__(self):
        self.calls, self.cache = 0, {}

    def get(self, path: str):
        if path not in self.cache:
            self.calls += 1
            out = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], capture_output=True, text=True,
                                 timeout=120, stdin=subprocess.DEVNULL)
            if out.returncode:
                raise RuntimeError("REHEARSAL_WAKE_READY_READ_FAILED:" + path.split("?")[0])
            self.cache[path] = json.loads(out.stdout)
        return json.loads(json.dumps(self.cache[path]))

    def pages(self, path: str) -> list:
        rows, page = [], 1
        while True:
            chunk = self.get(f"{path}?per_page=100&page={page}")
            rows += chunk
            if len(chunk) < 100 or page == 10:
                return rows
            page += 1


class Replay:
    """The wake step's GitHub and git, as of one moment."""

    def __init__(self, gh: GitHub, data: Path, as_of: str, state: dict):
        self.gh, self.data, self.as_of, self.now = gh, data, as_of, when(as_of)
        self.state = state          # recorded writes, shared by the moments of a case

    def _later(self, value) -> bool:
        moment = when(value)
        return moment is not None and moment > self.now

    def events(self) -> list:
        real = [e for e in self.gh.pages(f"issues/{ISSUE}/events") if not self._later(e.get("created_at"))]
        return real + [dict(e) for e in self.state["events"]]

    def labels(self) -> set:
        found: set = set()
        for event in self.events():
            name = (event.get("label") or {}).get("name")
            if event.get("event") == "labeled":
                found.add(name)
            elif event.get("event") == "unlabeled":
                found.discard(name)
        return found

    def issue(self) -> dict:
        return {"number": ISSUE, "state": "open", "labels": [{"name": n} for n in sorted(self.labels())]}

    def _write(self, action: str, label: str, *, applied: bool = True):
        self.state["writes"].append(f"{self.as_of[11:19]} {action} {label}")
        if applied:
            self.state["events"].append({"event": "labeled" if action == "add" else "unlabeled",
                                         "label": {"name": label}, "created_at": self.as_of})

    def add_label(self, number, label):
        assert number == ISSUE
        self._write("add", label)

    def remove_label(self, number, label):
        assert number == ISSUE
        if self.state["fail_remove"]:
            self.state["fail_remove"] -= 1
            self._write("remove-failed", label, applied=False)
            raise RuntimeError("gh: HTTP 502 (rehearsed failure)")
        self._write("remove", label)

    def label_events(self, number):
        return self.events()

    def issue_labels(self, number):
        return sorted(self.labels())

    def runs_listing(self):
        rows = self.gh.get(f"{RUNS}?per_page=100&created=%3C%3D{self.as_of}").get("workflow_runs", [])
        view = []
        for run in rows:
            if self._later(run.get("created_at")):
                continue
            if run.get("status") == "completed" and self._later(run.get("updated_at")):
                run = dict(run, status="in_progress", conclusion=None, updated_at=self.as_of)
            view.append(run)
        return {"total_count": len(view), "workflow_runs": view}

    def jobs(self, run_id):
        return self.gh.get(f"actions/runs/{int(run_id)}/jobs?per_page=100")

    def git(self, *args):
        out = subprocess.run(["git", "-C", str(self.data), *args], capture_output=True, text=True,
                             timeout=120, stdin=subprocess.DEVNULL)
        if out.returncode:
            raise RuntimeError("REHEARSAL_WAKE_READY_GIT_FAILED:" + args[0])
        if args[0] != "ls-remote":
            return out.stdout
        rows = [line.split("\t") for line in out.stdout.splitlines() if "\t" in line]
        keep = []
        for sha, ref in rows:     # a head whose commit is later did not exist yet
            subprocess.run(["git", "-C", str(self.data), "fetch", "--quiet", "--no-tags", "origin", sha],
                           capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
            stamp = subprocess.run(["git", "-C", str(self.data), "show", "-s", "--format=%ct", sha],
                                   capture_output=True, text=True, timeout=60).stdout.strip()
            if stamp.isdigit() and int(stamp) <= self.now:
                keep.append(f"{sha}\t{ref}")
        return "".join(line + "\n" for line in keep)


def decide(wake, replay: Replay):
    accepted = inspect.signature(wake.step).parameters
    extra = {name: getattr(replay, name) for name in ("jobs", "label_events", "issue_labels")
             if name in accepted}
    stderr = io.StringIO()
    with redirect_stderr(stderr):
        try:
            rows = wake.step(REQUEST, replay.issue(), root=replay.data, now=replay.now, git=replay.git,
                             runs_listing=replay.runs_listing, add_label=replay.add_label,
                             remove_label=replay.remove_label, **extra)
        except Exception as exc:  # noqa: BLE001 - the side's failure is a fact
            rows = [{"status": "FAILED:" + f"{type(exc).__name__}:{exc}"[:160]}]
    return rows, [x for x in stderr.getvalue().splitlines() if x.startswith("API_CALLS:")]


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    facts: dict = {"writes_sent": 0, "data_commit": DATA}
    status = "REHEARSAL_WAKE_READY_DONE"
    data = Path(tempfile.mkdtemp(prefix="wake-ready-")) / "data"
    try:
        if not os.environ.get("GH_TOKEN"):
            raise RuntimeError("REHEARSAL_WAKE_READY_TOKEN_MISSING")
        subprocess.run(["git", "-C", str(tree), "worktree", "add", "--detach", str(data), DATA],
                       check=True, capture_output=True, timeout=300)
        os.chdir(tree)
        sys.path.insert(0, str(tree))
        from pilot.orchestrator import programmer_wake as wake
        gh, lines = GitHub(), []
        for name, fail_remove in CASES:
            state = {"events": [], "writes": [], "fail_remove": fail_remove}
            statuses = []
            for moment in MOMENTS:
                rows, api = decide(wake, Replay(gh, data, moment, state))
                lines += api
                row = rows[0] if rows else {"status": "NONE"}
                statuses.append(f"{moment[11:19]} {row.get('status')}")
                if name == "real" and moment == MOMENTS[0] and row.get("ready_at"):
                    facts["real_ready_at"] = iso(int(row["ready_at"]))
                if row.get("tasks"):
                    facts.setdefault(f"{name}_tasks", row["tasks"])
            facts[f"{name}_statuses"] = statuses
            facts[f"{name}_writes"] = state["writes"]
            facts[f"{name}_adds"] = sum(1 for w in state["writes"] if w.endswith(f" add {LABEL}"))
        facts["api_calls"] = gh.calls
        facts["api_lines"] = lines
    except Exception as exc:  # noqa: BLE001
        status = "REHEARSAL_WAKE_READY_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-2000:]
    finally:
        subprocess.run(["git", "-C", str(tree), "worktree", "remove", "--force", str(data)],
                       capture_output=True, timeout=120)
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1, default=str) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
