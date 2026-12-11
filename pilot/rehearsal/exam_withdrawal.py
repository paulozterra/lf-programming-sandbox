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
  real_frontend5_retire     CHG-0924, read-only over the side's REAL state: the
                            E2 reasons one CP3.6 sweep of req-1226 would open for
                            the registered lot req1226frontend5 (no API, no PR,
                            no write: GitHub calls are stubbed, the retire is
                            recorded instead of opened)
  real_frontend5_admission  whether that sweep went on to admission/preparation
  real_frontend5_after_e2   CHG-0925, on the throwaway clone of the side's REAL
                            state with the E2 simulated (the exam's three files
                            deleted with git rm, never read): the outcomes one
                            CP3.6 sweep gives req1226frontend5 (GitHub stubbed)
  real_frontend5_e2_t40_selection  CHG-0927: the tasks the T40 selection
                            (exam_rehearsal.changed_tasks) picks for that simulated
                            E2 commit; selection only, nothing is rehearsed
  real_frontend5_exam_requested  whether that sweep asked for the new exam,
                            under the owner key, although the task is registered
  real_frontend5_reanchor   then, with a SYNTHETIC ciphertext and metadata in
                            place of a new exam (not an exam): the re-anchor
                            draft the sweep prepares (paths, registration keys
                            that changed, runs T32 forgives) and Policy C's
                            verdict on it against that state; "NONE" without it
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


# CHG-0924: the side's own CP3.6 loop over its real req-1226 plan, read-only.
# Only GitHub reads/writes are stubbed; plans, registrations, exam metadata,
# the withdrawal registry and registration_variant (git) are the real ones.
REAL_PROBE = r"""
import json, subprocess, sys
from pathlib import Path
from unittest.mock import patch
root = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root), str(root / "pilot/orchestrator"), str(root / "pilot/worker_v08")]
from pilot.orchestrator import chain_lots as cl
REQUEST, TASK = "req-1226", "req1226frontend5"
head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                      capture_output=True, text=True).stdout.strip()
_, lots, state, bindings = next(r for r in cl.plans() if r[0] == REQUEST)
lot = next(l for l, b in bindings.items() if b["task_name"] == TASK)
done = {l: {"task_name": b["task_name"], "lot_id": l} for l, b in bindings.items() if l != lot}
retires, reached = [], []
def retire(request, task, head, reason=None):
    retires.append(reason)
    return {"status": "RETIRE_RECORDED"}
def stop(*_a, **_k):
    reached.append(True)
    return {"status": "STOPPED"}
stubs = {"request_state": "OPEN", "completed_lots": done, "_s2_integrated": [], "s2_lot_verdicts": [],
         "close_orphan_variant_exam_requests": [], "complete_registered_exam_requests": [],
         "request_all_lot_exams": [], "failed_lots": {}, "open_integration_branches": [],
         "pending_draft": False, "close_failed_old_registration_drafts": []}
patches = [patch.object(cl, k, return_value=v) for k, v in stubs.items()]
patches += [patch.object(cl, "retire_stale_exam", side_effect=retire),
            patch.object(cl, "admit_registration", side_effect=stop),
            patch.object(cl, "prepare_successor", side_effect=stop)]
for p in patches:
    p.start()
try:
    cl.process_one_plan(REQUEST, lots, state, bindings, head, "TRAIN", True, None, None, [])
finally:
    for p in patches:
        p.stop()
print(json.dumps({"real_frontend5_retire": retires, "real_frontend5_admission": bool(reached)}))
"""

