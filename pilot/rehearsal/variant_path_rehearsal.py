#!/usr/bin/env python3
"""CHG-0984 and CHG-0983: rehearse, end to end and on the real request, the whole path of a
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

CHG-0983, from main with the exam and before the registration (step 5), the
variant's registration draft fails its T40 (synthetic PR, checks and verdict
line; the real rules read them):

  11_T40_fallido    CP3.6: the real rehearsal_retire_step on the variant and
                    retire_stale_exam (branch, commit with its cause, draft
                    closed, comment on #1380, CI dispatch; all recorded)
  12_vigilante      the CHG-0965 watcher (exam-rehearsal-retire.yml's handler)
                    dispatches the sweep and resolves on the retire PR
  13_politica_C     Policy C accepts the retire on trusted main
  14_retiro_integrado the Train's request scope; merged, the exam is retired
                    and the variant (not the lot task) spent one retire
  15_examen_pedido_de_nuevo the next sweep: EXAMEN_PENDIENTE on #1380 and the
                    real exam-retry signal (recorded)
  16_cola_reintento the examiner queue takes #1380 with exam-retry
  17_presupuesto    the same cause stops the loop; another cause retires
  18_registro_con_examen_nuevo the new exam on main: the variant's
                    registration is prepared on it (its holdout sha)

``light`` runs skip the environment-bound parts of step 3 (local iteration
only; the rehearsal job never sets it).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)
from types import SimpleNamespace
from unittest.mock import patch

REPO = route_identity.ROUTE_REPO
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
    # CHG-0983: the variant's registration draft fails its T40
    "t40_fallido_sweep": ("11_T40_fallido", "sweep"),
    "t40_fallido_retire_step": ("11_T40_fallido", "retire_step_task"),
    "t40_fallido_deleted": ("11_T40_fallido", "deleted"),
    "t40_fallido_trailer": ("11_T40_fallido", "trailer"),
    "t40_fallido_closed_draft": ("11_T40_fallido", "closed_draft"),
    "t40_fallido_comment": ("11_T40_fallido", "commented_issue"),
    "t40_fallido_ci": ("11_T40_fallido", "ci_dispatch"),
    "vigilante_status": ("12_vigilante", "status"),
    "vigilante_resolution": ("12_vigilante", "resolution"),
    "retiro_variante_policy_c": ("13_politica_C", "policy_c"),
    "retiro_train_scope": ("14_retiro_integrado", "train_scope"),
    "retiro_count_variant": ("14_retiro_integrado", "variant_retire_count"),
    "retiro_count_lot": ("14_retiro_integrado", "lot_task_retire_count"),
    "pedido_de_nuevo_sweep": ("15_examen_pedido_de_nuevo", "sweep"),
    "pedido_de_nuevo_exam_retry": ("15_examen_pedido_de_nuevo", "exam_retry"),
    "pedido_de_nuevo_label": ("15_examen_pedido_de_nuevo", "labelled"),
    "cola_reintento": ("16_cola_reintento", "exam_retry"),
    "presupuesto_misma_causa": ("17_presupuesto", "same_cause"),
    "presupuesto_otra_causa": ("17_presupuesto", "other_cause"),
    "registro_nuevo_sweep": ("18_registro_con_examen_nuevo", "sweep"),
    "registro_nuevo_ligado": ("18_registro_con_examen_nuevo", "bound_to_new_exam"),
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
    git(dest, "config", "user.name", route_identity.ACTIONS_BOT)
    git(dest, "config", "user.email", f"41898282+{route_identity.ACTIONS_BOT}@users.noreply.github.com")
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
            "user": {"login": route_identity.ACTIONS_BOT}, "labels": [{"name": n} for n in labels],
            "body": body}


# --------------------------------------------------------------------- steps

def freeze_request_state(today: list) -> None:
    """The case stands for 15/12/2026, before the variant's exam, when req-1364
    was open; the request closed afterwards (15/12, 23:06Z, #1390). Every
    lifecycle read of req-1364 still runs for real and its answer today is
    recorded (``request_state_today``), but the rehearsal answers OPEN, as it
    was then. Patched in the clone's request_lifecycle (package and flat
    module) before anything imports request_state by name; any other request
    is answered for real."""
    import importlib
    # CHG-1011: the closed request is read for real once per rehearsal, not
    # on every lookup; each later lookup records that same answer.
    answer: list = []
    for name in ("pilot.orchestrator.request_lifecycle", "request_lifecycle"):
        module = importlib.import_module(name)
        real = module.request_state

        def frozen(request, api, *args, _real=real, _module=module, **kwargs):
            if request != REQUEST:
                return _real(request, api, *args, **kwargs)
            if not answer:
                try:
                    answer.append(_real(request, api, *args, **kwargs))
                except Exception as exc:
                    answer.append(code(exc))
            today.append(answer[0])
            return _module.OPEN

        module.request_state = frozen


def case_moment(tree: Path) -> str:
    """The commit time of the side (UTC, GitHub's format): the moment the case
    stands for. Worker runs created later are not history yet."""
    stamp = int(git(tree, "show", "-s", "--format=%ct", "HEAD").strip())
    import datetime as dt
    return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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

    ctx["issue"] = lambda labels: issue(key, lot, labels)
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


def sweep(work: Path, ctx: dict, *, pending=False, extra=(), reads=None, open_prs=None,
          real=(), values=None):
    """One CP3.6 sweep on the clone. GitHub is read for real except the paths
    in ``reads`` (synthetic ``gh api`` answers) and ``open_prs`` (the open PR
    list); every write is recorded, never sent (a push too). ``real`` names
    functions run for real instead of stubbed; ``values`` overrides stubs."""
    from pilot.orchestrator import chain_lots as cl
    calls, drafted = [], {}
    real_run = cl.run
    reads = reads or {}
    prefix = f"repos/{REPO}/"

    def fake_run(*argv, **kw):
        if argv[:2] == ("gh", "api") and len(argv) == 3:
            path = argv[2][len(prefix):] if argv[2].startswith(prefix) else None
            if path in reads:
                return reads[path]                # synthetic public metadata
            return real_run(*argv, **kw)          # a read (the job's read-only token)
        if argv[:3] == ("gh", "pr", "list") and open_prs is not None and "--head" not in argv:
            return json.dumps(open_prs)
        if argv and argv[0] == "gh":
            calls.append(list(argv))
            return "[]" if "list" in argv else ""
        if argv[:2] == ("git", "ls-remote"):
            if "refs/heads/main" in argv:          # the retire's "main did not move"
                return git(work, "rev-parse", "HEAD") + "\trefs/heads/main"
            return ""
        if argv[:2] == ("git", "push"):
            calls.append(list(argv))              # recorded, never sent
            return ""
        if argv[:2] == ("git", "fetch"):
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
             "publish_registered_page_refresh": None, **(values or {})}
    overridden = {e.attribute for e in extra if hasattr(e, "attribute")}
    ps = [patch.object(cl, k, return_value=v) for k, v in stubs.items()
          if hasattr(cl, k) and k not in real and k not in overridden]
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
        for s in reversed(ps):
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
        # Main with the variant's exam and before its registration: where
        # steps 11-19 (the draft's T40 fails) start.
        ctx["exam_head"] = git(work, "rev-parse", "HEAD")
        ctx["registration_path"] = registration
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


def step_worker_start(p: Path_, work: Path, tmp: Path, token: str, moment: str) -> None:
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
    # The real variant ran after this case's moment (15/12): history then.
    later = [r for r in runs if str(r.get("created_at", "")) > moment]
    runs = [r for r in runs if r not in later]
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
           request_gate=gate, attempt=attempt, worker_runs_read=len(runs),
           worker_runs_after_the_case=len(later))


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


# ------------------------------------------- CHG-0983: the draft's T40 fails

# Synthetic public metadata of the failed registration draft (never sent):
# the PR, its "rehearse" checks and the verdict line of its own job.
DRAFT_PR, RETIRE_PR, DRAFT_SHA = 990001, 990002, "e" * 40
FAILED_AT, RETIRE_AT = "2026-12-15T19:10:00Z", "2026-12-15T19:12:00Z"
CAUSE = "REHEARSAL_FAIL:ENSAYO_SINTETICO_CHG0983"
REHEARSE_JOB, TASK_JOB = 5000001, 5000002


def failed_draft(ctx: dict) -> dict:
    branch = f"lf/native-registration/{VARIANT}-{ctx['exam_head'][:12]}"
    pr = {"number": DRAFT_PR, "state": "open", "draft": True, "created_at": FAILED_AT,
          "user": {"login": route_identity.ACTIONS_BOT}, "head": {"ref": branch, "sha": DRAFT_SHA}}
    checks = [{"name": "rehearse", "status": "completed", "conclusion": "failure",
               "id": REHEARSE_JOB, "started_at": FAILED_AT},
              {"name": f"rehearse_task ({VARIANT})", "status": "completed", "conclusion": "failure",
               "id": TASK_JOB, "started_at": FAILED_AT}]
    listed = [{"number": DRAFT_PR, "headRefName": branch, "headRefOid": DRAFT_SHA, "isDraft": True,
               "author": {"login": route_identity.ACTIONS_BOT}}]
    reads = {"pulls?state=all&sort=created&direction=desc&per_page=100": json.dumps([pr]),
             f"commits/{DRAFT_SHA}/check-runs?per_page=100": json.dumps({"total_count": 2,
                                                                          "check_runs": checks}),
             f"actions/jobs/{TASK_JOB}/logs": f"{VARIANT}: {CAUSE}\n"}
    return {"branch": branch, "pr": pr, "checks": checks, "listed": listed, "reads": reads}


def at_exam_head(work: Path, ctx: dict) -> None:
    """Main as it is when the draft's T40 fails: the exam, no registration."""
    git(work, "checkout", "-q", "--detach", ctx["exam_head"])
    git(work, "update-ref", "refs/remotes/origin/main", "HEAD")


def step_failed_t40(p: Path_, work: Path, ctx: dict) -> None:
    """CP3.6 on main with the variant's draft open and its T40 failed: the
    real rehearsal_retire_step (budget, cause) and retire_stale_exam (branch,
    commit, PR, comment, CI dispatch; all recorded)."""
    from pilot.orchestrator import chain_lots as cl
    at_exam_head(work, ctx)
    draft = ctx["failed"] = failed_draft(ctx)
    seen = []
    real_step = cl.rehearsal_retire_step
    extra = [patch.object(cl, "pending_draft",
                          side_effect=lambda prefix: prefix == f"lf/native-registration/{VARIANT}-"),
             patch.object(cl, "listed_exam_requests", return_value=[ctx["issue"](["exam-request"])]),
             patch.object(cl, "rehearsal_retire_step",
                          side_effect=lambda *a: seen.append(a[1]) or real_step(*a))]
    rows, _, calls = sweep(work, ctx, extra=extra, reads=draft["reads"], open_prs=draft["listed"])
    statuses = [str(o.get("reason_code") or o.get("status")) for o in rows]
    branch = f"lf/exam-retire/{VARIANT}-{ctx['exam_head'][:12]}"
    facts = {"sweep": statuses, "retire_step_task": seen, "sweep_all": ctx.get("sweep_all")}
    retire = git(work, "rev-parse", "--verify", "-q", branch + "^{commit}") if statuses == [
        "EXAM_STALE_RETIRE_PROPOSED"] else ""
    if retire:
        deleted = sorted(git(work, "diff", "--name-only", "--diff-filter=D", ctx["exam_head"], retire)
                         .splitlines())
        changed = sorted(git(work, "diff", "--name-only", ctx["exam_head"], retire).splitlines())
        message = git(work, "log", "-1", "--format=%B", retire)
        ctx["retire"] = {"branch": branch, "sha": retire, "deleted": deleted, "message": message}
        facts.update(retire_branch=branch, deleted=deleted, only_deletions=deleted == changed,
                     trailer=[x for x in message.splitlines() if x.startswith("LF-E2-Reason:")],
                     closed_draft=[c[3] for c in calls if c[:3] == ["gh", "pr", "close"]],
                     pushed=[c[-1] for c in calls if c[:2] == ["git", "push"]],
                     pr_created=any(c[:3] == ["gh", "pr", "create"] for c in calls),
                     commented_issue=[c[3] for c in calls if c[:3] == ["gh", "issue", "comment"]],
                     ci_dispatch=[c[-1] for c in calls if c[:3] == ["gh", "workflow", "run"]])
    ok = (statuses == ["EXAM_STALE_RETIRE_PROPOSED"] and seen == [VARIANT] and bool(retire)
          and facts.get("only_deletions") and facts.get("trailer") == ["LF-E2-Reason: " + CAUSE])
    p.done("11_T40_fallido", ok, **facts)


class TriggerAPI:
    """The CHG-0965 watcher's GitHub: real reads, synthetic draft/retire PRs,
    writes recorded."""

    def __init__(self, token: str, ctx: dict, *, with_retire: bool):
        from request_failure_notify import Github
        self.real, self.ctx, self.posts = Github(token), ctx, []
        self.with_retire = with_retire

    def api(self, method, path, body=None):
        draft = self.ctx["failed"]
        if method != "GET":
            self.posts.append(path)
            return {}
        if path == "/pulls?state=all&sort=created&direction=desc&per_page=100":
            rows = [draft["pr"]]
            if self.with_retire:
                rows.insert(0, {"number": RETIRE_PR, "state": "open", "created_at": RETIRE_AT,
                                "head": {"ref": self.ctx["retire"]["branch"], "sha": "d" * 40}})
            return rows
        if path == f"/commits/{DRAFT_SHA}/check-runs?per_page=100":
            return {"total_count": 2, "check_runs": draft["checks"]}
        if path.startswith("/actions/workflows/chain-lots.yml/runs?status=queued"):
            return {"total_count": 0, "workflow_runs": []}
        if path == "/git/ref/heads/main":
            return {"object": {"sha": self.ctx["exam_head"]}}
        return self.real.api(method, path)

    def pages(self, path, *args):
        return self.real.pages(path, *args)


def step_watcher(p: Path_, work: Path, ctx: dict, token: str) -> None:
    """exam-rehearsal-retire.yml's handler on the failed rehearsal run of the
    variant's draft: it dispatches the sweep and sees the retire PR."""
    import rehearsal_retire_trigger as rrt
    from datetime import datetime, timezone
    run = {"id": 777000001, "path": rrt.REHEARSAL_PATH, "repository": {"full_name": REPO},
           "head_repository": {"full_name": REPO}, "event": "pull_request", "status": "completed",
           "conclusion": "failure", "head_sha": DRAFT_SHA, "head_branch": ctx["failed"]["branch"],
           "updated_at": FAILED_AT}
    api = TriggerAPI(token, ctx, with_retire=True)

    def no_wait(_seconds):
        raise RuntimeError("REHEARSAL_WATCHER_WOULD_WAIT")
    try:
        result = rrt.handle(api, run, now=lambda: datetime(2026, 12, 15, 19, 13, tzinfo=timezone.utc),
                            sleep=no_wait)
    except Exception as exc:
        result = {"status": code(exc)}
    p.done("12_vigilante", result.get("status") == "RETIRE_TRIGGER_RESOLVED"
           and result.get("resolution") == f"RETIRE_OPENED:{RETIRE_PR}" and result.get("request") == REQUEST,
           status=result.get("status"), resolution=result.get("resolution"), request=result.get("request"),
           sweep=result.get("sweep"), writes_recorded=api.posts)


def step_policy_c(p: Path_, work: Path, ctx: dict) -> None:
    """Policy C on the retire PR, on trusted main (before it merges)."""
    import auto_integrate as ai
    retire, draft = ctx["retire"], ctx["failed"]

    class API:
        def pages(self, path, field):
            if path == f"/pulls/{RETIRE_PR}/files":
                return [{"filename": f, "status": "removed"} for f in retire["deleted"]]
            if path == f"/pulls/{RETIRE_PR}/commits":
                return [{"commit": {"message": retire["message"]}}]
            if path == f"/commits/{DRAFT_SHA}/check-runs":
                return draft["checks"]
            return []

        def request(self, method, path):
            return [draft["pr"]] if path.startswith("/pulls?state=all") else []

    pr = {"head": {"ref": retire["branch"]}}
    try:
        with patch.object(ai, "__file__", str(work / "pilot/auto_integrate.py")), \
                patch.object(sys, "path", list(sys.path)):
            ai.verify_exam_retire(API(), RETIRE_PR, pr, retire["deleted"])
        verdict = "ACCEPTED"
    except BaseException as exc:
        verdict = code(exc)
    p.done("13_politica_C", verdict == "ACCEPTED", policy_c=verdict)


def step_retire_train(p: Path_, work: Path, ctx: dict) -> None:
    """The Train's request scope of the retire PR, then its merge into main."""
    from pilot.orchestrator.request_lifecycle import request_ids_for_pr
    from pilot.orchestrator import stale_exam
    retire = ctx["retire"]
    try:
        scope = sorted(request_ids_for_pr(retire["branch"], retire["deleted"], root=work))
    except Exception as exc:
        scope = code(exc)
    git(work, "-c", "user.name=R", "-c", "user.email=r@example.invalid", "merge", "-q", "--no-ff",
        "-m", route_identity.merge_subject(RETIRE_PR) + " (ensayo CHG-0983)", retire["sha"])
    git(work, "update-ref", "refs/remotes/origin/main", "HEAD")
    retired = stale_exam.exam_retired(work, VARIANT)
    count = stale_exam.retire_count(work, VARIANT, ["req1364backend1"])
    lot_count = stale_exam.retire_count(work, LOT_TASK, ["req1364backend1"])
    p.done("14_retiro_integrado", scope == [REQUEST] and retired and count == 1,
           train_scope=scope, exam_retired=retired, variant_retire_count=count,
           lot_task_retire_count=lot_count)


def step_requested_again(p: Path_, work: Path, ctx: dict) -> None:
    """The next sweep: no exam, #1380 still open -> EXAMEN_PENDIENTE, and the
    real signal_exam_retry labels it exam-retry (recorded)."""
    from pilot.orchestrator import chain_lots as cl
    extra = [patch.object(cl, "listed_exam_requests", return_value=[ctx["issue"](["exam-request"])])]
    rows, drafted, calls = sweep(work, ctx, extra=extra, real=("signal_exam_retry",))
    statuses = [str(o.get("reason_code") or o.get("status")) for o in rows]
    retry = [o.get("exam_retry") for o in rows]
    labelled = [c[3] for c in calls if c[:3] == ["gh", "issue", "edit"] and "exam-retry" in c]
    p.done("15_examen_pedido_de_nuevo", statuses == ["EXAMEN_PENDIENTE"]
           and retry == ["EXAM_RETRY_SIGNALED"] and labelled == ["1380"] and not drafted,
           sweep=statuses, exam_retry=retry, labelled=labelled, issues_created=sum(
               c[:3] == ["gh", "issue", "create"] for c in calls))


def step_queue_again(p: Path_, work: Path, ctx: dict) -> None:
    from pilot.orchestrator import examiner_queue as eq
    queue = eq.build_queue([ctx["issue"](["exam-request", "exam-retry"])], [], root=work)
    buckets = [name for name in ("pending", "blocked", "in_flight", "stale")
               if any(row["task"] == VARIANT for row in queue[name])]
    p.done("16_cola_reintento", buckets == ["pending"], exam_retry=buckets)


def step_budget(p: Path_, work: Path) -> None:
    """Same budget and loop rule as a lot task, on the variant's own exam."""
    from pilot.orchestrator import stale_exam
    deps = ["req1364backend1"]
    same = stale_exam.retire_decision(work, VARIANT, deps, CAUSE)
    other = stale_exam.retire_decision(work, VARIANT, deps, CAUSE + "_OTRA")
    p.done("17_presupuesto", same == stale_exam.LOOP_STOPPED and other == "RETIRE",
           same_cause=same, other_cause=other, max_retires=stale_exam.MAX_REHEARSAL_RETIRES)


def step_new_exam_registered(p: Path_, work: Path, ctx: dict) -> None:
    """The examiner's new exam reaches main (the synthetic one again, as a new
    publication) and the next sweep prepares the variant's registration on it."""
    exam = ctx["retire"]["deleted"]
    git(work, "checkout", ctx["exam_head"], "--", *exam)
    commit(work, f"exam({VARIANT}): examen nuevo sintético tras el retiro (ensayo CHG-0983)")
    rows, drafted, _ = sweep(work, ctx)
    statuses = [str(o.get("reason_code") or o.get("status")) for o in rows]
    record = json.loads(drafted["files"][ctx["registration_path"]]) if ctx["registration_path"] in drafted.get(
        "files", {}) else {}
    oracle = f"pilot/holdouts/{VARIANT}.oracle.json.age"
    bound = record.get("holdout_ref") == oracle and record.get("holdout_sha256") == hashlib.sha256(
        (work / oracle).read_bytes()).hexdigest()
    p.done("18_registro_con_examen_nuevo", statuses == ["DRAFT_PREPARED"] and bound,
           sweep=statuses, branch=drafted.get("branch"), bound_to_new_exam=bound,
           holdout_ref=record.get("holdout_ref"))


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
        today: list = []
        facts["request_state_today"] = today
        freeze_request_state(today)
        moment = case_moment(work)
        facts["case_moment"] = moment
        ctx: dict = {}
        try:
            step_queue(path, work, ctx)
            step_brief(path, work, ctx)
            step_publish(path, work, scratch, tmp, ctx)
            step_exam_on_main(path, work, ctx)
            step_registration(path, work, ctx)
            step_registration_t40(path, work, tmp)
            step_blocked_lot(path, work)
            step_worker_start(path, work, tmp, token, moment)
            step_playwright(path, work)
            step_retire(path, work)
            # CHG-0983: the variant's registration draft fails its T40.
            step_failed_t40(path, work, ctx)
            step_watcher(path, work, ctx, token)
            step_policy_c(path, work, ctx)
            step_retire_train(path, work, ctx)
            step_requested_again(path, work, ctx)
            step_queue_again(path, work, ctx)
            step_budget(path, work)
            step_new_exam_registered(path, work, ctx)
        except Stop:
            pass
    except Exception as exc:
        status = "REHEARSAL_VARIANT_PATH_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-3000:]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if isinstance(facts.get("request_state_today"), list):
        facts["request_state_today"] = sorted(set(facts["request_state_today"]))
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
