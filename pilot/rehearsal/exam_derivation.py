#!/usr/bin/env python3
"""CHG-0916: rehearse "the exam only demands what the ficha defines".

    exam_derivation.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Read-only,
in a disposable shared clone of the tree (removed afterwards). Synthetic cases
only: no exam, reference, oracle or holdout is read or decrypted (rule 4).

The lot is req1226frontend5's (req-1226, its pinned ficha and, computed from
it, its gaps). The same synthetic cases go through:

  publish   the side's publish_exam.check_derivation (before any reference
            build): a case without derivation, a case derived from a gap,
            a case derived only from a rule that rests on a gap, a case that
            contradicts a value the ficha defines, and a well-derived exam.
  t40       the side's exam_rehearsal.derivation_failure on a synthetic V3
            reference package written to a temporary private folder (never
            pilot/holdouts), independently of publish; and a V2 package
            (legacy) that passes with its note.
  t40_registration
            (CHG-0929) the same references through derivation_failure with
            the lot's real registration as rehearse() passes it: the
            task_spec that load_registration returns, never a wrapped
            template. Read-only; the registration carries no exam content.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FIXTURE = Path(__file__).with_name("fixtures") / "exam_derivation" / "cases.json"
SPEC = json.loads(FIXTURE.read_text("utf-8"))   # synthetic codes live in the fixture, not here (T2)
REQUEST, TASK = SPEC["request"], SPEC["task"]
TIMEOUT = 300

PROBE = r"""
import json, sys, types
from pathlib import Path
root = Path(sys.argv[1]); request, task = sys.argv[2], sys.argv[3]; private = Path(sys.argv[4])
sys.path[:0] = [str(root), str(root / "pilot/worker_v08"), str(root / "vendor/programming-agent/src")]
from pilot.orchestrator import publish_exam as pe
out = {}
if not hasattr(pe, "check_derivation"):
    print(json.dumps({"publish": "ABSENT", "t40": "ABSENT"}))
    raise SystemExit(0)
SPEC = json.loads(Path(sys.argv[5]).read_text("utf-8"))
SAFE, CASES = SPEC["trace_case"], SPEC["cases"]
from pilot.config.project_config import storage_path
template = json.loads((storage_path("requests_root", request, root=root) / "templates"
                       / (task + ".task.json")).read_text("utf-8"))
args = types.SimpleNamespace(request=request, task=task, worktree=root, reference=root)
publish = {}
for name, case in CASES.items():
    script = 'fail("CASE_A")\nfail("CASE_B")\n'
    flat = {"CASE_A": SAFE, "CASE_B": "env:build"}
    cases = {"CASE_A": dict(case, expects=case.get("expects", {})),
             "CASE_B": {"derived_from": ["env:build"], "expects": {}}}
    try:
        rows = pe.check_derivation(root, args, script, flat, cases, True)
        publish[name] = "DERIVED:" + ",".join(sorted(rows))
    except pe.ExamBlocked as exc:
        publish[name] = str(exc)
out["publish"] = publish
import exam_rehearsal as rh
import native_exam_control as c
t40 = {}
for name, case in CASES.items():
    folder = private / name
    folder.mkdir(parents=True)
    signal = {"64": SPEC["signal_obligation"], "65": None}
    derivation = {"64": {"kind": "rule", "derived_from": case["derived_from"],
                         "expects": case.get("expects", {})},
                  "65": {"kind": "env", "derived_from": ["env:build"], "expects": {}}}
    (folder / "reference.json").write_text(json.dumps({
        "schema_version": c.SCHEMA_V3, "task": task, "holdout_sha256": "0" * 64,
        "patch": "--- a/x\n+++ b/x\n", "signal": signal, "derivation": derivation}), "utf-8")
    failure, legacy = rh.derivation_failure(root, root, task, folder, "0" * 64, template, root, "")
    t40[name] = failure or ("LEGACY" if legacy else "DERIVED")
legacy = private / "legacy"
legacy.mkdir()
(legacy / "reference.json").write_text(json.dumps({
    "schema_version": c.SCHEMA_V2, "task": task, "holdout_sha256": "0" * 64,
    "patch": "--- a/x\n+++ b/x\n", "signal": {"64": SPEC["signal_obligation"]}}), "utf-8")
failure, is_legacy = rh.derivation_failure(root, root, task, legacy, "0" * 64, template, root, "")
t40["legacy_v2"] = failure or ("LEGACY" if is_legacy else "DERIVED")
t40["legacy_note"] = rh.LEGACY_NOTE.strip()
out["t40"] = t40
# CHG-0929: the same synthetic references, with the lot's real registration
# in the form rehearse() passes it (load_registration -> its task_spec).
from native_run import load_registration
spec, _sha = load_registration(root, task)
form = {"registration_form": "WRAPPED" if "task_spec" in spec else "TASK_SPEC"}
for name in CASES:
    failure, legacy = rh.derivation_failure(root, root, task, private / name, "0" * 64, spec, root, "")
    form[name] = failure or ("LEGACY" if legacy else "DERIVED")
out["t40_registration"] = form
print(json.dumps(out, ensure_ascii=False, sort_keys=True))
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    with tempfile.TemporaryDirectory(prefix="lf-exam-derivation-") as tmp:
        work = Path(tmp)
        repo = work / "repo"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                       check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        git(repo, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GH_", "GITHUB_", "ACTIONS_", "PILOT_"))}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        done = subprocess.run([sys.executable, "-c", PROBE, str(repo), REQUEST, TASK, str(work / "private"),
                               str(FIXTURE)],
                              cwd=repo, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                              stdin=subprocess.DEVNULL)
        try:
            seen = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            seen = {"error": (done.stderr or "")[-400:]}
        shutil.rmtree(repo, ignore_errors=True)
    facts = {}
    for side in ("publish", "t40", "t40_registration"):
        value = seen.get(side)
        if isinstance(value, dict):
            facts.update({f"{side}_{k}": v for k, v in value.items()})
        else:
            facts[side] = value if value is not None else "ERROR"
    if "error" in seen:
        facts["error"] = seen["error"]
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_DERIVATION_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden
        facts = {"status": "REHEARSAL_DERIVATION_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
