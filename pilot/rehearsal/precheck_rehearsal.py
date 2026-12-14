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

CHG-0964 (when the side has ``native_format_fix.py``): the formatter's diff in
the precheck; that base + the envelope's patch + that diff passes the
registered ``spotless:check``; and the attempt's own path (``native_run``'s
format fix, then its own notice built by ``native_format_fix.publish`` with
GitHub replaced by a recorder) gives the same diff, whole.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import replace
from unittest.mock import patch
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


def format_facts(tree: Path, source: Path, work: Path, registration: dict, report: dict) -> dict:
    """CHG-0964: the precheck's diff fixes the check; the attempt path agrees."""
    from programming_agent_runner.worker_commands import run_acceptance_command
    from programming_agent_runner.worker_patch import parse_patch_proposal
    from programming_agent_runner.worker_spec import parse_worker_task
    import native_feedback_delivery as fd
    import native_format_fix
    import native_run
    fix = report.get("format_fix") or native_format_fix.empty()
    facts = {"format_fix_status": fix["status"], "format_fix_reason": fix["reason"],
             "format_fix_paths": fix["paths"],
             "format_fix_paths_outside_proposal": fix["paths_outside_proposal"],
             "format_fix_diff_chars": fix["diff_chars"],
             "format_fix_diff_truncated": fix["diff_truncated"],
             "format_fix_commands": [f"{c['name']}:{c['status']}" for c in fix["commands"]]}
    body = native_precheck_body(report)
    facts["comment_has_whole_format_diff"] = bool(fix["diff"]) and fix["diff"].rstrip("\n") in body
    envelope = json.loads(envelope_bytes(tree))
    spec = replace(parse_worker_task(registration["task_spec"]), max_attempts=1)
    proposal = parse_patch_proposal(envelope["proposal"], spec)
    check = next(c for c in spec.acceptance_commands if c.name == SPOTLESS)
    # 1. base + the envelope's patch + the diff passes the registered check.
    fresh = work / "fresh"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(source), str(fresh)],
                   check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    git(fresh, "checkout", "-q", "--detach", registration["task_spec"]["base_head_sha"])
    for text in (proposal.patch, fix["diff"]):
        if text:
            subprocess.run(["git", "-C", str(fresh), "apply", "-"], input=text, text=True,
                           check=True, capture_output=True, timeout=120)
    result = run_acceptance_command(fresh, check)
    facts["format_diff_makes_check_pass"] = result.status == "PASS"
    facts["format_diff_check_reason"] = result.reason
    shutil.rmtree(fresh, ignore_errors=True)
    # 2. The attempt's path: what the Worker ran (up to the first failure).
    acceptance = []
    for command in report["commands"]:
        if not command.get("worker_runs_it"):
            break
        acceptance.append({"name": command["name"], "status": command["status"],
                           "reason": command["reason"], "returncode": command["returncode"],
                           "stdout_excerpt": command["stdout"][-4000:],
                           "stderr_excerpt": command["stderr"][-4000:]})
    visible = {"attempts": [{"acceptance": acceptance}]}
    attempt_private = work / "attempt-private"
    public = attempt_private / "public"
    native_run._format_fix(source, spec, proposal, visible, attempt_private, public)
    attempt_fix = native_format_fix.read(public / "format-fix.json")
    facts["attempt_format_fix_status"] = attempt_fix["status"] if attempt_fix else "NONE"
    facts["attempt_diff_equals_precheck_diff"] = bool(attempt_fix) and attempt_fix["diff"] == fix["diff"]
    facts["attempt_diff_file_equals_diff"] = bool(attempt_fix) and (
        (public / "format-fix.diff").is_file()
        and (public / "format-fix.diff").read_text("utf-8") == attempt_fix["diff"])
    facts["attempt_path_attempt_files_left"] = sorted(
        {p.name for p in attempt_private.rglob("*")} & set(ATTEMPT_FILES))
    # The attempt's own notice through the real publisher; GitHub replaced by
    # a recorder (no comment is written anywhere).
    from pilot.orchestrator import request_lifecycle
    posted = []

    def recorder(*args):
        if args[:2] == ("gh", "api"):
            return "[]"
        posted.append(args[args.index("--body") + 1])
        return ""
    issue = fd.issue_for_task(tree, TASK)
    api = lambda route: {"number": issue, "state": "open"}   # noqa: E731
    with patch.object(request_lifecycle, "request_state", lambda *a, **k: request_lifecycle.OPEN):
        facts["attempt_notice_status"] = native_format_fix.publish(
            recorder, api, native_format_fix.REPO, tree, TASK, ENVELOPE_COMMIT, 3, attempt_fix, 1)
    notice = posted[0] if posted else ""
    facts["attempt_notice_issue"] = issue
    facts["attempt_notice_is_its_own_comment"] = (
        notice.startswith(f"<!-- LF_NATIVE_FORMAT_FIX:{TASK}:{ENVELOPE_COMMIT}:3 -->")
        and "LF_NATIVE_VISIBLE_FEEDBACK" not in notice)
    facts["attempt_notice_has_whole_format_diff"] = bool(attempt_fix) and bool(attempt_fix["diff"]) and (
        attempt_fix["diff"].rstrip("\n") in notice)
    facts["attempt_notice_chars"] = len(notice)
    facts["attempt_notice_under_github_limit"] = len(notice) <= 65_536
    return facts


def native_precheck_body(report: dict) -> str:
    import native_precheck
    return native_precheck.comment_body(dict(report, run_id=0))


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
            has_fix = (tree / "pilot/worker_v08/native_format_fix.py").is_file()
            facts["format_fix"] = "PRESENT" if has_fix else "ABSENT"
            if has_fix:
                facts.update(format_facts(tree, source, work, registration, report))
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
