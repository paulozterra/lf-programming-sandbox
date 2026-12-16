#!/usr/bin/env python3
"""T2: generic fail-closed OpenAPI/source/client checks."""
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import urlopen

import yaml

try:
    from openapi_spec_validator import validate_spec
except ImportError:
    validate_spec = None

METHODS = {"get","post","put","patch","delete","head","options"}


class ContractBlocked(ValueError):
    pass


def deny(code):
    raise ContractBlocked(code)


def load(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1000000:
        deny("CONTRACT_FILE_INVALID")
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        deny("CONTRACT_YAML_INVALID")
    if (not isinstance(value, dict) or not str(value.get("openapi", "")).startswith("3.")
            or not isinstance(value.get("info"), dict)
            or not value["info"].get("title") or not value["info"].get("version")
            or not isinstance(value.get("paths"), dict) or not value["paths"]):
        deny("CONTRACT_OPENAPI_INVALID")
    if validate_spec is None:
        deny("CONTRACT_SPEC_VALIDATOR_UNAVAILABLE")
    try:
        validate_spec(value)
    except Exception as exc:
        deny("CONTRACT_OPENAPI_INVALID:" + type(exc).__name__)
    return value


def operations(spec):
    ops = []
    for route, methods in spec["paths"].items():
        if not isinstance(route, str) or not route.startswith("/") or not isinstance(methods, dict):
            deny("CONTRACT_PATH_INVALID")
        for method, op in methods.items():
            if method not in METHODS:
                continue
            if not isinstance(op, dict) or not isinstance(op.get("responses"), dict):
                deny("CONTRACT_OPERATION_INVALID")
            ids = op.get("x-requirement-ids")
            if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i for i in ids):
                deny("CONTRACT_REQUIREMENT_EXTENSION_INVALID")
            ops.append((route, method, op))
    if not ops:
        deny("CONTRACT_OPERATIONS_MISSING")
    return ops


def _examples(obj, parents=(), in_example=False):
    """Block unredacted secret examples, including nested JSON payload values."""
    secret_terms = ("password", "passwd", "secret", "token", "api_key",
                    "apikey", "authorization", "private_key")
    placeholders = ("[REDACTED]", "<redacted>", "***", None)
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str):
                deny("CONTRACT_EXAMPLE_INVALID")
            sensitive = any(term in key.casefold() for term in secret_terms)
            if in_example and sensitive and value not in placeholders:
                deny("CONTRACT_SECRET_EXAMPLE")
            next_example = in_example or key in ("example", "examples", "default")
            if next_example and any(
                    any(term in piece.casefold() for term in secret_terms)
                    for piece in parents) and key in ("example", "examples", "default"):
                if value not in placeholders:
                    deny("CONTRACT_SECRET_EXAMPLE")
            if next_example and isinstance(value, str):
                lowered = value.casefold()
                if "bearer " in lowered or value.startswith("sk-"):
                    deny("CONTRACT_SECRET_EXAMPLE")
            _examples(value, parents + (key,), next_example)
    elif isinstance(obj, list):
        for part in obj:
            _examples(part, parents, in_example)


def _field_names(operation, spec=None):
    """Only schema properties and explicit parameters count as visible API fields.

    T36: local `#/components/...` references are followed (bounded, no cycles),
    so a valid OpenAPI that uses $ref for its request/response schemas counts."""
    names = set()
    seen_refs = set()
    def resolve(ref):
        if not (isinstance(spec, dict) and isinstance(ref, str) and ref.startswith("#/")) or ref in seen_refs:
            return None
        seen_refs.add(ref)
        node = spec
        for key in ref[2:].split("/"):
            if not isinstance(node, dict) or key not in node:
                return None
            node = node[key]
        return node
    def walk(value):
        if isinstance(value, dict):
            target = resolve(value.get("$ref")) if "$ref" in value else None
            if target is not None:
                walk(target)
            properties = value.get("properties")
            if isinstance(properties, dict):
                names.update(properties)
            for part in value.values():
                walk(part)
        elif isinstance(value, list):
            for part in value:
                walk(part)
    for parameter in operation.get("parameters", []):
        if isinstance(parameter, dict) and isinstance(parameter.get("name"), str):
            names.add(parameter["name"])
    walk(operation.get("requestBody", {}))
    walk(operation.get("responses", {}))
    return names


