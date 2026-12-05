"""TEMPORARY (CHG-0808 rehearsal): removed before the merge is requested.

Read-only rehearsal on GitHub's real runner, repository and API of the H3
deduplication ("already admitted") for every T7 entry and of the watchdog's
safety net. Nothing is written: git only fetches; GitHub is read with the job's
read-only token; the watchdog's writes are captured, never sent.

Cases (the four observed duplicate T7 failures, globally the same mechanism):
for each one a worktree at the exact base the failed second T7 run checked out;
the filter must drop the request (already admitted) and a rejected push must
count as a duplicate. Control: a request folder nobody admitted is kept and a
rejected push for it stays a real failure.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from pilot.orchestrator import t7_pending_reconcile as r1

ROOT = Path(__file__).resolve().parents[2]
CASES = [  # (request, failed second T7 run, base it checked out)
    ("req-619", 45517816034, "7747a02032809877a4de5f9bb674cbae4c194852"),
    ("req-825", 45901069697, "110ccbd4b8b6ffe05a8de334d319569f708c9785"),
    ("req-1005", 46709452162, "0cc9d0facbf45ef1f9814db784735700e1bde6b3"),
    ("req-1095", 47453260936, "4438cfc31b576236b9dca5e4ca08dbbe719e90af"),
]
CONTROL = "req-999999"


def git(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def listing(folder: Path, request: str) -> Path:
    path = folder / f"{request}.txt"
    path.write_text(f"pilot/runs/{request}/request.md\n", encoding="utf-8")
    return path


def notifier():
    spec = importlib.util.spec_from_file_location(
        "request_failure_notify", ROOT / "pilot/request_failure_notify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    report, failures = [], []
    with tempfile.TemporaryDirectory(prefix="chg0808-") as tmp:
        tmp = Path(tmp)
        for request, run_id, base in CASES + [(CONTROL, None, CASES[-1][2])]:
            tree = tmp / request
            git("worktree", "add", "--detach", "-q", str(tree), base)
            at_base = (tree / f"pilot/runs/{request}/analysis.json").exists()
            kept = listing(tmp, request)
            notices = r1.filter_admitted(kept, root=tree)
            after = kept.read_text()
            # After this run generated its own files: only the remote counts.
            (tree / f"pilot/runs/{request}").mkdir(parents=True, exist_ok=True)
            (tree / f"pilot/runs/{request}/analysis.json").write_text("{}")
            duplicate = r1.duplicate_push(listing(tmp, request), root=tree)
            row = {"request": request, "failed_run": run_id, "base": base[:12],
                   "analysis_in_base_checkout": at_base,
                   "filter_notices": notices, "listing_after_filter": after,
                   "duplicate_push": duplicate}
            report.append(row)
            if request == CONTROL:
                ok = notices == [] and after != "" and duplicate is None
            else:
                ok = (not at_base and len(notices) == 1
                      and notices[0].startswith(f"T7_ALREADY_ADMITTED:{request}:")
                      and after == ""
                      and duplicate is not None
                      and duplicate[0].startswith(f"T7_DUPLICATE_BRANCH:{request}:"))
            row["ok"] = ok
            if not ok:
                failures.append(request)

    # Watchdog safety net, against the real API; writes are captured.
    notify = notifier()

    class Captured(notify.Github):
        writes = []

        def api(self, method, path, body=None):
            if method != "GET":
                self.writes.append((method, path))
                return {}
            return super().api(method, path, body)

    api = Captured(os.environ["GH_TOKEN"])
    for request, run_id, _ in CASES + [(CONTROL, None, None)]:
        number = int(request[4:])
        reason = notify.t7_admitted_on_remote(api, number)
        row = {"watchdog_issue": number, "t7_admitted_on_remote": reason}
        row["ok"] = (reason is None) if request == CONTROL else (reason is not None)
        report.append(row)
        if not row["ok"]:
            failures.append(f"watchdog:{request}")
    # Full decision for the req-1095 case. The original run id is already
    # notified in the issue, so it is replayed under an id never used by GitHub.
    run = api.api("GET", f"/actions/runs/{CASES[-1][1]}")
    jobs = api.api("GET", f"/actions/runs/{CASES[-1][1]}/jobs?per_page=100").get("jobs", [])
    original = notify.emit(api, run, jobs)
    replay = notify.emit(api, dict(run, id=1), jobs)
    writes = list(Captured.writes)
    decision = {"emit_original_run": original, "emit_replay": replay,
                "captured_writes_not_sent": writes}
    decision["ok"] = (original in ("RUTA_ALREADY_NOTIFIED", "RUTA_T7_DUPLICADO_INOFENSIVO")
                      and replay in ("RUTA_T7_DUPLICADO_INOFENSIVO", "RUTA_ISSUE_NOT_OPEN")
                      and not any(path.endswith("/labels") for _, path in writes))
    report.append(decision)
    if not decision["ok"]:
        failures.append("watchdog:emit")

    text = json.dumps({"cases": report, "failures": failures}, indent=2, ensure_ascii=False)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## CHG-0808 T7 dedup rehearsal (read-only)\n\n```json\n" + text + "\n```\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
