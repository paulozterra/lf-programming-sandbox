#!/usr/bin/env python3
"""CHG-0931: an exam must keep the contract of its request.

An exam that simulates API responses could hand the candidate a response the
request's OpenAPI contract does not allow (a required field missing, a field
the schema forbids, a value outside its pattern), and a proposal that keeps
the contract would then fail. This module is the single control, with two
independent callers: ``publish_exam`` (before the reference is built, with the
detail the examiner needs) and the T40 rehearsal (on the decrypted oracle,
with only a closed code).

New exams (convention v3, CHG-0931) declare every simulated response as data,
a pure literal at module level::

    LF_API_RESPONSES = {
        "<name>": {"operation": "GET /path/{id}", "status": 401, "body": {...}},
    }

and simulate them only with the preamble's ``lf_api_route(page_or_context,
"<name>")``, which derives the URL and the method from ``operation``. The
literal is read with ``ast.literal_eval`` (nothing runs) and ``wrap`` embeds
it in the oracle, so what is checked is exactly what is served. The v3 lint
(``lint_api``) rejects any other way to simulate a response.

Exams published before (no declaration) get a best-effort static reading of
their literal ``route.fulfill(...)`` calls, only in the T40 and only as a
note: what cannot be read is NO_EXTRAIBLE, never a failure.

Self-contained on purpose: the T40 runs it as ``lf-python -I`` (the pinned
runtime has PyYAML and openapi-schema-validator; the T40's own python does
not). The parsing functions use the standard library only; the validator is
imported lazily. The command line prints one JSON line and never the body of
a response or anything else of the exam.
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

SCHEMA = "LF_EXAM_API_CONTRACT_V1"
DECLARATION = "LF_API_RESPONSES"
HELPER = "lf_api_route"
ENTRY_KEYS = {"operation", "status", "body"}
NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
OPERATION = re.compile(r"(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) (/[A-Za-z0-9._~{}/-]*)\Z")
MAX_ENTRIES = 64
MAX_BODY_BYTES = 64 * 1024
CONTRACT_REF = re.compile(r"contracts/[a-z0-9_-]+[.]openapi[.]yaml\Z")
TOOL_TIMEOUT = 120

# Codes (closed list).
CONTRADICTS = "EXAM_CASE_CONTRADICTS_CONTRACT"
NOT_LITERAL = "EXAM_API_RESPONSES_NOT_LITERAL"
UNDECLARED = "EXAM_V3_LINT_API_SIMULATION_UNDECLARED"
UNRESOLVED = "EXAM_CONTRACT_UNRESOLVED"
UNAVAILABLE = "EXAM_CONTRACT_VALIDATOR_UNAVAILABLE"
# Motives of CONTRADICTS (the only detail the T40 prints).
OPERACION_INEXISTENTE = "OPERACION_INEXISTENTE"
STATUS_INEXISTENTE = "STATUS_INEXISTENTE"
CUERPO_FUERA_DE_ESQUEMA = "CUERPO_FUERA_DE_ESQUEMA"
VALOR_DISTINTO = "VALOR_DISTINTO"
# CHG-1081: an operation the lot's contract does not serve, named by a rule of
# the request's ficha, that no contract serves, or that more than one serves.
OPERACION_SIN_CONTRATO = "OPERACION_SIN_CONTRATO"
OPERACION_EN_VARIOS_CONTRATOS = "OPERACION_EN_VARIOS_CONTRATOS"
MOTIVES = (OPERACION_INEXISTENTE, STATUS_INEXISTENTE, CUERPO_FUERA_DE_ESQUEMA, VALOR_DISTINTO,
           OPERACION_SIN_CONTRATO, OPERACION_EN_VARIOS_CONTRATOS)
# Outcomes of a reading.
SIN_SIMULACION = "SIN_SIMULACION"
NO_EXTRAIBLE = "NO_EXTRAIBLE"
CONFORME = "CONFORME"
CONTRADICE = "CONTRADICE"

# v3 lint: the known ways to simulate a response outside the helper. Not a
# sandbox (like the v2 lint): the examiner's discipline, written down.
SIMULATION_ATTRS = frozenset({"fulfill", "route_from_har", "route_web_socket",
                              "serve_forever", "start_server", "bind", "listen"})
SERVER_MODULES = ("http.server", "socketserver", "wsgiref", "xmlrpc.server", "aiohttp", "flask",
                  "fastapi", "uvicorn", "werkzeug", "bottle", "tornado", "twisted")
SERVER_TEXT = ("http.server", "SimpleHTTPServer")
# A simulation written as text (a test file the exam writes and runs apart):
# a literal naming it is rejected too. lf_api_route(...) is a call, not text.
SIMULATION_TEXT = (".fulfill(", ".route(", "route_from_har")
SCHEMA_KEYS = frozenset({"type", "enum", "pattern", "format", "$ref", "properties", "items",
                         "allOf", "oneOf", "anyOf", "maxLength", "minLength", "minimum",
                         "maximum", "additionalProperties", "nullable"})


class ApiContractError(ValueError):
    pass


# ------------------------------------------------------------------ declaration

def _json_value(value) -> bool:
    if value is None or type(value) in (bool, int, str):
        return True
    if type(value) is float:
        return value == value and value not in (float("inf"), float("-inf"))
    if type(value) is list:
        return all(_json_value(item) for item in value)
    if type(value) is dict:
        return all(type(k) is str and _json_value(v) for k, v in value.items())
    return False


def valid_entries(value) -> bool:
    """Shape of a declaration: {name: {operation, status[, body]}}."""
    if type(value) is not dict or not 1 <= len(value) <= MAX_ENTRIES:
        return False
    for name, entry in value.items():
        if type(name) is not str or not NAME.fullmatch(name) or type(entry) is not dict:
            return False
        if not {"operation", "status"} <= set(entry) <= ENTRY_KEYS:
            return False
        if type(entry["operation"]) is not str or not OPERATION.fullmatch(entry["operation"]):
            return False
        if type(entry["status"]) is not int or not 100 <= entry["status"] <= 599:
            return False
        if "body" in entry:
            if not _json_value(entry["body"]):
                return False
            if len(json.dumps(entry["body"], ensure_ascii=False).encode("utf-8")) > MAX_BODY_BYTES:
                return False
    return True


def _mentions(tree, name: str) -> int:
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == name:
            count += 1
        elif isinstance(node, ast.Attribute) and node.attr == name:
            count += 1
        elif isinstance(node, ast.arg) and node.arg == name:
            count += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            count += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            count += sum(1 for a in node.names if (a.asname or a.name.split(".")[0]) == name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names:
            count += 1
    return count


def declared_responses(script: str):
    """The exam's declaration, or None when it declares none. Raises
    ApiContractError(NOT_LITERAL) when the declaration is not one module-level
    pure literal of the right shape, never touched again by the exam."""
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return None   # the exam lint reports it
    if _mentions(tree, DECLARATION) == 0:
        return None
    assigns = [node for node in tree.body if isinstance(node, ast.Assign)
               and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
               and node.targets[0].id == DECLARATION]
    if len(assigns) != 1 or _mentions(tree, DECLARATION) != 1:
        raise ApiContractError(NOT_LITERAL)
    try:
        value = ast.literal_eval(assigns[0].value)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        raise ApiContractError(NOT_LITERAL) from None
    if not valid_entries(value):
        raise ApiContractError(NOT_LITERAL)
    return value


def _module_names(node) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    module = node.module or ""
    return [module] + [module + "." + alias.name for alias in node.names]


def _simulation_text(node) -> bool:
    """A text literal (str, bytes or a fixed part of an f-string) that names
    a simulation or a server: written to a file the exam runs apart."""
    if not isinstance(node, ast.Constant) or not isinstance(node.value, (str, bytes)):
        return False
    text = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
    return any(item in text for item in SERVER_TEXT + SIMULATION_TEXT)


def lint_api(script: str) -> None:
    """v3 lint for a new exam: a simulated response exists only as an entry of
    LF_API_RESPONSES served by lf_api_route. Raises ApiContractError."""
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return   # the exam lint reports it
    uses_helper = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in SIMULATION_ATTRS:
            raise ApiContractError(UNDECLARED)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for module in _module_names(node):
                if any(module == m or module.startswith(m + ".") for m in SERVER_MODULES):
                    raise ApiContractError(UNDECLARED)
        if _simulation_text(node):
            raise ApiContractError(UNDECLARED)
        if isinstance(node, ast.Name) and node.id == HELPER:
            if not isinstance(node.ctx, ast.Load):
                raise ApiContractError(UNDECLARED)
            uses_helper = True
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == HELPER
                or isinstance(node, ast.arg) and node.arg == HELPER
                or isinstance(node, (ast.Import, ast.ImportFrom))
                and any((a.asname or a.name.split(".")[0]) == HELPER for a in node.names)):
            raise ApiContractError(UNDECLARED)
    declared = declared_responses(script)
    if uses_helper and declared is None:
        raise ApiContractError(UNDECLARED)


def wrapped_body(oracle_manifest: bytes | str | dict) -> str | None:
    """The examiner's body inside a v2 oracle (``_LF_BODY``), or the script
    of a legacy oracle. None when the manifest is not one command."""
    try:
        manifest = (json.loads(oracle_manifest) if isinstance(oracle_manifest, (bytes, str))
                    else oracle_manifest)
        commands = manifest["commands"]
        if not isinstance(commands, list) or len(commands) != 1:
            return None
        argv = commands[0]["argv"]
        script = "".join(argv[3:]) if len(argv) > 3 else ""
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return None
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "_LF_BODY"
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            return node.value.value
    return script


# ------------------------------------------------------- published exams (T40)

def _glob_regex(glob: str) -> str:
    """Playwright's URL glob: ** any text, * any text without '/', {a,b}."""
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "{":
            end = glob.find("}", i)
            if end < 0:
                raise ValueError("glob")
            out.append("(?:" + "|".join(re.escape(x) for x in glob[i + 1:end].split(",")) + ")")
            i = end + 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return "".join(out)