def required_contract_operations(rules):
    """Typed, source-backed contract exposure, independent of code ownership."""
    result = {}
    for rule in rules:
        config = rule.get("valor_config")
        if not isinstance(config, dict) or "required_contract_operations" not in config:
            continue
        ops = config["required_contract_operations"]
        rid = rule.get("requirement_id")
        if (not isinstance(rid, str) or not isinstance(ops, list) or not ops
                or any(not isinstance(op, str) or not re.fullmatch(
                    r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) /[A-Za-z0-9_/{}/.-]*",
                    op) for op in ops)
                or len(set(ops)) != len(ops)):
            deny("CONTRACT_REQUIRED_OPERATIONS_INVALID")
        for op in ops:
            result.setdefault(op, set()).add(rid)
    return {op: sorted(ids) for op, ids in sorted(result.items())}


def _check_skeleton(skeleton, module):
    if (not isinstance(skeleton, dict)
            or skeleton.get("schema_version") != "T2_CONTRACT_SKELETON_V1"
            or skeleton.get("functional_module") != module
            or skeleton.get("production_authority") is not False
            or any(not isinstance(skeleton.get(k), list)
                   for k in ("fields", "errors", "requirement_ids", "rules"))):
        deny("CONTRACT_SKELETON_INVALID")
    field_codes = set()
    api_names = set()
    for field in skeleton["fields"]:
        if (not isinstance(field, dict) or not isinstance(field.get("field_code"), str)
                or not field["field_code"] or not isinstance(field.get("required"), bool)):
            deny("CONTRACT_SKELETON_FIELD_INVALID")
        if (not isinstance(field.get("api_name"), str) or not field["api_name"].strip()
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field["api_name"])):
            deny("CAMPO_SIN_NOMBRE_API")
        api_names.add(field["api_name"])
        field_codes.add(field["field_code"])
    error_codes = set()
    for error in skeleton["errors"]:
        if (not isinstance(error, dict) or not isinstance(error.get("error_code"), str)
                or not error["error_code"]):
            deny("CONTRACT_SKELETON_ERROR_INVALID")
        error_codes.add(error["error_code"])
    requirements = skeleton["requirement_ids"]
    if not requirements or not all(isinstance(r, str) and r.startswith("REQ-") for r in requirements):
        deny("CONTRACT_SKELETON_REQUIREMENTS_INVALID")
    if (len(api_names) != len(skeleton["fields"])
            or len(field_codes) != len(skeleton["fields"])
            or len(error_codes) != len(skeleton["errors"])
            or len(set(requirements)) != len(requirements)):
        deny("CONTRACT_SKELETON_DUPLICATE")
    reused = skeleton.get("reused_endpoints", [])
    if (not isinstance(reused, list) or len(set(reused)) != len(reused)
            or any(not isinstance(op, str) or not re.fullmatch(
                r"(?:GET|POST|PUT|PATCH|DELETE|PAGE) /[A-Za-z0-9_/{}/.-]*", op)
                for op in reused)):
        deny("REUTILIZACION_INDETERMINADA")
    extended = skeleton.get("extended_endpoints", [])
    if (not isinstance(extended, list) or len(set(extended)) != len(extended)
            or not set(extended).issubset(set(reused))):
        deny("REUTILIZACION_INDETERMINADA")
    declared = required_contract_operations(skeleton["rules"])
    if (skeleton.get("required_contract_operations", {}) != declared
            or any(not set(ids) <= set(requirements) for ids in declared.values())):
        deny("CONTRACT_REQUIRED_OPERATIONS_INVALID")
    return api_names, error_codes, set(requirements)


