#!/usr/bin/env python3
"""CHG-0984: rehearse, end to end and on the real request, the whole path of a
registration variant (req1364frontend22, the lot req1364frontend2 of req-1364
re-planned by CHG-0979), with the side's own code.

    variant_path_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side; everything runs in a disposable clone of it
(``tree_clean`` checks the tree was not touched). GitHub is only read, with the
job's read-only token; every write (issue, PR, dispatch) is recorded, never
sent. The exam, the reference and the mutant are SYNTHETIC
(pilot/rehearsal/fixtures/variant_path: one browser case on /saly-login,
derived from the ficha's email label); the real exam of the task is never read
(rule 4). "age" is a copy (no cryptography, no key), as in exam-withdrawal.

Steps, in the order the variant goes through them; the run stops at the first
step that fails (``stopped_at``) and says how far it got (``reached``):

  1_cola            examiner queue: the #1380 request (CP3.6 key) with
                    exam-retry is pending; with examiner-working, in flight
  2_brief           examiner brief: the four pages, the variant's identity
  3_publicacion     publish_exam up to the encryption: lifecycle_guard (task ->
                    request, request open, read), the CHG-0961 reference gate
                    (T7/T8 with the registration the route will write),
                    rehearse() (lint, trace, derivation, scope, environment,
                    visible commands, exam with reference and mutant, budget)
                    and the T40 derivation on the reference package
  4_examen_en_main  the exam PR's request scope (request_ids_for_pr, Train)
  5_registro        CP3.6 on req-1364 with the exam on main: admission and
                    the real registration of the variant (prepare_native_lot),
                    the draft recorded
  6_registro_T40    the registration's T40 (exam_rehearsal.rehearse): its
                    request, CHG-0961 gate and derivation; the reference run
                    itself is stubbed (it already ran in step 3)
  7_lote_bloqueado  the Worker's blocked-lot gate for the variant: open, and
                    refused when the request is BLOCKED on SOL-001 (clone only)
  8_arranque_worker the Worker's request gate (read) and the attempt history
                    (real Worker runs, read): the variant starts at attempt 1
  9_playwright      the Worker's visible suite: a case marked for the lot's
                    task is required when the variant runs
  10_retiro_E2      Policy C on an E2 retire of the variant's exam: the lot is
                    resolved (the verdict is the retire's own rule)

Notes (not part of the path): ``nota_t40_fallido_variante`` is what CP3.6 does
today when the variant's registration draft fails its T40 (proposal of
CHG-0984, not built). ``light`` runs skip the environment-bound parts of step
3 (local iteration only; the rehearsal job never sets it).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = "paulozterra/lf-programming-sandbox"
REQUEST, LOT, LOT_TASK, VARIANT = "req-1364", "SOL-001", "req1364frontend2", "req1364frontend22"
DEPENDENCY = "SOL-002"
FIXTURES = Path(__file__).resolve().with_name("fixtures") / "variant_path"
LF_PYTHON = "/usr/local/bin/lf-python"
KEY = "AGE-SECRET-KEY-1SYNTHETICREHEARSALKEYNOTAREALKEY"
LIGHT = os.environ.get("VARIANT_PATH_LIGHT") == "1"


# Flat facts for the self-test expectations: fact -> (step, key in that step).
SUMMARY = {
    "cola_exam_retry": ("1_cola", "exam_retry"),
    "cola_examiner_working": ("1_cola", "examiner_working"),
    "brief_status": ("2_brief", "status"),
    "brief_write_paths": ("2_brief", "write_paths"),
    "publicacion_status": ("3_publicacion", "status"),
    "publicacion_request_for_task": ("3_publicacion", "request_for_task"),
    "publicacion_reference_gates": ("3_publicacion", "reference_gates"),
    "publicacion_mutants_killed": ("3_publicacion", "mutants_killed"),
    "examen_train_scope": ("4_examen_en_main", "train_scope"),
    "registro_sweep": ("5_registro", "sweep"),
    "registro_template_path": ("5_registro", "template_path"),
    "registro_t40": ("6_registro_T40", "t40"),
    "registro_t40_request": ("6_registro_T40", "request_for_task"),
    "lote_abierto": ("7_lote_bloqueado", "open"),
    "lote_bloqueado": ("7_lote_bloqueado", "blocked"),
    "worker_request_gate": ("8_arranque_worker", "request_gate"),
    "worker_attempt": ("8_arranque_worker", "attempt"),
    "playwright_lot": ("9_playwright", "lot_of_task"),
    "playwright_case_when_variant_runs": ("9_playwright", "case_of_lot_task_when_variant_runs"),
    "retiro_policy_c": ("10_retiro_E2", "policy_c"),
}


class Stop(Exception):
    pass


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=R", "-c", "user.email=r@example.invalid", "commit", "-q",
        "--allow-empty", "-m", message)
    # What the rehearsal commits stands for what the Train integrated: main.
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def clone(tree: Path, dest: Path) -> Path:
    subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(tree), str(dest)],
                   check=True, capture_output=True, timeout=300)
    git(dest, "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach",
        git(tree, "rev-parse", "HEAD"))
    git(dest, "remote", "set-url", "origin", f"https://github.com/{REPO}.git")
    # The identity chain-lots.yml configures before CP3.6 commits a registration
    # (the clone's own config: the runner has no global one).
    git(dest, "config", "user.name", "github-actions[bot]")
    git(dest, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    # CP3.6 diffs registrations against origin/main: the clone's main is the side.
    git(dest, "update-ref", "refs/remotes/origin/main", "HEAD")
    return dest


class Path_:
    """Ordered steps with stop-at-first-failure, as exam-withdrawal's e2e."""

    def __init__(self):
        self.steps, self.reached, self.stopped_at = {}, None, None

    def done(self, name, ok, **facts):
        self.steps[name] = {"ok": bool(ok), **facts}
        if not ok:
            self.stopped_at = name
            raise Stop()
        self.reached = name


