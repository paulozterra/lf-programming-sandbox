#!/usr/bin/env python3
"""CHG-1032: rehearse a shadow proposal (Claude) of a lot that GPT programs.

``shadow_rehearsal.py <tree> <out.json> <task> <commit>`` reads ONE file from
``<commit>`` (``pilot/native_proposals/<task>.json``, as data; nothing of that
commit is ever executed or checked out) and runs the side's uncharged precheck
(``pilot/worker_v08/native_precheck.py``, CHG-0963) on it, against the lot's
registered base, in a disposable clone, with the examiner's environment:

* the shadow leg: the envelope as the shadow's author (``CLAUDE_NATIVE``),
  with the lot treated as assigned to Claude ONLY inside this process
  (``programmer_assignment.assigned_author`` replaced for this task); the
  repository's ``programmer_assignment.json`` is never written;
* the real lane: the same envelope with the lot's real assignment (from the
  side's requests folder), which must refuse it before any command
  (``NATIVE_AUTHOR_MISMATCH``): a shadow never enters the real lane.

The shadow branch ``lf/shadow-proposal/<task>`` is checked against the side's
workflows: no ``push`` trigger may react to it (nor the push guard, which only
runs from ``worker-native-trigger.yml``).

Closed output (decision of the design, #1454 §5): only verdicts per control
and per visible command (``name:STATUS``), never command output, patch or
proposal text, so nothing of the shadow reaches GPT through a comment or an
artifact. Nothing is charged, nothing is commented, nothing is integrated.

The hidden exam is NOT run: running it needs the T40 key in a new job of
``route-rehearsal.yml``, which is an owner decision (CHG-1032). The fact
``exam_leg`` says so.

A commit whose envelope says ``GPT_NATIVE`` (no shadow exists yet) is used as a
stand-in only to rehearse the plumbing: it is relabeled ``CLAUDE_NATIVE`` in
memory and ``envelope_source`` says ``STAND_IN_RELABELED``.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

SHADOW_PREFIX = "lf/shadow-proposal/"
SHADOW_AUTHOR = "CLAUDE_NATIVE"
EXAM_LEG = "PENDIENTE_DECISION_OWNER"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
ATTEMPT_FILES = ("attempt-proof.json", "no-attempt.json", "worker.patch", "holdout.oracle.json",
                 "control-receipt.json", "feedback.json")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=600, stdin=subprocess.DEVNULL).stdout.strip()


def envelope_path(task: str) -> str:
    return f"pilot/native_proposals/{task}.json"


def envelope_bytes(tree: Path, task: str, commit: str) -> bytes:
    """The envelope blob of ``commit`` (fetched by sha if needed); read only."""
    show = ["git", "-C", str(tree), "show", f"{commit}:{envelope_path(task)}"]
    done = subprocess.run(show, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        subprocess.run(["git", "-C", str(tree), "fetch", "-q", "--no-tags", "origin", commit],
                       capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
        done = subprocess.run(show, capture_output=True, timeout=120, stdin=subprocess.DEVNULL,
                              check=True)
    return done.stdout


def _glob(pattern: str, value: str) -> bool:
    """GitHub's filter globs: ``**`` crosses ``/``, ``*`` does not."""
    regex = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            regex, i = regex + ".*", i + 2
        elif pattern[i] == "*":
            regex, i = regex + "[^/]*", i + 1
        elif pattern[i] == "?":
            regex, i = regex + "[^/]", i + 1
        else:
            regex, i = regex + re.escape(pattern[i]), i + 1
    return re.fullmatch(regex, value) is not None


def _filter(patterns, value: str) -> bool:
    """A GitHub filter list (``!`` negates, the last match wins)."""
    hit = False
    for pattern in patterns or []:
        pattern = str(pattern)
        if pattern.startswith("!"):
            if _glob(pattern[1:], value):
                hit = False
        elif _glob(pattern, value):
            hit = True
    return hit


def push_triggers(workflows: Path, branch: str, path: str) -> list[str]:
    """Workflows whose ``push`` trigger fires for ``branch`` touching ``path``."""
    import yaml
    hits = []
    for file in sorted(workflows.glob("*.y*ml")):
        doc = yaml.safe_load(file.read_text("utf-8")) or {}
        on = doc.get(True, doc.get("on"))
        if isinstance(on, str):
            on = {on: None}
        elif isinstance(on, list):
            on = {name: None for name in on}
        if not isinstance(on, dict) or "push" not in on:
            continue
        push = on.get("push") or {}
        if "branches" in push:
            fires = _filter(push["branches"], branch)
        elif "branches-ignore" in push:
            fires = not _filter(push["branches-ignore"], branch)
        else:
            # Only tags listed: a branch push does not fire it.
            fires = not ("tags" in push or "tags-ignore" in push)
        if fires and "paths" in push:
            fires = _filter(push["paths"], path)
        if fires and "paths-ignore" in push:
            fires = not _filter(push["paths-ignore"], path)
        if fires:
            hits.append(file.name)
    return hits


def load_side(tree: Path):
    for sub in ("vendor/programming-agent/src", "pilot/orchestrator", "pilot/worker_v08", ""):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)
    if not (tree / "pilot/worker_v08/native_precheck.py").is_file():
        return None, None
    if not (tree / "pilot/orchestrator/programmer_assignment.py").is_file():
        return None, None
    import native_precheck
    from pilot.orchestrator import programmer_assignment
    return native_precheck, programmer_assignment


