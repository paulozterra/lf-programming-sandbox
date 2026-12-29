#!/usr/bin/env python3
"""T4 admission guards for governed native chain registration.

No model, oracle read, or hidden-test discovery. These checks execute on the
trusted main checkout, before prepare_native_lot.py is invoked.
"""
from __future__ import annotations

import json
import hashlib
import copy
from pathlib import Path
import re
import sys
import subprocess
import tempfile
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage, storage_path, repo_storage, product_top_dirs as _product_top_dirs

TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class AdmissionBlocked(ValueError):
    """Machine-readable T4 registration blocker."""


def require_green_base(sha: str, fetch) -> None:
    """Require a successful ci.yml run on exactly this main commit.

    GitHub's combined commit status is not sufficient: this project executes
    its CI through Actions, including workflow_dispatch.
    """
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise AdmissionBlocked("BASE_NO_VERDE")
    payload = fetch("actions/workflows/ci.yml/runs?head_sha=" + sha + "&per_page=100")
    if not isinstance(payload, dict):
        raise AdmissionBlocked("BASE_NO_VERDE")
    runs = payload.get("workflow_runs")
    count = payload.get("total_count")
    if not isinstance(runs, list) or type(count) is not int or count > 100:
        raise AdmissionBlocked("BASE_NO_VERDE")
    eligible = [run for run in runs
                if isinstance(run, dict) and run.get("head_sha") == sha
                and run.get("head_branch") == "main"
                and run.get("event") in ("push", "workflow_dispatch")
                and type(run.get("run_attempt")) is int]
    if not eligible:
        raise AdmissionBlocked("BASE_NO_VERDE")
    latest = max(eligible, key=lambda run: (run.get("created_at") or "", run.get("id") or 0))
    if latest.get("status") != "completed" or latest.get("conclusion") != "success":
        raise AdmissionBlocked("BASE_NO_VERDE")


def examinable_requirements(lot: dict):
    """Requirements a lot's exam and worker context are bound to: its own, or,
    for a characterization lot (implements none), the ones it pins.
    CHG-1112: the exam also covers the reused rules whose files the lot
    rewrites (exam_requirements); their text reaches the Worker apart, in
    reglas_negocio.json (business_context, reexamined_ids)."""
    if lot.get("lot_kind") == "CHARACTERIZATION":
        return lot.get("characterized_requirement_ids")
    return lot.get("requirement_ids")


def exam_requirements(lot: dict):
    """CHG-1112: the rules the lot's exam is bound to (exam_rule_coverage.lot_rules):
    examinable_requirements plus reexamined_requirement_ids."""
    here = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if here not in sys.path:
        sys.path.insert(0, here)
    import exam_rule_coverage as erc
    return erc.lot_rules(lot)


def missing_exam(root: Path, task: str) -> bool:
    """Inspect only the ciphertext path's existence, NEVER its contents."""
    if not isinstance(task, str) or not TASK.fullmatch(task):
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    path = root / "pilot" / "holdouts" / (task + ".oracle.json.age")
    if path.is_symlink():
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    return not path.is_file()


