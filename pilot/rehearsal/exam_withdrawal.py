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
  real_frontend5_charged_proofs  CHG-0928 (H3): the real attempt proofs of the runs
                            the owner row gives back, read with the job's read-only
                            token by the Worker's proof reader: OK or the code that
                            would block the re-anchor draft ("ABSENT" on older code)
  real_frontend5_e2e*       CHG-0928, end to end on a fresh throwaway clone of the
                            real state (retire, request, publication and its T40,
                            the window, re-anchor + Policy C + its T40, T32 and the
                            attempt gate, Worker start): the last step reached, the
                            step where it stopped, the publication's T40 verdict,
                            the T40 verdict when the owner row is only in the PR
                            tree, H2's signals, the strict parity T40 = draft =
                            Policy C, and the next attempt. The new exam is
                            synthetic plaintext and "age" is a copy: no exam is
                            read and nothing is decrypted
  second_frontend5_e2e*     CHG-0932, the same end to end for a SECOND replacement
                            of the task's exam: on another throwaway clone of the
                            real state, once the first replacement is on it (a T32
                            record exists) and main has no owner row yet for the
                            exam the registration binds, a SYNTHETIC second owner
                            row (synthetic runs) is committed first. Step 6 counts
                            the charged runs of every owner row of the task.
                            "NOT_APPLICABLE" in any other state
  real_frontend5_reanchor   then, with a SYNTHETIC ciphertext and metadata in
                            place of a new exam (not an exam): the re-anchor
                            draft the sweep prepares (paths, registration keys
                            that changed, runs T32 forgives) and Policy C's
                            verdict on it against that state; "NONE" without it
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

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