def _assignment_files(tree: Path, assignment) -> list[str]:
    """Every programmer_assignment.json of the side's requests (with bytes)."""
    from pilot.config.project_config import storage_path   # the side's storage layout
    folder = storage_path("requests_root", root=tree)
    return sorted(f"{p.relative_to(tree)}:{p.read_bytes().hex()}"
                  for p in folder.glob(f"*/{assignment.FILE}"))


def _closed(report: dict) -> dict:
    """Only verdicts: never output, patch or proposal text."""
    return {
        "status": report["status"], "error": report["error"],
        "envelope": report["envelope"]["status"],
        "envelope_reason": report["envelope"].get("reason")
        if report["envelope"]["status"] != "PASS" else None,
        "reuse_gate": report["reuse_gate"]["status"],
        "rule_gate": report["rule_gate"]["status"],
        "rule_violations": sorted({v.get("rule_id") or "" for v in
                                   report["rule_gate"].get("violations", [])} - {""}),
        "worker_visible": report["worker_visible"]["status"],
        "commands": [f"{c['name']}:{c['status']}" for c in report["commands"]],
        "charged": report["charged"], "attempt_registered": report["attempt_registered"],
        "hidden_exam": report["hidden_exam"],
    }


def _leg(side, tree: Path, work: Path, task: str, commit: str, base: str,
         raw: bytes, name: str) -> tuple[dict, list[str]]:
    source = work / f"source-{name}"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(source)],
                   check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    git(source, "checkout", "-q", "--detach", base)
    proposal = work / f"proposal-{name}"
    (proposal / envelope_path(task)).parent.mkdir(parents=True)
    (proposal / envelope_path(task)).write_bytes(raw)
    private = work / f"private-{name}"
    report = side.run(tree, source, proposal, private, task, 0, commit)
    left = sorted({p.name for p in private.rglob("*")} & set(ATTEMPT_FILES)) if private.exists() else []
    shutil.rmtree(source, ignore_errors=True)
    return report, left


def run(tree: Path, task: str, commit: str) -> dict:
    if TASK.fullmatch(task) is None or SHA40.fullmatch(commit) is None:
        raise ValueError("SHADOW_CASE_INVALID")
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    branch = SHADOW_PREFIX + task
    facts: dict = {"task": task, "envelope_commit": commit, "shadow_branch": branch,
                   "exam_leg": EXAM_LEG}
    facts["workflows_on_shadow_branch"] = push_triggers(tree / ".github/workflows", branch,
                                                        envelope_path(task))
    # The real lane's own branch (a control: it must fire the Worker trigger).
    facts["workflows_on_native_branch"] = push_triggers(
        tree / ".github/workflows", "lf/native-proposal/" + task, envelope_path(task))
    side, assignment = load_side(tree)
    facts["shadow_support"] = "PRESENT" if side else "ABSENT"
    if side is not None:
        raw = envelope_bytes(tree, task, commit)
        envelope = json.loads(raw)
        submitted_author = envelope.get("author") if isinstance(envelope, dict) else None
        facts["envelope_author"] = submitted_author
        if submitted_author == SHADOW_AUTHOR:
            facts["envelope_source"] = "SHADOW"
        else:
            facts["envelope_source"] = "STAND_IN_RELABELED"
            envelope["author"] = SHADOW_AUTHOR
            raw = (json.dumps(envelope, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        facts["real_assignment"] = assignment.assigned_author(task, root=tree)
        if facts["real_assignment"] == SHADOW_AUTHOR:
            # A lot Claude already programs for real has no shadow.
            facts["tree_clean"] = git(tree, "status", "--porcelain") == before
            facts["status"] = "REHEARSAL_SHADOW_LOT_NOT_GPT"
            return facts
        registration = json.loads((tree / f"pilot/worker_v08/native_tasks/{task}.json").read_text("utf-8"))
        base = registration["task_spec"]["base_head_sha"]
        assignment_files = _assignment_files(tree, assignment)
        with tempfile.TemporaryDirectory(prefix="lf-shadow-rehearsal-") as tmp:
            work = Path(tmp)
            # 1. The real lane: the lot's own assignment refuses the shadow.
            real, _ = _leg(side, tree, work, task, commit, base, raw, "real")
            facts["real_lane"] = {"status": real["status"], "envelope": real["envelope"]["status"],
                                  "envelope_reason": real["envelope"].get("reason"),
                                  "commands_run": len(real["commands"])}
            # 2. The shadow: the lot assigned to Claude only in this process.
            original = assignment.assigned_author

            def shadow_author(name, *args, **kwargs):
                return SHADOW_AUTHOR if name == task else original(name, *args, **kwargs)
            with patch.object(assignment, "assigned_author", shadow_author):
                shadow, left = _leg(side, tree, work, task, commit, base, raw, "shadow")
            facts["shadow"] = _closed(shadow)
            facts["attempt_files_left"] = left
        facts["assignment_files_unchanged"] = assignment_files == _assignment_files(tree, assignment)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_SHADOW_PROPOSAL_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out, task, commit = Path(argv[0]), Path(argv[1]), argv[2], argv[3]
    try:
        facts = run(tree, task, commit)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_SHADOW_PROPOSAL_ERROR",
                 "error": type(exc).__name__ + ":" + str(exc)[:300]}
    # Closed output: the report is the facts, never the precheck's report.
    out.write_text(json.dumps({"status": facts["status"], "facts": facts},
                              ensure_ascii=False, sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