class _Unreadable(Exception):
    pass


def _literal(node, constants: dict):
    if isinstance(node, ast.Name):
        if node.id not in constants:
            raise _Unreadable()
        return copy.deepcopy(constants[node.id])
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        raise _Unreadable() from None


def _module_constants(tree) -> dict:
    counts: dict[str, int] = {}
    values = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            counts[node.id] = counts.get(node.id, 0) + 1
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)):
            try:
                values[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                continue
    return {k: v for k, v in values.items() if counts.get(k) == 1}


def _fulfilled(call, constants: dict) -> dict:
    if call.args or any(k.arg is None for k in call.keywords):
        raise _Unreadable()
    kw = {k.arg: k.value for k in call.keywords}
    if set(kw) - {"status", "json", "body", "content_type", "headers"}:
        raise _Unreadable()
    status = _literal(kw["status"], constants) if "status" in kw else 200
    if type(status) is not int:
        raise _Unreadable()
    if "json" in kw and "body" in kw:
        raise _Unreadable()
    if "json" in kw:
        body = _literal(kw["json"], constants)
        return {"status": status, "has_body": True, "body": body, "json": True}
    if "body" in kw:
        node = kw["body"]
        if (isinstance(node, ast.Call) and not node.keywords and len(node.args) == 1
                and (isinstance(node.func, ast.Attribute) and node.func.attr == "dumps"
                     or isinstance(node.func, ast.Name) and node.func.id == "dumps")):
            return {"status": status, "has_body": True, "body": _literal(node.args[0], constants),
                    "json": True}
        text = _literal(node, constants)
        if type(text) is not str:
            raise _Unreadable()
        if text == "":
            return {"status": status, "has_body": False, "body": None, "json": False}
        try:
            return {"status": status, "has_body": True, "body": json.loads(text), "json": True}
        except ValueError:
            return {"status": status, "has_body": True, "body": text, "json": False}
    return {"status": status, "has_body": False, "body": None, "json": False}


def _methods(handler) -> set | None:
    found = set()
    for node in ast.walk(handler):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        if not any(isinstance(s, ast.Attribute) and s.attr == "method" for s in sides):
            continue
        for side in sides:
            if isinstance(side, ast.Constant) and isinstance(side.value, str):
                found.add(side.value.upper())
            elif isinstance(side, (ast.Tuple, ast.List, ast.Set)):
                found |= {e.value.upper() for e in side.elts
                          if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    return found or None


def extract_published(script: str) -> tuple[str, list[dict]]:
    """Best-effort static reading of a published exam's simulated responses:
    (SIN_SIMULACION, []), (NO_EXTRAIBLE, []) or ("EXTRAIDA", rows). A row
    names a URL pattern (regex), the methods its handler filters (or None)
    and one literal response."""
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return NO_EXTRAIBLE, []
    fulfills = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute) and n.func.attr == "fulfill"]
    other = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in SIMULATION_ATTRS - {"fulfill"}:
            other = True
        if _simulation_text(node):   # a simulation written as text: it exists, unread
            other = True
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
                any(m == s or m.startswith(s + ".") for s in SERVER_MODULES) for m in _module_names(node)):
            other = True
    if not fulfills:
        return (NO_EXTRAIBLE if other else SIN_SIMULACION), []
    if other:
        return NO_EXTRAIBLE, []
    constants = _module_constants(tree)
    functions: dict[str, list] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.setdefault(node.name, []).append(node)
    owner: dict[int, list] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "route"):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        url = node.args[0] if node.args else kw.get("url")
        handler = node.args[1] if len(node.args) > 1 else kw.get("handler")
        if url is None or handler is None:
            continue
        if isinstance(url, ast.Constant) and isinstance(url.value, str):
            try:
                pattern = ("glob", _glob_regex(url.value))
            except ValueError:
                continue
        elif (isinstance(url, ast.Call) and isinstance(url.func, ast.Attribute)
              and url.func.attr == "compile" and len(url.args) == 1
              and isinstance(url.args[0], ast.Constant) and isinstance(url.args[0].value, str)):
            pattern = ("regex", url.args[0].value)
        else:
            continue
        if isinstance(handler, ast.Lambda):
            bodies = [handler]
        elif isinstance(handler, ast.Name) and len(functions.get(handler.id, [])) == 1:
            bodies = functions[handler.id]
        else:
            continue
        for body in bodies:
            inner = [n for n in ast.walk(body) if n in fulfills]
            methods = _methods(body) if len(inner) == 1 else None
            for call in inner:
                owner.setdefault(id(call), []).append((pattern, methods))
    rows = []
    for call in fulfills:
        bound = owner.get(id(call), [])
        if len(bound) != 1:
            return NO_EXTRAIBLE, []
        try:
            response = _fulfilled(call, constants)
        except _Unreadable:
            return NO_EXTRAIBLE, []
        (kind, pattern), methods = bound[0]
        rows.append(dict(response, pattern_kind=kind, pattern=pattern,
                         methods=sorted(methods) if methods else None))
    return "EXTRAIDA", rows


