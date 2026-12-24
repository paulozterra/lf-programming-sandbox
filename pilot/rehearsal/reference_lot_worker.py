#!/usr/bin/env python3
"""CHG-1202/CHG-1203 rehearsal: a lot by exact reference (CHG-1049) through
the original Worker, up to and including its last visible command.

    reference_lot_worker.py <code> <data> <out.json> [--commands] [--patch-bytes N]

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
   CHG-1203: the proposal is a comment block on that page of ``--patch-bytes``
   bytes (default 90 000: over the old 60 000, under the visual lots' 120 000),
   and the Worker runs with the T40's own database bridge (worker_db_env:
   reset_disposable_database, worker_database_environment). The Worker stops at
   the first failed command; when that is the visual suite (a synthetic page
   cannot pass it), the commands after it run in a second Worker run on the
   same registration (with the install first), so every command runs once.
3. CHG-1203, the steps after the Worker that run without GitHub: CP3.5's
   patch check and apply (native_verified_integration.allowed_paths and
   validate_patch_against_repo) on the registration commit, and F1C's
   template/registration equality (the template the T26 regeneration seals,
   generate_chain on the data's plan, against the registered spec).

Facts: the registration's files (index name, references), the Worker's
preflight (verify_source_repository), the context the Worker builds (bytes,
whether the index is in it and the referenced files are not), the proposal
status and each visible command's name and status. CHG-1203:
``patch_bytes``, ``patch_limit``, ``route_patch_check``,
``oversize_patch_check`` (a patch over the limit, route check only),
``expected_green_failed`` (every visible command except the visual suite must
pass; a command that never ran is listed as ``<name>:NOT_RUN``),
``visual_suite`` (status, reason, seconds, timeout), ``visual_suite_complete``
(it ran to its end within its timeout and output limit), ``cp35_apply`` and
``f1c_template_limit``. Never the exam.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import replace
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REQUEST = "req-1571"
TASK = "req1571frontend4"
VISUAL = "frontend-visual-suite"      # pilot.ux.visual_lot.COMMAND
INSTALL = "frontend-install"
DEFAULT_PATCH_BYTES = 90_000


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


def synthetic_page(text: str, target_bytes: int, path: str) -> str:
    """The page with a comment block after its first line, sized so that its
    git diff is about ``target_bytes``: lines under 80 characters, no code."""
    head, rest = text.split("\n", 1)
    lines, size, n = [], 0, 0
    overhead = len(path) * 4 + 200
    while size + overhead < target_bytes:
        n += 1
        line = f"// Ensayo CHG-1203: propuesta sintética, línea {n:05d}, sin efecto en la página."
        lines.append(line)
        size += len(line.encode("utf-8")) + 2
    return head + "\n" + "\n".join(lines) + "\n" + rest


def diff_patch(root: Path) -> str:
    """CHG-1210: the proposal's patch exactly as ``git diff`` writes it. Never
    stripped: a hunk whose last context line is an empty line ends with a line
    holding a single space, and removing it leaves a corrupt patch (what the
    Worker rejected once the page started with a blank line after its import)."""
    return subprocess.run(["git", "-C", str(root), "diff", "--no-ext-diff", "--no-renames"],
                          check=True, capture_output=True, text=True).stdout


def command_rows(receipt: dict) -> list[dict]:
    attempts = receipt.get("attempts") or []
    return list(attempts[0].get("acceptance") or []) if attempts else []


def main(argv: list[str]) -> int:
    code, data, out = Path(argv[1]).resolve(), Path(argv[2]).resolve(), Path(argv[3])
    commands = "--commands" in argv[4:]
    target_bytes = (int(argv[argv.index("--patch-bytes") + 1]) if "--patch-bytes" in argv
                    else DEFAULT_PATCH_BYTES)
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
                                                     project=route_identity.PROJECT_REF)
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
        page.write_text(synthetic_page(page.read_text("utf-8"), target_bytes, target), "utf-8")
        patch = diff_patch(scratch)
        proposal = {"schema_version": 1, "summary": "Ensayo CHG-1203: propuesta sintética.",
                    "patch": patch, "changed_paths": [target]}
        facts["patch_bytes"] = len(patch.encode("utf-8"))
        facts["patch_limit"] = spec.max_patch_bytes
        # CHG-1203: the route's own check, before the Worker (absent on a side
        # without it).
        try:
            from native_run import proposal_patch_size
            from programming_agent_runner.worker_patch import PatchValidationError
        except ImportError:
            facts["route_patch_check"] = facts["oversize_patch_check"] = "ABSENTE"
        else:
            for key, value in (("route_patch_check", proposal),
                               ("oversize_patch_check",
                                dict(proposal, patch=patch + "+" * (spec.max_patch_bytes + 1)))):
                try:
                    proposal_patch_size(value, spec)
                    facts[key] = "PASS"
                except PatchValidationError as exc:
                    facts[key] = str(exc).split(" ", 1)[0]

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

        # The T40's database bridge (native_exam_control.run_reference): a
        # fresh disposable database and the job's DB_* in every command.
        from pilot.worker_v08.worker_db_env import (native_task_name, reset_disposable_database,
                                                   worker_database_environment)
        worker_task = native_task_name(spec.task_id)

        def worker(run_spec):
            reset_disposable_database()
            with tempfile.TemporaryDirectory(prefix="ref-lot-run-") as parent, \
                    worker_database_environment(worker_task):
                return run_worker(source, run_spec, Client(), work_parent=Path(parent)).receipt

        started = time.monotonic()
        receipt = worker(spec)
        facts["worker_seconds"] = round(time.monotonic() - started)
        facts["worker_status"] = receipt.get("status")
        facts["worker_reason"] = str(receipt.get("reason") or "")[:300]
        attempts = receipt.get("attempts") or []
        rows = command_rows(receipt)
        if attempts:
            facts["proposal_reason"] = str(attempts[0].get("proposal_reason") or "")[:200]
        names = [c.name for c in spec.acceptance_commands]
        ran = [str(r.get("name")) for r in rows]
        if commands and rows and rows[-1].get("name") == VISUAL and rows[-1].get("status") != "PASS":
            # The Worker stopped at the visual suite: the commands after it run
            # once on the same registration (install first, nothing else).
            after = [c for c in spec.acceptance_commands
                     if c.name == INSTALL or names.index(c.name) > names.index(VISUAL)]
            if len(after) > 1:
                second = worker(replace(spec, acceptance_commands=tuple(after)))
                rows += [r for r in command_rows(second) if r.get("name") != INSTALL]
                facts["second_run_status"] = second.get("status")
        facts["commands"] = [f"{a.get('name')}:{a.get('status')}" + (
            f":{a.get('reason')}" if a.get("status") != "PASS" else "") for a in rows]
        facts["failed_tail"] = {a.get("name"): (str(a.get("stderr") or a.get("stderr_excerpt") or "")
                                                + str(a.get("stdout") or a.get("stdout_excerpt") or ""))[-600:]
                                for a in rows if a.get("status") != "PASS"}
        if commands:
            status_of = {str(r.get("name")): r for r in rows}
            facts["expected_green_failed"] = [
                f"{n}:{status_of[n].get('status')}" if n in status_of else f"{n}:NOT_RUN"
                for n in names if n != VISUAL and (n not in status_of
                                                   or status_of[n].get("status") != "PASS")]
            if VISUAL in names:
                row = status_of.get(VISUAL)
                timeout = next(c.timeout_seconds for c in spec.acceptance_commands if c.name == VISUAL)
                facts["visual_suite"] = (None if row is None else {
                    "status": row.get("status"), "reason": row.get("reason"),
                    "seconds": round((row.get("duration_ms") or 0) / 1000), "timeout": timeout})
                facts["visual_suite_complete"] = (row is not None
                                                  and row.get("status") in ("PASS", "FAIL")
                                                  and row.get("reason") not in ("TIMEOUT",
                                                                                "OUTPUT_LIMIT_EXCEEDED"))
            facts["cp35_apply"] = cp35_apply(code, source, raw, patch)
            facts["f1c_template_limit"] = f1c_template_limit(code, data, raw)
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


def cp35_apply(code: Path, source: Path, raw: dict, patch: str) -> str:
    """CP3.5's own patch checks on a clean worktree of the registration commit:
    the registered scope (allowed_paths) and validate_patch_against_repo (size,
    base, git apply, scope). PASS:<files> or the block code."""
    tree = Path(tempfile.mkdtemp(prefix="ref-lot-cp35-")) / "tree"
    _git(source, "worktree", "add", "-q", "--detach", str(tree), "HEAD")
    try:
        from pilot.orchestrator import native_verified_integration as nvi
        base, allowed = nvi.allowed_paths({"task_spec": raw})
        try:
            changed = nvi.validate_patch_against_repo(tree, patch.encode("utf-8"), base, allowed)
        except nvi.IntegrationBlocked as exc:
            return f"BLOCKED:{exc}"
        return f"PASS:{len(changed)}"
    except Exception as exc:  # noqa: BLE001 - reported, the rehearsal goes on
        return f"ERROR:{type(exc).__name__}:{str(exc)[:120]}"
    finally:
        subprocess.run(["git", "-C", str(source), "worktree", "remove", "--force", str(tree)],
                       capture_output=True)


def f1c_template_limit(code: Path, data: Path, raw: dict) -> str:
    """F1C (intervention_report) requires the sealed template's
    max_patch_bytes to equal the registration's. The template the registration
    seals is the side's generator on the data's plan (T26, regenerate_template):
    EQUAL:<n> or DIFFERENT:<template>:<registration>."""
    try:
        import generate_chain
        from pilot.config.project_config import storage_path
        folder = storage_path("requests_root", REQUEST, root=data)
        lots = json.loads((folder / "lots.json").read_text("utf-8"))
        drift = {p for lot in lots["lots"] for p in lot.get("write_paths", []) if "*" not in p}
        result = generate_chain.generate(str(data), REQUEST, lots, persist=False,
                                         allow_source_drift=drift)
        key = (folder / "templates" / f"{TASK}.task.json").relative_to(data).as_posix()
        template = result["templates"][key]["task_spec"]
        sealed, registered = template["max_patch_bytes"], raw["max_patch_bytes"]
        return f"EQUAL:{sealed}" if sealed == registered else f"DIFFERENT:{sealed}:{registered}"
    except Exception as exc:  # noqa: BLE001
        return f"ERROR:{type(exc).__name__}:{str(exc)[:120]}"


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
