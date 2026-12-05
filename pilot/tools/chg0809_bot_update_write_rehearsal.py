"""TEMPORARY (CHG-0809 rehearsal): removed before the merge is requested.

Write rehearsal of the H1 update path on GitHub's real runner, with the real
Train updater (default_updater -> update_branch_locally) and the real main.
It acts ONLY on scratch branches `chg0809-rehearsal/<family>`, outside lf/
(no workflow, sweep or Policy C reacts to them), each a copy of the pre-update
HEAD of a real bot PR that the Train itself updated from main and then merged
(#1018 registration, #855 integration: first run). No PR, issue or lf/ branch is touched.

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
    # family, scratch branch, real PR, its bot HEAD, unused (base is the merge-base)
    # #1092: request PR the bot opened and that was closed unmerged, so its
    # content is NOT in main: the update must keep it byte for byte.
    # #1105: native registration (CONTRATO of req-1095) KEPT by CP3.6 with
    # CONFLICT_ONLY_GENERATED_CHANGES_INDEX: its HEAD conflicts with main only
    # in standards/CAMBIOS.md. The copy proves the Train's updater resolves it.
    ("registration", "chg0809-rehearsal/registration", 1105,
     "9f70034be5812d42fe28ef1b938b6d68544062f6", None),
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
            git(work, "fetch", "-q", "--no-tags", "origin", old_head)
            base = git(work, "merge-base", old_head, main_sha)
            bot_files = git(work, "diff", "--name-only", base, old_head).splitlines()
            on_main = set(git(work, "diff", "--name-only", base, main_sha).splitlines())
            changed = [f for f in bot_files if f != "standards/CAMBIOS.md" and f not in on_main
                       and git(work, "rev-parse", f"{old_head}:{f}", check=False)
                       != git(work, "rev-parse", f"{pushed}:{f}", check=False)]
            # Outside the bot's files, the merged tree must be exactly main's.
            foreign = [f for f in git(work, "diff", "--name-only", main_sha, pushed).splitlines()
                       if f not in bot_files and f != "standards/CAMBIOS.md"]
            row["files_differing_from_main_outside_bot_files"] = foreign
            row["bot_files_also_changed_on_main"] = sorted(on_main.intersection(bot_files))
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
                        "changes_render_check": render.returncode == 0,
                        "conflicted_before": git(work, "merge-tree", "--write-tree", "--name-only",
                                                 main_sha, old_head, check=False).splitlines()[1:2]})
            ok = (new_head == pushed and parents == [old_head, main_sha] and not changed and not foreign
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