def code(exc: BaseException) -> str:
    return (str(exc).splitlines() or [type(exc).__name__])[0][:160] or type(exc).__name__


def folder(work: Path) -> Path:
    """The request's folder on the clone (the project's storage, T54)."""
    from pilot.config.project_config import storage_path
    return storage_path("requests_root", root=work) / REQUEST


def lot_row(work: Path) -> dict:
    lots = json.loads((folder(work) / "lots.json").read_text("utf-8"))["lots"]
    return next(lot for lot in lots if lot["id"] == LOT)


def issue(key: str, lot: dict, labels: list[str]) -> dict:
    body = ("Solicitud automática de examen independiente (T4).\n\n"
            f"- Pedido: `{REQUEST}`\n- Lote: `{LOT}`\n- Task ID: `{VARIANT}`\n"
            f"- Rutas de escritura: `{json.dumps(lot['write_paths'])}`\n"
            f"- REQ: `{json.dumps(lot['requirement_ids'])}`\n\n"
            f"<!-- LF_EXAM_REQUEST_TASK:{VARIANT} -->\n<!-- {key} -->\n")
    return {"number": 1380, "state": "open", "title": f"EXAM_REQUEST: {VARIANT}",
            "user": {"login": "github-actions[bot]"}, "labels": [{"name": n} for n in labels],
            "body": body}


# --------------------------------------------------------------------- steps

def step_queue(p: Path_, work: Path, ctx: dict) -> None:
    from pilot.orchestrator import chain_lots as cl, examiner_queue as eq
    plan = json.loads((folder(work) / "chain_plan.json").read_text("utf-8"))
    binding = next(b for b in plan["bindings"] if b["task_name"] == LOT_TASK)
    chosen = dict(binding, task_name=VARIANT, original_task_name=LOT_TASK, lot_id=LOT, area="FRONTEND")
    metadata = Path(chosen["holdout_metadata_path"])
    chosen["holdout_metadata_path"] = str(metadata.with_name(VARIANT + metadata.suffix))
    ctx["chosen"] = chosen
    key = cl.exam_key(REQUEST, chosen)
    lot = lot_row(work)
    ctx["lot"] = lot

    def bucket(labels):
        queue = eq.build_queue([issue(key, lot, labels)], [], root=work)
        return [name for name in ("pending", "blocked", "in_flight", "stale")
                if any(row["task"] == VARIANT for row in queue[name])]

    retry = bucket(["exam-request", "exam-retry"])
    working = bucket(["exam-request", "examiner-working"])
    p.done("1_cola", retry == ["pending"], key_version=key.rsplit(":", 1)[1][:12], exam_retry=retry,
           examiner_working=working)


