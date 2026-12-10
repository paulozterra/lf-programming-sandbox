#!/usr/bin/env python3
"""CHG-0919: rehearse the owner withdrawal of an exam that is not derivable
from the ficha and the restitution of its attempts (E2 and T32).

    exam_withdrawal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Everything
runs in a throwaway git repository with a synthetic task, synthetic hashes and
a synthetic file in place of the ciphertext: no exam, reference or holdout is
read or decrypted (rule 4). Facts:

  registry            the side's own pilot/registry/exam_withdrawals.json
  reason_recorded     the E2 cause OWNER_UNDERIVABLE:<CHG> is a recorded cause
  budget_after_owner  rehearsal-retire budget spent after an owner retirement
  pending_retire      CP3.6: the withdrawn exam is published (and another one)
  policy_c_*          policy C with the right cause, a wrong CHG, no trailer
  forgive_before      T32 record before the registration binds a new exam
  t32_new_exam        runs T32 forgives once the new exam is bound
  t32_old_exam        runs T32 forgives while the old exam is still bound
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TIMEOUT = 300

PROBE = r"""
import json, subprocess, sys
from pathlib import Path
root, work = Path(sys.argv[1]), Path(sys.argv[2])
sys.path[:0] = [str(root), str(root / "pilot/worker_v08")]
from pilot.config.project_config import storage_path
from pilot.orchestrator import stale_exam
TASK, REQUEST, OLD, NEW, CHG = "req990019frontend1", "req-990019", "a" * 64, "b" * 64, "CHG-0999"
RUNS = [{"run_id": 11, "proposal_commit_sha": "1" * 40, "task_pack_sha256": "c" * 64},
        {"run_id": 12, "proposal_commit_sha": "2" * 40, "task_pack_sha256": "d" * 64}]
ROW = {"task": TASK, "request": REQUEST, "holdout_sha256": OLD, "cause": "EXAMEN_NO_DERIVABLE",
       "decision_chg": CHG, "approved_by": "owner", "approved_on": "2026-12-10",
       "evidence": {"t40_run": None, "ficha_gaps": ["ficha:errors/E-X/action"], "summary": "Ensayo sintético."},
       "charged_runs": RUNS}
exam = work / "pilot/holdouts" / (TASK + ".oracle.json.age")
meta = storage_path("requests_root", REQUEST, "claude_meta", TASK + ".json", root=work)
registration = storage_path("registrations_root", TASK + ".json", root=work)

def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")

def git(*args):
    return subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True, text=True).stdout

def commit(message):
    git("add", "-A")
    git("-c", "user.name=R", "-c", "user.email=r@example.invalid", "commit", "-q", "--allow-empty", "-m", message)

out = {"reason_recorded": stale_exam.REASON.fullmatch(f"OWNER_UNDERIVABLE:{CHG}") is not None}
git("init", "-q", "-b", "main")
write(exam, "synthetic ciphertext\n")
commit("publish")
exam.unlink()
commit(f"[E2] retiro\n\nLF-E2-Reason: OWNER_UNDERIVABLE:{CHG}")
out["budget_after_owner"] = len(stale_exam.rehearsal_retirements(work, TASK, []))
try:
    from pilot.orchestrator import exam_withdrawal as ew
except ImportError:
    for key in ("registry", "pending_retire", "pending_retire_other_exam", "policy_c_owner",
                "policy_c_wrong_chg", "policy_c_no_trailer", "forgive_before", "t32_new_exam", "t32_old_exam"):
        out[key] = "ABSENT"
    print(json.dumps(out, sort_keys=True))
    raise SystemExit(0)
from native_examiner_defect import verified_examiner_defects
try:
    out["registry"] = "VALID:%d" % len(ew.load(root))
except ValueError as exc:
    out["registry"] = str(exc)
write(exam, "synthetic ciphertext\n")
write(meta, json.dumps({"holdout_sha256": OLD}))
write(work / ew.REGISTRY, json.dumps({"schema_version": ew.SCHEMA, "withdrawals": [ROW]}))
out["pending_retire"] = ew.pending_retire(work, REQUEST, TASK) or "NONE"
trailer = f"LF-E2-Reason: OWNER_UNDERIVABLE:{CHG}"
out["policy_c_owner"] = ew.owner_retire_allowed(work, REQUEST, TASK, ["[E2] retiro\n\n" + trailer])
out["policy_c_wrong_chg"] = ew.owner_retire_allowed(work, REQUEST, TASK, [trailer.replace(CHG, "CHG-0998")])
out["policy_c_no_trailer"] = ew.owner_retire_allowed(work, REQUEST, TASK, ["[E2] retiro"])
write(registration, json.dumps({"holdout_sha256": OLD}))
try:
    ew.forgive_record(work, TASK)
    out["forgive_before"] = "WRITTEN"
except ValueError as exc:
    out["forgive_before"] = str(exc)
write(meta, json.dumps({"holdout_sha256": NEW}))
out["pending_retire_other_exam"] = ew.pending_retire(work, REQUEST, TASK) or "NONE"
write(registration, json.dumps({"holdout_sha256": NEW}))
write(work / "pilot/worker_v08/examiner_defects" / (TASK + ".json"), json.dumps(ew.forgive_record(work, TASK)))
out["t32_new_exam"] = sorted(str(r) for r in verified_examiner_defects(work, TASK, {"holdout_sha256": NEW}))
out["t32_old_exam"] = sorted(str(r) for r in verified_examiner_defects(work, TASK, {"holdout_sha256": OLD}))
print(json.dumps(out, sort_keys=True))
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    with tempfile.TemporaryDirectory(prefix="lf-exam-withdrawal-") as tmp:
        work = Path(tmp)
        repo, synthetic = work / "repo", work / "synthetic"
        synthetic.mkdir()
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                       check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        git(repo, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GH_", "GITHUB_", "ACTIONS_", "PILOT_"))}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        done = subprocess.run([sys.executable, "-c", PROBE, str(repo), str(synthetic)],
                              cwd=repo, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                              stdin=subprocess.DEVNULL)
        try:
            facts = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            facts = {"error": (done.stderr or "")[-400:]}
        shutil.rmtree(repo, ignore_errors=True)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_WITHDRAWAL_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden
        facts = {"status": "REHEARSAL_WITHDRAWAL_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
