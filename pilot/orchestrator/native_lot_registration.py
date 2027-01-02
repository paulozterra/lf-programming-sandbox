#!/usr/bin/env python3
"""CP3.4 native per-lot handoff, entirely offline; no Worker model execution.

Two-stage process:
  register: uses the *actual* pinned connector and emits context/native task.
  export: after committing context, invokes export_task_pack.py against the
          task's exact base commit (never fabricates captured model payload).
No GitHub push, merge or approval is performed by this script.
"""
from __future__ import annotations
# Direct-script entrypoint: resolve the trusted repository root from this file,
# not from the caller's working directory or PYTHONPATH.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import is_other_project, project_ref, storage_path, storage

import argparse
import contextlib
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

# CHG-1208 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ORCHESTRATOR = Path(__file__).resolve().parent
ROOT = ORCHESTRATOR.parents[1]
WORKER = ROOT / "pilot/worker_v08"
sys.path.insert(0, str(WORKER))

sys.path.insert(0, str(ORCHESTRATOR))
from t4_admission import examinable_requirements
from native_lot_binding import NativeLotBlocked, map_profile, real_write_paths, next_ready
from worker_template_contract import validate_template_worker
from register_task_context import (
    ContextBlocked, canonical, expanded_context_size, native_registration_bytes, register,
    write_native_registration,
)
from export_task_pack import export
from programming_agent_runner.hashutil import source_snapshot_sha256

SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
TASK_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")


def blocked(message: str):
    raise NativeLotBlocked(message)


def git(root: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, text=True, timeout=30).stdout.strip()
    except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired):
        blocked("CP34_GIT_UNAVAILABLE")


def load(folder: Path, name: str) -> dict:
    target = folder / name
    if target.is_symlink() or not target.is_file():
        blocked("CP34_INPUT_MISSING:" + name)
    try:
        return json.loads(target.read_text("utf-8"))
    except (UnicodeError, ValueError):
        blocked("CP34_INPUT_INVALID:" + name)


def verify_handoffs(root: Path, lots: dict, proofs: list[dict], tip: str = "HEAD") -> set[str]:
    """A dependent lot never unlocks based on caller-supplied IDs alone.

    CP3.4 validates only explicit, existing merge evidence. The later CP3.6
    stage remains responsible for automatically discovering those receipts.
    """
    completed = set()
    by_id = {item["id"]: item for item in lots.get("lots", [])}
    if not isinstance(proofs, list):
        blocked("CP34_HANDOFF_PROOF_INVALID")
    for proof in proofs:
        if not isinstance(proof, dict):
            blocked("CP34_HANDOFF_PROOF_INVALID")
        lot_id = proof.get("lot_id")
        sha = proof.get("merge_sha")
        files = proof.get("expected_files")
        if (lot_id not in by_id or lot_id in completed or
                not isinstance(sha, str) or not SHA40.fullmatch(sha) or
                not isinstance(files, list) or
                not files or not all(isinstance(f, str) for f in files)
                or not set(files) <= set(by_id[lot_id]["write_paths"])):
            blocked("CP34_HANDOFF_PROOF_INVALID")
        # Prove SHA is on current HEAD history (caller should work on main
        # containing the predecessor merge), not just any reachable object.
        git(root, "merge-base", "--is-ancestor", sha, tip)
        for path in files:
            git(root, "cat-file", "-e", f"{sha}:{path}")
        completed.add(lot_id)
    return completed


def choose(root: Path, request: str, lot_id: str, proofs: list[dict], remote: dict | None = None):
    """`remote` (composite_lot.begin, CHG-1145): the lot's code and its
    predecessors' merges are the product's, not the route's."""
    folder = storage_path("requests_root", root=root) / request
    if folder.is_symlink() or not folder.is_dir():
        blocked("CP34_RUN_INVALID")
    state, lots = load(folder, "state.json"), load(folder, "lots.json")
    if state.get("stage") != "LOTS_PLANNED":
        blocked("CP34_LOTS_NOT_PLANNED")
    if state.get("lots_sha256") != hashlib.sha256(canonical(lots)).hexdigest():
        blocked("CP34_LOTS_SHA_DRIFT")
    completed = (verify_handoffs(root, lots, proofs) if remote is None else
                 verify_handoffs(remote["product"], lots, proofs, remote["record"]["product_sha"]))
    candidates = {lot["id"]: lot for lot in next_ready(lots, completed)}
    if lot_id not in candidates:
        blocked("CP34_DEPENDENCY_NOT_VERIFIED")
    lot = candidates[lot_id]
    return folder, lot, map_profile(lot["profile_code"], lot["area"]), real_write_paths(
        root if remote is None else remote["source"], lot["area"], lot["write_paths"], lot=lot)