def step_brief(p: Path_, work: Path, ctx: dict) -> None:
    from pilot.orchestrator import examiner_brief
    lot = ctx["lot"]
    try:
        brief = examiner_brief.build_brief(work, REQUEST, VARIANT, lot["write_paths"],
                                           lot["requirement_ids"], issue=1380)
    except Exception as exc:
        p.done("2_brief", False, status=code(exc))
    pages = sorted(brief["write_paths"])
    p.done("2_brief", brief["task"] == VARIANT and pages == sorted(lot["write_paths"]),
           status="EXAMINER_BRIEF_READY", task=brief["task"], write_paths=pages,
           branch=brief["publish"]["branch"], rules=len(brief["rules"]),
           rules_without_text=brief["rules_without_text"])


def step_publish(p: Path_, work: Path, scratch: Path, tmp: Path, ctx: dict) -> None:
    """publish_exam.main() itself, on the clone (its ROOT), with the synthetic
    exam: lifecycle_guard (read), CHG-0961 gates, rehearse(), the T40
    derivation on the reference package, and the files it writes. Only the
    encryption is replaced: "age" copies (no key exists here)."""
    import io
    from contextlib import redirect_stdout
    from pilot.orchestrator import publish_exam as pe
    reference = tmp / "ref"
    shutil.copytree(FIXTURES / "ref", reference)
    python = LF_PYTHON if Path(LF_PYTHON).exists() else sys.executable
    argv = ["publish_exam.py", "--task", VARIANT, "--request", REQUEST,
            "--script", str(FIXTURES / "exam.py"), "--trace", str(FIXTURES / "trace.json"),
            "--family", ctx["lot"]["area"].lower(), "--version", "v1", "--timeout", "600",
            "--worktree", str(scratch), "--reference", str(reference),
            "--mutants", str(FIXTURES / "mut"), "--python", python,
            "--derived-from", "ensayo sintético CHG-0984 (no es un examen)"]
    seen = {}

    def copy_encrypt(raw, recipient, identity, out):
        out.write_bytes(raw)
        seen[out.name] = hashlib.sha256(raw).hexdigest()

    real_gates, real_package = pe.check_reference_gates, pe.check_reference_package
    gates = []
    stubs = [patch.object(sys, "argv", argv), patch.object(pe, "encrypt_roundtrip", side_effect=copy_encrypt),
             patch.object(pe, "check_reference_gates",
                          side_effect=lambda *a: (real_gates(*a), gates.append("T7_T8")) and None),
             patch.object(pe, "check_reference_package",
                          side_effect=lambda *a: (real_package(*a), gates.append("T40_derivation")) and None)]
    if LIGHT:
        stubs += [patch.object(pe, "environment_doctor", return_value=None),
                  patch.object(pe, "visible_preflight", return_value=0),
                  patch.object(pe, "exercise_v2",
                               return_value={"results": [{}, {}], "reference_seconds": 0}),
                  patch.object(pe, "time_budget", return_value=None)]
    from pilot.orchestrator.request_lifecycle import request_for_task
    try:
        owner = request_for_task(VARIANT, root=pe.ROOT, registered=False)
    except Exception as exc:
        owner = code(exc)
    out = io.StringIO()
    for s in stubs:
        s.start()
    try:
        with redirect_stdout(out):
            rc = pe.main()
    finally:
        for s in stubs:
            s.stop()
    lines = out.getvalue().strip().splitlines() or [""]
    try:
        result = json.loads(lines[-1])
    except ValueError:
        result = {"status": lines[-1][:200]}
    ctx["published"] = sorted(seen)
    p.done("3_publicacion", rc == 0 and result.get("status") == "EXAM_READY_TO_PUBLISH",
           status=result.get("status"), request_for_task=owner, reference_gates=gates,
           mutants_killed=result.get("mutants_killed"), files_written=sorted(seen), light=LIGHT)


def step_exam_on_main(p: Path_, work: Path, ctx: dict) -> None:
    from pilot.orchestrator.request_lifecycle import request_ids_for_pr
    paths = sorted(git(work, "status", "--porcelain", "--untracked-files=all").replace("?? ", "")
                   .split())
    commit(work, f"exam({VARIANT}): examen sintético (ensayo CHG-0984)")
    try:
        scope = sorted(request_ids_for_pr(f"exam/{VARIANT}", paths, root=work))
    except Exception as exc:
        scope = code(exc)
    p.done("4_examen_en_main", scope == [REQUEST], train_scope=scope, paths=paths)


