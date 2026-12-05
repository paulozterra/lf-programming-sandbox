"""TEMPORARY (CHG-0809 rehearsal): removed before the merge is requested.

Read-only rehearsal on GitHub's real runner, repository and API of B0 (T20's
bot identity) and of the new T20_MAIN_UPDATE recovery. Real open PR listing,
real PR details, CI runs, comments and compares; every write (comment,
dispatch, branch push) is captured and never sent. The job token is read-only
anyway.

Also measured from the real history of main: for every Train merge whose PR
branch was updated from main by the Train itself (commit "Merge main into PR
branch (sandbox-train)"), the bot family of that branch. Families that the
Train already updated and then merged show that their content survives an
update from main.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pilot.auto_integrate import accepted_branch_kind
from pilot.orchestrator import bot_ci_retry as retry
from pilot.orchestrator import bot_main_update as upd

ROOT = Path(__file__).resolve().parents[2]
REPO = os.environ.get("GITHUB_REPOSITORY", "paulozterra/lf-programming-sandbox")
WRITES: list[list[str]] = []


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def run(*args: str) -> str:
    """Reads go to GitHub; anything else is captured, never executed."""
    if args[:3] == ("gh", "pr", "list") or (args[:2] == ("gh", "api") and "-X" not in args
                                           and "--method" not in args):
        return gh(*args[1:])
    WRITES.append(list(args[:4]))
    return ""


def api(path: str):
    return json.loads(gh("api", path))


def api_list(path: str):
    sep = "&" if "?" in path else "?"
    rows = []
    for page in range(1, 11):
        part = api(f"repos/{REPO}/{path}{sep}per_page=100&page={page}")
        rows.extend(part)
        if len(part) < 100:
            return rows
    raise ValueError("PAGINATION")


def repo_api(path: str):
    return api(f"repos/{REPO}/{path}")


def captured_updater(branch, head, main, repo):
    WRITES.append(["updater", branch, head[:12], main[:12]])
    return "f" * 40


def train_update_history() -> dict:
    lines = subprocess.run(["git", "log", "origin/main", "--merges", "-n", "3000",
                            "--format=%H %s"], cwd=ROOT, check=True, capture_output=True,
                           text=True).stdout.splitlines()
    families: dict[str, int] = {}
    for line in lines:
        sha, _, subject = line.partition(" ")
        match = re.fullmatch(r"Merge PR #([0-9]+) via sandbox-train", subject)
        if not match:
            continue
        second = subprocess.run(["git", "log", "-1", "--format=%s", sha + "^2"], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip()
        if second != "Merge main into PR branch (sandbox-train)":
            continue
        ref = repo_api(f"pulls/{match.group(1)}").get("head", {}).get("ref", "")
        kind = accepted_branch_kind(ref) or "human"
        families[kind] = families.get(kind, 0) + 1
    return families


def main() -> int:
    main_sha = subprocess.run(["git", "rev-parse", "origin/main"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()
    listed = retry._listed(run, REPO)
    bot_rows = [r for r in listed if accepted_branch_kind(r.get("headRefName", ""))]
    old_filter = [r["number"] for r in bot_rows
                  if (r.get("author") or {}).get("login") == retry.BOT]
    new_filter = [r["number"] for r in bot_rows
                  if retry.is_bot((r.get("author") or {}).get("login"))]
    t20 = retry.retry_failed_bot_prs(main_sha, run, repo_api, REPO, [], lambda _r: True,
                                     api_list)
    update = upd.update_red_bot_prs(main_sha, run, repo_api, REPO, api_list,
                                    updater=captured_updater)
    history = train_update_history()
    report = {
        "main": main_sha,
        "open_bot_family_prs": [(r["number"], r["headRefName"], (r.get("author") or {}).get("login"))
                                for r in bot_rows],
        "t20_listing_before_b0": old_filter,
        "t20_listing_after_b0": new_filter,
        "t20_outcomes": t20,
        "main_update_outcomes": update,
        "captured_writes_not_sent": WRITES,
        "train_updated_then_merged_by_family": history,
    }
    failures = []
    if bot_rows and old_filter:
        failures.append("B0_PREMISE")        # the old filter was expected to see none
    if [r["number"] for r in bot_rows] != new_filter:
        failures.append("B0_NEW_FILTER")
    if any(w[0] == "updater" for w in WRITES) and not any(
            o.get("status") == "MAIN_UPDATE_DISPATCHED" for o in update):
        failures.append("UPDATER_WITHOUT_OUTCOME")
    report["failures"] = failures
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## CHG-0809 bot update rehearsal (read-only)\n\n```json\n" + text + "\n```\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