@contextlib.contextmanager
def lot_source(root: Path, request: str, task_name: str, *, fetch=None):
    """CHG-1145: None for a lot of the sandbox (nothing is read or changed);
    for a remote one, what composite_lot.begin gives, with the product's
    configuration active meanwhile."""
    import tempfile
    from pilot.orchestrator import composite_lot, composite_source
    with tempfile.TemporaryDirectory(prefix="cp34-remote-") as tmp:
        try:
            found = composite_lot.remote_destination(root, request)
            if found is not None:
                found = composite_lot.begin(root, request, task_name, Path(tmp), fetch=fetch)
        except (composite_lot.CompositeLotBlocked, composite_source.CompositeError) as exc:
            blocked("CP34_" + str(exc))
        with composite_lot.active(None if found is None else found["project"]):
            yield found


def verify_holdout(root: Path, name: str, config: dict) -> tuple[str, str]:
    sha = config.get("holdout_sha256")
    ref = config.get("holdout_ref")
    if not isinstance(sha, str) or not SHA64.fullmatch(sha):
        blocked("CP34_HOLDOUT_SHA_REQUIRED")
    expected = f"pilot/holdouts/{name}.oracle.json.age"
    if ref != expected:
        blocked("CP34_HOLDOUT_REF_INVALID")
    path = root / ref
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        blocked("CP34_HOLDOUT_CIPHERTEXT_MISSING")
    # Never inspect or decrypt the holdout or infer its plaintext checksum.
    return sha, ref


def common(root: Path, folder: Path, lot: dict, mapped: dict,
           paths: list[str], task_name: str, template: dict):
    if not TASK_ID.fullmatch(task_name):
        blocked("CP34_TASK_ID_INVALID")
    if not isinstance(template, dict) or "task_spec" not in template:
        blocked("CP34_TEMPLATE_INVALID")
    spec = template["task_spec"]
    if not isinstance(spec, dict) or spec.get("max_attempts") != 1:
        blocked("CP34_TEMPLATE_INVALID")
    if sorted(spec.get("write_path_patterns", [])) != paths:
        blocked("CP34_SCOPE_MISMATCH")
    head = git(root, "rev-parse", "HEAD")
    if not SHA40.fullmatch(head) or spec.get("base_head_sha") != head:
        blocked("CP34_BASE_NOT_PINNED_TO_HEAD")
    if git(root, "status", "--porcelain"):
        blocked("CP34_WORKTREE_NOT_CLEAN")
    if spec.get("schema_version") != 1:
        blocked("CP34_TASK_SCHEMA_INVALID")
    return spec, head


def _lot_skills(artifacts: dict[str, bytes], task_name: str) -> list:
    try:
        receipt = json.loads(artifacts[f".lf/worker-context/{task_name}/receipt.json"])
        return [s.get("code") for s in receipt.get("skills", []) if isinstance(s, dict)]
    except (KeyError, ValueError, AttributeError):
        return []


def _ekb_client_path() -> None:
    ekb_dir = Path(__file__).resolve().parents[1] / "ekb"
    if str(ekb_dir) not in sys.path:
        sys.path.insert(0, str(ekb_dir))


def _lot_ekb_context(area: str, artifacts: dict[str, bytes], task_name: str,
                     paths: list[str]) -> tuple[bytes | None, bytes | None, str]:
    skills = _lot_skills(artifacts, task_name)
    _ekb_client_path()
    try:
        from route_ekb import lot_context
    except ImportError:
        return None, None, "EKB_CONTEXT_SKIPPED:CLIENT_MISSING"
    # F4.6 (CHG-0789): by catalogue codes + route-scoped text, with the T56
    # text search kept as its own section; the manifest always says why.
    return lot_context(area, skills, paths)


def _lot_ekb_lookup(area: str, artifacts: dict[str, bytes], task_name: str,
                    paths: list[str]) -> dict | None:
    """CHG-0893: the same F4.6 read as _lot_ekb_context, kept to render it
    again within the context budget. None when the EKB client is missing."""
    skills = _lot_skills(artifacts, task_name)
    _ekb_client_path()
    try:
        from route_ekb import lot_lookup_context
    except ImportError:
        return None
    return lot_lookup_context(area, skills, paths)


def _render_ekb(found: dict | None, max_bytes: int | None = None):
    if found is None:
        return None, None, "EKB_CONTEXT_SKIPPED:CLIENT_MISSING"
    _ekb_client_path()
    from route_ekb import render_lot_context
    return render_lot_context(found, max_bytes=max_bytes)


