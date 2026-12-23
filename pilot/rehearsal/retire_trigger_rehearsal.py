#!/usr/bin/env python3
"""CHG-0965: rehearse, on req-1338's real events, the E2 retire trigger of a
failed registration rehearsal and the stage watchdog.

    retire_trigger_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. GitHub is
read with the job's read-only token (GH_TOKEN) and replayed AS OF a moment of
the past: pulls, comments, check runs and workflow runs created later are
hidden, and a run or check that finished later is seen queued or running.
Nothing is written: every non-GET call is recorded instead of sent. The
request's lifecycle (request_lifecycle.request_state: issue, D22 control,
terminal authority) is replayed as OPEN, as req-1338 was on 14/12, so the case
does not change when the request closes; labels are read as they are now.
No exam, reference or holdout is read (rule 4): only public metadata.

Real events (14/12/2026):

* registration draft #1349 of req1338backend2: its T40 rehearsal run
  49376779513 failed at 19:55:16; no CP3.6 sweep ran until the owner
  dispatched one at 20:14; the retire #1350 opened at 20:20.
* Train PR #1340 (ANALYSIS_MERGED) and native integration #1344
  (INTEGRATION_MERGED): "PEDIDO_ESTANCADO" was posted at 18:26 and 19:48
  although a "CP3.6 sweep" ran right after each merge (the request-specific
  run was displaced by GitHub concurrency).

Facts:

  trigger                  PRESENT / ABSENT: the side's rehearsal_retire_trigger.py
  rehearsal_failure_wakes  workflows of the side that run when the rehearsal ends
  registration_*           the trigger replayed from 19:55:16 with the 20-minute
                           window and nothing else acting (its own dispatch is only
                           recorded): status, sweep decision, the dispatch it records,
                           the notice code it records, the minutes waited
  registration_long_*      the same replay with a 40-minute window: what the
                           trigger sees once the retire opened (#1350, 20:20)
  stage_<pr>_status        the side's watchdog evaluated as of one second before
                           the real alert of that PR
  stage_<pr>_notified      whether that evaluation records a notice
  stage_<pr>_sweeps        titles of the executed CP3.6 runs between merge and alert
  writes_sent              always 0: the replay never sends a write
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import sys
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
from urllib.parse import parse_qsl, quote, urlencode

REPO = route_identity.ROUTE_REPO
REHEARSAL_NAME = "LF exam rehearsal (reference through the real Worker, T40)"
TASK = "req1338backend2"
REQUEST = "req-1338"
REGISTRATION_RUN = 49376779513          # rehearsal of #1349, failed 19:55:16
STAGES = ((1340, 49352662588), (1344, 49369650563))   # (merged PR, its Train run)
SHORT_MINUTES, LONG_MINUTES = 20, 40
NOTICE_CODE = "PEDIDO_ESTANCADO:REGISTRO_SIN_RETIRO"
BOT = route_identity.ACTIONS_BOT
PULLS_DAYS, PULLS_PAGES = 3, 60


def _when(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Replay:
    """GitHub as of a moment of the past, read-only (writes are recorded)."""

    def __init__(self, real, upper: datetime):
        self.real, self.upper = real, upper
        self.as_of = upper
        self.cache: dict[str, object] = {}
        self.writes: list[dict] = []
        self.reads = 0

    def _get(self, path: str):
        if path not in self.cache:
            self.reads += 1
            self.cache[path] = self.real.api("GET", path)
        return copy.deepcopy(self.cache[path])

    def api(self, method: str, path: str, body=None):
        if method != "GET":
            self.writes.append({"method": method, "path": path.split("?")[0],
                                "body": body if isinstance(body, dict) else None})
            return {}
        runs = re.fullmatch(r"(/actions/workflows/[A-Za-z0-9_.-]+/runs)(?:\?(.*))?", path)
        if runs:
            query = dict(parse_qsl(runs.group(2) or ""))
            status = query.pop("status", None)
            query.update(per_page="100", created="<=" + _stamp(self.upper))
            data = self._get(runs.group(1) + "?" + urlencode(query, quote_via=quote, safe=":"))
            rows = [self._run(r) for r in data.get("workflow_runs", [])
                    if self._seen(r.get("created_at"))]
            if status:
                rows = [r for r in rows if r.get("status") == status]
            return {"total_count": len(rows), "workflow_runs": rows}
        if path.startswith("/pulls?") and "state=all" in path and "head=" not in path:
            # The newest pulls AS OF the moment (not the newest of today).
            return [self._pull(x) for x in self._pulls_then() if self._seen(x.get("created_at"))][:100]
        return self._view(path, self._get(path))

    def _pulls_then(self) -> list:
        rows: list = []
        floor = self.upper - timedelta(days=PULLS_DAYS)
        for page in range(1, PULLS_PAGES + 1):
            part = self._get(f"/pulls?state=all&sort=created&direction=desc&per_page=100&page={page}")
            if not isinstance(part, list):
                raise ValueError("REPLAY_INVALID_PULLS")
            rows.extend(part)
            if len(part) < 100 or (_when(part[-1].get("created_at")) or floor) < floor:
                return rows
        raise ValueError("REPLAY_PULLS_TOO_FAR")

    def pages(self, path: str) -> list:
        result = []
        for page in range(1, 11):
            sep = "&" if "?" in path else "?"
            part = self.api("GET", f"{path}{sep}per_page=100&page={page}")
            if not isinstance(part, list):
                raise ValueError("REPLAY_INVALID_PAGE")
            result.extend(part)
            if len(self._get(f"{path}{sep}per_page=100&page={page}")) < 100:
                break
        return result

    def _seen(self, created) -> bool:
        moment = _when(created)
        return moment is not None and moment <= self.as_of

    def _later(self, value) -> bool:
        moment = _when(value)
        return moment is not None and moment > self.as_of

    def _run(self, run: dict) -> dict:
        if self._later(run.get("updated_at")) and run.get("status") == "completed":
            started = _when(run.get("run_started_at"))
            run = dict(run, conclusion=None,
                       status="in_progress" if started and started <= self.as_of else "queued")
        return run

    def _pull(self, pr: dict) -> dict:
        if self._later(pr.get("closed_at")):
            pr = dict(pr, state="open", closed_at=None, merged_at=None, merged=False)
        return pr

    def _view(self, path: str, data):
        if isinstance(data, list):
            data = [x for x in data if not isinstance(x, dict) or "created_at" not in x
                    or self._seen(x.get("created_at"))]
            if path.startswith("/pulls"):
                data = [self._pull(x) for x in data]
            return data
        if not isinstance(data, dict):
            return data
        if re.fullmatch(r"/pulls/[0-9]+", path):
            return self._pull(data)
        if re.fullmatch(r"/actions/runs/[0-9]+", path):
            return self._run(data)
        if re.fullmatch(r"/issues/[0-9]+", path) and self._later(data.get("closed_at")):
            return dict(data, state="open", closed_at=None)
        if "check_runs" in data:
            rows = []
            for check in data["check_runs"]:
                if not self._seen(check.get("started_at")):
                    continue
                if self._later(check.get("completed_at")):
                    check = dict(check, status="in_progress", conclusion=None)
                rows.append(check)
            return dict(data, check_runs=rows, total_count=len(rows))
        return data


def load_side(tree: Path) -> None:
    for sub in ("pilot/orchestrator", "pilot", ""):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)


def rehearsal_wakes(tree: Path) -> list[str]:
    """Workflows of the side that run when the T40 rehearsal workflow ends."""
    found = []
    for path in sorted((tree / ".github/workflows").glob("*.yml")):
        text = path.read_text("utf-8")
        if path.name == "exam-rehearsal.yml" or "workflow_run:" not in text:
            continue
        head = "\n".join(text.split("workflow_run:", 1)[1].splitlines()[:6])
        if REHEARSAL_NAME in head:
            found.append(path.name)
    return found


def _sim(replay: Replay, start: datetime):
    clock = {"now": start}

    def now():
        return clock["now"]

    def sleep(seconds):
        clock["now"] = clock["now"] + timedelta(seconds=seconds)
        replay.as_of = clock["now"]
    return now, sleep


def registration(real, facts: dict, prefix: str, minutes: int) -> None:
    import rehearsal_retire_trigger as trigger
    failed = _when(real.api("GET", f"/actions/runs/{REGISTRATION_RUN}").get("updated_at"))
    replay = Replay(real, failed + timedelta(minutes=minutes + 5))
    replay.as_of = failed
    run = replay.api("GET", f"/actions/runs/{REGISTRATION_RUN}")
    now, sleep = _sim(replay, failed)
    result = trigger.handle(replay, run, now=now, sleep=sleep, minutes=minutes)
    dispatches = [w for w in replay.writes if w["path"].endswith("/chain-lots.yml/dispatches")]
    inputs = (dispatches[0]["body"] or {}).get("inputs", {}) if dispatches else {}
    comments = [w["body"].get("body", "") for w in replay.writes
                if w["path"].endswith("/comments") and isinstance(w["body"], dict)]
    facts.update({
        f"{prefix}_status": result.get("status"),
        f"{prefix}_task": result.get("task"),
        f"{prefix}_request": result.get("request"),
        f"{prefix}_sweep": result.get("sweep"),
        f"{prefix}_resolution": result.get("resolution"),
        f"{prefix}_notice": result.get("notice"),
        f"{prefix}_minutes": result.get("minutes"),
        f"{prefix}_dispatches": len(dispatches),
        f"{prefix}_dispatch_shape": ("ref=main,sweep=true,base_sha=main" if dispatches
                                     and dispatches[0]["body"].get("ref") == "main"
                                     and inputs.get("sweep") == "true"
                                     and re.fullmatch(r"[0-9a-f]{40}", str(inputs.get("base_sha")))
                                     else None),
        f"{prefix}_notice_has_code": any(NOTICE_CODE in c for c in comments),
        f"{prefix}_ended_at": _stamp(now()),
        f"{prefix}_writes": sorted({f"{w['method']} {w['path']}" for w in replay.writes}),
        f"{prefix}_reads": replay.reads,
    })


def stages(real, facts: dict) -> None:
    import request_stage_watchdog as watchdog
    config = watchdog.stage_config()
    for number, train in STAGES:
        key = f"stage_{number}"
        pr = real.api("GET", f"/pulls/{number}")
        marker = f"<!-- LF_ROUTE_FAILURE_RUN:{train}:failure -->"
        alerts = [c for c in Replay(real, datetime.now(timezone.utc)).pages(f"/issues/{REQUEST[4:]}/comments")
                  if marker in str(c.get("body") or "") and (c.get("user") or {}).get("login") == BOT]
        if not alerts:
            facts[f"{key}_status"] = "REAL_ALERT_NOT_FOUND"
            continue
        moment = _when(alerts[0]["created_at"]) - timedelta(seconds=1)
        replay = Replay(real, moment)
        try:
            status, wait = watchdog.evaluate(replay, number, pr["merge_commit_sha"], train, moment, config)
        except Exception as exc:  # the side's own blocked code, kept as a fact
            status, wait = f"EXCEPTION:{type(exc).__name__}:{exc}"[:160], None
        merged = _when(pr.get("merged_at"))
        sweeps = sorted({r.get("display_title", "")[:60] for r in replay.api(
            "GET", "/actions/workflows/chain-lots.yml/runs?per_page=100")["workflow_runs"]
            if _when(r.get("created_at")) >= merged
            and r.get("conclusion") in ("success", "failure")})
        facts.update({
            f"{key}_status": status,
            f"{key}_wait": wait,
            f"{key}_alert_at": alerts[0]["created_at"],
            f"{key}_notified": any("PEDIDO_ESTANCADO" in str((w["body"] or {}).get("body", ""))
                                   for w in replay.writes),
            f"{key}_sweeps": sweeps,
        })


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    facts: dict = {"writes_sent": 0, "trigger": "ABSENT"}
    status = "REHEARSAL_RETIRE_TRIGGER_DONE"
    try:
        token = os.environ.get("GH_TOKEN", "")
        if not token:
            raise RuntimeError("REHEARSAL_RETIRE_TRIGGER_TOKEN_MISSING")
        os.chdir(tree)
        load_side(tree)
        from request_failure_notify import Github
        from pilot.orchestrator import request_lifecycle
        # req-1338 was open (no suspension, no terminal state) on 14/12/2026.
        request_lifecycle.request_state = lambda request, api, **_: request_lifecycle.OPEN
        facts["request_state"] = "OPEN_AS_OF_2026-12-14"
        real = Github(token, token)
        facts["rehearsal_failure_wakes"] = rehearsal_wakes(tree)
        if (tree / "pilot/orchestrator/rehearsal_retire_trigger.py").is_file():
            facts["trigger"] = "PRESENT"
            registration(real, facts, "registration", SHORT_MINUTES)
            registration(real, facts, "registration_long", LONG_MINUTES)
        stages(real, facts)
    except Exception as exc:
        status = "REHEARSAL_RETIRE_TRIGGER_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-2000:]
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1, default=str) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
