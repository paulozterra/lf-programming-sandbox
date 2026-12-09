#!/usr/bin/env python3
"""CHG-0897: does the examiner's rehearsal agree with the Worker's T40 run?

    exam_parity.py <tree> <out.json> <exams_dir> [--python lf-python]

<tree> is a checkout of the code to rehearse (base or ref). Its own modules
are imported, never this checkout's. <exams_dir> holds one folder per exam
(exam.py + trace.json), all synthetic: the DATA canary exam, never an exam
of a request (CLAUDE.md rule 4: no hidden exam is read or decrypted).

For each exam, on the DATA canary lot (a V3 DATA lot, real Flyway restart):

* examiner: the tree's publish_exam.rehearse, as exam_canary.py runs it
  (visible preflight, reference, mutants, timeout probe);
* worker: the tree's T40 control, native_exam_control.run_reference, with
  the same oracle bytes and the same reference as a patch, on a registered
  spec of that lot: the original vendored Worker runs the visible commands
  and then the hidden oracle, exactly as exam_rehearsal.py does in CI.

It also asks the tree's E2 rule what happens on a repeated failure: on a
synthetic history (one retirement whose cause was HIDDEN_ORACLE_FAILED,
then the same failure again) and on req1226data1's real history.

Needs the job's disposable PostgreSQL (DB_*), and lf-python, java, mvn and
psql on the vendor's fixed PATH (pilot/orchestrator/examiner_env.sh).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

HIDDEN = "REHEARSAL_FAIL:HIDDEN_ORACLE_FAILED"
CANARY = "DATA"


def git(cwd: Path, *args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


def load_tree(tree: Path) -> None:
    for extra in (tree / "pilot/worker_v08", tree / "vendor/programming-agent/src", tree):
        sys.path.insert(0, str(extra))
    os.chdir(tree)


def examiner(tree: Path, exam: Path, python: str) -> tuple[str, bytes | None, float]:
    """The tree's publish_exam.rehearse on the canary lot, with this exam.
    Returns (EXAM_READY_TO_PUBLISH or the block code, oracle bytes, seconds)."""
    from pilot.orchestrator import exam_canary as ec
    from pilot.orchestrator import publish_exam as pe
    canary = ec.CANARIES[CANARY]
    seen: dict = {}
    original = pe.exercise_v2

    def capture(raw, *a, **k):
        seen["raw"] = raw
        return original(raw, *a, **k)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="lf-parity-exam-") as tmp:
        data_root = Path(tmp) / "data"
        ec.write_request(data_root, canary)
        reference = Path(tmp) / "ref"
        reference.mkdir()
        fixed = ec.FIXTURES / CANARY.lower() / "ref"
        if fixed.is_dir():
            import shutil
            shutil.copytree(fixed, reference, dirs_exist_ok=True)
        args = SimpleNamespace(
            task=canary["task"], request=canary["request"], script=exam / "exam.py",
            trace=exam / "trace.json", family="data", version="parity", name="holdout",
            timeout=600, max_output=8000, worktree=tree, reference=reference,
            mutants=ec.FIXTURES / CANARY.lower() / "mut", python=python)
        pe.exercise_v2 = capture
        try:
            pe.rehearse(data_root, args, True)
            verdict = "EXAM_READY_TO_PUBLISH"
        except pe.ExamBlocked as exc:
            verdict = str(exc)[:120]
        finally:
            pe.exercise_v2 = original
        seen["reference"] = {p.relative_to(reference).as_posix(): p.read_bytes()
                             for p in reference.rglob("*") if p.is_file()}
    examiner.last = seen
    return verdict, seen.get("raw"), round(time.monotonic() - started, 1)


def template_spec(tree: Path) -> dict:
    """The canary lot's template, written by the tree's own generator."""
    from pilot.orchestrator import exam_canary as ec
    from pilot.config.project_config import storage_path
    canary = ec.CANARIES[CANARY]
    with tempfile.TemporaryDirectory(prefix="lf-parity-tpl-") as tmp:
        ec.write_request(Path(tmp), canary)
        folder = storage_path("requests_root", root=Path(tmp)) / canary["request"]
        return json.loads((folder / "templates" / (canary["task"] + ".task.json"))
                          .read_text("utf-8"))["task_spec"]


def worker(tree: Path, raw: bytes, reference_files: dict) -> tuple[str, float]:
    """The tree's T40 control (run_reference) with the original Worker."""
    from dataclasses import replace
    from pilot.orchestrator import exam_canary as ec
    from programming_agent_runner.worker_spec import parse_worker_task
    from programming_agent_runner.worker_oracle import load_hidden_oracle
    from programming_agent_runner.worker_workspace import source_snapshot_sha256
    from native_exam_control import run_reference
    from pilot.orchestrator.publish_exam import reference_patch
    canary = ec.CANARIES[CANARY]
    spec_value = template_spec(tree)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="lf-parity-worker-") as tmp:
        tmp = Path(tmp)
        source = tmp / "source"
        git(tree, "worktree", "add", "-q", "--detach", str(source), "HEAD")
        try:
            reference = tmp / "reference"
            for rel, body in reference_files.items():
                (reference / rel).parent.mkdir(parents=True, exist_ok=True)
                (reference / rel).write_bytes(body)
            patch = reference_patch(source, reference)
            paths = list(spec_value["write_path_patterns"])
            spec_value.update(
                schema_version=1, task_id="LF-WORKER-NATIVE-" + canary["task"].upper(),
                objective="Rehearsal of the DATA canary lot (CHG-0897), synthetic",
                base_head_sha=git(source, "rev-parse", "HEAD"),
                source_snapshot_sha256=source_snapshot_sha256(source),
                context_path_patterns=paths,
                protected_path_patterns=spec_value.get("protected_path_patterns") or [".github/**"],
                max_attempts=1, max_changed_files=len(paths), max_context_bytes=200000,
                max_patch_bytes=200000, allow_deletions=False)
            spec = replace(parse_worker_task(spec_value), max_attempts=1)
            private = tmp / "private"
            private.mkdir(mode=0o700)
            (private / "holdout.oracle.json").write_bytes(raw)
            oracle = load_hidden_oracle(private / "holdout.oracle.json", hashlib.sha256(raw).hexdigest())
            result = run_reference(source, spec, oracle, patch, tmp / "work")
        finally:
            subprocess.run(["git", "-C", str(tree), "worktree", "remove", "--force", str(source)],
                           capture_output=True)
    verdict = "PASS" if result.get("status") == "PASS" else (
        str(result.get("status")) + ":" + str(result.get("reason")))
    return verdict, round(time.monotonic() - started, 1)