def worker_context_bytes(root: Path, spec: dict, artifacts: dict[str, bytes]) -> int:
    """CHG-0893: the bytes the vendored Worker counts against max_context_bytes.

    Same rule as worker_workspace.build_model_context at export: every
    tracked file of the registration commit (HEAD plus these artifacts) that
    matches context_path_patterns, its path plus its content. Registration
    used to compare a smaller estimate (template patterns only, no derived
    sources, no path bytes), so a lot over budget failed only at export.
    """
    from programming_agent_runner.worker_spec import path_matches_any
    try:
        listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached"],
                                check=True, capture_output=True, timeout=60).stdout
        tracked = {item.decode("utf-8") for item in listed.split(b"\0") if item}
    except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        blocked("CP34_GIT_UNAVAILABLE")
    patterns = tuple(spec["context_path_patterns"])
    total = 0
    for relative in sorted(tracked | set(artifacts)):
        if not path_matches_any(relative, patterns):
            continue
        if relative in artifacts:
            data = artifacts[relative]
        else:
            path = root / relative
            if not path.exists():
                continue
            data = path.read_bytes()
        total += len(relative.encode("utf-8")) + len(data)
    return total


# CHG-0893: what ekb.md and ekb_manifest.json add beyond their own bytes
# (their two paths and two digests in receipt.json); only used to size the
# trim when register()'s own estimate already refuses the EKB.
EKB_OVERHEAD_BYTES = 1024
FIT_ROUNDS = 4


