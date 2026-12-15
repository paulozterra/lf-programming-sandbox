#!/usr/bin/env python3
"""CHG-0963: rehearse the uncharged precheck on a real envelope.

``precheck_rehearsal.py <tree> <out.json>`` runs the side's
``pilot/worker_v08/native_precheck.py`` (absent on main before CHG-0963) with
the envelope GPT sent as attempt 2 of req1338backend2 (commit 0e1e1e43, public;
worker-native run 49400772641 failed it only on std-be-05-spotless-check),
against the lot's registered base, in a disposable clone, with the examiner's
environment (disposable PostgreSQL, java and mvn on the Worker's fixed PATH).
No exam, reference or holdout is read: the precheck never loads one.

Facts: the precheck's verdict per control and per visible command, the
whole size of the Spotless output against the vendor's 4,000-character
excerpt, and that nothing an attempt leaves exists afterwards.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TASK = "req1338backend2"
ENVELOPE_COMMIT = "0e1e1e43c8e83891d6973d65040bbfed3beb7d06"   # attempt 2, run 49400772641
ENVELOPE = f"pilot/native_proposals/{TASK}.json"
SPOTLESS = "std-be-05-spotless-check"
VENDOR_EXCERPT = 4000
ATTEMPT_FILES = ("attempt-proof.json", "no-attempt.json", "worker.patch", "holdout.oracle.json",
                 "control-receipt.json", "feedback.json")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=600, stdin=subprocess.DEVNULL).stdout.strip()


def load_side(tree: Path):
    for sub in ("vendor/programming-agent/src", "pilot/orchestrator", "pilot/worker_v08", ""):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)
    if not (tree / "pilot/worker_v08/native_precheck.py").is_file():
        return None
    import native_precheck
    return native_precheck


def envelope_bytes(tree: Path) -> bytes:
    show = ["git", "-C", str(tree), "show", f"{ENVELOPE_COMMIT}:{ENVELOPE}"]
    done = subprocess.run(show, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        subprocess.run(["git", "-C", str(tree), "fetch", "-q", "--no-tags", "origin", ENVELOPE_COMMIT],
                       capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
        done = subprocess.run(show, capture_output=True, timeout=120, stdin=subprocess.DEVNULL, check=True)
    return done.stdout


def run(tree: Path) -> tuple[dict, dict | None]:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    side = load_side(tree)
    facts: dict = {"precheck": "PRESENT" if side else "ABSENT"}
    history = (tree / "pilot/worker_v08/native_run_history.py").read_text("utf-8")
    facts["attempt_history_reads_only_worker_native"] = '_WORKFLOW = "worker-native.yml"' in history
    chained = []
    for file in sorted((tree / ".github/workflows").glob("*.yml")):
        text = file.read_text("utf-8")
        if "LF Native precheck (trusted workflow_run" in text and "workflow_run:" in text \
                and file.name != "worker-native-precheck.yml":
            chained.append(file.name)
    facts["workflows_chained_on_precheck"] = chained
    report = None
    if side is not None:
        registration = json.loads((tree / f"pilot/worker_v08/native_tasks/{TASK}.json").read_text("utf-8"))
        base = registration["task_spec"]["base_head_sha"]
        with tempfile.TemporaryDirectory(prefix="lf-precheck-rehearsal-") as tmp:
            work = Path(tmp)
            # A plain clone at the registered base, as the Worker's checkout.
            source = work / "source"
            subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(source)],
                           check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
            git(source, "checkout", "-q", "--detach", base)
            proposal = work / "proposal"
            (proposal / ENVELOPE).parent.mkdir(parents=True)
            (proposal / ENVELOPE).write_bytes(envelope_bytes(tree))
            private = work / "private"
            report = side.run(tree, source, proposal, private, TASK, 0, ENVELOPE_COMMIT)
            left = sorted({p.name for p in private.rglob("*")} & set(ATTEMPT_FILES)) if private.exists() else []
            facts["attempt_files_left"] = left
            shutil.rmtree(source, ignore_errors=True)
        facts.update({
            "precheck_status": report["status"], "precheck_error": report["error"],
            "charged": report["charged"], "attempt_registered": report["attempt_registered"],
            "hidden_exam": report["hidden_exam"],
            "envelope": report["envelope"]["status"], "reuse_gate": report["reuse_gate"]["status"],
            "rule_gate": report["rule_gate"]["status"],
            "worker_visible": report["worker_visible"]["status"],
            "commands": [f"{c['name']}:{c['status']}" for c in report["commands"]],
        })
        facts["commands_longer_than_vendor_excerpt"] = [
            c["name"] for c in report["commands"]
            if max(c.get("stdout_chars", 0), c.get("stderr_chars", 0)) > VENDOR_EXCERPT]
        spotless = next((c for c in report["commands"] if c["name"] == SPOTLESS), None)
        if spotless is not None:
            facts.update({
                "spotless_status": spotless["status"],
                "spotless_output_chars": spotless["stdout_chars"] + spotless["stderr_chars"],
                # The route never cuts: only a probable secret or an exam
                # pattern would replace the text (as the visible feedback).
                "spotless_output_masked": any(
                    spotless[k] in ("[REDACTED_PROBABLE_SECRET]", "[OMITIDO:PATRON_PRIVADO]")
                    for k in ("stdout", "stderr")),
                "spotless_own_truncation_note": "more lines that didn't fit" in (
                    spotless["stdout"] + spotless["stderr"]),
            })
        body = side.comment_body(dict(report, run_id=0))
        facts["comment_chars"] = len(body)
        facts["comment_has_whole_spotless_output"] = bool(spotless) and all(
            part in body for part in (spotless["stdout"], spotless["stderr"]) if part)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_NATIVE_PRECHECK_DONE"
    return facts, report


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    report = None
    try:
        facts, report = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_NATIVE_PRECHECK_ERROR",
                 "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts, "report": report},
                              ensure_ascii=False, sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