def sweep(work: Path, ctx: dict, *, pending=False, extra=()):
    from pilot.orchestrator import chain_lots as cl
    calls, drafted = [], {}
    real_run = cl.run

    def fake_run(*argv, **kw):
        if argv[:2] == ("gh", "api") and len(argv) == 3:
            return real_run(*argv, **kw)          # a read (the job's read-only token)
        if argv and argv[0] == "gh":
            calls.append(list(argv))
            return "[]" if "list" in argv else ""
        if argv[:2] == ("git", "ls-remote"):
            return ""
        if argv[:2] in (("git", "push"), ("git", "fetch")):
            raise RuntimeError("REHEARSAL_NO_REMOTE")
        return real_run(*argv, **kw)

    def fake_draft(where, branch, request, paths, reason, title, **_):
        drafted.update(branch=branch, files={q: (where / q).read_bytes() for q in paths})
        return {"draft_pr": "RECORDED"}

    plans = [r for r in cl.plans() if r[0] == REQUEST]
    _, lots, state, bindings = plans[0]
    stubs = {"_s2_integrated": [], "s2_lot_verdicts": [], "close_orphan_variant_exam_requests": [],
             "complete_registered_exam_requests": [], "request_all_lot_exams": [],
             "failed_lots": {}, "open_integration_branches": [], "pending_draft": pending,
             "close_failed_old_registration_drafts": [], "listed_exam_requests": [],
             "exam_notice": None, "signal_exam_retry": "RECORDED", "require_green_base": None,
             "publish_registered_page_refresh": None}
    ps = [patch.object(cl, k, return_value=v) for k, v in stubs.items() if hasattr(cl, k)]
    ps += [patch.object(cl, "run", side_effect=fake_run),
           patch.object(cl, "draft", side_effect=fake_draft), *extra]
    for s in ps:
        s.start()
    try:
        cl._EXAM_RUN_CACHE.clear()
        head = git(work, "rev-parse", "HEAD")
        history = cl.first_parent_merges(REQUEST, root=work)   # CP3.6's own (reads PRs)
        res = cl.process_one_plan(REQUEST, lots, state, bindings, head, "TRAIN", True, None, None,
                                  history)
    finally:
        for s in ps:
            s.stop()
    rows = [o for o in res if o.get("lot_id") == LOT or o.get("task") in (LOT_TASK, VARIANT)]
    ctx["sweep_all"] = [{k: o.get(k) for k in ("lot_id", "task", "status", "reason_code") if o.get(k)}
                        for o in res]
    return rows, drafted, calls


def step_registration(p: Path_, work: Path, ctx: dict) -> None:
    from pilot.orchestrator.pending_plan_refresh import registered_pages
    current, derived = registered_pages(work, REQUEST, LOT)
    rows, drafted, calls = sweep(work, ctx)
    statuses = [str(o.get("reason_code") or o.get("status")) for o in rows]
    tasks = [o.get("task") for o in rows]
    from pilot.config.project_config import storage_path
    registration = (storage_path("registrations_root", root=work) / f"{VARIANT}.json").relative_to(work).as_posix()
    files = sorted(drafted.get("files", {}))
    ok = statuses == ["DRAFT_PREPARED"] and tasks == [VARIANT] and registration in files
    if ok:
        # Note (proposal of CHG-0984, not built): the same sweep while that
        # draft is open and its T40 failed, before it reaches main.
        try:
            ctx["note"] = note_failed_t40(work, ctx)
        except Exception as exc:
            ctx["note"] = "ERROR:" + code(exc)
        for rel, raw in drafted["files"].items():
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            (work / rel).write_bytes(raw)
        commit(work, f"native registration {VARIANT} (ensayo CHG-0984)")
        record = json.loads((work / registration).read_text("utf-8"))
        ctx["registration"] = record
    p.done("5_registro", ok, sweep=statuses, task=tasks, branch=drafted.get("branch"),
           files=files, pages_current_equal_derived=current == derived,
           template_path=(ctx.get("registration") or {}).get("template_path"),
           writes_recorded=len(calls), sweep_all=ctx.get("sweep_all"))