def validate(path, skeleton, module):
    spec = load(path)
    fields, errors, required = _check_skeleton(skeleton, module)
    seen_requirements, seen_errors, seen_fields = set(), set(), set()
    # T33.3: PAGE entries are reused frontend pages (T7), not API operations;
    # the OpenAPI contract only governs HTTP endpoints.
    reused = {op for op in skeleton.get("reused_endpoints", []) if not op.startswith("PAGE ")}
    extended = {op for op in skeleton.get("extended_endpoints", []) if not op.startswith("PAGE ")}
    declared = skeleton.get("required_contract_operations", {})
    seen_extensions = set()
    seen_declared = set()
    for route, method, operation in operations(spec):
        identity = method.upper() + " " + route
        if identity in reused and identity not in extended and identity not in declared:
            deny("DUPLICA_COMPONENTE_EXISTENTE")
        if identity in declared:
            if not set(declared[identity]) <= set(operation["x-requirement-ids"]):
                deny("CONTRACT_DECLARED_ENDPOINT_REQUIREMENT_MISSING:" + identity)
            seen_declared.add(identity)
        if identity in extended:
            seen_extensions.add(identity)
        seen_requirements.update(operation["x-requirement-ids"])
        seen_fields.update(_field_names(operation, spec))
        for response in operation["responses"].values():
            if not isinstance(response, dict):
                deny("CONTRACT_RESPONSE_INVALID")
            codes = response.get("x-error-codes", [])
            if not isinstance(codes, list) or any(not isinstance(code, str) for code in codes):
                deny("CONTRACT_RESPONSE_ERROR_CODES_INVALID")
            seen_errors.update(codes)
    if set(declared) - seen_declared:
        deny("CONTRACT_DECLARED_ENDPOINT_MISSING:" + ",".join(sorted(set(declared) - seen_declared)))
    if extended - seen_extensions:
        deny("CONTRACT_DECLARED_ENDPOINT_MISSING:" + ",".join(sorted(extended - seen_extensions)))
    if required - seen_requirements:
        deny("CONTRACT_REQ_COVERAGE_MISSING:" + ",".join(sorted(required - seen_requirements)))
    if fields - seen_fields:
        deny("CONTRACT_FIELD_COVERAGE_MISSING:" + ",".join(sorted(fields - seen_fields)))
    if errors - seen_errors:
        deny("CONTRACT_ERROR_COVERAGE_MISSING:" + ",".join(sorted(errors - seen_errors)))
    _examples(spec)
    if "ficha_api" in skeleton:
        _ficha(Path(path), spec, skeleton["ficha_api"])
    return True


def _ficha(path, spec, declared):
    """CHG-0975: the generated contract may not differ from what the ficha
    declares. An operation the ficha declares and this contract does not have
    is compared against the versioned contract beside it that serves it."""
    import contract_ficha
    if not isinstance(declared, dict) or declared.get("schema_version") != contract_ficha.SCHEMA:
        deny("CONTRACT_SKELETON_INVALID")
    specs = {path.as_posix(): spec}
    for other in sorted(path.parent.glob("*.openapi.yaml")):
        if other.resolve() != path.resolve() and not other.is_symlink():
            try:
                value = yaml.safe_load(other.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, yaml.YAMLError):
                continue
            if isinstance(value, dict) and isinstance(value.get("paths"), dict):
                specs[other.as_posix()] = value
    diffs = contract_ficha.compare(specs, declared)
    if diffs:
        deny("CONTRACT_FICHA_DIFFERS:" + " | ".join(contract_ficha.line(d) for d in diffs[:20]))


def compare_live(path, live, pending_backend=frozenset()):
    """Every contract operation must be served live, except an operation whose
    requirement is owned by a BACKEND lot that is planned and not yet
    integrated (pending_backend). Returns the deferred operations."""
    if not isinstance(live, dict) or not isinstance(live.get("paths"), dict):
        deny("CONTRACT_LIVE_INVALID")
    deferred = []
    for route, method, op in operations(load(path)):
        if method not in live["paths"].get(route, {}):
            name = method.upper() + " " + route
            if set(op["x-requirement-ids"]) & set(pending_backend):
                deferred.append(name)
                continue
            deny("CONTRACT_LIVE_OPERATION_MISSING:" + name)
    return deferred


INTEGRATED_TASK = re.compile(r"\[CP3\.5\][^\n]*Verified native ([a-z][a-z0-9_-]{0,63}) run [0-9]+")