def public_exam_request(root: Path, request: str, binding: dict, lot: dict) -> tuple[str, str]:
    """Prepare only public request information; never embed oracle metadata."""
    task = binding["task_name"]
    if not TASK.fullmatch(task):
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    template = root / binding["template_path"]
    if template.is_symlink() or not template.is_file():
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    parsed = json.loads(template.read_text("utf-8"))
    spec = parsed.get("task_spec", {})
    if not isinstance(spec, dict):
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    scope = spec.get("write_path_patterns")
    if not isinstance(scope, list) or not scope or any(not isinstance(p, str) for p in scope):
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    # Use the authoritative public T2 skeleton when the lot references one.
    # Other areas still have a public task skeleton and REQ IDs in lots.json;
    # never guess a module or search encrypted examiner material.
    context = spec.get("context_path_patterns", [])
    skeleton_paths = [path for path in context if isinstance(path, str)
                      and re.fullmatch(r"contracts/[a-z0-9_-]+[.]skeleton[.]json", path)]
    requirements = exam_requirements(lot)
    if (not isinstance(requirements, list) or not requirements
            or any(not isinstance(r, str) or not r.startswith("REQ-") for r in requirements)):
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    if len(skeleton_paths) > 1:
        raise AdmissionBlocked("EXAMEN_PENDIENTE")
    public = {"schema_version": "T4_PUBLIC_TASK_SKELETON_V1",
              "area": lot.get("area"), "requirement_ids": requirements,
              "write_paths": scope}
    if skeleton_paths:
        skeleton_file = root / skeleton_paths[0]
        if skeleton_file.is_symlink() or not skeleton_file.is_file():
            raise AdmissionBlocked("EXAMEN_PENDIENTE")
        skeleton = json.loads(skeleton_file.read_text("utf-8"))
        if skeleton.get("schema_version") != "T2_CONTRACT_SKELETON_V1":
            raise AdmissionBlocked("EXAMEN_PENDIENTE")
        public = {key: skeleton[key] for key in ("schema_version", "functional_module",
                   "fields", "errors", "rules", "requirement_ids") if key in skeleton}
        # The skeleton covers what the lot implements; a rule re-examined
        # because the lot rewrites its files (CHG-1112) is not part of it.
        if not set(examinable_requirements(lot)).issubset(set(public.get("requirement_ids", []))):
            raise AdmissionBlocked("EXAMEN_PENDIENTE")
    body = ("Solicitud automática de examen independiente (T4).\n\n"
            f"- Pedido: `{request}`\n- Lote: `{lot['id']}`\n"
            f"- Task ID: `{task}`\n"
            f"- Rutas de escritura: `{json.dumps(scope, ensure_ascii=False)}`\n"
            f"- REQ: `{json.dumps(requirements, ensure_ascii=False)}`\n"
            "- Esqueleto público:\n\n```json\n"
            + json.dumps(public, ensure_ascii=False, indent=2, sort_keys=True)
            + "\n```\n\n"
            "El examinador independiente aporta el cifrado y su metadata. "
            "NO publicar claves ni resultados privados. "
            "La cadena permanece bloqueada con EXAMEN_PENDIENTE.")
    return "EXAM_REQUEST: " + task, body


def incremental_task(task: str, unavailable: set[str]) -> str:
    """Deterministically allocate an unused task suffix; never overwrite."""
    if not isinstance(task, str) or not TASK.fullmatch(task):
        raise AdmissionBlocked("TASK_INVALID")
    if task not in unavailable:
        return task
    for suffix in range(2, 1000):
        candidate = task + str(suffix)
        if TASK.fullmatch(candidate) and candidate not in unavailable:
            return candidate
    raise AdmissionBlocked("TASK_SUFFIX_EXHAUSTED")