def lot_context_registration(root: Path, folder: Path, lot: dict, paths: list[str],
                             task_name: str, template: dict, project: str, *,
                             ekb_lookup=None, request_root: Path | None = None
                             ) -> tuple[dict, dict[str, bytes], dict]:
    """The lot's registered context, within the Worker's budget (CHG-0893).

    Same files as before for every lot that fits. When it would not fit,
    what is not about this lot gives way first: the request's T7 report is
    replaced by the lot's view of it (CHG-1021, reuse_view: its own rules
    whole, the rest only where they cite a file the lot reads; every control
    still reads the whole report). Then the advisory material, in this
    order: the request memory (as before, F4.3), then the lowest-ranked EKB
    entries (listed in ekb_manifest.json). Last, only where the registration
    used to stop (CHG-1061, context_yield): once more without the code of the
    other implementation area, with the memory and the EKB back, trimmed again
    as above; then (CHG-1229), only for a FRONTEND characterization lot, the
    browser gate's source is read in the repository by path and sha256. If the rest alone exceeds the budget, the registration stops
    here, before any commit.
    """
    # CHG-1145: of a remote lot, `root` is its composed workspace and
    # `request_root` the route, where the request's folder and history are.
    remote_extra = {} if request_root is None else {"request_root": request_root}
    # CHG-1144 (D6): an exam or a call that names another project of the route
    # never registers this one's lot.
    if is_other_project(project):
        blocked("CP34_PROJECT_REF_MISMATCH")
    budget = template["task_spec"].get("max_context_bytes", 240000)
    template_context = list(template["task_spec"].get("context_path_patterns", []))
    from reuse_view import REPORT as REUSE_REPORT
    has_report = sum(1 for p in template_context
                     if isinstance(p, str) and REUSE_REPORT.fullmatch(p)) == 1
    view_extra: dict = {}
    foreign_extra: dict = {}
    reference_extra: dict = {}
    repository_extra: dict = {}

    def build(memory_extra: dict, ekb: bytes | None, ekb_manifest: bytes | None):
        # CHG-1021: the view, when asked for; CHG-1061: the foreign sources out.
        # CHG-1049: the screen-wide material by exact reference, last.
        extra = {**memory_extra, **view_extra, **foreign_extra, **repository_extra, **reference_extra}
        # CHG-1112: the text of the reused rules the lot's exam examines again
        # (absent field: the same registration as before).
        if "reexamined_requirement_ids" in lot:
            extra["reexamined_requirement_ids"] = lot["reexamined_requirement_ids"]
        return register(
            template, project=project, area=lot["area"], lot_paths=paths, task_name=task_name,
            budget=budget, root=root, persist=False,
            requirement_ids=examinable_requirements(lot), **extra, **remote_extra, ekb_markdown=ekb,
            ekb_manifest=ekb_manifest)

    def log(**row):
        print(json.dumps({**row, "task_name": task_name}), file=sys.stderr)

    def use_view() -> bool:
        """CHG-1021: the lot's view of the T7 report, once, if it has one."""
        nonlocal view_extra
        if view_extra or not has_report:
            return False
        view_extra = {"reuse_view_requirements": sorted(
            r for r in lot.get("requirement_ids") or [] if isinstance(r, str))}
        log(reuse_view="REUSE_VIEW_LOT:CONTEXT_BUDGET")
        # API budget (LF-ROUTE-GITHUB-ACTIONS-API-QUOTA): the view reads the
        # report from the tree; no GitHub call.
        print("API_CALLS:CP34_REUSE_VIEW:0", file=sys.stderr)
        return True

    def use_foreign() -> bool:
        """CHG-1061: once, last, and only if the lot reads such sources."""
        nonlocal foreign_extra
        from context_yield import foreign_sources, STATUS
        if foreign_extra or not foreign_sources(template_context, lot["area"]):
            return False
        foreign_extra = {"yield_foreign_sources": True}
        log(foreign_sources=STATUS)
        # API budget: decided from the template's paths; no GitHub call.
        print("API_CALLS:CP34_FOREIGN_SOURCES:0", file=sys.stderr)
        return True

    def use_repository() -> bool:
        """CHG-1229: once, after the foreign sources, and only for a FRONTEND
        characterization lot whose context has the browser gate's source."""
        nonlocal repository_extra
        from context_references import repository_files, REPOSITORY_STATUS
        if (repository_extra or lot.get("lot_kind") != "CHARACTERIZATION" or lot["area"] != "FRONTEND"
                or not repository_files(template_context, paths)):
            return False
        repository_extra = {"reference_repository_files": True}
        log(repository_references=REPOSITORY_STATUS)
        # API budget: decided from the template's paths; no GitHub call.
        print("API_CALLS:CP34_REPOSITORY_REFERENCES:0", file=sys.stderr)
        return True

    def use_references() -> bool:
        """CHG-1049: once, after everything else, and only for a lot the plan
        marks (lot_split context_references: no split of it fits)."""
        nonlocal reference_extra
        material = lot.get("context_references")
        if reference_extra or not material:
            return False
        reference_extra = {"reference_material": list(material)}
        log(context_references="CONTEXT_REFERENCES:" + "+".join(material))
        # API budget: decided from the plan; no GitHub call.
        print("API_CALLS:CP34_CONTEXT_REFERENCES:0", file=sys.stderr)
        return True

    while True:
        try:
            first, first_artifacts = build({}, None, None)
            break
        except ContextBlocked as exc:
            # register()'s own estimate refuses even the context without EKB
            # nor memory: the view first (CHG-1021), then, where it used to
            # stop, the foreign sources (CHG-1061), then the references (CHG-1049).
            # CHG-1049: for a lot that reads its visual spec by reference, the
            # spec's own cap (it protects the context) is the same kind of stop.
            over = "CONTEXT_BUDGET_EXCEEDED" in str(exc) or (
                "CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE" in str(exc)
                and "especificacion_visual.json" in (lot.get("context_references") or []))
            if not over or not (use_view() or use_foreign() or use_repository() or use_references()):
                raise
    first_view, first_foreign = dict(view_extra), dict(foreign_extra)
    first_reference, first_repository = dict(reference_extra), dict(repository_extra)
    output, artifacts = first, first_artifacts
    # T56: consult the EKB for this lot (area, its skills, its paths). Only
    # a trusted step with the read secret adds ekb.md; it never blocks.
    found = (ekb_lookup or _lot_ekb_lookup)(lot["area"], artifacts, task_name, paths)
    ekb, ekb_manifest, ekb_status = _render_ekb(found)
    log(route_ekb=ekb_status)
    # F4.3 (CHG-0791): a variant/successor also receives the memory of this
    # same task in this same request. Gated by LF_REQUEST_MEMORY=1 (trusted
    # CP3.6 step only); it never blocks the registration.
    memory, memory_status = _lot_request_memory(
        root if request_root is None else request_root, folder, lot, task_name, output, artifacts)
    log(request_memory=memory_status)
    # With the memory first; if the context exceeds the budget, once more
    # without it (the memory is advisory and never blocks a registration).
    memory_extra = {"request_memory": memory} if memory is not None else {}
    start = (memory_extra, memory_status, ekb, ekb_manifest, ekb_status)
    fixed = None
    # One more round only when the view is used (CHG-1021): every other lot
    # gets exactly the rounds it had before.
    rounds, done = FIT_ROUNDS, 0
    while True:
        while done < rounds:
            done += 1
            over = None
            try:
                if (ekb is None and ekb_manifest is None and not memory_extra
                        and view_extra == first_view and foreign_extra == first_foreign
                        and repository_extra == first_repository
                        and reference_extra == first_reference):
                    output, artifacts = first, first_artifacts
                else:
                    output, artifacts = build(memory_extra, ekb, ekb_manifest)
                limit = output["task_spec"]["max_context_bytes"]
                total = worker_context_bytes(root, output["task_spec"], artifacts)
                log(worker_context_bytes=total, max_context_bytes=limit)
                over = total - limit
            except ContextBlocked as exc:
                # register()'s own, smaller estimate already refuses this context.
                if "CONTEXT_BUDGET_EXCEEDED" not in str(exc):
                    raise
            if over is not None and over <= 0:
                # CHG-1202: also the files the lot will write (its literal
                # write paths): the programmer learns it before writing.
                _path_order(root, [*artifacts, *(p for p in paths if not set(p) & set("*?["))],
                            strict=False)
                statuses = {"route_ekb": ekb_status, "request_memory": memory_status}
                if view_extra:
                    statuses["reuse_view"] = "REUSE_VIEW_LOT:CONTEXT_BUDGET"
                if foreign_extra:
                    from context_yield import STATUS
                    statuses["foreign_sources"] = STATUS
                if repository_extra:
                    from context_references import REPOSITORY_STATUS
                    statuses["repository_references"] = REPOSITORY_STATUS
                if reference_extra:
                    statuses["context_references"] = "CONTEXT_REFERENCES:" + "+".join(
                        reference_extra["reference_material"])
                return output, artifacts, statuses
            if use_view():
                rounds += 1
                fixed = None
                continue
            if memory_extra:
                memory_extra, memory_status = {}, "REQUEST_MEMORY_OMITTED:CONTEXT_BUDGET"
                log(request_memory=memory_status)
                continue
            if ekb is None:
                break
            current = len(ekb) + len(ekb_manifest)
            if over is None:
                # Size the trim by both counts of the context without the EKB:
                # the Worker's and register()'s own (template patterns on disk).
                if fixed is None:
                    base, base_artifacts = ((first, first_artifacts)
                                            if view_extra == first_view and foreign_extra == first_foreign
                                            and repository_extra == first_repository
                                            and reference_extra == first_reference
                                            else build({}, None, None))
                    counted = template_context
                    if view_extra:
                        counted = [p for p in counted
                                   if not (isinstance(p, str) and REUSE_REPORT.fullmatch(p))]
                    if foreign_extra:
                        from context_yield import foreign_sources
                        gone = set(foreign_sources(template_context, lot["area"]))
                        counted = [p for p in counted if p not in gone]
                    if repository_extra:
                        from context_references import repository_files
                        gone = set(repository_files(template_context, paths))
                        counted = [p for p in counted if p not in gone]
                    fixed = max(worker_context_bytes(root, base["task_spec"], base_artifacts),
                                expanded_context_size(root, counted, set(base_artifacts))
                                + sum(map(len, base_artifacts.values())))
                over = max(1, fixed + current + EKB_OVERHEAD_BYTES - budget)
            ekb, ekb_manifest, ekb_status = _render_ekb(found, max_bytes=current - over)
            log(route_ekb=ekb_status)
        # CHG-1061: where it used to stop, start the fitting again without the
        # foreign sources, with the memory and the EKB as they first came.
        # CHG-1229: then, a FRONTEND characterization lot, with the gate read in place.
        # CHG-1049: then, for a lot the plan marks, with its references.
        if not (use_foreign() or use_repository() or use_references()):
            break
        memory_extra, memory_status, ekb, ekb_manifest, ekb_status = start
        rounds, fixed = done + FIT_ROUNDS, None
    blocked("CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES")