# CHG-0928: end to end over a throwaway clone of the side's REAL state of
# req1226frontend5: retire -> request -> publication -> T40 -> re-anchor -> T32
# -> Worker start. The real exam is never read: if the E2 already merged, its
# three files are put back as opaque blobs only so the retire can be replayed;
# the "new exam" is synthetic plaintext and "age" is a copy (no cryptography,
# no key). The run stops at the first step that fails and says where.
E2E_PROBE = r"""
import hashlib, json, os, stat, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
root = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root), str(root / "pilot"), str(root / "pilot/orchestrator"),
                str(root / "pilot/worker_v08"), str(root / "vendor/programming-agent/src")]
from pilot.orchestrator import chain_lots as cl
from pilot.orchestrator import stale_exam
from pilot.orchestrator import exam_withdrawal as ew
from pilot.worker_v08 import exam_rehearsal as rh
REQUEST, TASK = "req-1226", "req1226frontend5"
REG = ew.registration_path(root, TASK)
tmp = Path(tempfile.mkdtemp(prefix="lf-e2e-"))
steps, out = {}, {"reached": None, "stopped_at": None}
def git(*args, cwd=root):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()
def commit(message):
    git("add", "-A")
    git("-c", "user.name=R", "-c", "user.email=r@example.invalid", "commit", "-q", "--allow-empty", "-m", message)
class Stop(Exception):
    pass
def done(name, ok, **facts):
    steps[name] = facts
    if not ok:
        out["stopped_at"] = name
        raise Stop()
    out["reached"] = name
_, lots, state, bindings = next(r for r in cl.plans() if r[0] == REQUEST)
lot = next(l for l, b in bindings.items() if b["task_name"] == TASK)
finished = {l: {"task_name": b["task_name"], "lot_id": l} for l, b in bindings.items() if l != lot}
calls, drafted, retired = [], {}, {}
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
    drafted.clear()
    drafted.update(branch=branch, files={p: (where / p).read_bytes() for p in paths})
    return {"draft_pr": "STUB"}
# CHG-0932: the owner row of the exam the registration binds (the newest
# withdrawal), not the first row of the task.
row = ew.owner_row_for_registration(root, REQUEST, TASK)
def matching_proofs(repository, token):
    packs = {r["run_id"]: r["task_pack_sha256"] for r in row["charged_runs"]}
    return lambda run_id: {"task_id": TASK, "attempt": 1, "task_pack_sha256": packs[run_id], "run_id": run_id}
def sweep():
    head = git("rev-parse", "HEAD")
    stubs = {"request_state": "OPEN", "completed_lots": finished, "_s2_integrated": [],
             "s2_lot_verdicts": [], "close_orphan_variant_exam_requests": [],
             "complete_registered_exam_requests": [], "request_all_lot_exams": [],
             "failed_lots": {}, "open_integration_branches": [], "pending_draft": False,
             "close_failed_old_registration_drafts": [], "listed_exam_requests": [],
             "require_open": None, "exam_notice": None, "signal_exam_retry": "STUB"}
    ps = [patch.object(cl, k, return_value=v) for k, v in stubs.items()]
    ps += [patch.object(cl, "ROOT", root), patch.object(cl, "run", side_effect=fake_run),
           patch.object(cl, "retire_stale_exam", side_effect=lambda *a, **k: retired.update(k) or {"status": "RETIRE_RECORDED"}),
           patch.object(cl, "admit_registration", return_value={"status": "ADMISSION_REACHED"}),
           patch.object(cl, "prepare_successor", return_value={"status": "PREPARATION_REACHED"}),
           patch.object(cl, "worktree", side_effect=lambda base, branch, cb: cb(root)),
           patch.object(cl, "draft", side_effect=fake_draft)]
    if hasattr(ew, "github_proof_fetch"):      # the real proofs are a separate fact (H3)
        ps.append(patch.object(ew, "github_proof_fetch", side_effect=matching_proofs))
    for p in ps:
        p.start()
    try:
        cl._EXAM_RUN_CACHE.clear()
        res = cl.process_one_plan(REQUEST, lots, state, bindings, head, "TRAIN", True, None, None, [])
    finally:
        for p in ps:
            p.stop()
    return [str(o.get("reason_code") or o.get("status")) for o in res if o.get("lot_id") == lot]
fake_age = tmp / "age"
fake_age.write_text("#!/usr/bin/env python3\nimport shutil, sys\na = sys.argv\n"
                    "shutil.copyfile(a[-1], a[a.index('--output') + 1])\n")
fake_age.chmod(fake_age.stat().st_mode | stat.S_IEXEC)
KEY = "AGE-SECRET-KEY-1SYNTHETICREHEARSALKEYNOTAREALKEY"
def snapshot(rev, name):
    where = tmp / name
    git("worktree", "add", "-q", "--detach", str(where), rev)
    return where
# rehearse() puts its control checkout first on sys.path: everything this
# probe uses is imported from the clone beforehand and sys.path is restored.
import native_run_history as h, native_run, holdout_age, native_examiner_defect, native_exam_control
import auto_integrate
def rehearse(control, label):
    import native_exam_control as c
    import programming_agent_runner.worker_oracle as wo
    saved = list(sys.path)
    ps = [patch.object(rh, "reference_gate_failure", return_value=None),
          patch.object(rh, "derivation_failure", return_value=(None, False)),
          patch.object(c, "run_reference", return_value={"status": "PASS", "reason": "STUB"}),
          patch.object(wo, "load_hidden_oracle", return_value=object())]
    for p in ps:
        p.start()
    try:
        return rh.rehearse(control, root, TASK, tmp / ("private-" + label), str(fake_age), KEY)
    except Exception as exc:
        return "ERROR:" + type(exc).__name__
    finally:
        sys.path[:] = saved
        for p in ps:
            p.stop()
try:
    if row is None:
        done("0_estado_inicial", False, code="NO_OWNER_ROW")
    exam = stale_exam.exam_paths(REQUEST, TASK)
    if not (root / exam[0]).is_file():          # the E2 is on main: replay it from the blobs before it
        deleted = git("log", "-1", "--format=%H", "--diff-filter=D", "--", exam[0])
        git("checkout", "-q", deleted + "^", "--", *exam)
        commit("ensayo: estado previo al E2 (blobs opacos, no se leen)")
    done("0_estado_inicial", True, state=(ew.reanchor_state(root, REQUEST, TASK) or ("NONE",))[0])
    # 1. retire
    res = sweep()
    msg = "[E2] retiro (ensayo)\n\nLF-E2-Reason: " + str(retired.get("reason"))
    allowed = ew.owner_retire_allowed(root, REQUEST, TASK, [msg])
    git("rm", "-q", "--", *exam)
    commit(msg)
    selection = rh.changed_tasks(root, "HEAD~1")
    done("1_retiro_E2", res == ["RETIRE_RECORDED"] and allowed and selection == [],
         sweep=res, reason=retired.get("reason"), policy_c=allowed, t40_selection=selection)
    # 2. request
    calls.clear()
    res = sweep()
    created = [x for x in calls if x[:3] == ["gh", "issue", "create"]]
    owner_key = len(created) == 1 and ":owner-" in created[0][created[0].index("--body") + 1]
    signals = {}
    for name, labels, exam_pr in (("blocked", ["exam-request", "examiner-blocked"], False),
                                  ("exam_pr_open", ["exam-request"], True)):
        rows = [{"number": 1284, "state": "open", "title": "EXAM_REQUEST: " + TASK,
                 "labels": [{"name": n} for n in labels]}]
        def gh(*argv, **kw):
            if argv[:3] == ("gh", "pr", "list"):
                return json.dumps([{"headRefName": "exam/" + TASK}] if exam_pr else [])
            return ""
        with patch.object(cl, "listed_exam_requests", return_value=rows), \
             patch.object(cl, "require_open", return_value=None), patch.object(cl, "run", side_effect=gh):
            signals[name] = cl.signal_exam_retry(TASK, REQUEST)
    done("2_pedido", res == ["EXAMEN_PENDIENTE"] and owner_key,
         sweep=res, owner_key=owner_key, exam_retry=signals)
    # 3. publication (synthetic exam PR) and its T40
    import native_exam_control as c
    plain = json.dumps({"synthetic": True, "note": "ensayo, no es un examen"}).encode()
    new_sha = hashlib.sha256(plain).hexdigest()
    (root / exam[0]).write_bytes(plain)
    (root / exam[1]).write_bytes(json.dumps({"schema_version": c.SCHEMA, "task": TASK,
                                             "holdout_sha256": new_sha, "patch": "--- a/x\n+++ b/x\n"}).encode())
    (root / exam[2]).write_text(json.dumps({"holdout_sha256": new_sha, "holdout_ref": exam[0]}), "utf-8")
    commit("exam(" + TASK + "): examen sintético (ensayo)")
    main_now = snapshot("HEAD~1", "control-main")
    verdict = rehearse(main_now, "publication")
    simulated = None
    if hasattr(ew, "replacement_registration"):
        simulated = ew.replacement_registration(main_now, root, TASK)
    # condition 1: a row that only the PR tree carries never authorizes
    git("checkout", "-q", "-b", "fake-main", "HEAD~1")
    (root / ew.REGISTRY).write_text(json.dumps({"schema_version": ew.SCHEMA, "withdrawals": []}), "utf-8")
    commit("main sin fila (ensayo)")
    fake_main = snapshot("HEAD", "control-fake")
    git("checkout", "-q", "-")
    fake_verdict = rehearse(fake_main, "fake-row")
    steps["3_fila_solo_en_el_pr"] = fake_verdict
    done("3_publicacion_T40", verdict.startswith("REHEARSAL_PASS"),
         t40_selection=rh.changed_tasks(root, "HEAD~1"), rehearse=verdict)
    # 4. window: new exam on main, registration still on the old one (a Worker run is not charged)
    from holdout_age import decrypt_private, AgeBlocked
    reg = json.loads((root / REG).read_text())
    try:
        decrypt_private(root, TASK, reg["holdout_ref"], reg["holdout_sha256"], KEY, tmp / "window", str(fake_age))
        window = "DECRYPT_OK"
    except AgeBlocked as exc:
        window = str(exc)
    import native_run_history as h
    jobs = {"total_count": 1, "jobs": [{"name": "native", "conclusion": "failure", "steps": [
        {"name": h._WORKER_STEP, "status": "completed", "conclusion": "skipped"}]}]}
    with patch.object(h, "_artifact_json", return_value=None), patch.object(h, "_api", return_value=jobs):
        uncharged = h._no_attempt_attested("x", "t", {"id": 1, "conclusion": "failure"}, TASK)
    done("4_ventana", uncharged, worker_decrypt=window, uncharged=uncharged)
    # 5. re-anchor draft, Policy C, its T40
    res = sweep()
    if not drafted:
        done("5_reanclaje", False, sweep=res)
    files = drafted["files"]
    git("checkout", "-q", "--", REG)
    defect = root / ew.DEFECTS / (TASK + ".json")
    if defect.exists() and not git("ls-files", str(defect.relative_to(root))):
        defect.unlink()
    elif defect.exists():       # CHG-0932: main already has the record (an earlier replacement)
        git("checkout", "-q", "--", str(defect.relative_to(root)))
    try:
        ew.verify_reanchor(root, TASK, files)
        pc = "OK"
    except ValueError as exc:
        pc = str(exc)
    import auto_integrate as ai
    pr = {"head": {"ref": drafted["branch"], "sha": "h"}}
    paths = sorted(files) + ["standards/changes/CHG-9999.json", "standards/CAMBIOS.md"]
    try:
        with patch.object(ai, "_content", side_effect=lambda api, path, head: files[path]), \
             patch.object(ew, "github_proof_fetch", side_effect=matching_proofs, create=True), \
             patch.object(ai, "__file__", str(root / "pilot/auto_integrate.py")):
            ai.verify_exam_reanchor(None, pr, paths)
        pc_paths = "OK"
    except BaseException as exc:
        pc_paths = "BLOCK:" + str(exc)[:100]
    parity = simulated is not None and files[REG] == simulated
    old = json.loads(git("show", "HEAD:" + REG))
    for rel, raw in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(raw)
    commit("re-anclaje (ensayo)")
    new = json.loads((root / REG).read_text())
    reanchor_t40 = rehearse(snapshot("HEAD~1", "control-reanchor"), "reanchor")
    done("5_reanclaje", pc == "OK" and pc_paths == "OK" and parity and reanchor_t40.startswith("REHEARSAL_PASS"),
         sweep=res, policy_c=pc, policy_c_paths=pc_paths, parity_t40_draft_policy_c=parity,
         registration_changed=sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k)),
         t40=reanchor_t40)
    # 6. T32 and the attempt gate (the two charged runs, proofs stubbed with the row's pack)
    from native_examiner_defect import verified_examiner_defects
    forgiven = verified_examiner_defects(root, TASK, new)
    # CHG-0932: the charged runs of EVERY owner row of the task (an earlier
    # replacement's runs must stay given back).
    charged = [{"id": r["run_id"], "event": "workflow_run", "head_branch": "main", "run_attempt": 1,
                "status": "completed", "conclusion": "failure", "name": "x",
                "display_title": "lf-native-auto-lf/native-proposal/" + TASK + "-" + r["proposal_commit_sha"]}
               for owner in ew.load(root) if owner["task"] == TASK for r in owner["charged_runs"]]
    current = {"id": 99999999999, "display_title": "lf-native-auto-lf/native-proposal/" + TASK + "-" + "f" * 40,
               "event": "workflow_run", "head_branch": "main", "run_attempt": 1, "status": "in_progress",
               "conclusion": None, "name": "x"}
    runs = charged + [current]
    def proof(base, token, run_id, artifact_name=None):
        r = forgiven.get(run_id)
        return {"task_id": TASK, "attempt": 1, "run_id": run_id,
                "task_pack_sha256": r["task_pack_sha256"] if r else "0" * 64}
    with patch.object(h, "_api", return_value={"total_count": len(runs), "workflow_runs": runs}), \
         patch.object(h, "_artifact_json", side_effect=proof):
        try:
            attempt = h.admit_attempt(repository=ROUTE_REPO, token="t", task=TASK,
                                      attempt=None, run_id=current["id"], run_attempt=1, sha="f" * 40,
                                      output=tmp / "history.json", event="workflow_run",
                                      proposal_branch="lf/native-proposal/" + TASK)
        except Exception as exc:
            attempt = str(exc)
    done("6_T32_intentos", attempt == 1, forgiven=sorted(str(k) for k in forgiven), next_attempt=attempt,
         charged=len(charged))
    # 7. Worker start with a synthetic proposal: registration -> exam binding
    import native_run
    try:
        _spec, sha = native_run.load_registration(root, TASK)
        decrypt_private(root, TASK, new["holdout_ref"], sha, KEY, tmp / "worker", str(fake_age))
        worker = "EXAM_BOUND_OK"
    except (ValueError, AgeBlocked) as exc:
        worker = str(exc)
    done("7_worker_arranque", worker == "EXAM_BOUND_OK", result=worker)
except Stop:
    pass
except Exception as exc:
    out["stopped_at"] = "ERROR:" + type(exc).__name__ + ":" + str(exc)[:160]
for w in ("control-main", "control-fake", "control-reanchor"):
    if (tmp / w).exists():
        subprocess.run(["git", "-C", str(root), "worktree", "remove", "--force", str(tmp / w)], capture_output=True)
out["steps"] = steps
pick = lambda name, key: (steps.get(name) or {}).get(key) if isinstance(steps.get(name), dict) else None
print(json.dumps({"real_frontend5_e2e": out,
                  "real_frontend5_e2e_reached": out["reached"],
                  "real_frontend5_e2e_stopped_at": out["stopped_at"],
                  "real_frontend5_e2e_publication_t40": pick("3_publicacion_T40", "rehearse"),
                  "real_frontend5_e2e_fake_row_t40": steps.get("3_fila_solo_en_el_pr"),
                  "real_frontend5_e2e_exam_retry": pick("2_pedido", "exam_retry"),
                  "real_frontend5_e2e_parity": pick("5_reanclaje", "parity_t40_draft_policy_c"),
                  "real_frontend5_e2e_reanchor_policy_c": pick("5_reanclaje", "policy_c_paths"),
                  "real_frontend5_e2e_next_attempt": pick("6_T32_intentos", "next_attempt")},
                 sort_keys=True))
"""