def integrated_tasks(root):
    """Task names integrated on the first-parent history of HEAD by the Train
    (CP3.5 'Verified native <task> run <id>' merges). A shallow or unreadable
    history is incomplete evidence and denies."""
    root = Path(root)
    try:
        shallow = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=root,
                                 check=True, capture_output=True, text=True).stdout.strip()
        bodies = subprocess.run(["git", "log", "--first-parent", "--format=%B%x00", "HEAD"],
                                cwd=root, check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        deny("CONTRACT_LIVE_PENDING_EVIDENCE_INCOMPLETE")
    if shallow != "false":
        deny("CONTRACT_LIVE_PENDING_EVIDENCE_INCOMPLETE")
    return frozenset(INTEGRATED_TASK.findall(bodies))


def pending_backend_requirements(root):
    """Requirement ids of BACKEND lots bound in a request's chain plan whose
    task has not been integrated by the Train. A request without a chain plan
    cannot run lots and contributes nothing (never widens the deferral)."""
    root = Path(root)
    done = integrated_tasks(root)
    from pilot.config.project_config import storage_path
    runs = storage_path("requests_root", root=root)
    pending = set()
    for lots_file in sorted(runs.glob("*/lots.json")):
        plan_file = lots_file.parent / "chain_plan.json"
        if not plan_file.is_file():
            continue
        if lots_file.is_symlink() or plan_file.is_symlink():
            deny("CONTRACT_LIVE_PENDING_EVIDENCE_INCOMPLETE")
        try:
            lots = json.loads(lots_file.read_text("utf-8"))["lots"]
            tasks = {b["lot_id"]: b["task_name"]
                     for b in json.loads(plan_file.read_text("utf-8"))["bindings"]}
        except (OSError, ValueError, KeyError, TypeError):
            deny("CONTRACT_LIVE_PENDING_EVIDENCE_INCOMPLETE")
        for lot in lots:
            if lot.get("area") != "BACKEND":
                continue
            task = tasks.get(lot.get("id"))
            if not isinstance(task, str):
                deny("CONTRACT_LIVE_PENDING_EVIDENCE_INCOMPLETE")
            if task in done:
                continue
            ids = lot.get("requirement_ids")
            if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
                deny("CONTRACT_LIVE_PENDING_EVIDENCE_INCOMPLETE")
            pending.update(ids)
    return frozenset(pending)


def _web():
    from pilot.config import project_config as _project
    return _project.generated_client_component()


def check_frontend(root):
    root = Path(root)
    source = _web()["source_roots"][0]
    if not (root / source).is_dir():
        deny("CONTRACT_FRONTEND_ROOT_MISSING")
    pattern = re.compile(r"(?<![a-zA-Z0-9_])(?:window[.])?fetch[ ]*[(]")
    for path in sorted((root / source).rglob("*")):
        if path.is_file() and path.suffix in (".ts", ".tsx") and "generated" not in path.parts:
            if pattern.search(path.read_text(encoding="utf-8")):
                deny("CONTRACT_MANUAL_FETCH_FORBIDDEN:" + str(path.relative_to(root)))
    return True


def check_generated(root):
    root = Path(root)
    web = _web()
    generated = web["generated_client"]["dir"]
    subprocess.run(["npm","--prefix",web["root"],"run",web["generated_client"]["script"]], cwd=root, check=True)
    diff = subprocess.run(["git","diff","--exit-code","--",generated],cwd=root)
    untracked = subprocess.run(["git","ls-files","--others","--exclude-standard",
                                "--",generated],cwd=root,check=True,
                               capture_output=True,text=True)
    if diff.returncode != 0 or untracked.stdout.strip():
        deny("CONTRACT_GENERATED_CLIENT_STALE")
    return True


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--contract", type=Path)
    p.add_argument("--skeleton", type=Path)
    p.add_argument("--module")
    p.add_argument("--compare-live")
    p.add_argument("--defer-pending-backend", action="store_true",
                   help="integration CI only: defer operations owned by a planned, not yet integrated BACKEND lot")
    p.add_argument("--check-frontend",type=Path)
    p.add_argument("--check-client",type=Path)
    a=p.parse_args()
    try:
        if a.contract and a.skeleton and a.module:
            validate(a.contract,json.loads(a.skeleton.read_text()),a.module)
        if a.compare_live:
            with urlopen(a.compare_live,timeout=15) as stream:
                live=json.load(stream)
            pending = (pending_backend_requirements(Path("."))
                       if a.defer_pending_backend else frozenset())
            for spec in sorted(Path("contracts").glob("*.openapi.yaml")):
                for name in compare_live(spec,live,pending):
                    print("CONTRACT_LIVE_DEFERRED:"+spec.name+":"+name)
        if a.check_frontend:
            check_frontend(a.check_frontend)
        if a.check_client:
            check_generated(a.check_client)
    except (ContractBlocked,ValueError,OSError,subprocess.CalledProcessError) as exc:
        print("BLOCKED:"+str(exc),file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
