"""CHG-0936 rehearsal (std-baseline): the C9 baseline D11 step
(``changes.py baseline-check``) on a given commit (the target), measured with
the side's standards tools.

Run by route_rehearsal.py on each side: ``std_baseline.py <tree> <target> <out>``.
A throwaway worktree of the target gets the side's ``standards/tools`` (with
its pinned JSX parser, when the side has one and the job installed it) in
place of its own; nothing else of the target changes. The base of the check
is the target's merge-base with main, as in the target PR's CI. The target's
code is only read and measured: it is never edited, pushed or run.

Facts:
  target, target_base   the measured commit and its base on main
  verdict, findings     baseline-check's verdict and reason codes
  gen01_head            STD-GEN-01 findings the side's scanner measures at the target
  parser                PINNED_<version> | ABSENT (the side has no standards/tools/jsx)
  tree_clean            the side's tree is unchanged
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TIMEOUT = 600
MEASURE = r"""
import json, sys
sys.path.insert(0, "standards/tools")
import changes, glossary
try:
    found = changes.measured_shadow_findings("HEAD")["STD-GEN-01"]
    print(json.dumps({"gen01_head": len(found)}))
except Exception as exc:
    print(json.dumps({"gen01_head": type(exc).__name__ + ":" + str(exc)[:200]}))
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def last_json(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def run(tree: Path, target: str) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    target = git(tree, "rev-parse", "--verify", target + "^{commit}")
    base = git(tree, "merge-base", target, "refs/remotes/origin/main")
    lock = tree / "standards/tools/jsx/package-lock.json"
    installed = tree / "standards/tools/jsx/node_modules/typescript/package.json"
    if not lock.is_file():
        parser = "ABSENT"
    elif installed.is_file():
        parser = "PINNED_" + json.loads(installed.read_text("utf-8"))["version"]
    else:
        parser = "NOT_INSTALLED"
    facts = {"target": target, "target_base": base, "parser": parser}
    with tempfile.TemporaryDirectory(prefix="lf-std-baseline-") as tmp:
        work = Path(tmp) / "target"
        git(tree, "worktree", "add", "--detach", str(work), target)
        try:
            tools = work / "standards/tools"
            shutil.rmtree(tools)
            shutil.copytree(tree / "standards/tools", tools, symlinks=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
            # No token: only PATH (git, node) and an empty HOME.
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHONUTF8": "1", "HOME": tmp}
            check = subprocess.run([sys.executable, "standards/tools/changes.py", "baseline-check",
                                    "--base", base], cwd=work, env=env, capture_output=True, text=True,
                                   timeout=TIMEOUT, stdin=subprocess.DEVNULL)
            result = last_json(check.stdout)
            facts.update(verdict=result.get("verdict"), rc=check.returncode,
                         findings=sorted({f.get("reason_code") for f in result.get("findings", [])}))
            if not result:
                facts["error"] = (check.stderr or check.stdout)[-400:]
            measured = subprocess.run([sys.executable, "-c", MEASURE], cwd=work, env=env,
                                      capture_output=True, text=True, timeout=TIMEOUT,
                                      stdin=subprocess.DEVNULL)
            facts.update(last_json(measured.stdout) or {"gen01_head": (measured.stderr or "")[-200:]})
        finally:
            subprocess.run(["git", "-C", str(tree), "worktree", "remove", "--force", str(work)],
                           capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_STD_BASELINE_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, target, out = Path(argv[0]), argv[1], Path(argv[2])
    try:
        facts = run(tree, target)
    except Exception as exc:  # recorded, never hidden
        facts = {"status": "REHEARSAL_STD_BASELINE_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
