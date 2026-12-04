#!/usr/bin/env python3
"""TEMPORARY (CHG-0798 rehearsal; removed with its workflow before the merge).
Log and step summary only. The job token is read-only: no push, PR, label,
comment or dispatch is possible. No repository secret is used.

On the current origin/main, which must have green CI (as a CP3.6 sweep):
  1. The production REGISTRY phase (chain_lots.sync_implemented_registry,
     inside a sweep budget session) with this PR's code: expected
     REGISTRY_CURRENT and API_CALLS:REGISTRY:11.
  2. The same phase with main's current code, as the contrast: expected the
     REGISTRY_PR_UNAVAILABLE failure after 10 listing pages.
  3. Policy C's reader (auto_integrate.GitHub.pages with the shared bound):
     the reconstruction equals pilot/registry/implemented.json on main.
  4. The CI reader (implemented_registry.py --main-sha, without --write).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
TEMP = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "chg0798"

PROBE = r'''
import json, sys
root, sha = sys.argv[1], sys.argv[2]
sys.path[:0] = [root, root + "/pilot/orchestrator"]
import pilot.orchestrator.sweep_api_budget as budget
from pilot.orchestrator import chain_lots as cl
out = {"main_ci": cl.main_ci_decision(sha)}
with budget.session() as session:
    with budget.phase("REGISTRY"):
        try:
            out["status"] = cl.sync_implemented_registry(sha)
        except Exception as exc:
            out["error"] = cl.safe_failure_code(exc)
    out["registry_calls"] = session.calls.get("REGISTRY", 0)
print("PROBE " + json.dumps(out, sort_keys=True), flush=True)
'''


def git(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def probe(root: Path, sha: str) -> dict:
    result = subprocess.run([sys.executable, "-c", PROBE, str(root), sha], cwd=root,
                            capture_output=True, text=True, timeout=900)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr[-4000:])
    lines = [l for l in result.stdout.splitlines() if l.startswith("PROBE ")]
    return json.loads(lines[-1][6:]) if lines else {"error": "PROBE_NO_OUTPUT",
                                                    "returncode": result.returncode}


def policy_c_reader(sha: str) -> dict:
    sys.path[:0] = [str(ROOT), str(ROOT / "pilot")]
    import auto_integrate as ai
    from pilot.orchestrator.implemented_registry import (
        CLOSED_PULLS, CLOSED_PULLS_MAX_PAGES, batched_pr_reader, reconstruct)
    api = ai.GitHub(os.environ["GH_TOKEN"])
    calls = []
    real = api.request

    def counted(method, path, data=None, *, raw=False):
        assert method == "GET", method
        calls.append(path.split("?")[0])
        return real(method, path, data, raw=raw)
    api.request = counted
    ledger = reconstruct(ROOT, sha, batched_pr_reader(
        lambda: api.pages("/" + CLOSED_PULLS, None, max_pages=CLOSED_PULLS_MAX_PAGES),
        lambda n: api.request("GET", f"/pulls/{n}")))
    on_main = json.loads(git("show", f"{sha}:pilot/registry/implemented.json"))
    return {"list_pages": calls.count("/pulls"), "single_reads": len(calls) - calls.count("/pulls"),
            "entries": len(ledger["entries"]),
            "equals_main_registry": ledger["entries"] == on_main.get("entries")}


def main() -> int:
    sha = git("rev-parse", "origin/main")
    TEMP.mkdir(parents=True, exist_ok=True)
    main_tree = TEMP / "main"
    git("worktree", "add", "--detach", str(main_tree), sha)
    report = {"main_sha": sha, "pr_head": git("rev-parse", "HEAD")}
    report["pr_code"] = probe(ROOT, sha)
    report["main_code"] = probe(main_tree, sha)
    try:
        report["policy_c_reader"] = policy_c_reader(sha)
    except Exception as exc:  # report only
        report["policy_c_reader"] = {"error": type(exc).__name__ + ":" + str(exc)[:200]}
    ci = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint",
                         "pilot/orchestrator/implemented_registry.py", "--main-sha", sha],
                        cwd=ROOT, capture_output=True, text=True, timeout=900)
    report["ci_reader"] = {"returncode": ci.returncode, "stdout": ci.stdout.strip()[-300:],
                           "stderr": ci.stderr.strip()[-300:]}
    pr, base = report["pr_code"], report["main_code"]
    checks = {
        "main_ci_green": pr.get("main_ci") == "GREEN",
        "pr_registry_ok": isinstance(pr.get("status"), dict)
        and pr["status"].get("status") in ("REGISTRY_CURRENT", "REGISTRY_DRAFT",
                                           "REGISTRY_PENDING_REVIEW"),
        "pr_registry_calls_11": pr.get("registry_calls") == 11,
        "main_code_still_fails": "error" in base,
        "policy_c_equals_main_registry": report["policy_c_reader"].get("equals_main_registry") is True,
        "ci_reader_ok": ci.returncode == 0,
    }
    report["checks"] = checks
    print("CHG0798_REHEARSAL " + json.dumps(report, sort_keys=True), flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## CHG-0798 registry pagination rehearsal (temporary)\n\n```json\n"
                         + json.dumps(report, sort_keys=True, indent=2) + "\n```\n")
    git("worktree", "remove", "--force", str(main_tree))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