# CHG-0925: the same loop after the E2 and after a (synthetic) new exam, on the
# throwaway clone only. GitHub is stubbed; nothing is pushed or opened.
REANCHOR_PROBE = r"""
import hashlib, json, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
root = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root), str(root / "pilot/orchestrator"), str(root / "pilot/worker_v08")]
from pilot.orchestrator import chain_lots as cl
from pilot.orchestrator import stale_exam
REQUEST, TASK = "req-1226", "req1226frontend5"
def git(*args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()
def commit(message):
    git("add", "-A")
    git("-c", "user.name=R", "-c", "user.email=r@example.invalid", "commit", "-q", "--allow-empty", "-m", message)
_, lots, state, bindings = next(r for r in cl.plans() if r[0] == REQUEST)
lot = next(l for l, b in bindings.items() if b["task_name"] == TASK)
done = {l: {"task_name": b["task_name"], "lot_id": l} for l, b in bindings.items() if l != lot}
calls, drafted = [], {}
real_run = cl.run
def fake_run(*argv, **kw):
    if argv and argv[0] == "gh":
        calls.append(list(argv))
        if argv[:3] == ("gh", "label", "list"):
            return json.dumps([{"name": "exam-request"}])
        if argv[:3] == ("gh", "issue", "create"):
            return "https://github.com/example/sandbox/issues/1\n"
        return ""
    if argv[:2] == ("git", "ls-remote"):
        return ""
    if argv[:2] in (("git", "push"), ("git", "worktree")):
        raise RuntimeError("REHEARSAL_NO_REMOTE")
    return real_run(*argv, **kw)
def fake_draft(where, branch, request, paths, reason, title, **_):
    drafted.update(branch=branch, files={p: (where / p).read_bytes() for p in paths})
    return {"draft_pr": "STUB"}
def sweep():
    head = git("rev-parse", "HEAD")
    stubs = {"request_state": "OPEN", "completed_lots": done, "_s2_integrated": [], "s2_lot_verdicts": [],
             "close_orphan_variant_exam_requests": [], "complete_registered_exam_requests": [],
             "request_all_lot_exams": [], "failed_lots": {}, "open_integration_branches": [],
             "pending_draft": False, "close_failed_old_registration_drafts": [],
             "listed_exam_requests": [], "require_open": None, "exam_notice": None,
             "signal_exam_retry": "STUB"}
    patches = [patch.object(cl, k, return_value=v) for k, v in stubs.items()]
    patches += [patch.object(cl, "run", side_effect=fake_run),
                patch.object(cl, "retire_stale_exam", return_value={"status": "RETIRE_RECORDED"}),
                patch.object(cl, "admit_registration", return_value={"status": "ADMISSION_REACHED"}),
                patch.object(cl, "prepare_successor", return_value={"status": "PREPARATION_REACHED"})]
    if hasattr(cl, "publish_reanchor_draft"):
        patches += [patch.object(cl, "worktree", side_effect=lambda base, branch, cb: cb(root)),
                    patch.object(cl, "draft", side_effect=fake_draft)]
    for p in patches:
        p.start()
    try:
        cl._EXAM_RUN_CACHE.clear()
        out = cl.process_one_plan(REQUEST, lots, state, bindings, head, "TRAIN", True, None, None, [])
    finally:
        for p in patches:
            p.stop()
    return [str(o.get("reason_code") or o.get("status")) for o in out if o.get("lot_id") == lot]
facts = {}
present = [p for p in stale_exam.exam_paths(REQUEST, TASK) if (root / p).is_file()]
git("rm", "-q", "--", *present)                                   # what the E2 PR deletes
commit("[E2] retiro (ensayo)\n\nLF-E2-Reason: OWNER_UNDERIVABLE:CHG-0923")
try:   # CHG-0927: what T40 would select for that E2 PR (selection only, no rehearsal)
    from pilot.worker_v08 import exam_rehearsal
    facts["real_frontend5_e2_t40_selection"] = exam_rehearsal.changed_tasks(root, "HEAD~1")
except Exception as exc:
    facts["real_frontend5_e2_t40_selection"] = "ERROR:" + type(exc).__name__
facts["real_frontend5_after_e2"] = sweep()
created = [c for c in calls if c[:3] == ["gh", "issue", "create"]]
facts["real_frontend5_exam_requested"] = (len(created) == 1 and ":owner-" in created[0][created[0].index("--body") + 1])
synthetic = b"synthetic ciphertext for the rehearsal, not an exam\n"
ref = f"pilot/holdouts/{TASK}.oracle.json.age"
(root / ref).write_bytes(synthetic)
meta = root / f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json"
meta.write_text(json.dumps({"holdout_sha256": hashlib.sha256(synthetic).hexdigest(), "holdout_ref": ref}), "utf-8")
commit("synthetic new exam (ensayo)")
sweep()
if not drafted:
    facts["real_frontend5_reanchor"] = "NONE"
else:
    from pilot.orchestrator import exam_withdrawal as ew
    from native_examiner_defect import verified_examiner_defects
    files = drafted["files"]
    reg = f"pilot/worker_v08/native_tasks/{TASK}.json"
    old = json.loads(git("show", f"HEAD:{reg}"))
    new = json.loads(files[reg])
    git("checkout", "-q", "--", reg)                             # back to the state on "main"
    (root / f"pilot/worker_v08/examiner_defects/{TASK}.json").unlink()
    try:
        ew.verify_reanchor(root, TASK, files)
        verdict = "OK"
    except ValueError as exc:
        verdict = str(exc)
    with tempfile.TemporaryDirectory() as tmp:
        defect = Path(tmp) / f"pilot/worker_v08/examiner_defects/{TASK}.json"
        defect.parent.mkdir(parents=True)
        defect.write_bytes(files[f"pilot/worker_v08/examiner_defects/{TASK}.json"])
        forgiven = sorted(verified_examiner_defects(Path(tmp), TASK, new))
    facts["real_frontend5_reanchor"] = {
        "branch_family": drafted["branch"].rsplit("-", 1)[0], "paths": sorted(files),
        "registration_changed": sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k)),
        "forgiven": [str(r) for r in forgiven], "policy_c": verdict}
print(json.dumps(facts, sort_keys=True))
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
        real = subprocess.run([sys.executable, "-c", REAL_PROBE, str(repo)],
                              cwd=repo, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                              stdin=subprocess.DEVNULL)
        try:
            facts.update(json.loads(real.stdout.strip().splitlines()[-1]))
        except (ValueError, IndexError):
            facts["real_frontend5_error"] = (real.stderr or "")[-400:]
        again = subprocess.run([sys.executable, "-c", REANCHOR_PROBE, str(repo)],
                               cwd=repo, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                               stdin=subprocess.DEVNULL)
        try:
            facts.update(json.loads(again.stdout.strip().splitlines()[-1]))
        except (ValueError, IndexError):
            facts["real_frontend5_reanchor_error"] = (again.stderr or "")[-400:]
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