# CHG-0928 (H3): the real attempt proofs of the runs the owner row gives back,
# read with the job's read-only token by the Worker's own proof reader.
PROOF_PROBE = r"""
import json, os, sys
from pathlib import Path
root = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root), str(root / "pilot/worker_v08")]
from pilot.orchestrator import exam_withdrawal as ew
if not hasattr(ew, "charged_proofs_for"):
    print(json.dumps({"real_frontend5_charged_proofs": "ABSENT"}))
    raise SystemExit(0)
try:
    ew.charged_proofs_for(root, "req1226frontend5", ew.github_proof_fetch(
        ROUTE_REPO, os.environ.get("GH_TOKEN")))
    verdict = "OK"
except ValueError as exc:
    verdict = str(exc)
print(json.dumps({"real_frontend5_charged_proofs": verdict}))
"""

# The probes run in a separate interpreter on the clone: they get the route's
# repository in their first line, not by importing route_identity there.
_PROBE_IDENTITY = f"ROUTE_REPO = {route_identity.ROUTE_REPO!r}\n"
E2E_PROBE = _PROBE_IDENTITY + E2E_PROBE
PROOF_PROBE = _PROBE_IDENTITY + PROOF_PROBE


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


SECOND_TASK, SECOND_REQUEST = "req1226frontend5", "req-1226"


