"""TEMPORARY (CHG-0809 rehearsal): removed before the merge is requested.

Write rehearsal of the H1 update path on GitHub's real runner, with the real
Train updater (default_updater -> update_branch_locally) and the real main.
It acts ONLY on scratch branches `chg0809-rehearsal/<family>`, outside lf/
(no workflow, sweep or Policy C reacts to them), each a copy of the pre-update
HEAD of a real bot PR that the Train itself updated from main and then merged
(#1018 registration, #855 integration). No PR, issue or lf/ branch is touched.

Verified per branch: the updater returns the pushed HEAD; its parents are
the old bot HEAD and the current main; every file the bot changed keeps the
bot's content (CAMBIOS.md is the only re-rendered file); the CHG catalogue
validates and renders identically in the merged tree.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from pilot.orchestrator.bot_main_update import default_updater

REPO = os.environ["GITHUB_REPOSITORY"]
CASES = [
    # family, scratch branch, real PR, bot HEAD before the Train update, main it was cut from
    ("registration", "chg0809-rehearsal/registration", 1018,
     "51bb63fc926794b7dd1e4bf8a3aa2d82ea5a5403", "f6f97681480dc43ad97d4ea43977aa3519fca263"),
    ("integration", "chg0809-rehearsal/integration", 855,
     "c0ce8836c1d384aec200ebef956593f000c1579c", "754719b3886c39447884d8365b3436c21ab91db2"),
]


def git(root, *args, check=True):
    return subprocess.run(["git", *args], cwd=root, check=check, capture_output=True,
                          text=True).stdout.strip()


def main() -> int:
    report, failures = [], []
    work = Path(tempfile.mkdtemp())
    git(work, "init", "-q")
    git(work, "remote", "add", "origin", f"https://github.com/{REPO}.git")
    for family, branch, pr, old_head, old_main in CASES:
        row = {"family": family, "scratch_branch": branch, "real_pr": pr, "old_head": old_head}
        try:
            git(work, "fetch", "-q", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main",
                f"+refs/heads/{branch}:refs/remotes/origin/scratch")
            main_sha = git(work, "rev-parse", "refs/remotes/origin/main")
            if git(work, "rev-parse", "refs/remotes/origin/scratch") != old_head:
                row["result"] = "SKIPPED_SCRATCH_NOT_AT_OLD_HEAD"
                failures.append(f"SCRATCH:{family}")
                report.append(row)
                continue
            new_head = default_updater(branch, old_head, main_sha, REPO)
            git(work, "fetch", "-q", "--no-tags", "origin", f"+refs/heads/{branch}:refs/remotes/origin/scratch")
            pushed = git(work, "rev-parse", "refs/remotes/origin/scratch")
            parents = git(work, "rev-list", "--parents", "-n", "1", pushed).split()[1:]
            bot_files = git(work, "diff", "--name-only", old_main, old_head).splitlines()
            changed = [f for f in bot_files if f != "standards/CAMBIOS.md"
                       and git(work, "rev-parse", f"{old_head}:{f}", check=False)
                       != git(work, "rev-parse", f"{pushed}:{f}", check=False)]
            tree = work / ("tree-" + family)
            git(work, "worktree", "add", "-q", "--detach", str(tree), pushed)
            env = dict(os.environ, PYTHONUTF8="1")
            validate = subprocess.run([sys.executable, "standards/tools/changes.py", "validate"],
                                      cwd=tree, capture_output=True, text=True, env=env)
            render = subprocess.run([sys.executable, "standards/tools/changes.py", "render", "--check"],
                                    cwd=tree, capture_output=True, text=True, env=env)
            row.update({"main": main_sha, "updater_returned": new_head, "pushed_head": pushed,
                        "parents": parents, "bot_files": len(bot_files),
                        "bot_files_changed_by_update": changed,
                        "changes_validate": validate.returncode == 0,
                        "changes_render_check": render.returncode == 0})
            ok = (new_head == pushed and parents == [old_head, main_sha] and not changed
                  and validate.returncode == 0 and render.returncode == 0)
            row["result"] = "OK" if ok else "MISMATCH"
            if not ok:
                failures.append(f"MISMATCH:{family}")
        except Exception as error:  # noqa: BLE001 - reported
            row["result"] = f"ERROR {type(error).__name__}: {error}"[:300]
            failures.append(f"ERROR:{family}")
        report.append(row)
    text = json.dumps({"cases": report, "failures": failures}, indent=2, ensure_ascii=False)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## CHG-0809 write rehearsal (scratch branches only)\n\n```json\n"
                         + text + "\n```\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