def fake_age(tmp: Path) -> str:
    path = tmp / "age"
    path.write_text("#!/usr/bin/env python3\nimport shutil, sys\na = sys.argv\n"
                    "shutil.copyfile(a[-1], a[a.index('--output') + 1])\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def step_registration_t40(p: Path_, work: Path, tmp: Path) -> None:
    from pilot.worker_v08 import exam_rehearsal as rh
    import native_exam_control as c
    import programming_agent_runner.worker_oracle as wo
    from pilot.orchestrator.request_lifecycle import request_for_task
    control = tmp / "control-main"
    git(work, "worktree", "add", "-q", "--detach", str(control), "HEAD~1")
    owner = request_for_task(VARIANT, root=work)
    saved = list(sys.path)
    ps = [patch.object(c, "run_reference", return_value={"status": "PASS", "reason": "STUB"}),
          patch.object(wo, "load_hidden_oracle", return_value=object())]
    for s in ps:
        s.start()
    try:
        verdict = rh.rehearse(control, work, VARIANT, tmp / "private-t40", fake_age(tmp), KEY)
    except Exception as exc:
        verdict = "ERROR:" + code(exc)
    finally:
        sys.path[:] = saved
        for s in ps:
            s.stop()
    selection = rh.changed_tasks(work, "HEAD~1") if hasattr(rh, "changed_tasks") else None
    p.done("6_registro_T40", owner == REQUEST and str(verdict).startswith("REHEARSAL_PASS"),
           request_for_task=owner, t40=verdict, t40_selection=selection, reference_run="STUB")


class Recorder:
    def __init__(self):
        self.posts = []

    def api(self, method, path, body=None):
        if method == "GET":
            return {"number": int(path.rsplit("/", 1)[1]), "state": "open"}
        self.posts.append(body)
        return {}

    def pages(self, path):
        return []


def lot_gate(work: Path) -> tuple[str, int]:
    import io
    from contextlib import redirect_stderr, redirect_stdout
    from pilot.orchestrator import blocked_lot
    recorder = Recorder()
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = blocked_lot.main(["--control", str(work), "--task", VARIANT, "--sha", "f" * 40,
                               "--notify", "worker"], api=recorder)
    result = "REQUEST_LOT_OPEN_VERIFIED" if rc == 0 else (err.getvalue().strip().splitlines() or ["?"])[-1]
    return result, len(recorder.posts)


def step_blocked_lot(p: Path_, work: Path) -> None:
    open_gate, _ = lot_gate(work)
    state_path = folder(work) / "state.json"
    before = state_path.read_bytes()
    state = json.loads(before)
    state.update(stage="BLOCKED", reason_code="OWNER_DECISION_BLOCKED", blocked_lot_ids=[LOT])
    state_path.write_text(json.dumps(state), "utf-8")
    try:
        blocked_gate, notices = lot_gate(work)
    finally:
        state_path.write_bytes(before)
    p.done("7_lote_bloqueado", open_gate == "REQUEST_LOT_OPEN_VERIFIED"
           and blocked_gate.startswith("REQUEST_LOT_BLOCKED:"),
           open=open_gate, blocked=blocked_gate, notices_recorded=notices)


def step_worker_start(p: Path_, work: Path, tmp: Path, token: str) -> None:
    import native_run_history as h
    import request_lifecycle_gate
    try:
        request_lifecycle_gate.recheck(work, VARIANT)
        gate = "REQUEST_OPEN_VERIFIED"
    except Exception as exc:
        gate = code(exc)
    runs, total = [], None
    for page in range(1, 11):
        obj = h._api(REPO, token, f"actions/workflows/worker-native.yml/runs?per_page=100&page={page}")
        total = obj.get("total_count", 0)
        runs.extend(obj.get("workflow_runs", []))
        if len(runs) >= total:
            break
    current = {"id": 99999999999, "event": "workflow_run", "head_branch": "main", "run_attempt": 1,
               "status": "in_progress", "conclusion": None, "name": "x",
               "display_title": f"lf-native-auto-lf/native-proposal/{VARIANT}-" + "f" * 40}
    listed = runs + [current]
    real_api = h._api

    def api(repository, tok, route):
        if route.startswith("actions/workflows/worker-native.yml/runs"):
            return {"total_count": len(listed), "workflow_runs": listed if "page=1" in route else []}
        return real_api(repository, tok, route)

    with patch.object(h, "_api", side_effect=api):
        try:
            attempt = h.admit_attempt(repository=REPO, token=token, task=VARIANT, attempt=None,
                                      run_id=current["id"], run_attempt=1, sha="f" * 40,
                                      output=tmp / "history.json", event="workflow_run",
                                      proposal_branch=f"lf/native-proposal/{VARIANT}")
        except Exception as exc:
            attempt = code(exc)
    p.done("8_arranque_worker", gate == "REQUEST_OPEN_VERIFIED" and attempt == 1,
           request_gate=gate, attempt=attempt, worker_runs_read=len(runs))


def step_playwright(p: Path_, work: Path) -> None:
    from pilot.worker_v08 import playwright_gate as pg
    lot = pg.lot_of_task(work, VARIANT)
    case = {"id": "lot-case", "pending_lot": LOT_TASK}
    own = pg.pending_reason(case, ("task", VARIANT), work)
    main_suite = pg.pending_reason(case, ("main", None), work)
    p.done("9_playwright", lot == (REQUEST, LOT) and own is None,
           lot_of_task=list(lot) if lot else None, case_of_lot_task_when_variant_runs=own,
           same_case_on_main=main_suite)


def step_retire(p: Path_, work: Path) -> None:
    import auto_integrate as ai

    class API:
        def pages(self, path, field):
            if path.endswith("/files"):
                return [{"status": "removed"}] * 3
            return []

        def request(self, method, path):
            return []

    paths = [f"pilot/holdouts/{VARIANT}.oracle.json.age", f"pilot/holdouts/{VARIANT}.reference.json.age",
             (folder(work) / "claude_meta" / f"{VARIANT}.json").relative_to(work).as_posix()]
    pr = {"head": {"ref": f"lf/exam-retire/{VARIANT}-" + "a" * 12}}
    try:
        with patch.object(ai, "__file__", str(work / "pilot/auto_integrate.py")), \
                patch.object(sys, "path", list(sys.path)):
            ai.verify_exam_retire(API(), 1, pr, paths)
        verdict = "ACCEPTED"
    except BaseException as exc:
        verdict = code(exc)
    p.done("10_retiro_E2", verdict != "EXAM_RETIRE_LOT_UNRESOLVED", policy_c=verdict)


def note_failed_t40(work: Path, ctx: dict) -> str:
    """What CP3.6 does today when the variant's registration draft is open and
    failed its T40: the E2 retire step only runs for candidate == lot task."""
    from pilot.orchestrator import chain_lots as cl
    seen = []
    extra = [patch.object(cl, "rehearsal_retire_step",
                          side_effect=lambda *a, **k: seen.append(a[1]) or {"status": "RETIRE_RECORDED"})]
    rows, _, _ = sweep(work, ctx, pending=True, extra=extra)
    return ",".join(str(o.get("reason_code") or o.get("status")) for o in rows) + (
        ";retire_step_called" if seen else ";retire_step_not_called")


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    facts: dict = {"writes_sent": 0, "light": LIGHT}
    status = "REHEARSAL_VARIANT_PATH_DONE"
    before = git(tree, "status", "--porcelain")
    path = Path_()
    tmp = Path(tempfile.mkdtemp(prefix="lf-variant-path-"))
    try:
        token = os.environ.get("GH_TOKEN", "")
        if not token:
            raise RuntimeError("REHEARSAL_VARIANT_PATH_TOKEN_MISSING")
        os.environ.setdefault("GITHUB_REPOSITORY", REPO)
        work = clone(tree, tmp / "work")
        scratch = clone(tree, tmp / "main")
        os.chdir(work)
        for sub in ("vendor/programming-agent/src", "pilot/worker_v08", "pilot/orchestrator", "pilot", ""):
            sys.path.insert(0, str(work / sub) if sub else str(work))
        facts["variant_resolver"] = "PRESENT" if "def variant_binding" in (
            work / "pilot/orchestrator/lot_recovery.py").read_text("utf-8") else "ABSENT"
        ctx: dict = {}
        try:
            step_queue(path, work, ctx)
            step_brief(path, work, ctx)
            step_publish(path, work, scratch, tmp, ctx)
            step_exam_on_main(path, work, ctx)
            step_registration(path, work, ctx)
            step_registration_t40(path, work, tmp)
            step_blocked_lot(path, work)
            step_worker_start(path, work, tmp, token)
            step_playwright(path, work)
            step_retire(path, work)
        except Stop:
            pass
        if "note" in ctx:
            facts["nota_t40_fallido_variante"] = ctx["note"]
    except Exception as exc:
        status = "REHEARSAL_VARIANT_PATH_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-3000:]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    facts.update(reached=path.reached, stopped_at=path.stopped_at)
    for name, row in path.steps.items():
        facts[name] = row
    for fact, (step, key) in SUMMARY.items():
        facts[fact] = (path.steps.get(step) or {}).get(key)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False, sort_keys=True,
                              indent=1, default=str) + "\n", "utf-8")
    print(json.dumps({"status": status, "reached": path.reached, "stopped_at": path.stopped_at},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