def registrations_root(repo: Path) -> Path:
    """The clone's configured registrations folder (its own storage config,
    the same one its probes and the Worker read)."""
    code = ("import sys; from pathlib import Path; sys.path[:0] = [sys.argv[1]]\n"
            "from pilot.config.project_config import storage_path\n"
            "print(storage_path('registrations_root', root=Path(sys.argv[1])))")
    out = subprocess.run([sys.executable, "-c", code, str(repo)], cwd=repo, check=True,
                         capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    return Path(out.stdout.strip().splitlines()[-1])


def second_row(repo: Path) -> bool:
    """CHG-0932: commit a SYNTHETIC second owner row in the throwaway clone
    ``repo`` for the exam the registration binds now, once a first
    replacement is on it (its T32 record exists) and main has no row for that
    exam yet. Public files only (registry, registration hash, T32 record):
    no exam is read. False when the state does not apply."""
    registry = repo / "pilot/registry/exam_withdrawals.json"
    registration = registrations_root(repo) / (SECOND_TASK + ".json")
    defect = repo / "pilot/worker_v08/examiner_defects" / (SECOND_TASK + ".json")
    if not (registry.is_file() and registration.is_file() and defect.is_file()):
        return False
    data = json.loads(registry.read_text("utf-8"))
    bound = json.loads(registration.read_text("utf-8")).get("holdout_sha256")
    rows = [r for r in data.get("withdrawals", []) if r.get("task") == SECOND_TASK]
    if not rows or any(r.get("holdout_sha256") == bound for r in rows):
        return False
    data["withdrawals"].append({
        "task": SECOND_TASK, "request": SECOND_REQUEST, "holdout_sha256": bound,
        "cause": "EXAMEN_NO_DERIVABLE", "decision_chg": "CHG-0998", "approved_by": "owner",
        "approved_on": "2026-12-11",
        "evidence": {"t40_run": None, "ficha_gaps": rows[-1]["evidence"]["ficha_gaps"],
                     "summary": "Ensayo sintético del segundo reemplazo."},
        "charged_runs": [{"run_id": 990000001, "proposal_commit_sha": "1" * 40, "task_pack_sha256": "c" * 64},
                         {"run_id": 990000002, "proposal_commit_sha": "2" * 40, "task_pack_sha256": "c" * 64}]})
    registry.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", "utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=R", "-c", "user.email=r@example.invalid", "commit", "-q",
        "-m", "ensayo: segunda fila sintética del owner")
    return True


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
               if not k.startswith(("GH_", "GITHUB_", "ACTIONS_", "PILOT_", "LF_GH_"))}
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
        # CHG-0928: the end-to-end run on a fresh throwaway clone of the side.
        repo2 = work / "repo-e2e"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo2)],
                       check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        git(repo2, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
        # H3 only: the read-only token reaches this probe, never the others.
        token_env = dict(env, GH_TOKEN=os.environ.get("GH_TOKEN", ""))
        proofs = subprocess.run([sys.executable, "-c", PROOF_PROBE, str(repo2)],
                                cwd=repo2, env=token_env, capture_output=True, text=True,
                                timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        try:
            facts.update(json.loads(proofs.stdout.strip().splitlines()[-1]))
        except (ValueError, IndexError):
            facts["real_frontend5_charged_proofs"] = "ERROR:" + (proofs.stderr or "")[-200:]
        e2e = subprocess.run([sys.executable, "-c", E2E_PROBE, str(repo2)],
                             cwd=repo2, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                             stdin=subprocess.DEVNULL)
        try:
            facts.update(json.loads(e2e.stdout.strip().splitlines()[-1]))
        except (ValueError, IndexError):
            facts["real_frontend5_e2e"] = {"error": (e2e.stderr or "")[-400:]}
        shutil.rmtree(repo2, ignore_errors=True)
        # CHG-0932: the second replacement, end to end, with a synthetic second row.
        repo3 = work / "repo-second"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo3)],
                       check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        git(repo3, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
        if second_row(repo3):
            second = subprocess.run([sys.executable, "-c", E2E_PROBE, str(repo3)],
                                    cwd=repo3, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                                    stdin=subprocess.DEVNULL)
            try:
                found = json.loads(second.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                found = {"real_frontend5_e2e": {"error": (second.stderr or "")[-400:]}}
            facts.update({"second" + key[len("real"):]: value for key, value in found.items()})
        else:
            facts["second_frontend5_e2e_reached"] = "NOT_APPLICABLE"
        shutil.rmtree(repo3, ignore_errors=True)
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