# ------------------------------------------------------------------ contract

def load_contract(path: Path) -> dict:
    """The contract as data (PyYAML, pinned runtime). Raises UNRESOLVED."""
    import yaml
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1000000:
        raise ApiContractError(UNRESOLVED)
    try:
        spec = yaml.safe_load(path.read_text("utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ApiContractError(UNRESOLVED) from None
    if (not isinstance(spec, dict) or not str(spec.get("openapi", "")).startswith("3.")
            or not isinstance(spec.get("paths"), dict)):
        raise ApiContractError(UNRESOLVED)
    return spec


def resolve_pointer(document, pointer: str):
    """RFC 6901 over the parsed document. Raises KeyError."""
    if pointer == "":
        return document
    if not pointer.startswith("/"):
        raise KeyError(pointer)
    node = document
    for raw in pointer[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and token in node:
            node = node[token]
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            node = node[int(token)]
        else:
            raise KeyError(pointer)
    return node


def deref(node, spec: dict, depth: int = 0):
    """The node with every local $ref replaced (OpenAPI 3.0: siblings of a
    $ref are ignored). Raises ApiContractError(UNRESOLVED) on a cycle or an
    external reference."""
    if depth > 32:
        raise ApiContractError(UNRESOLVED)
    if isinstance(node, dict):
        if "$ref" in node:
            ref = node["$ref"]
            if not isinstance(ref, str) or not ref.startswith("#"):
                raise ApiContractError(UNRESOLVED)
            try:
                target = resolve_pointer(spec, ref[1:])
            except KeyError:
                raise ApiContractError(UNRESOLVED) from None
            return deref(target, spec, depth + 1)
        return {k: deref(v, spec, depth + 1) for k, v in node.items()}
    if isinstance(node, list):
        return [deref(v, spec, depth + 1) for v in node]
    return node


def _validator(schema: dict):
    from openapi_schema_validator import OAS30ReadValidator, oas30_format_checker
    return OAS30ReadValidator(schema, format_checker=oas30_format_checker)


def body_conforms(schema, body, spec: dict) -> bool:
    return not any(True for _ in _validator(deref(schema, spec)).iter_errors(body))


def _template_regex(template: str) -> re.Pattern:
    parts = ["[^/]+" if re.fullmatch(r"\{[^/{}]+\}", seg) else re.escape(seg)
             for seg in template.split("/")]
    return re.compile("(?:/.*)?" + "/".join(parts) + "/?")


def operations(spec: dict) -> list[tuple[str, str]]:
    ops = []
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(path, str) or not isinstance(item, dict):
            continue
        for method, op in item.items():
            if method.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS") \
                    and isinstance(op, dict):
                ops.append((method.upper(), path))
    return sorted(ops)


def response_motive(spec: dict, method: str, path: str, status: int, has_body: bool,
                    body, json_body: bool = True) -> str | None:
    """None when the response keeps the contract, else its motive."""
    item = (spec.get("paths") or {}).get(path)
    op = item.get(method.lower()) if isinstance(item, dict) else None
    if not isinstance(op, dict):
        return OPERACION_INEXISTENTE
    responses = op.get("responses") or {}
    key = next((k for k in (str(status), f"{status // 100}XX", "default") if k in responses), None)
    if key is None:
        return STATUS_INEXISTENTE
    response = deref(responses[key], spec)
    content = response.get("content") if isinstance(response, dict) else None
    content = content if isinstance(content, dict) else {}
    if not has_body:
        return CUERPO_FUERA_DE_ESQUEMA if content and status not in (204, 304) else None
    media = [k for k in sorted(content) if "json" in k]
    if not json_body:
        return None if any("json" not in k for k in content) else CUERPO_FUERA_DE_ESQUEMA
    if not media:
        return CUERPO_FUERA_DE_ESQUEMA
    schema = (content[media[0]] or {}).get("schema") if isinstance(content[media[0]], dict) else None
    if schema is None:
        return None
    return None if body_conforms(schema, body, spec) else CUERPO_FUERA_DE_ESQUEMA


# ------------------------------------- operations of another screen (CHG-1081)
#
# An exam may also simulate an operation its lot's contract does not serve when
# all three hold: a rule of the request's ficha names it (a string of the rule's
# configuration that is exactly "METHOD /path"), exactly one versioned contract
# (contracts/*.openapi.yaml) serves it, and the response keeps that contract with
# the same check as the lot's own operations (response_motive). Anything else
# stays as before: an operation no rule names is OPERACION_INEXISTENTE; one the
# ficha names that no contract serves is OPERACION_SIN_CONTRATO and one that
# several contracts serve is OPERACION_EN_VARIOS_CONTRATOS (fails closed).

def named_operations(package) -> list[str]:
    """The operations a rule of the request's ficha names (analysis.json,
    applicable_rules[].valor_config): every string that is exactly one
    operation. Standard library only (the T40 calls it)."""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str) and OPERATION.fullmatch(node.strip()):
            found.add(node.strip())

    for rule in (package.get("applicable_rules") or []) if isinstance(package, dict) else []:
        if isinstance(rule, dict):
            walk(rule.get("valor_config"))
    return sorted(found)


def request_named_operations(folder: Path) -> list[str]:
    """named_operations of a request folder's analysis.json; [] without it."""
    analysis = Path(folder) / "analysis.json"
    if not analysis.is_file() or analysis.is_symlink():
        return []
    try:
        return named_operations(json.loads(analysis.read_text("utf-8")))
    except (OSError, ValueError):
        return []


def _serves(spec: dict, method: str, path: str) -> bool:
    item = (spec.get("paths") or {}).get(path)
    return isinstance(item, dict) and isinstance(item.get(method.lower()), dict)


def foreign_specs(contract: Path | None, named: list[str], folder: Path | None) -> dict:
    """{operation: [spec, ...]}: for each named operation the lot's contract
    does not serve, the other versioned contracts of ``folder`` (never a
    symbolic link) that serve it, by exact method and path. Raises
    ApiContractError(UNRESOLVED) on a contract that cannot be read."""
    if not named or folder is None or not Path(folder).is_dir():
        return {}
    own = Path(contract).resolve() if contract is not None else None
    lot_spec = load_contract(Path(contract)) if contract is not None else {}
    others = []
    for path in sorted(Path(folder).glob("*.openapi.yaml")):
        if path.is_symlink() or not CONTRACT_REF.fullmatch("contracts/" + path.name):
            continue
        if own is not None and path.resolve() == own:
            continue
        others.append(load_contract(path))
    out = {}
    for op in named:
        method, _, route = op.partition(" ")
        if _serves(lot_spec, method, route):
            continue
        out[op] = [spec for spec in others if _serves(spec, method, route)]
    return out


def check_declared(spec: dict, declared: dict, foreign: dict | None = None) -> list[dict]:
    """Every declared response against the contract: sorted findings.
    ``foreign`` (CHG-1081, foreign_specs): the other contracts of the
    operations the ficha names."""
    findings = []
    for name in sorted(declared):
        entry = declared[name]
        method, _, path = entry["operation"].partition(" ")
        motive = response_motive(spec, method, path, entry["status"], "body" in entry,
                                 entry.get("body"))
        if motive == OPERACION_INEXISTENTE and foreign and entry["operation"] in foreign:
            served = foreign[entry["operation"]]
            if len(served) == 1:
                motive = response_motive(served[0], method, path, entry["status"], "body" in entry,
                                         entry.get("body"))
            else:
                motive = OPERACION_SIN_CONTRATO if not served else OPERACION_EN_VARIOS_CONTRATOS
        if motive is not None:
            findings.append({"method": method, "path": path, "status": entry["status"],
                             "motive": motive})
    return sorted(findings, key=lambda f: (f["motive"], f["method"], f["path"], f["status"]))


def check_extracted(spec: dict, rows: list[dict]) -> list[dict]:
    """Published exams: a response conforms when it keeps the contract of at
    least one operation its URL pattern and method filter can reach."""
    findings = []
    ops = operations(spec)
    for row in rows:
        matcher = re.compile(row["pattern"])
        candidates = []
        for method, path in ops:
            url = "http://127.0.0.1:8080" + re.sub(r"\{[^/{}]+\}", "1", path)
            hit = (matcher.fullmatch(url) if row["pattern_kind"] == "glob" else matcher.search(url))
            if hit and (row["methods"] is None or method in row["methods"]):
                candidates.append((method, path))
        if not candidates:
            findings.append({"method": ",".join(row["methods"] or ["*"]), "path": "?",
                             "status": row["status"], "motive": OPERACION_INEXISTENTE})
            continue
        motives = [response_motive(spec, m, p, row["status"], row["has_body"], row["body"], row["json"])
                   for m, p in candidates]
        if None in motives:
            continue
        motive = (STATUS_INEXISTENTE if all(x == STATUS_INEXISTENTE for x in motives)
                  else CUERPO_FUERA_DE_ESQUEMA)
        findings.append({"method": candidates[0][0], "path": candidates[0][1],
                         "status": row["status"], "motive": motive})
    return sorted(findings, key=lambda f: (f["motive"], f["method"], f["path"], f["status"]))


def read_responses(body: str, contract: Path | None, mode: str, named: list[str] | None = None,
                   folder: Path | None = None, unlinked: bool = False) -> dict:
    """{"outcome", "findings"} for one exam body. mode "new": the declaration
    is the only form (publish_exam). mode "published": a body without it is
    read best effort (T40). ``named`` and ``folder`` (CHG-1081): the
    operations the ficha names and the folder of the versioned contracts; a
    declared response of one of them is checked against the one contract
    that serves it. ``unlinked`` (CHG-1249): the plan gives the lot no
    contract, so every declared response follows that same rule; a request
    whose ficha names no operation, an exam without the declaration and a
    contract that is named but missing stay UNRESOLVED."""
    try:
        declared = declared_responses(body)
    except ApiContractError as exc:
        return {"outcome": NO_EXTRAIBLE if mode == "published" else str(exc), "findings": []}
    if declared is not None:
        rows, kind = declared, "declared"
    elif mode == "new":
        return {"outcome": SIN_SIMULACION, "findings": []}
    else:
        state, rows = extract_published(body)
        if state != "EXTRAIDA":
            return {"outcome": state, "findings": []}
        kind = "extracted"
    if contract is None:
        if not (unlinked and kind == "declared" and named and folder is not None):
            return {"outcome": UNRESOLVED, "findings": []}
        spec = {"paths": {}}   # serves nothing: the ficha and one versioned contract decide
    else:
        spec = load_contract(contract)
    if kind == "declared":
        findings = check_declared(spec, rows, foreign_specs(contract, named or [], folder))
    else:
        findings = check_extracted(spec, rows)
    return {"outcome": CONTRADICE if findings else CONFORME, "findings": findings}


# -------------------------------------------- contract citations (derivation)

def _exact(node) -> bool:
    if isinstance(node, (str, int, float, bool)) or node is None:
        return True
    if isinstance(node, list):
        return all(isinstance(x, (str, int, float, bool)) for x in node)
    return isinstance(node, dict) and "content" not in node and bool(SCHEMA_KEYS & set(node))


def split_ref(ref: str) -> tuple[str, str]:
    """'contract:<file>#<pointer>' -> (file, pointer)."""
    value = ref[len("contract:"):] if ref.startswith("contract:") else ref
    file, _, pointer = value.strip().partition("#")
    return file, pointer


def citations(roots: list[Path], refs: list[str], expects: list) -> dict:
    """For derivation: each cited contract part ("OK", "RUTA_INEXISTENTE" or
    "CITA_NO_EXACTA") and each expected value ("OK", "RUTA_INEXISTENTE" or
    VALOR_DISTINTO). The contract is public: nothing of the exam is read."""
    cache: dict[str, dict | None] = {}

    def node(ref: str):
        file, pointer = split_ref(ref)
        if file not in cache:
            cache[file] = None
            if file and ".." not in Path(file).parts and not Path(file).is_absolute():
                for root in roots:
                    if (Path(root) / file).is_file():
                        try:
                            cache[file] = load_contract(Path(root) / file)
                        except ApiContractError:
                            cache[file] = None
                        break
        spec = cache[file]
        if spec is None:
            raise KeyError(ref)
        return spec, resolve_pointer(spec, pointer)

    out_citations = {}
    for ref in refs:
        try:
            _spec, found = node(ref)
        except KeyError:
            out_citations[ref] = "RUTA_INEXISTENTE"
            continue
        out_citations[ref] = "OK" if _exact(found) else "CITA_NO_EXACTA"
    out_expects = []
    for ref, wanted in expects:
        try:
            spec, found = node(ref)
        except KeyError:
            out_expects.append([ref, "RUTA_INEXISTENTE"])
            continue
        if isinstance(found, dict) and _exact(found):
            try:
                ok = body_conforms(found, wanted, spec)
            except ApiContractError:
                out_expects.append([ref, "RUTA_INEXISTENTE"])
                continue
        elif _exact(found):
            ok = found == wanted
        else:
            out_expects.append([ref, "RUTA_INEXISTENTE"])
            continue
        out_expects.append([ref, "OK" if ok else VALOR_DISTINTO])
    return {"citations": out_citations, "expects": out_expects}


# ------------------------------------------------------------ in-process callers

def run_tool(python: str, args: list[str], timeout: int = TOOL_TIMEOUT) -> dict | None:
    """Run this module with the pinned interpreter (``python -I``); its one
    JSON line, or None when it could not run (no interpreter, no validator,
    timeout). Never prints anything."""
    try:
        done = subprocess.run([python, "-I", str(Path(__file__).resolve()), *args],
                              capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    try:
        value = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    return value if isinstance(value, dict) and value.get("schema_version") == SCHEMA else None


def contract_refs(cases: dict) -> tuple[list[str], list]:
    """The contract parts a derivation cites (with a pointer) and expects."""
    refs, expects = set(), []
    for row in (cases or {}).values():
        if not isinstance(row, dict):
            continue
        for item in row.get("derived_from") or []:
            if isinstance(item, str) and item.startswith("contract:") and "#" in item:
                refs.add(item)
        for key, value in sorted((row.get("expects") or {}).items()) if isinstance(
                row.get("expects"), dict) else []:
            if isinstance(key, str) and key.startswith("contract:") and "#" in key:
                expects.append([key, value])
    return sorted(refs), expects


def contract_resolvers(python: str, roots: list[Path], cases: dict, scratch: Path) -> dict:
    """Context for exam_derivation.validate: two lookups over one run of the
    tool. Empty when nothing cites a contract part. Raises
    ApiContractError(UNAVAILABLE) when the tool cannot run."""
    refs, expects = contract_refs(cases)
    if not refs and not expects:
        return {}
    query = Path(scratch) / "contract-citations.json"
    query.write_text(json.dumps({"refs": refs, "expects": expects}), "utf-8")
    args = ["citations", "--query", str(query)]
    for root in roots:
        args += ["--root", str(root)]
    try:
        result = run_tool(python, args)
    finally:
        query.unlink(missing_ok=True)
    if result is None or not isinstance(result.get("citations"), dict) \
            or not isinstance(result.get("expects"), list):
        raise ApiContractError(UNAVAILABLE)
    cited = result["citations"]
    expected = {(ref, json.dumps(value, sort_keys=True)): state
                for (ref, state), (_r, value) in zip(result.get("expects") or [], expects)}
    return {"contract_citation": lambda ref: cited.get(ref, "RUTA_INEXISTENTE"),
            "contract_expect": lambda ref, value: expected.get(
                (ref, json.dumps(value, sort_keys=True)), "RUTA_INEXISTENTE")}


def foreign_args(folder: Path, roots: list[Path], scratch: Path) -> list[str]:
    """CHG-1081: the tool's arguments for the operations of another screen:
    the operations the request's ficha names (``folder``: the request's
    folder) and the contracts folder of the first root that has one. Empty
    when the ficha names none."""
    named = request_named_operations(folder)
    contracts = next((Path(r) / "contracts" for r in roots if (Path(r) / "contracts").is_dir()), None)
    if not named or contracts is None:
        return []
    target = Path(scratch) / "named-operations.json"
    target.write_text(json.dumps(named), "utf-8")
    return ["--named", str(target), "--contracts", str(contracts)]


def lot_contract(lot: dict, roots: list[Path]) -> Path | None:
    """The lot's contract (lots.json contract_context_ref) in the first root
    that has it, or None."""
    ref = lot.get("contract_context_ref") if isinstance(lot, dict) else None
    if not isinstance(ref, str) or not CONTRACT_REF.fullmatch(ref):
        return None
    for root in roots:
        candidate = Path(root) / ref
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def lot_args(lot: dict, contract: Path | None, foreign: list[str]) -> list[str]:
    """The tool's arguments for the lot's contract (``foreign``: foreign_args).
    CHG-1249: a lot the plan links to no contract (a request that changes only
    one area of a screen) is ``--unlinked``; one whose named contract is not
    there is not, and stays UNRESOLVED."""
    if contract is not None:
        return ["--contract", str(contract), *foreign]
    linked = not isinstance(lot, dict) or lot.get("contract_context_ref") is not None
    return [*foreign] if linked or not foreign else ["--unlinked", *foreign]


# --------------------------------------------------------------------- CLI

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    responses = sub.add_parser("responses")
    source = responses.add_mutually_exclusive_group(required=True)
    source.add_argument("--script", type=Path)
    source.add_argument("--oracle", type=Path)
    responses.add_argument("--contract", type=Path)
    responses.add_argument("--mode", choices=("new", "published"), required=True)
    # CHG-1081: the operations the ficha names (a JSON list) and the contracts folder
    responses.add_argument("--named", type=Path)
    responses.add_argument("--contracts", type=Path)
    responses.add_argument("--unlinked", action="store_true")   # CHG-1249: lot_args
    cite = sub.add_parser("citations")
    cite.add_argument("--query", type=Path, required=True)
    cite.add_argument("--root", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    try:
        import yaml  # noqa: F401  (pinned runtime)
        import openapi_schema_validator  # noqa: F401
    except ImportError:
        print(json.dumps({"schema_version": SCHEMA, "outcome": UNAVAILABLE, "findings": []}))
        return 0
    try:
        if args.command == "responses":
            if args.script is not None:
                body = args.script.read_text("utf-8")
            else:
                body = wrapped_body(args.oracle.read_bytes())
                if body is None:
                    print(json.dumps({"schema_version": SCHEMA, "outcome": NO_EXTRAIBLE, "findings": []}))
                    return 0
            named = json.loads(args.named.read_text("utf-8")) if args.named is not None else []
            if not isinstance(named, list) or not all(isinstance(x, str) and OPERATION.fullmatch(x)
                                                      for x in named):
                raise ApiContractError(UNRESOLVED)
            value = read_responses(body, args.contract, args.mode, named, args.contracts,
                                   args.unlinked)
        else:
            query = json.loads(args.query.read_text("utf-8"))
            value = citations(args.root, list(query.get("refs") or []), list(query.get("expects") or []))
    except ApiContractError as exc:
        value = {"outcome": str(exc), "findings": []}
    except Exception:   # never print exam content
        value = {"outcome": UNAVAILABLE, "findings": []}
    value["schema_version"] = SCHEMA
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
