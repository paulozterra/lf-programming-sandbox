"""TEMPORARY (CHG-0810 rehearsal): removed before the merge is requested.

Read-only rehearsal on GitHub's real runner, repository and API of the H2
watchdog changes. For the real failed ci.yml runs dispatched on bot branches
(workflow token: no workflow_run event), it compares main's watchdog with
this branch's: issue mapping and check_run outcome, with every write
(comment, label) captured and never sent. It also reports whether main's
watchdog was ever woken for each run, and the H1 state of every open bot PR
(main_update_blocked), read-only. The job token is read-only anyway.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pilot import request_failure_notify as new
from pilot.auto_integrate import accepted_branch_kind
from pilot.orchestrator.bot_ci_retry import is_bot

ROOT = Path(__file__).resolve().parents[2]
WRITES: list[dict] = []
LIMIT = 40


def old_module():
    source = subprocess.run(["git", "show", "origin/main:pilot/request_failure_notify.py"],
                            cwd=ROOT, check=True, capture_output=True, text=True).stdout
    path = Path(tempfile.mkdtemp()) / "old_request_failure_notify.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("old_request_failure_notify", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def captured(base):
    class Captured(base.Github):
        def api(self, method, path, body=None):
            if method != "GET":
                WRITES.append({"module": base.__name__, "method": method, "path": path,
                               "body": (body or {}).get("body", body)})
                return {}
            return super().api(method, path, body)
    return Captured(os.environ["GH_TOKEN"])


def gh(*args):
    return json.loads(subprocess.run(["gh", *args], check=True, capture_output=True,
                                     text=True).stdout)


def main() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    old = old_module()
    since = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    rows = []
    for status in ("failure", "timed_out"):
        rows += gh("api", f"repos/{repo}/actions/workflows/ci.yml/runs?event=workflow_dispatch"
                          f"&status={status}&created=%3E{since}&per_page=100")["workflow_runs"]
    rows = [r for r in rows if accepted_branch_kind(r.get("head_branch") or "")]
    rows.sort(key=lambda r: r["id"], reverse=True)
    woken = {}
    for page in (1, 2, 3):
        for w in gh("api", f"repos/{repo}/actions/workflows/request-failure-watchdog.yml/runs"
                           f"?per_page=100&page={page}")["workflow_runs"]:
            title = w.get("display_title") or ""
            if "source=" in title:
                woken.setdefault(title.split("source=")[-1], []).append(w["event"])
    old_api, new_api = captured(old), captured(new)
    cases = []
    for run in rows[:LIMIT]:
        case = {"run": run["id"], "branch": run["head_branch"],
                "family": accepted_branch_kind(run["head_branch"]),
                "watchdog_woken_by": woken.get(str(run["id"]), [])}
        for name, module, api in (("old", old, old_api), ("new", new, new_api)):
            before = len(WRITES)
            try:
                case[name + "_issue"] = module.generated_ci_issue(api, run)
                case[name + "_check_run"] = module.check_run(api, run)
            except Exception as error:  # noqa: BLE001 - reported, not hidden
                case[name + "_error"] = f"{type(error).__name__}: {error}"[:200]
            case[name + "_writes"] = WRITES[before:]
        cases.append(case)
    prs = gh("api", f"repos/{repo}/pulls?state=open&per_page=100")
    states = []
    for pr in prs:
        branch = pr["head"]["ref"]
        if not accepted_branch_kind(branch) or not is_bot(pr["user"]["login"]):
            continue
        comments = new_api.pages(f"/issues/{pr['number']}/comments")
        states.append({"pr": pr["number"], "branch": branch,
                       "main_update_blocked": new.main_update_blocked(
                           new_api, pr["number"], pr["head"]["sha"], branch, comments)})
    report = {"dispatched_red_bot_ci_runs": len(rows), "replayed": len(cases),
              "cases": cases, "open_bot_pr_states": states}
    failures = []
    for case in cases:
        if case.get("new_error"):
            failures.append(f"NEW_ERROR:{case['run']}")
        if case.get("old_issue") and case.get("new_issue") != case.get("old_issue"):
            failures.append(f"MAPPING_CHANGED:{case['run']}")
        labels = [w for w in case["new_writes"] if w["path"].endswith("/labels")]
        if labels and case.get("new_check_run") != "T20_RETRY_EXHAUSTION_STUCK_NOTIFIED":
            failures.append(f"LABEL_OUTSIDE_STUCK:{case['run']}")
    report["failures"] = failures
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## CHG-0810 bot CI signal rehearsal (read-only)\n\n```json\n"
                         + text + "\n```\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