def loop_decisions(tree: Path) -> dict:
    """What the tree's E2 rule does when a failure repeats."""
    from pilot.orchestrator import stale_exam as se
    decide = getattr(se, "retire_decision", None)

    def base_rule(root, task, deps, reason):   # main before CHG-0897 (chain_lots CP3.6)
        return "RETIRE" if se.retire_count(root, task, deps) < se.MAX_REHEARSAL_RETIRES \
            else "NO_RETIRE_SILENT"
    rule = decide or base_rule
    out = {"rule": "retire_decision" if decide else "emulated_retire_count_cap"}
    with tempfile.TemporaryDirectory(prefix="lf-parity-loop-") as tmp:
        repo = Path(tmp)
        env = {**os.environ, "GIT_AUTHOR_NAME": "rehearsal", "GIT_AUTHOR_EMAIL": "r@example.test",
               "GIT_COMMITTER_NAME": "rehearsal", "GIT_COMMITTER_EMAIL": "r@example.test"}
        g = lambda *a: git(repo, *a, env=env)  # noqa: E731
        g("init", "-q", "-b", "main")
        (repo / "pilot/holdouts").mkdir(parents=True)
        (repo / "a.txt").write_text("0")
        g("add", ".")
        g("commit", "-qm", "base")
        oracle = repo / "pilot/holdouts/r1data1.oracle.json.age"
        oracle.write_bytes(b"synthetic-1")
        g("add", ".")
        g("commit", "-qm", "exam v1")
        g("checkout", "-qb", "retire")
        g("rm", "-q", "pilot/holdouts/r1data1.oracle.json.age")
        g("commit", "-qm", "[E2] retiro de examen desactualizado r1data1",
          "-m", "LF-E2-Reason: " + HIDDEN)
        g("checkout", "-q", "main")
        g("merge", "--no-ff", "-qm", "Merge PR #1 via sandbox-train", "retire")
        oracle.parent.mkdir(parents=True, exist_ok=True)   # git rm removed the empty folder
        oracle.write_bytes(b"synthetic-2")
        g("add", ".")
        g("commit", "-qm", "exam v2")
        out["same_cause_second_failure"] = rule(repo, "r1data1", [], HIDDEN)
    out["req1226data1_third_failure"] = rule(tree, "req1226data1", [], HIDDEN)
    out["req1226data1_retirements"] = se.retire_count(tree, "req1226data1", [])
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("tree", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("exams", type=Path)
    p.add_argument("--python", default="/usr/local/bin/lf-python")
    a = p.parse_args()
    tree, out = a.tree.resolve(), a.out.resolve()
    exams = sorted(d for d in a.exams.resolve().iterdir() if (d / "exam.py").is_file())
    load_tree(tree)
    rows, facts = {}, {}
    for exam in exams:
        label = exam.name
        verdict, raw, seconds = examiner(tree, exam, a.python)
        row = {"examiner": verdict, "examiner_seconds": seconds}
        if raw is None:
            row["worker"] = "NOT_RUN:NO_ORACLE"
        else:
            row["worker"], row["worker_seconds"] = worker(tree, raw, examiner.last["reference"])
        row["agree"] = (row["examiner"] == "EXAM_READY_TO_PUBLISH") == (row["worker"] == "PASS")
        rows[label] = row
        facts["examiner_" + label] = row["examiner"].split(":", 1)[0]
        facts["worker_" + label] = row["worker"]
        print(json.dumps({"exam": label, **row}, sort_keys=True), flush=True)
    loop = loop_decisions(tree)
    facts.update(status="REHEARSAL_PARITY_DONE",
                 disagree=sorted(k for k, r in rows.items() if not r["agree"]),
                 all_agree=all(r["agree"] for r in rows.values()) and bool(rows),
                 loop_same_cause=loop["same_cause_second_failure"],
                 loop_req1226data1=loop["req1226data1_third_failure"])
    out.write_text(json.dumps({"status": "REHEARSAL_PARITY_DONE", "exams": rows, "loop": loop,
                               "facts": facts}, sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
