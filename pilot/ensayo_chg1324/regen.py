"""Throwaway rehearsal of CHG-1324 (#1758). Regenerates stored templates with the code of a checkout (read-only, no exam, no key).

    regen.py <checkout> <out.json> <task>...

Each lot is regenerated in its own disposable worktree of the checkout's
commit, removed before the next one, all in this one process.
"""
import hashlib, json, os, subprocess, sys, tempfile
from pathlib import Path

tree, out, tasks = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3:]
for sub in ("pilot/worker_v08", "pilot/orchestrator", ""):
    sys.path.insert(0, str(tree / sub))
os.chdir(tree)
from pilot.orchestrator import chain_lots
assert Path(chain_lots.__file__).resolve().is_relative_to(tree)
REQUEST = "req-1571"


def git(*argv):
    return subprocess.run(["git", "-C", str(tree), *argv], check=True, capture_output=True, text=True).stdout


rows = {}
for task in tasks:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "tree"
        git("worktree", "add", "-q", "--detach", str(root), "HEAD")
        try:
            path = f"pilot/runs/{REQUEST}/templates/{task}.task.json"
            stored = json.loads((root / path).read_text("utf-8"))
            try:
                fresh = chain_lots.regenerate_template(root, REQUEST, {"template_path": path, "task_name": task}, {}, stored)
                raw = json.dumps(fresh, sort_keys=True, ensure_ascii=False).encode()
                rows[task] = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                              "equals_stored": fresh == stored}
            except Exception as exc:  # the type and the route's own code only
                rows[task] = {"stopped": type(exc).__name__ + ":" + str(exc)[:160]}
        finally:
            git("worktree", "remove", "--force", str(root))
out.write_text(json.dumps(rows, indent=1, sort_keys=True))
print(json.dumps(rows, sort_keys=True))
