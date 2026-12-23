#!/usr/bin/env python3
"""CHG-1202 rehearsal: a lot by exact reference (CHG-1049) through the
original Worker, up to and including its visible commands.

    reference_lot_worker.py <code> <data> <out.json> [--commands]

<code> is a worktree of the side whose route code registers the lot (main
before CHG-1202, or this branch); <data> is a worktree of main (the request's
plan and templates). The lot is req-1571's SOL-003 (req1571frontend4, the
Home's FRONTEND lot, by reference since CHG-1049).

What it does, as the route does it, with no exam and no GitHub:
1. the side's own registration of the lot on main (the code publish_exam and
   the T40 run, exam_reference_gate.simulated_registration), committed in a
   disposable worktree as CP3.4 commits it, and the task pinned to that commit;
2. the vendor's original ``run_worker`` (visible phase only, never the hidden
   exam) with a synthetic proposal: a one-line change of a page the lot may
   write. With ``--commands`` the Worker runs every visible command;
   without it the proposal is refused right after the Worker has built the
   context (it reaches the commands only with ``--commands``).

Facts: the registration's files (index name, references), the Worker's
preflight (verify_source_repository), the context the Worker builds (bytes,
whether the index is in it and the referenced files are not), the proposal
status and each visible command's name and status. Never the exam.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import replace
from pathlib import Path

REQUEST = "req-1571"
TASK = "req1571frontend4"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=lf-rehearsal",
                           "-c", "user.email=lf-rehearsal@invalid.local", "-c", "commit.gpgsign=false",
                           *args], check=True, capture_output=True, text=True).stdout.strip()


def main_base(data: Path) -> str:
    """The merge-base of ``data``'s HEAD with main (origin/main first)."""
    for ref in ("refs/remotes/origin/main", "refs/heads/main"):
        probe = subprocess.run(["git", "-C", str(data), "rev-parse", "--verify", "--quiet", ref],
                               capture_output=True, text=True, check=False)
        if probe.returncode == 0:
            return _git(data, "merge-base", "HEAD", probe.stdout.strip())
    return _git(data, "rev-parse", "HEAD")


def main(argv: list[str]) -> int:
    code, data, out = Path(argv[1]).resolve(), Path(argv[2]).resolve(), Path(argv[3])
    commands = "--commands" in argv[4:]
    for extra in (code / "vendor/programming-agent/src", code / "pilot/worker_v08",
                  code / "pilot/orchestrator", code):
        sys.path.insert(0, str(extra))
    # The registration's base must be on main (lot_preflight.base_tree), as in
    # the T40: the merge-base of the data checkout with main (main itself on
    # the base side; the PR's base on the ref side).
    data_base = main_base(data)
    facts: dict = {"code_head": _git(code, "rev-parse", "HEAD"), "data_head": data_base}
    status = "REHEARSAL_REFERENCE_LOT_DONE"
    work = Path(tempfile.mkdtemp(prefix="ref-lot-"))
    source, scratch = work / "source", work / "scratch"
    try:
        from pilot.orchestrator import exam_reference_gate as gate
        from programming_agent_runner.hashutil import source_snapshot_sha256
        from programming_agent_runner.model_client import ModelResponse
        from programming_agent_runner.worker import run_worker
        from programming_agent_runner.worker_spec import parse_worker_task
        from programming_agent_runner.worker_workspace import WorkspaceError, verify_source_repository

        _git(data, "worktree", "add", "-q", "--detach", str(source), data_base)
        base = _git(source, "rev-parse", "HEAD")
        raw, artifacts = gate.simulated_registration(code, data, REQUEST, TASK, source, base,
                                                     project="lf_java")
        gate.write_artifacts(source, artifacts)
        _git(source, "add", "--", *sorted(artifacts))
        _git(source, "commit", "-q", "--no-verify", "-m", f"rehearsal registration {TASK}")
        head = _git(source, "rev-parse", "HEAD")
        folder = f".lf/worker-context/{TASK}/"
        facts["registration_files"] = sorted(p[len(folder):] for p in artifacts if p.startswith(folder))
        raw = dict(raw, base_head_sha=head, source_snapshot_sha256=source_snapshot_sha256(source))
        spec = replace(parse_worker_task(raw), max_attempts=1)
        try:
            verify_source_repository(source, spec)
            facts["worker_preflight"] = "PASS"
        except WorkspaceError as exc:
            facts["worker_preflight"] = str(exc)[:200]

        # The synthetic proposal: one comment line on a page the lot writes.
        _git(source, "worktree", "add", "-q", "--detach", str(scratch), "HEAD")
        # The lot's first literal page (from its own write paths, no
        # component literal in the route's code: T54).
        target = next(p for p in raw.get("write_path_patterns") or []
                      if p.endswith("/page.tsx") and not set(p) & set("*?[")
                      and (scratch / p).is_file()
                      and '"use client";\n' in (scratch / p).read_text("utf-8"))
        facts["proposal_path"] = target
        page = scratch / target
        page.write_text(page.read_text("utf-8").replace(
            '"use client";\n', '"use client";\n// Ensayo CHG-1202 (propuesta sintética).\n', 1), "utf-8")
        patch = _git(scratch, "diff", "--no-ext-diff", "--no-renames") + "\n"
        proposal = {"schema_version": 1, "summary": "Ensayo CHG-1202: propuesta sintética.",
                    "patch": patch, "changed_paths": [target]}

        class Client:
            provider, model = "rehearsal", "synthetic-proposal"

            def generate(self, system_instruction, payload):
                files = payload["workspace"]["files"]
                paths = [f["path"] for f in files]
                facts["context_bytes"] = sum(len(f["path"].encode()) + len((f["content"] or "").encode())
                                             for f in files)
                facts["context_has_index"] = [p[len(folder):] for p in paths
                                              if p.startswith(folder) and "referencias" in p]
                facts["context_has_referenced_files"] = any(p.startswith(folder + "referencias/") for p in paths)
                text = json.dumps(proposal if commands else {"refused": "context only"})
                return ModelResponse("rehearsal", self.model, self.model, text, {})

        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="ref-lot-run-") as parent:
            outcome = run_worker(source, spec, Client(), work_parent=Path(parent))
        receipt = outcome.receipt
        facts["worker_seconds"] = round(time.monotonic() - started)
        facts["worker_status"] = receipt.get("status")
        facts["worker_reason"] = str(receipt.get("reason") or "")[:300]
        attempts = receipt.get("attempts") or []
        if attempts:
            facts["proposal_reason"] = str(attempts[0].get("proposal_reason") or "")[:200]
            facts["commands"] = [f"{a.get('name')}:{a.get('status')}" + (
                f":{a.get('reason')}" if a.get("status") != "PASS" else "")
                for a in attempts[0].get("acceptance") or []]
            facts["failed_tail"] = {a.get("name"): (str(a.get("stderr_excerpt") or "")
                                                    + str(a.get("stdout_excerpt") or ""))[-600:]
                                    for a in attempts[0].get("acceptance") or [] if a.get("status") != "PASS"}
    except Exception as exc:
        status = "REHEARSAL_REFERENCE_LOT_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:400]
        facts["traceback"] = traceback.format_exc()[-2000:]
    finally:
        for tree in (scratch, source):
            subprocess.run(["git", "-C", str(data), "worktree", "remove", "--force", str(tree)],
                           capture_output=True)
        subprocess.run(["git", "-C", str(data), "worktree", "prune"], capture_output=True)
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False, sort_keys=True,
                              indent=1) + "\n", "utf-8")
    print(json.dumps(facts, ensure_ascii=False, sort_keys=True, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