def _legacy_template_matches(root: Path, newest: str, template_path: str,
                             desired: dict, registered: dict) -> bool:
    """Replay the exact pinned context enrichment used by registration.

    No second merge/allowlist approximation. Missing or stale historical
    evidence is not proof of equivalence: require a new independent exam.
    """
    try:
        from pathlib import PurePosixPath
        request = PurePosixPath(template_path).parts[len(repo_storage()["requests_root"].split("/"))]
        chain = json.loads((storage_path("requests_root", request, root=root) / "chain_plan.json")
                           .read_text("utf-8"))
        lots = json.loads((storage_path("requests_root", request, root=root) / "lots.json")
                          .read_text("utf-8"))
        bindings = [b for b in chain.get("bindings", [])
                    if b.get("template_path") == template_path]
        if len(bindings) != 1:
            return False
        lot_rows = [l for l in lots.get("lots", [])
                    if l.get("id") == bindings[0].get("lot_id")]
        if len(lot_rows) != 1:
            return False
        lot = lot_rows[0]
        base = registered.get("base_head_sha")
        if not isinstance(base, str) or not SHA.fullmatch(base):
            return False
        # Only immutable ancestors can attest a historical enrichment input.
        subprocess.run(["git", "-C", str(root), "merge-base",
                        "--is-ancestor", base, "HEAD"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=30)
        expected = copy.deepcopy(desired)
        for key in ("base_head_sha", "source_snapshot_sha256", "task_id"):
            if key in registered:
                expected[key] = registered[key]
        if not all(isinstance(x, str) for x in examinable_requirements(lot) or []):
            return False
        worker = root / "pilot/worker_v08"
        if str(worker) not in sys.path:
            sys.path.insert(0, str(worker))
        from register_task_context import register
        from visible_output_limit import limits_applied
        with tempfile.TemporaryDirectory(prefix="lf-t47-legacy-") as temp:
            historical = Path(temp) / "checkout"
            subprocess.run(["git", "-C", str(root), "worktree", "add",
                            "--detach", str(historical), base], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=45)
            try:
                # Historical commits predate project configuration. Supply the
                # current *validated* project contract to this detached,
                # disposable replay checkout, without changing its git tree.
                from pilot.config.project_config import active_project, load
                import shutil
                project_id = active_project(root=root)
                load(project_id, root=root)
                for relative in ("pilot/config/active_project.json",
                                 f"pilot/config/projects/{project_id}.json"):
                    original = root / relative
                    target = historical / relative
                    if target.exists() or target.is_symlink():
                        if target.is_symlink() or target.read_bytes() != original.read_bytes():
                            return False
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(original, target)
                receipt_path = historical / ".lf/worker-context" / newest / "receipt.json"
                if receipt_path.is_symlink() or not receipt_path.is_file():
                    return False
                receipt = json.loads(receipt_path.read_text("utf-8"))
                project = receipt.get("project_ref")
                if not isinstance(project, str) or not project:
                    return False
                # T33 business context was introduced after some genuine
                # registrations. The historical pinned receipt explicitly
                # attests whether that phase was active; do not infer it
                # from the current source's new defaults.
                context_paths = receipt.get("context_paths")
                if not isinstance(context_paths, list) or not all(
                        isinstance(p, str) for p in context_paths):
                    return False
                prefix = f".lf/worker-context/{newest}/"
                business = {prefix + "pantalla.json",
                            prefix + "reglas_negocio.json"}
                # CHG-1049: material read by exact reference is listed in
                # its index (in the context) instead of being in it.
                from context_references import INDEX
                references = None
                if prefix + INDEX in context_paths:
                    ref_path = historical / (prefix + INDEX)
                    if ref_path.is_symlink() or not ref_path.is_file():
                        return False
                    from context_references import stored_material
                    references = stored_material(ref_path.read_bytes())
                    if references is None:
                        return False
                present = (set(context_paths)
                           | {prefix + n for n in references or []}) & business
                if present not in (set(), business):
                    return False
                requirements = (examinable_requirements(lot)
                                if present == business else None)
                # T56: ekb.md is a looked-up input, not derivable offline.
                # Replay with the exact committed bytes the receipt attests.
                ekb = None
                if prefix + "ekb.md" in context_paths:
                    ekb_path = historical / (prefix + "ekb.md")
                    if ekb_path.is_symlink() or not ekb_path.is_file():
                        return False
                    ekb = ekb_path.read_bytes()
                # F4.6 (CHG-0789): the EKB manifest is replayed the same way.
                ekb_manifest = None
                if prefix + "ekb_manifest.json" in context_paths:
                    manifest_path = historical / (prefix + "ekb_manifest.json")
                    if manifest_path.is_symlink() or not manifest_path.is_file():
                        return False
                    ekb_manifest = manifest_path.read_bytes()
                # F4.3 (CHG-0791): the request memory is replayed the same way.
                request_memory = None
                if prefix + "memoria_pedido.md" in context_paths:
                    memory_path = historical / (prefix + "memoria_pedido.md")
                    if memory_path.is_symlink() or not memory_path.is_file():
                        return False
                    request_memory = memory_path.read_bytes()
                # CHG-1021: a lot registered with its view of the T7 report is
                # replayed with the same lot rules (the view itself is rebuilt
                # from the report of that commit and must match).
                reuse_view = None
                if prefix + "reutilizacion_lote.json" in context_paths:
                    view_path = historical / (prefix + "reutilizacion_lote.json")
                    if view_path.is_symlink() or not view_path.is_file():
                        return False
                    from reuse_view import stored_requirements
                    reuse_view = stored_requirements(view_path.read_bytes())
                    if reuse_view is None:
                        return False
                rebuilt, _ = register(
                    {"task_spec": expected}, project=project, area=lot["area"],
                    lot_paths=list(lot["write_paths"]), task_name=newest,
                    budget=expected.get("max_context_bytes", 240000),
                    root=historical, pinned=historical / "pilot/lf_profiles_pinned",
                    persist=False, requirement_ids=requirements,
                    **({"ekb_markdown": ekb} if ekb is not None else {}),
                    **({"ekb_manifest": ekb_manifest} if ekb_manifest is not None else {}),
                    **({"request_memory": request_memory} if request_memory is not None else {}),
                    **({"reuse_view_requirements": reuse_view} if reuse_view is not None else {}),
                    # CHG-1112: replayed with the reused rules it re-examines.
                    **({"reexamined_requirement_ids": lot["reexamined_requirement_ids"]}
                       if requirements is not None and "reexamined_requirement_ids" in lot
                       else {}),
                    **({"reference_material": references} if references is not None else {}),
                    # CHG-1061 registrations (the foreign sources the model did
                    # not read) are replayed with that same step; CHG-1049 needs
                    # it, since references come after it.
                    **({"yield_foreign_sources": True}
                       if receipt.get("context_yielded_foreign_sources") else {}),
                    # CHG-1229: the same for the browser gate read in place.
                    **({"reference_repository_files": True}
                       if receipt.get("context_repository_references") else {}),
                    # CHG-1027: replayed with the limit rule it was registered with.
                    visible_output_limits=limits_applied(registered))
                return rebuilt.get("task_spec") == registered
            finally:
                subprocess.run(["git", "-C", str(root), "worktree", "remove",
                                "--force", str(historical)], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=45)
    except (OSError, ValueError, KeyError, TypeError, ImportError, IndexError,
            subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False

def registration_variant(root: Path, base_task: str, template_path: str,
                         changed_since) -> str | None:
    """Choose an immutable retry only if the task template or relevant
    base files changed. Ignore generated registration/CI bookkeeping.

    changed_since(base_sha) must independently verify ancestry and return
    exact git-changed paths. Comparing the vendor's full-tree snapshot on
    current main would be incorrect: a registration merge itself changes it.
    """
    from fnmatch import fnmatch
    if not TASK.fullmatch(base_task):
        raise AdmissionBlocked("TASK_INVALID")
    directory = storage_path("registrations_root", root=root)
    if not directory.is_dir() or directory.is_symlink():
        raise AdmissionBlocked("TASK_DIRECTORY_INVALID")
    names = []
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file() or path.suffix != ".json":
            continue
        stem = path.stem
        if stem == base_task or (stem.startswith(base_task)
                and re.fullmatch(r"(?:[2-9]|[1-9][0-9]+)", stem[len(base_task):])):
            names.append(stem)
    if not names:
        return base_task
    def order(name):
        return 1 if name == base_task else int(name[len(base_task):])
    newest = max(names, key=order)
    record = json.loads((directory / (newest + ".json")).read_text("utf-8"))
    spec = record.get("task_spec")
    source = root / template_path
    if source.is_symlink() or not source.is_file() or not isinstance(spec, dict):
        raise AdmissionBlocked("TASK_REGISTRATION_INVALID")
    desired = json.loads(source.read_text("utf-8")).get("task_spec")
    if not isinstance(desired, dict):
        raise AdmissionBlocked("TASK_TEMPLATE_INVALID")
    # New registrations attest the *entire* original template task_spec.
    # Previous records are comparable only by re-running the pinned register
    # enrichment, never by ignoring a list of allowed differences.
    marker = object()
    stamped = record.get("template_sha256", marker)
    path = record.get("template_path", marker)
    if stamped is marker and path is marker:
        same_pack = _legacy_template_matches(root, newest, template_path,
                                             desired, spec)
    elif (isinstance(stamped, str) and SHA256.fullmatch(stamped)
          and path == template_path):
        same_pack = stamped == hashlib.sha256(
            (json.dumps(desired, sort_keys=True, separators=(",", ":"),
                        ensure_ascii=True) + "\n").encode("utf-8")
        ).hexdigest()
    else:
        same_pack = False
    base = spec.get("base_head_sha")
    if not isinstance(base, str) or not SHA.fullmatch(base):
        raise AdmissionBlocked("TASK_BASE_INVALID")
    changed = changed_since(base)
    if not isinstance(changed, set) or any(not isinstance(p, str) for p in changed):
        raise AdmissionBlocked("TASK_CHANGED_PATHS_INVALID")
    meaningful = set(desired.get("write_path_patterns", []))
    meaningful.update(desired.get("context_path_patterns", []))
    meaningful.update(p for p in desired.get("protected_path_patterns", [])
                      if isinstance(p, str)
                      and p.startswith(_product_top_dirs()))
    for path in changed:
        if any(fnmatch(path, pattern) for pattern in meaningful
               if isinstance(pattern, str)):
            return incremental_task(base_task, set(names))
    if same_pack:
        return None
    return incremental_task(base_task, set(names))


# Explicit HTTP outcome assertions from existing protected Java tests. Do not
# interpret test names, comments, or free-form expectations as executable facts.
_HTTP_STATUS = {
    "Ok": 200, "Created": 201, "Accepted": 202, "NoContent": 204,
    "BadRequest": 400, "Unauthorized": 401, "Forbidden": 403,
    "NotFound": 404, "Conflict": 409, "UnprocessableEntity": 422,
    "InternalServerError": 500, "ServiceUnavailable": 503,
}
_ENDPOINT = re.compile(
    r"(?<!\w)(?P<method>get|post|put|patch|delete)\s*\(\s*"
    r'["\x27](?P<route>/[^"\x27]+)["\x27]', re.I)
_STATUS = re.compile(r"status\(\)\s*\.\s*is(?P<name>[A-Za-z]+)\(\)")
_TEST_TYPES = {".java", ".ts", ".tsx"}


def _route_matches(template: str, actual: str) -> bool:
    segments = []
    for part in template.split("/"):
        if part.startswith("{") and part.endswith("}"):
            segments.append(r"[^/]+")
        else:
            segments.append(re.escape(part))
    return re.fullmatch("/".join(segments), actual) is not None


def protected_test_conflict(root: Path, lot: dict, binding: dict) -> None:
    """Block only a demonstrable HTTP-status contradiction with a signed-in
    contract. Never rewrite an existing test; don't infer test semantics.

    If the contract isn't yet produced (CONTRATO lot), no comparison is
    possible at this stage. The native Worker still runs protected tests.
    """
    from fnmatch import fnmatch
    ref = lot.get("contract_context_ref")
    if not isinstance(ref, str) or not re.fullmatch(r"contracts/[a-z0-9_-]+[.]openapi[.]yaml", ref):
        return
    contract = root / ref
    if not contract.exists():
        return  # contract lot precedes its consumers
    if contract.is_symlink() or not contract.is_file():
        raise AdmissionBlocked("TEST_PROTEGIDO_EN_CONFLICTO")
    try:
        import yaml
        doc = yaml.safe_load(contract.read_text("utf-8"))
    except Exception as exc:
        raise AdmissionBlocked("TEST_PROTEGIDO_EN_CONFLICTO") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict):
        raise AdmissionBlocked("TEST_PROTEGIDO_EN_CONFLICTO")
    template = root / binding["template_path"]
    if template.is_symlink() or not template.is_file():
        raise AdmissionBlocked("TEST_PROTEGIDO_EN_CONFLICTO")
    spec = json.loads(template.read_text("utf-8")).get("task_spec", {})
    patterns = spec.get("protected_path_patterns", [])
    if not isinstance(patterns, list):
        raise AdmissionBlocked("TEST_PROTEGIDO_EN_CONFLICTO")
    from pilot.config import project_config as _project
    roots = tuple(root / name for name in _project.affected_test_roots())
    for folder in roots:
        if not folder.is_dir() or folder.is_symlink():
            continue
        for file in sorted(folder.rglob("*")):
            if not file.is_file() or file.suffix not in _TEST_TYPES:
                continue
            relative = file.relative_to(root).as_posix()
            if not any(isinstance(p, str) and fnmatch(relative, p) for p in patterns):
                continue
            source = file.read_text("utf-8")
            for found in _ENDPOINT.finditer(source):
                # An assertion must belong to this invocation; crossing the
                # next request would attribute an unrelated expectation.
                tail = source[found.end():found.end() + 1200]
                next_request = _ENDPOINT.search(tail)
                if next_request:
                    tail = tail[:next_request.start()]
                statuses = list(_STATUS.finditer(tail))
                if not statuses:
                    continue
                method = found.group("method").lower()
                route = found.group("route")
                targets = [methods for pattern, methods in doc["paths"].items()
                           if isinstance(pattern, str)
                           and isinstance(methods, dict)
                           and _route_matches(pattern, route)
                           and isinstance(methods.get(method), dict)]
                if len(targets) != 1:
                    continue
                operation = targets[0][method]
                responses = operation.get("responses", {})
                if not isinstance(responses, dict):
                    raise AdmissionBlocked("TEST_PROTEGIDO_EN_CONFLICTO")
                for assertion in statuses:
                    expected = _HTTP_STATUS.get(assertion.group("name"))
                    if (expected is not None and str(expected) not in responses
                            and "default" not in responses):
                        raise AdmissionBlocked("TEST_PROTEGIDO_EN_CONFLICTO:"
                                               + relative + ":" + method.upper()
                                               + ":" + route + ":" + str(expected))