def _path_order(root: Path, written, *, strict: bool = True) -> None:
    """CHG-1202: main's tracked files plus what this registration writes must
    sort the same as text and as the Worker's folder walk (path_order);
    otherwise the Worker would refuse this task and every later one. Not
    strict (the context count, also used outside a checkout): a folder that
    is not a Git work tree is not checked here; the seal always is."""
    from path_order import PathOrderConflict, check_tree
    if not strict and subprocess.run(["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
                                     capture_output=True).returncode != 0:
        return
    try:
        check_tree(root, add=written)
    except PathOrderConflict as exc:
        blocked(str(exc))
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        blocked("ORDEN_RUTAS_NO_VERIFICABLE")


def _lot_request_memory(root: Path, folder: Path, lot: dict, task_name: str,
                        output: dict, artifacts: dict[str, bytes]) -> tuple[bytes | None, str]:
    """F4.3 (CHG-0791): memoria_pedido.md for a variant/successor; never blocks."""
    if os.environ.get("LF_REQUEST_MEMORY") != "1":
        return None, "REQUEST_MEMORY_DISABLED"
    try:
        from request_memory import for_registration
        spec = output.get("task_spec", output)
        rules = artifacts.get(f".lf/worker-context/{task_name}/reglas_negocio.json")
        return for_registration(root, folder.name, lot["id"], task_name, spec, rules)
    except Exception as exc:  # the memory is advisory: registration goes on without it
        return None, "REQUEST_MEMORY_FAILED:" + type(exc).__name__


def register_lot(root: Path, folder: Path, lot: dict, mapped: dict,
                 paths: list[str], task_name: str, template: dict,
                 holdout: dict, *, template_path: str | None = None,
                 remote: dict | None = None) -> dict:
    spec, base = common(root, folder, lot, mapped, paths, task_name, template)
    sha, ref = verify_holdout(root, task_name, holdout)
    # CHG-0893: EKB, memory and the Worker's exact context count, in one place
    # the route rehearsal can also run without a holdout.
    reading, extra = root, {}
    if remote is not None:
        # CHG-1145: the code the Worker will see, at the base it was composed at.
        reading, extra = remote["source"], {"request_root": root}
        template = copy.deepcopy(template)
        template["task_spec"]["base_head_sha"] = remote["base"]
    output, artifacts, _statuses = lot_context_registration(
        reading, folder, lot, paths, task_name, template,
        holdout.get("project_ref", project_ref()), **extra)
    enriched = output["task_spec"]
    validate_template_worker({"task_spec": enriched}, lot["area"])
    native_registration_bytes(enriched, sha, ref, task_name)
    native_file = WORKER / "native_tasks" / (task_name + ".json")
    if native_file.exists() or native_file.is_symlink():
        blocked("CP34_TASK_ALREADY_REGISTERED")
    for rel, raw in artifacts.items():
        target = root / rel
        if target.is_symlink() or (target.exists() and target.read_bytes() != raw):
            blocked("CP34_CONTEXT_CONFLICT")
    for rel, raw in artifacts.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    stamp_path = None
    stamp_sha = None
    if template_path is not None:
        candidate = root / template_path
        if (candidate.is_symlink() or not candidate.is_file()
                or not candidate.resolve().is_relative_to((storage_path("requests_root", root=root)).resolve())):
            blocked("CP34_TEMPLATE_PROVENANCE_INVALID")
        origin = json.loads(candidate.read_text("utf-8"))
        source_spec = origin.get("task_spec") if isinstance(origin, dict) else None
        if not isinstance(source_spec, dict):
            blocked("CP34_TEMPLATE_PROVENANCE_INVALID")
        stamp_path = template_path
        stamp_sha = hashlib.sha256(canonical(source_spec)).hexdigest()
    write_native_registration(root, task_name, native_file, enriched, sha, ref,
                              stamp_path, stamp_sha,
                              **({} if remote is None else {"composite": remote["record"]}))
    return {"status": "CONTEXT_CREATED_NOT_COMMITTED", "task_name": task_name,
            "lot_id": lot["id"], "base_head_sha": base,
            "profile": mapped, "write_paths": paths,
            "context_paths": sorted(artifacts),
            "native_task": native_file.relative_to(root).as_posix(),
            "production_authority": False}


def _remote_lot(root: Path, task_name: str) -> dict | None:
    """The registration's remote lot, checked against its request's
    destination; None for a lot of the sandbox."""
    from pilot.orchestrator import composite_lot
    try:
        return composite_lot.resolve(root, task_name)
    except composite_lot.CompositeLotBlocked as exc:
        blocked("CP34_" + str(exc))


def _seal_remote(root: Path, task_name: str, spec: dict, remote: dict, head: str,
                 fetch) -> tuple[dict, dict]:
    """CHG-1145: compose the workspace with the context committed at `head`
    and the same product commit the registration read."""
    import tempfile
    from pilot.orchestrator import composite_lot, composite_source
    with tempfile.TemporaryDirectory(prefix="cp34-seal-") as tmp:
        try:
            product = (fetch or composite_lot.fetch_on_main)(
                remote["product_repo"], remote["product_sha"], Path(tmp) / "product.git")
            record, base = composite_lot.seal(
                root, task_name, destination=remote["destination"], product=product,
                product_sha=remote["product_sha"], route_sha=head, output=Path(tmp) / "source")
        except (composite_lot.CompositeLotBlocked, composite_source.CompositeError) as exc:
            blocked("CP34_" + str(exc))
        _path_order(Path(tmp) / "source", ())
        sealed = dict(spec, base_head_sha=base,
                      source_snapshot_sha256=source_snapshot_sha256(Path(tmp) / "source"))
    return sealed, {"composite": record}


@contextlib.contextmanager
def _base_tree(root: Path, base: str, task_name: str, remote: dict | None, tmp: Path, fetch):
    """The tree the Worker will hash: the route's commit in a worktree or, for
    a remote lot, the composition of its record (it must give `base`)."""
    source = tmp / "source"
    if remote is not None:
        from pilot.orchestrator import composite_lot, composite_source
        try:
            composite_lot.prepare(root, task_name, source, fetch=fetch)
        except (composite_lot.CompositeLotBlocked, composite_source.CompositeError) as exc:
            blocked("CP34_" + str(exc))
        yield source
        return
    # The Worker hashes the base source tree. Never export from the control
    # checkout containing the newer sealed registration commit.
    git(root, "worktree", "add", "--detach", str(source), base)
    try:
        yield source
    finally:
        git(root, "worktree", "remove", "--force", str(source))


def seal_lot(root: Path, folder: Path, lot: dict, mapped: dict,
             paths: list[str], task_name: str, template: dict, holdout: dict, *,
             fetch=None) -> dict:
    """After committing generated context, pin the native task to that commit.

    This deliberately precedes any export. The seal itself must be committed
    before export so the Worker sees exactly the intended task and context.
    """
    sha, ref = verify_holdout(root, task_name, holdout)
    task_file = WORKER / "native_tasks" / (task_name + ".json")
    record = load(WORKER / "native_tasks", task_name + ".json")
    spec = record.get("task_spec")
    if (not isinstance(spec, dict) or record.get("holdout_sha256") != sha
            or record.get("holdout_ref") != ref
            or sorted(spec.get("write_path_patterns", [])) != paths):
        blocked("CP34_NATIVE_REGISTRATION_DRIFT")
    if git(root, "status", "--porcelain"):
        blocked("CP34_WORKTREE_NOT_CLEAN")
    head = git(root, "rev-parse", "HEAD")
    # CHG-1145: a remote lot's base is a composed commit; the route's commit it
    # was registered at is in its record.
    remote = _remote_lot(root, task_name)
    old = spec.get("base_head_sha") if remote is None else remote["route_sha"]
    if old == head or not SHA40.fullmatch(old or ""):
        blocked("CP34_SEAL_BASE_INVALID")
    if git(root, "merge-base", "--is-ancestor", old, head):
        # Success of merge-base has empty stdout. A failing command is
        # handled by git() and therefore fails closed.
        pass
    for name in ("profile.md", "skills.md", "receipt.json"):
        git(root, "cat-file", "-e", f"{head}:.lf/worker-context/{task_name}/{name}")
    # CHG-1202: the committed tree the Worker will list, as it lists it.
    _path_order(root, ())
    composite = {}
    if remote is None:
        sealed = dict(spec, base_head_sha=head,
                      source_snapshot_sha256=source_snapshot_sha256(root))
    else:
        sealed, composite = _seal_remote(root, task_name, spec, remote, head, fetch)
    # Validate the sealed input against the identical Worker parser used in
    # native_run; registration-time SHA mutations cannot bypass T16.
    validate_template_worker({"task_spec": sealed}, lot["area"])
    payload = native_registration_bytes(sealed, sha, ref, task_name,
                                        record.get("template_path"),
                                        record.get("template_sha256"), **composite)
    task_file.write_bytes(payload)
    return {"status": "SEALED_NEEDS_COMMIT", "base_head_sha": sealed["base_head_sha"],
            "native_task": task_file.relative_to(root).as_posix(),
            "production_authority": False}


def export_lot(root: Path, folder: Path, lot: dict, mapped: dict,
               paths: list[str], task_name: str, template: dict, holdout: dict, *,
               fetch=None) -> dict:
    sha, ref = verify_holdout(root, task_name, holdout)
    record = load(WORKER / "native_tasks", task_name + ".json")
    spec = record.get("task_spec")
    if (record.get("holdout_sha256") != sha or record.get("holdout_ref") != ref
            or not isinstance(spec, dict)):
        blocked("CP34_NATIVE_REGISTRATION_DRIFT")
    if sorted(spec.get("write_path_patterns", [])) != paths:
        blocked("CP34_SCOPE_MISMATCH")
    base = spec.get("base_head_sha")
    if not isinstance(base, str) or not SHA40.fullmatch(base):
        blocked("CP34_BASE_INVALID")
    # The native Worker reads the base commit, not the present checkout. The
    # three generated files MUST be in that base before export.
    remote = _remote_lot(root, task_name)
    committed = base if remote is None else remote["route_sha"]
    for name in ("profile.md", "skills.md", "receipt.json"):
        rel = f".lf/worker-context/{task_name}/{name}"
        git(root, "cat-file", "-e", f"{committed}:{rel}")
    if git(root, "status", "--porcelain"):
        blocked("CP34_WORKTREE_NOT_CLEAN")
    pack_dir = folder / "proposal_requests"
    pack_dir.mkdir(exist_ok=True)
    pack_path = pack_dir / (task_name + ".task-pack.json")
    if pack_path.exists() or pack_path.is_symlink():
        blocked("CP34_PACK_EXISTS")
    # export_task_pack consumes the raw WorkerTaskSpec, not its wrapper.
    # Temporary specs never enter the git repository or the proposal pack.
    import tempfile
    with tempfile.TemporaryDirectory(prefix="cp34-source-") as tmp:
        with _base_tree(root, base, task_name, remote, Path(tmp), fetch) as source:
            raw_spec = Path(tmp) / "task.json"
            raw_spec.write_bytes(canonical(spec))
            try:
                pack_hash = export(source, raw_spec, pack_path)
            except RuntimeError as exc:
                # The vendor capture reports only a bounded machine code;
                # CP3.5/CP3.6 must not bury this behind a generic traceback.
                message = str(exc)
                match = re.fullmatch(
                    r"NATIVE_CAPTURE_FAILED_OR_PREFLIGHT_BLOCKED:([A-Z][A-Z0-9_]{0,79})",
                    message)
                blocked("CP34_EXPORT_" + match.group(1)
                        if match else "CP34_EXPORT_FAILED")
    request = {"schema_version": "CP34_NATIVE_PROPOSAL_REQUEST_V1",
               "status": "PROPOSAL_REQUEST_ONLY",
               "task_name": task_name, "lot_id": lot["id"],
               "branch": "lf/native-proposal/" + task_name,
               "base_head_sha": base, "task_spec_path": "pilot/worker_v08/native_tasks/" + task_name + ".json",
               "task_pack_path": pack_path.relative_to(root).as_posix(),
               "task_pack_sha256": pack_hash,
               "profile": mapped,
               "production_authority": False, "model_invoked": False,
               "merge_authorized": False}
    target = pack_dir / (task_name + ".proposal-request.json")
    if target.exists() or target.is_symlink():
        blocked("CP34_REQUEST_EXISTS")
    from native_submission_contract import enrich_request
    # CHG-1028: the contract names the lot's assigned programmer (GPT if none).
    from pilot.orchestrator.programmer_assignment import author_for, AUTHORS, DEFAULT
    author = author_for(folder.name, task_name, root=root)
    target.write_bytes(canonical(enrich_request(request, spec) if author == AUTHORS[DEFAULT]
                                 else enrich_request(request, spec, author)))
    return request


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--request-id", required=True)
    ap.add_argument("--lot-id", required=True)
    ap.add_argument("--task-name", required=True)
    ap.add_argument("--template", type=Path, required=True)
    ap.add_argument("--holdout-metadata", type=Path, required=True)
    ap.add_argument("--handoff-proof", type=Path, action="append", default=[],
                    help="One JSON proof per merged predecessor (lot_id, merge_sha, expected_files)")
    ap.add_argument("--phase", choices=("register", "seal", "export"), required=True)
    args = ap.parse_args()
    try:
        proofs = [json.loads(path.read_text("utf-8")) for path in args.handoff_proof]
        template = json.loads(args.template.read_text("utf-8"))
        metadata = json.loads(args.holdout_metadata.read_text("utf-8"))
        with lot_source(args.root, args.request_id, args.task_name) as remote:
            folder, lot, mapped, paths = choose(
                args.root, args.request_id, args.lot_id, proofs, remote)
            if args.phase == "register":
                result = register_lot(args.root, folder, lot, mapped, paths,
                                      args.task_name, template, metadata, remote=remote)
            elif args.phase == "seal":
                result = seal_lot(args.root, folder, lot, mapped, paths,
                                  args.task_name, template, metadata)
            else:
                result = export_lot(args.root, folder, lot, mapped, paths,
                                    args.task_name, template, metadata)
    except (NativeLotBlocked, ContextBlocked, OSError, ValueError, KeyError) as exc:
        print("CP34_BLOCKED:" + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
