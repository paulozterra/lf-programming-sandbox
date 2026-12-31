#!/usr/bin/env python3
"""T40 capa 1: rehearse an exam with the real Worker before it can be used.

For every task whose registration, exam or reference changes in a pull request
(or the task named by hand), the examiner's reference must pass visible and
hidden acceptance through the original run_verified_worker, on the registered
base, in the CI Worker environment. No attempt, proposal or issue is touched.

Data (registration, ciphertexts) is read from the --data checkout; code always
comes from trusted main (--control). Output is a verdict per task, never exam
content.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import project_ref, storage_path, storage

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

# CHG-1209 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

# A delayed/replayed step cannot reuse an old local admission.
GATE_MAX_AGE_NS = 60 * 1_000_000_000

TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
# S2 (CHG-0729): a convention-v2 exam must fit the Worker step (35 min):
# visible + hidden of the proposal, then the reference control (same again).
WORKER_STEP_BUDGET_SECONDS = 35 * 60
BUDGET_MARGIN_SECONDS = 3 * 60
WATCHED = re.compile(
    r"pilot/(?:worker_v08/native_tasks/([a-z][a-z0-9_-]{0,31})\.json"
    r"|holdouts/([a-z][a-z0-9_-]{0,31})\.(?:oracle|reference)\.json\.age)\Z")


def _git_blob(data: Path, rev: str, path: str) -> bytes | None:
    done = subprocess.run(["git", "-C", str(data), "cat-file", "blob", f"{rev}:{path}"],
                          capture_output=True)
    return done.stdout if done.returncode == 0 else None


def exam_withdrawn(data: Path, base_ref: str, task: str) -> bool:
    """CHG-0927: the complete shape of an E2 retire for ``task``: its oracle,
    its reference and its public metadata existed at ``base_ref`` and none
    exists at HEAD, and its registration is byte-identical. Such a PR leaves
    no exam to rehearse; anything less (one file kept, the registration
    touched) is still selected and fails as before."""
    registrations = storage_path("registrations_root", root=data).relative_to(data).as_posix()
    requests = storage_path("requests_root", root=data).relative_to(data).as_posix()
    listed = subprocess.run(["git", "-C", str(data), "ls-tree", "-r", "--name-only", base_ref, "--", requests],
                            check=True, capture_output=True, text=True).stdout.split()
    metas = [p for p in listed if re.fullmatch(re.escape(requests) + r"/[^/]+/claude_meta/"
                                               + re.escape(task) + r"[.]json", p)]
    if len(metas) != 1:
        return False
    exam = [f"pilot/holdouts/{task}.oracle.json.age", f"pilot/holdouts/{task}.reference.json.age", metas[0]]
    if any(_git_blob(data, base_ref, p) is None or _git_blob(data, "HEAD", p) is not None for p in exam):
        return False
    registration = f"{registrations}/{task}.json"
    before, after = _git_blob(data, base_ref, registration), _git_blob(data, "HEAD", registration)
    return before is not None and before == after


def changed_tasks(data: Path, base_ref: str) -> list[str]:
    out = subprocess.run(["git", "-C", str(data), "diff", "--name-only", base_ref, "HEAD"],
                         check=True, capture_output=True, text=True).stdout.split()
    tasks = set()
    for path in out:
        m = WATCHED.fullmatch(path)
        if m:
            tasks.add(m.group(1) or m.group(2))
    # only tasks that still exist as exam-backed registrations at HEAD, and
    # never the task whose exam an E2 retire PR deletes (CHG-0927); CHG-0961:
    # also a task whose exam is published at HEAD and is not registered yet
    # (the exam branch), rehearsed with the registration of its template.
    return sorted(t for t in tasks
                  if ((storage_path("registrations_root", root=data) / (t + ".json")).is_file()
                      and not exam_withdrawn(data, base_ref, t))
                  or pending_exam(data, t) is not None)


SHA64 = re.compile(r"[0-9a-f]{64}\Z")


def pending_exam(data: Path, task: str) -> dict | None:
    """CHG-0961: the exam of a task that is not registered yet, as an exam
    branch publishes it: its oracle and reference ciphertexts and exactly one
    public metadata claude_meta/<task>.json (holdout_ref, holdout_sha256), in
    the request the chain plan binds the task to. None otherwise (a registered
    task, a deleted or incomplete exam): never a reason to read the exam."""
    from pilot.orchestrator.request_lifecycle import request_for_task
    try:
        if not TASK.fullmatch(task):
            return None
        if storage_path("registrations_root", task + ".json", root=data).exists():
            return None
        holdouts = data / "pilot/holdouts"
        for name in (f"{task}.oracle.json.age", f"{task}.reference.json.age"):
            if holdouts.is_symlink() or (holdouts / name).is_symlink() or not (holdouts / name).is_file():
                return None
        metas = sorted(storage_path("requests_root", root=data).glob(f"*/claude_meta/{task}.json"))
        if len(metas) != 1 or metas[0].is_symlink():
            return None
        meta = json.loads(metas[0].read_text("utf-8"))
        request = metas[0].parent.parent.name
        ref, sha = meta.get("holdout_ref"), meta.get("holdout_sha256")
        if (ref != f"pilot/holdouts/{task}.oracle.json.age" or not isinstance(sha, str)
                or not SHA64.fullmatch(sha)
                or request_for_task(task, root=data, registered=False) != request):
            return None
        project = meta.get("project_ref") if isinstance(meta.get("project_ref"), str) else project_ref()
        return {"request": request, "holdout_ref": ref, "holdout_sha256": sha, "project_ref": project,
                **({"composite": meta["composite"]} if "composite" in meta else {})}
    except Exception:
        return None


def reference_gate_detail(control: Path, source: Path, raw_task: dict, task: str,
                          patch: str) -> tuple[str, str] | None:
    """None if the reference passes T7/T8 (or they do not apply), else
    (REFERENCE_PATCH_SIZE | REFERENCE_T7 | REFERENCE_T8 | REFERENCE_PATH_ORDER, public motive).
    Same trusted gate code as
    the Worker run. The motive is exactly what a proposal's feedback gets
    (CHG-0961): T7 the reuse-component-guard reason, T8 "<rule_id>:<code>"
    per violation. The T40 prints only the code (reference_gate_failure);
    publish_exam shows the motive to the examiner."""
    from native_run import _reuse_gate, _rule_gate, _rule_receipts, patch_size_text
    # CHG-1203: the reference must fit the lot's patch budget, as a proposal
    # must (the Worker refuses a bigger patch before running anything).
    limit = raw_task.get("max_patch_bytes") if isinstance(raw_task, dict) else None
    if type(limit) is int and isinstance(patch, str):
        size = len(patch.encode("utf-8", "surrogatepass"))
        if size > limit:
            return "REFERENCE_PATCH_SIZE", patch_size_text(size, limit).split(" ", 1)[0]
    # CHG-1202: the reference must leave main in an order the Worker accepts
    # (a proposal is refused for it before its attempt is charged).
    # A folder that is not a Git work tree is not checked here: the T40 still
    # runs the reference through the Worker, whose own check is the last word.
    from path_order import PathOrderConflict, check_tree, patch_paths
    written, deleted = patch_paths(patch)
    try:
        check_tree(source, add=written, remove=deleted)
    except PathOrderConflict as exc:
        return "REFERENCE_PATH_ORDER", str(exc).split(" ", 1)[0]
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        pass
    applies, failure = _reuse_gate(source, raw_task, patch)
    if applies and failure is not None:
        return "REFERENCE_T7", failure
    if _rule_receipts(raw_task, task):
        gate, _ = _rule_gate(source, control, raw_task, task, patch)
        if gate.get("status") != "PASS":
            motive = ",".join(f"{v.get('rule_id')}:{v.get('code')}"
                              for v in gate.get("violations") or [] if isinstance(v, dict))
            return "REFERENCE_T8", motive or "LF_RULE_GATE_FAILED"
    return None


def reference_gate_failure(control: Path, source: Path, raw_task: dict, task: str,
                           patch: str) -> str | None:
    """None if the reference passes T7/T8 (or they do not apply), else
    REFERENCE_T7 or REFERENCE_T8 (the fixed code only: T40 output is public).
    CHG-1203: REFERENCE_PATCH_SIZE:PARCHE_EXCEDE_TOPE:<bytes>:<limit> carries
    both numbers (a size, never the patch)."""
    found = reference_gate_detail(control, source, raw_task, task, patch)
    if found is not None and found[0] == "REFERENCE_PATCH_SIZE":
        return f"{found[0]}:{found[1]}"
    return None if found is None else found[0]


# CHG-0916: a legacy exam (no per-case derivation) stays valid; it is only noted.
LEGACY_NOTE = " derivation=LEGADO_SIN_DERIVACION"


def public_meta(data: Path, task: str) -> dict | None:
    """The exam's public metadata claude_meta/<task>.json (exactly one), or None."""
    metas = sorted(storage_path("requests_root", root=data).glob(f"*/claude_meta/{task}.json"))
    if len(metas) != 1 or metas[0].is_symlink():
        return None
    try:
        value = json.loads(metas[0].read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def legacy_rule_coverage_failure(data: Path, task: str) -> str | None:
    """Rule ledger cut 2 for a V1/V2 reference: it passes as before, unless its
    claude_meta publishes a declaration it cannot carry sealed."""
    import exam_rule_coverage as erc
    return erc.UNSEALED if erc.declared_in_meta(public_meta(data, task)) else None


def rule_coverage_failure(data: Path, task: str, private: Path, holdout_sha: str,
                          raw_task: dict, *, request: str | None = None) -> str | None:
    """Rule ledger cut 2 (owner decision 16/12/2026), checked again here with
    main's code. A V4 reference seals the examiner's per-rule declaration:
    its fingerprint and its not-examinable list must be the ones claude_meta
    publishes, and the cases each rule names are recomputed from the sealed
    signal and derivation against the lot. An exam published before (V1-V3,
    no declaration in claude_meta) passes as before; a declaration published
    without its sealed copy fails. Only a fixed code is reported."""
    from native_exam_control import load_reference_rule_coverage
    import exam_derivation as ed
    import exam_rule_coverage as erc
    from pilot.orchestrator.request_lifecycle import request_for_task
    meta = public_meta(data, task)
    try:
        loaded = load_reference_rule_coverage(private, task, holdout_sha)
    except (OSError, ValueError, UnicodeError):
        return erc.INVALID
    if loaded is None:
        return erc.UNSEALED if erc.declared_in_meta(meta) else None
    try:
        if request is None:
            request = request_for_task(task, root=data)
        nested = raw_task.get("task_spec") if isinstance(raw_task, dict) else None
        lot = ed.lot_for_task(data, request, nested if isinstance(nested, dict) else raw_task)
    except Exception:
        return "EXAM_DERIVATION_CONTEXT_UNRESOLVED"
    bound = erc.lot_rules(lot)
    return erc.verify(loaded["rule_coverage"], loaded["signal"], loaded["derivation"], bound or [], meta)


def derivation_failure(control: Path, data: Path, task: str, private: Path, holdout_sha: str,
                       raw_task: dict, source: Path, patch: str, *,
                       request: str | None = None) -> tuple[str | None, bool]:
    """CHG-0916 (part B): the per-case derivation of a V3 reference, checked
    again here, independently of publish_exam, with main's code against the
    request's ficha and gaps in the data tree. Returns (failure, legacy):
    failure is "EXAM_CASE_UNDERIVABLE:exit=<n>:<motive>" or
    "EXAM_CASE_CONTRADICTS_FICHA:exit=<n>:<ficha path>" (never the case's
    name or content); legacy is True for a V1/V2 reference.

    CHG-0929: raw_task is the task_spec as rehearse() gets it from
    load_registration (native_tasks/<task>.json -> its task_spec). A whole
    template or registration ({"task_spec": {...}, ...}) is still accepted;
    a task_spec never carries a "task_spec" key of its own.

    CHG-0961: ``request`` is given when the task is not registered yet (the
    exam branch's T40 and publish_exam, which resolve it from the chain plan);
    otherwise it is resolved from the registration, as before."""
    from native_exam_control import load_reference_derivation, changed_paths
    import exam_derivation as ed
    from pilot.orchestrator.request_lifecycle import request_for_task
    loaded = load_reference_derivation(private, task, holdout_sha)
    if loaded is None:
        return None, True
    try:
        if request is None:
            request = request_for_task(task, root=data)
        nested = raw_task.get("task_spec") if isinstance(raw_task, dict) else None
        task_spec = nested if isinstance(nested, dict) else raw_task
        lot = ed.lot_for_task(data, request, task_spec)
        context = ed.request_context(data, request, lot.get("area"), code_root=control)
    except Exception:
        return "EXAM_DERIVATION_CONTEXT_UNRESOLVED", False
    import exam_rule_coverage as erc
    import exam_defect_coverage as edc
    try:
        context["defects"] = edc.lot_defects(data, request, lot)[0]   # CHG-1239
    except edc.DefectCoverageError as exc:
        return str(exc), False
    bound = erc.lot_rules(lot)
    patched = set(changed_paths(patch))

    def public_path(value: str) -> bool:
        return bool(value) and ".." not in Path(value).parts and not Path(value).is_absolute() and (
            (source / value).is_file() or value in patched)

    rows = loaded["derivation"]
    # CHG-0931: a case may cite a part of the contract (contract:<file>#<ptr>);
    # read with the pinned interpreter, as publish_exam does. Only exams
    # published from now on can carry one.
    import exam_api_contract as api
    try:
        context.update(api.contract_resolvers(api_python(), [source], rows, private))
    except api.ApiContractError as exc:
        return str(exc), False
    failures = ed.validate(rows, {k: row["kind"] for k, row in rows.items()},
                           lot_rules=set(bound or []), request=request, public_path=public_path, **context)
    if not failures:
        return None, False
    prefix, key, motive = failures[0].split(":", 2)
    if prefix == ed.CONTRADICTS_CONTRACT:
        # Public T40 output: the motive only, never the case or the contract part.
        return f"{prefix}:{api.VALOR_DISTINTO}", False
    return f"{prefix}:exit={key}:{motive}", False


def defect_coverage(data: Path, task: str, private: Path, holdout_sha: str, raw_task: dict,
                    *, request: str | None = None) -> tuple[str | None, str]:
    """CHG-1239: (failure, note) of the inherited defects of the lot, from the
    sealed derivation with main's code. SHADOW: only the note, with counts,
    never a case. ENFORCED: a defect with neither case nor reason, or a
    published list that is not the recomputed one, fails."""
    from native_exam_control import load_reference_derivation
    import exam_defect_coverage as edc
    import exam_derivation as ed
    from pilot.orchestrator.inherited_defects import ENFORCED
    from pilot.orchestrator.request_lifecycle import request_for_task
    try:
        if request is None:
            request = request_for_task(task, root=data)
        nested = raw_task.get("task_spec") if isinstance(raw_task, dict) else None
        lot = ed.lot_for_task(data, request, nested if isinstance(nested, dict) else raw_task)
        defects, mode = edc.lot_defects(data, request, lot)
    except Exception:  # noqa: BLE001 - derivation_failure already failed for this same context
        return None, ""
    meta = None
    try:
        meta = public_meta(data, task)
        if not defects and not (isinstance(meta, dict) and edc.PUBLIC_KEY in meta):
            return None, ""
        loaded = load_reference_derivation(private, task, holdout_sha)
        problem = edc.verify(defects, (loaded or {}).get("derivation"), meta)
    except Exception:  # noqa: BLE001 - a fixed code, the T40 output is public
        problem = edc.INVALID
    if problem is None:
        missing = edc.without_case(edc.public_rows(meta))
        note = f" defectos={len(defects) - len(missing)}/{len(defects)}"
        problem = edc.WITHOUT_CASE if missing else None
    else:
        note = " defectos=" + problem
    return (problem if mode == ENFORCED else None), note


# CHG-0931: the interpreter of the exam-vs-contract control: the pinned
# runtime (PyYAML, openapi-schema-validator), which this job installs as
# lf-python. Without it the note says EXAM_CONTRACT_VALIDATOR_UNAVAILABLE.
API_PYTHON = "lf-python"


def api_python() -> str:
    import shutil
    return shutil.which(API_PYTHON) or API_PYTHON


# Closed vocabulary of the notes; anything else is reported as unavailable.
API_OUTCOMES = ("SIN_SIMULACION", "NO_EXTRAIBLE", "CONFORME", "EXAM_CONTRACT_UNRESOLVED",
                "EXAM_CONTRACT_VALIDATOR_UNAVAILABLE", "EXAM_API_RESPONSES_NOT_LITERAL")


def contract_notes(data: Path, task: str, private: Path, holdout_sha: str, raw_task: dict,
                   source: Path, *, request: str | None = None) -> str:
    """CHG-0931, first step (notes only, never a failure): the exam-vs-contract
    control on a V3 reference, independently of publish_exam, with main's
    code on the decrypted oracle and the lot's contract in the base.

    " api=<outcome>": SIN_SIMULACION, CONFORME, NO_EXTRAIBLE (a published
    exam whose simulated responses cannot be read statically),
    EXAM_CASE_CONTRADICTS_CONTRACT:<motive>, EXAM_CONTRACT_UNRESOLVED or
    EXAM_CONTRACT_VALIDATOR_UNAVAILABLE; plus, for a FRONTEND lot with a case
    that cites only rules, " cita=EXAM_CASE_UNDERIVABLE:SOLO_REGLA". Never
    the case, its exit code, the route, the method or the status (the T40
    output is public). A V1/V2 reference gets no note (legacy, unchanged)."""
    import exam_api_contract as api
    try:
        from native_exam_control import load_reference_derivation
        import exam_derivation as ed
        from pilot.orchestrator.request_lifecycle import request_for_task
        loaded = load_reference_derivation(private, task, holdout_sha)
        if loaded is None:
            return ""
        if request is None:   # CHG-0961: given for a task not registered yet
            request = request_for_task(task, root=data)
        nested = raw_task.get("task_spec") if isinstance(raw_task, dict) else None
        lot = ed.lot_for_task(data, request, nested if isinstance(nested, dict) else raw_task)
    except Exception:
        return " api=" + api.UNRESOLVED
    contract = api.lot_contract(lot, [source])
    args = ["responses", "--oracle", str(private / "holdout.oracle.json"), "--mode", "published"]
    # CHG-1081: an operation of another screen that the ficha names (same rule as publish_exam)
    args += api.foreign_args(storage_path("requests_root", root=data) / request, [source], private)
    result = api.run_tool(api_python(), args + (["--contract", str(contract)] if contract else []))
    outcome = result.get("outcome") if isinstance(result, dict) else None
    if outcome == api.CONTRADICE:
        motives = [f.get("motive") for f in result.get("findings") or [] if isinstance(f, dict)]
        motive = next((m for m in sorted(set(motives) & set(api.MOTIVES))), api.CUERPO_FUERA_DE_ESQUEMA)
        note = " api=" + api.CONTRADICTS + ":" + motive
    else:
        note = " api=" + (outcome if outcome in API_OUTCOMES else api.UNAVAILABLE)
    if lot.get("area") == "FRONTEND" and any(
            ed.solo_regla(row, row.get("kind")) for row in loaded["derivation"].values()
            if isinstance(row, dict)):
        note += " cita=" + ed.UNDERIVABLE + ":" + ed.SOLO_REGLA
    return note


# CHG-1146: nothing of this may be in the step that runs the product's build.
CREDENTIALS = ("PILOT_HOLDOUT_AGE_KEY", "GH_TOKEN", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN")
REANCHOR_NOTE = " reanchor=simulado"
# CHG-0961: rehearsed with the registration its template will produce.
TEMPLATE_NOTE = " registration=simulada"


def exam_branch_task(control: Path, data: Path, pending: dict, task: str, source: Path,
                     request_root: Path | None = None) -> dict:
    """CHG-0961: the task_spec of an exam branch whose task is not registered
    yet. ``source`` is a disposable worktree of the main commit the branch
    starts from (merge-base with origin/main). The route's own registration
    of the lot template (exam_reference_gate.simulated_registration, the code
    publish_exam runs before publishing) is written there and committed, as
    CP3.4 commits it, and the task is pinned to that commit, as its seal
    does. Raises GateSpecUnresolved with the registration's code."""
    from pilot.orchestrator import exam_reference_gate as gate
    from programming_agent_runner.hashutil import source_snapshot_sha256
    base = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    spec, artifacts = gate.simulated_registration(control, data, pending["request"], task, source,
                                                  base, project=pending["project_ref"],
                                                  **({} if request_root is None else {"request_root": request_root}))
    gate.write_artifacts(source, artifacts)
    git = ["git", "-C", str(source), "-c", "user.name=lf-exam-rehearsal",
           "-c", "user.email=lf-exam-rehearsal@invalid.local"]
    subprocess.run(git + ["add", "--", *sorted(artifacts)], check=True, capture_output=True)
    subprocess.run(git + ["commit", "-q", "--no-verify", "--no-gpg-sign", "-m",
                          f"T40 simulated registration {task}"], check=True, capture_output=True)
    head = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    return dict(spec, base_head_sha=head, source_snapshot_sha256=source_snapshot_sha256(source))


def exam_branch_dependency_failure(data: Path, request: str, task: str,
                                   remote: dict | None = None) -> str | None:
    """CHG-1010: None when every lot the task's lot depends on is integrated
    (by its task, variant or successor) at the main commit the exam branch
    starts from; else EXAM_DEPENDENCY_NOT_INTEGRATED:<lots> or
    EXAM_DEPENDENCY_UNVERIFIED:<why>. Lot ids only: never the exam.
    CHG-1146: a remote lot's predecessors are integrated in its product."""
    from pilot.orchestrator.exam_dependencies import (
        DependencyUnverified, blocked, pending_dependencies)
    from pilot.orchestrator.remote_chain import integrated_in
    try:
        pending = (pending_dependencies(data, request, task, data, exam_branch_base(data)) if remote is None
                   else pending_dependencies(data, request, task, remote["product"], integrated=integrated_in(
                       data, remote["product"], remote["record"]["product_sha"])))
    except DependencyUnverified as exc:
        return str(exc)
    except ValueError:
        return "EXAM_DEPENDENCY_UNVERIFIED:HISTORY"
    return blocked(pending) if pending else None


def exam_branch_base(data: Path) -> str:
    """CHG-0961: the main commit an exam branch starts from."""
    for main in ("refs/remotes/origin/main", "refs/heads/main"):
        done = subprocess.run(["git", "-C", str(data), "merge-base", "HEAD", main],
                              capture_output=True, text=True)
        if done.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", done.stdout.strip()):
            return done.stdout.strip()
    raise ValueError("REHEARSAL_EXAM_BRANCH_BASE_UNRESOLVED")


def replacement_registration(control: Path, data: Path, task: str) -> bytes | None:
    """CHG-0928: the re-anchored registration authorized by main (control)."""
    from pilot.orchestrator.exam_withdrawal import replacement_registration as authorized
    return authorized(Path(control), Path(data), task)


def remote_lot(control: Path, task: str) -> dict | None:
    """CHG-1146: the enabled destination of a task whose product is another
    repository, decided by trusted main; None for a lot of the sandbox."""
    from pilot.orchestrator import composite_lot
    named = composite_lot.REMOTE_TASK.match(task)
    found = composite_lot.remote_destination(control, "req-" + named.group(1)) if named else None
    return None if found is None else {"name": found[0], "item": found[1], "request": "req-" + named.group(1)}


def remote_source(control: Path, data: Path, task: str, lot: dict, pending: dict | None,
                  workdir: Path, *, fetch=None) -> dict:
    """CHG-1146: the composed workspace a remote lot's exam is rehearsed on. A
    registered lot: the one its registration seals (what the Worker composes).
    An exam branch: the one its exam was written on (claude_meta), read from
    trusted main and the product's main."""
    from pilot.orchestrator import composite_lot
    if pending is not None:
        if pending["project_ref"] != lot["item"]["project"]:
            raise composite_lot.CompositeLotBlocked("COMPOSITE_DESTINATION_MISMATCH")
        return composite_lot.exam_source(control, lot["request"], task, pending.get("composite"), workdir, fetch=fetch)
    source = workdir / "source"
    found = composite_lot.prepare(data, task, source, fetch=fetch)
    if found is None or found["destination"] != lot["name"] or found["product_repo"] != lot["item"]["repo"]:
        raise composite_lot.CompositeLotBlocked("COMPOSITE_DESTINATION_MISMATCH")
    return {"project": found["project"], "source": source}


def prepare_cache(control: Path, data: Path, task: str, *, fetch=None) -> str:
    """CHG-1146: the Maven cache of a remote lot, as the Worker prepares it: in
    a step of its own that has neither the exam's key nor a decrypted exam.
    Filling it runs the product's build with the network open, so it works on
    a workspace that is thrown away; rehearse() composes its own again and
    only finds the cache. A lot of the sandbox prepares nothing."""
    from pilot.orchestrator import composite_lot, composite_source
    try:
        lot = remote_lot(control, task)
        if lot is None:
            return "REHEARSAL_CACHE_NOT_NEEDED"
        pending = None
        if not storage_path("registrations_root", task + ".json", root=data).is_file():
            pending = pending_exam(data, task)
            if pending is None:
                return "REHEARSAL_FAIL:EXAM_TASK_NOT_REGISTERED_OR_PUBLISHED"
        with composite_lot.active(lot["item"]["project"]), tempfile.TemporaryDirectory(prefix="lf-t40-cache-") as tmp:
            found = remote_source(control, data, task, lot, pending, Path(tmp), fetch=fetch)
            composite_lot.isolated_cache(control, found["project"], task, found["source"])
    except (composite_lot.CompositeLotBlocked, composite_source.CompositeError) as exc:
        return "REHEARSAL_FAIL:" + str(exc)
    return "REHEARSAL_CACHE_READY"


def open_exam(control: Path, data: Path, task: str, private: Path, age_bin: str, key: str) -> str:
    """CHG-1248: decrypt the exam of a remote lot in a step of its own. The
    step that runs the reference (the product's code) then has no key: a
    program can read the environment its parent started with, even after the
    parent removed a variable. A lot of the sandbox is not opened here."""
    from pilot.orchestrator import composite_lot
    try:
        if remote_lot(control, task) is None:
            return "REHEARSAL_OPEN_NOT_NEEDED"
    except composite_lot.CompositeLotBlocked as exc:
        return "REHEARSAL_FAIL:" + str(exc)
    sys.path.insert(0, str(control / "pilot/worker_v08"))
    from native_run import load_registration
    if storage_path("registrations_root", task + ".json", root=data).is_file():
        _, sha = load_registration(data, task)
        reg = json.loads((storage_path("registrations_root", root=data) / (task + ".json")).read_text("utf-8"))
        simulated = replacement_registration(control, data, task)
        if simulated is not None:
            reg = json.loads(simulated)
            sha = reg["holdout_sha256"]
    else:
        reg = pending_exam(data, task)
        if reg is None:
            return "REHEARSAL_FAIL:EXAM_TASK_NOT_REGISTERED_OR_PUBLISHED"
        sha = reg["holdout_sha256"]
    if "holdout_ref" not in reg:
        return "REHEARSAL_OPEN_NOT_NEEDED"
    return decrypt_exam(data, task, reg["holdout_ref"], sha, key, private, age_bin) or "REHEARSAL_EXAM_OPEN"


def decrypt_exam(data: Path, task: str, ref: str, sha: str, key: str, private: Path, age_bin: str) -> str | None:
    """The oracle and its reference, in `private`; None or the failure."""
    from holdout_age import decrypt_private, decrypt_reference, AgeBlocked
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        decrypt_private(data, task, ref, sha, key, private, age_bin)
        if decrypt_reference(data, task, key, private, age_bin) is None:
            return "REHEARSAL_FAIL:EXAM_REFERENCE_MISSING"
    except AgeBlocked as exc:
        return "REHEARSAL_FAIL:" + str(exc)
    return None


def rehearse_lot(control: Path, data: Path, task: str, private: Path, age_bin: str,
                 key: str, *, fetch=None) -> str:
    """rehearse() of a task. CHG-1146: with the product's configuration active
    when the lot's product is another repository."""
    from pilot.orchestrator import composite_lot, composite_source
    try:
        lot = remote_lot(control, task)
        with composite_lot.active(None if lot is None else lot["item"]["project"]):
            return rehearse(control, data, task, private, age_bin, key,
                            **({} if lot is None else {"lot": lot, "fetch": fetch}))
    except (composite_lot.CompositeLotBlocked, composite_source.CompositeError) as exc:
        return "REHEARSAL_FAIL:" + str(exc)


def rehearse(control: Path, data: Path, task: str, private: Path, age_bin: str,
             key: str, *, lot: dict | None = None, fetch=None) -> str:
    sys.path.insert(0, str(control / "pilot/worker_v08"))
    sys.path.insert(0, str(control / "vendor/programming-agent/src"))
    from dataclasses import replace
    from native_run import load_registration
    from native_exam_control import load_reference, run_reference, load_reference_signal
    from programming_agent_runner.worker_spec import parse_worker_task
    from programming_agent_runner.worker_oracle import load_hidden_oracle

    # CHG-0961: an exam branch publishes the exam of a task that is not
    # registered yet. It is rehearsed like the registration PR will be, with
    # the registration its template produces (exam_branch_task), instead of
    # being skipped. A registered task follows the path it always had.
    pending = None
    simulated = None
    remote = None
    if not storage_path("registrations_root", task + ".json", root=data).is_file():
        pending = pending_exam(data, task)
        if pending is None:
            return "REHEARSAL_FAIL:EXAM_TASK_NOT_REGISTERED_OR_PUBLISHED"
        # CHG-1010: an exam branch is rehearsed (and merged) only on a main
        # commit where every lot its lot depends on is integrated; before
        # decrypting anything. The plan is the one pending_exam resolved (an
        # exam branch never changes a plan: Policy C and the Train scope). An
        # unreadable plan keeps the simulated registration's own code first.
        if lot is not None:
            private.mkdir(parents=True, exist_ok=True, mode=0o700)
            remote = remote_source(control, data, task, lot, pending, private, fetch=fetch)
        dependency = exam_branch_dependency_failure(data, pending["request"], task,
                                                    **({} if remote is None else {"remote": remote}))
        if dependency is not None and not dependency.endswith(":PLAN"):
            return "REHEARSAL_FAIL:" + dependency
        pending["dependency_plan"] = dependency
        raw_task, spec, holdout_sha = None, None, pending["holdout_sha256"]
        reg = {"holdout_ref": pending["holdout_ref"]}
    else:
        raw_task, holdout_sha = load_registration(data, task)
        reg = json.loads((storage_path("registrations_root", root=data) / (task + ".json")).read_text("utf-8"))
        # CHG-0928: the PR that publishes the new exam of a registered lot is
        # rehearsed with the registration its re-anchor draft will write, only
        # when trusted main (control, never this PR's tree) authorizes replacing
        # the exam the registration binds. Otherwise the registration is used as
        # it is, and any other hash difference fails as NATIVE_HOLDOUT_SHA_DRIFT.
        simulated = replacement_registration(control, data, task)
        if simulated is not None:
            reg = json.loads(simulated)
            holdout_sha = reg["holdout_sha256"]
            if reg.get("task_spec") != raw_task:
                return "REHEARSAL_FAIL:EXAM_REPLACEMENT_UNVERIFIED"
        if "holdout_ref" not in reg:
            return "REHEARSAL_SKIPPED_LEGACY"
        spec = replace(parse_worker_task(raw_task), max_attempts=1)
    if lot is None:
        failure = decrypt_exam(data, task, reg["holdout_ref"], holdout_sha, key, private, age_bin)
    elif key:                       # CHG-1248: this step runs the product's code
        failure = "REHEARSAL_FAIL:EXAM_KEY_NEXT_TO_PRODUCT_CODE"
    else:                           # open_exam left them here, or it did not run
        opened = all((private / name).is_file() for name in ("holdout.oracle.json", "reference.json"))
        failure = None if opened else "REHEARSAL_FAIL:EXAM_NOT_OPENED"
    if failure is not None:
        return failure
    try:
        patch = load_reference(private, task, holdout_sha)
    except (ValueError, UnicodeError) as exc:
        return "REHEARSAL_FAIL:" + str(exc).split(":", 1)[0]
    source = private / "source"
    if lot is None:
        subprocess.run(["git", "-C", str(data), "worktree", "add", "-q", "--detach", str(source),
                        exam_branch_base(data) if pending is not None else spec.base_head_sha],
                       check=True, capture_output=True)
    elif remote is None:
        remote = remote_source(control, data, task, lot, None, private, fetch=fetch)
    # A registered task calls the checks exactly as before (no new argument).
    request = {"request": pending["request"]} if pending is not None else {}
    try:
        if pending is not None:
            from pilot.orchestrator.exam_reference_gate import GateSpecUnresolved, PREFIX, SPEC_UNRESOLVED
            try:
                raw_task = exam_branch_task(control, data, pending, task, source,
                                            **({} if lot is None else {"request_root": data}))
            except GateSpecUnresolved as exc:
                return f"REHEARSAL_FAIL:{PREFIX}:{SPEC_UNRESOLVED}:{exc}"
            if pending.get("dependency_plan"):
                return "REHEARSAL_FAIL:" + pending["dependency_plan"]
            spec = replace(parse_worker_task(raw_task), max_attempts=1)
        # S1 (CHG-0705): the reference must also pass the deterministic
        # pre-acceptance gates (T7 reuse, T8 LF rules) a proposal faces. Only
        # the fixed code is reported, never the component, rule or path.
        gate_failure = reference_gate_failure(control, source, raw_task, task, patch)
        if gate_failure is not None:
            return "REHEARSAL_FAIL:" + gate_failure
        underivable, legacy = derivation_failure(control, data, task, private, holdout_sha,
                                                 raw_task, source, patch, **request)
        if underivable is not None:
            return "REHEARSAL_FAIL:" + underivable
        # A legacy (V1/V2) reference cannot seal a declaration: only its public
        # metadata is checked (no declaration published without its copy).
        uncovered = (rule_coverage_failure(data, task, private, holdout_sha, raw_task, **request)
                     if not legacy else legacy_rule_coverage_failure(data, task))
        if uncovered is not None:
            return "REHEARSAL_FAIL:" + uncovered
        notes = "" if legacy else contract_notes(data, task, private, holdout_sha, raw_task, source,
                                                 **request)
        if not legacy:
            missing_defects, defect_note = defect_coverage(data, task, private, holdout_sha, raw_task, **request)
            if missing_defects is not None:
                return "REHEARSAL_FAIL:" + missing_defects
            notes += defect_note
        notes = (TEMPLATE_NOTE if pending is not None else "") + notes
        oracle = load_hidden_oracle(private / "holdout.oracle.json", holdout_sha)
        convention_v2 = load_reference_signal(private, task, holdout_sha) is not None
        started = time.monotonic()
        result = run_reference(source, spec, oracle, patch, private / "work")
        elapsed = time.monotonic() - started
    finally:
        if lot is None:
            subprocess.run(["git", "-C", str(data), "worktree", "remove", "--force", str(source)],
                           capture_output=True)
    if result["status"] == "PASS":
        if convention_v2:
            # Measured on the original Worker. Only the rounded total is shown.
            needed = 2 * elapsed
            minutes = f"{int(needed // 60) + 1}/{WORKER_STEP_BUDGET_SECONDS // 60}min"
            if needed > WORKER_STEP_BUDGET_SECONDS - BUDGET_MARGIN_SECONDS:
                return "REHEARSAL_FAIL:EXAM_TIME_BUDGET_EXCEEDED " + minutes + notes
            return ("REHEARSAL_PASS time_budget=" + minutes + (LEGACY_NOTE if legacy else "")
                    + (REANCHOR_NOTE if simulated is not None else "") + notes)
        return "REHEARSAL_PASS" + LEGACY_NOTE + (REANCHOR_NOTE if simulated is not None else "") + notes
    failed = [n for n in result.get("visible_failed", []) if re.fullmatch(r"[a-z0-9_-]{1,64}", n)]
    # CHG-1026: how each failed visible command ended (fixed vendor reasons
    # only), so the examiner knows what to correct without any output.
    reasons = [r for r in result.get("visible_reasons", []) if re.fullmatch(r"[A-Z_]{1,32}", str(r))]
    patch = result.get("patch_reason")
    return ("REHEARSAL_FAIL:" + result["reason"]
            + (" visible_failed=" + ",".join(failed) if failed else "")
            + (" visible_reason=" + ",".join(reasons) if failed and reasons else "")
            + (" patch=" + patch if isinstance(patch, str) and patch else "") + notes)


def checkout_sha(root: Path) -> str:
    sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                         check=True, capture_output=True, text=True).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("REHEARSAL_CHECKOUT_UNVERIFIED")
    return sha


def gate_binding(control: Path, data: Path, task: str) -> dict:
    if not TASK.fullmatch(task):
        raise ValueError("REHEARSAL_TASK_INVALID")
    return {"task": task, "control_sha": checkout_sha(control),
            "data_sha": checkout_sha(data)}


def authorize_task(control: Path, data: Path, task: str, receipt: Path, *, api=None):
    """Trusted step with read-only GitHub token; never decrypt or run tests."""
    from pilot.orchestrator.request_lifecycle import (
        require_open, request_for_task, github_issue_api)
    binding = gate_binding(control, data, task)
    request = request_for_task(task, root=control, registered=False)
    require_open(request, api or github_issue_api, root=control)
    binding["authorized_at_ns"] = time.monotonic_ns()
    # An exclusive, runner-local, one-use handoff. No token or exam data.
    with receipt.open("x", encoding="utf-8") as handle:
        json.dump(binding, handle)


def hand_over(control: Path, data: Path, task: str, receipt: Path) -> None:
    """CHG-1248: consume the authorization and leave it for the next step of
    the same task, with the time it had: opening an exam extends nothing but
    the wait for age, which is seconds."""
    value = receipt.read_bytes() if receipt.is_file() and not receipt.is_symlink() else b""
    consume_authorization(control, data, task, receipt)
    with receipt.open("xb") as handle:
        handle.write(value)


def consume_authorization(control: Path, data: Path, task: str, receipt: Path):
    """Adjacent secret-free handoff, bound to this task and both checkouts."""
    if receipt.is_symlink() or not receipt.is_file():
        raise ValueError("REHEARSAL_AUTHORIZATION_MISSING")
    try:
        binding = json.loads(receipt.read_text("utf-8"))
    finally:
        receipt.unlink()
    if not isinstance(binding, dict):
        raise ValueError("REHEARSAL_AUTHORIZATION_MISMATCH")
    stamp = binding.pop("authorized_at_ns", None)
    if binding != gate_binding(control, data, task):
        raise ValueError("REHEARSAL_AUTHORIZATION_MISMATCH")
    if type(stamp) is not int or not 0 <= time.monotonic_ns() - stamp <= GATE_MAX_AGE_NS:
        raise ValueError("REHEARSAL_AUTHORIZATION_EXPIRED")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--control", type=Path, required=True)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--private", type=Path, required=True)
    p.add_argument("--age-bin", default="age")
    p.add_argument("--gate-receipt", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--lifecycle-only", action="store_true")
    mode.add_argument("--select-only", action="store_true")
    mode.add_argument("--cache-only", action="store_true")
    mode.add_argument("--open-only", action="store_true")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--task")
    g.add_argument("--changed-since")
    a = p.parse_args()
    import os
    from pilot.orchestrator.request_lifecycle import RequestStateError
    if a.task and not TASK.fullmatch(a.task):
        print("REHEARSAL_FAIL:TASK_INVALID")
        return 1
    if a.select_only:
        tasks = [a.task] if a.task else changed_tasks(a.data, a.changed_since)
        print(json.dumps(tasks, separators=(",", ":")))
        return 0
    if a.cache_only:
        # CHG-1146: this step runs the product's code before any decryption. A
        # child can read its parent's environment, so a secret here is refused.
        if not a.task:
            print("REHEARSAL_FAIL:INDIVIDUAL_AUTHORIZATION_REQUIRED")
            return 1
        if any(os.environ.get(k) for k in CREDENTIALS) or (a.private / a.task).exists():
            print(f"{a.task}: REHEARSAL_FAIL:CACHE_STEP_NOT_CLEAN")
            return 1
        try:
            verdict = prepare_cache(a.control, a.data, a.task)
            if os.environ.get("GITHUB_OUTPUT"):      # CHG-1248: which step gets the key
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                    out.write("remote=%s\n" % ("false" if verdict == "REHEARSAL_CACHE_NOT_NEEDED" else "true"))
        except Exception as exc:
            verdict = "REHEARSAL_FAIL:ERROR_" + type(exc).__name__
        print(f"{a.task}: {verdict}")
        return 1 if verdict.startswith("REHEARSAL_FAIL") else 0
    # The workflow selects first, then each task has its own adjacent gate
    # and rehearsal. No grouped execution or transferable authorization.
    if not a.task or a.gate_receipt is None:
        print("REHEARSAL_FAIL:INDIVIDUAL_AUTHORIZATION_REQUIRED")
        return 1
    if a.lifecycle_only:
        try:
            authorize_task(a.control, a.data, a.task, a.gate_receipt)
        except RequestStateError as exc:
            code = str(exc)
            if code not in ("REQUEST_SUSPENDED", "REQUEST_CLOSED", "REQUEST_STATE_UNRESOLVED"):
                code = "REQUEST_STATE_UNRESOLVED"
            print(f"{a.task}: REHEARSAL_SKIPPED_LIFECYCLE:{code}")
            return 1
        except Exception:
            print(f"{a.task}: REHEARSAL_SKIPPED_LIFECYCLE:REQUEST_STATE_UNRESOLVED")
            return 1
        print(f"{a.task}: REHEARSAL_LIFECYCLE_OPEN")
        return 0

    # The execution step never receives a GitHub token. The AGE key is used
    # only by trusted decryption, removed from inherited command environment.
    # The pinned Worker still builds its own isolated acceptance environment.
    if any(os.environ.get(k) for k in ("GH_TOKEN", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN")):
        print(f"{a.task}: REHEARSAL_FAIL:UNEXPECTED_GITHUB_CREDENTIAL")
        return 1
    key = os.environ.pop("PILOT_HOLDOUT_AGE_KEY", "")
    try:
        if a.open_only:
            hand_over(a.control, a.data, a.task, a.gate_receipt)
            verdict = open_exam(a.control, a.data, a.task, a.private / a.task, a.age_bin, key)
            print(f"{a.task}: {verdict}")
            return 1 if verdict.startswith("REHEARSAL_FAIL") else 0
        consume_authorization(a.control, a.data, a.task, a.gate_receipt)
        from pilot.worker_v08 import product_isolation
        if remote_lot(a.control, a.task) is not None and not product_isolation.inside():
            verdict = "REHEARSAL_FAIL:PRODUCT_NOT_ISOLATED"      # CHG-1322: never next to the key
        else:
            verdict = rehearse_lot(a.control, a.data, a.task, a.private / a.task, a.age_bin, key)
    except Exception as exc:  # never print exam content
        verdict = "REHEARSAL_FAIL:ERROR_" + type(exc).__name__
    print(f"{a.task}: {verdict}")
    return 1 if verdict.startswith("REHEARSAL_FAIL") else 0


if __name__ == "__main__":
    raise SystemExit(main())
