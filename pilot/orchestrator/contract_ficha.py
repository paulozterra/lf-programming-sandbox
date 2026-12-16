"""CHG-0975: the API contract may not differ from what the ficha declares.

Owner request (15/12/2026): a contract (``contracts/*.openapi.yaml``) that
differs from the rules or the ficha must never reach programming. The
comparison reads only what the ficha declares *structurally*: services found
the way the ficha checklist finds them (``ficha_request_readiness._services``:
``operation`` or ``method`` + ``route`` under ``/api/``), their ``responses``
(rows with ``http_status``, ``body`` and ``error_code``), ``response``,
``responses_declared``, ``errors`` and ``request`` (``schema_required``,
``body``), the screen errors that carry ``http_status``, and the responses a
deferred item leaves out. Nothing is inferred from prose; a legacy endpoint
string with no response declaration compares nothing (that is a ficha gap of
the checklist, not a contract difference).

``declared(package)`` is a pure projection of the A9 package; ``compare``
is a pure function of the parsed contract(s) and that projection. T7 uses it
for a contract the plan reuses as is (BLOQUEA with the PG-10 packet, before
any exam or attempt) and the CONTRATO lot acceptance for a generated
contract (``contract_validate.validate`` when the skeleton carries
``ficha_api``).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

SCHEMA = "SBX_CONTRACT_FICHA_API_V1"
CLASSIFICATION = "CONTRATO_DIFIERE_DE_LA_FICHA"
METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
LITERAL = re.compile(r"[A-Z][A-Z0-9_]*(?:-[A-Z0-9_]+)*\Z")
ERROR_CODE = re.compile(r"SBX-[A-Z0-9-]+\Z")
# Body values that name a type or a format, never a literal the contract must allow.
TYPE_WORDS = {"DENY"}


def _status(value):
    return value if type(value) is int and 100 <= value <= 599 else None


def _norm(op: str) -> str:
    method, path = op.split(None, 1)
    return method.upper() + " " + path.strip()


def _deferred(package: dict) -> set:
    out = set()
    for item in package.get("deferred_items") or []:
        for row in ((item or {}).get("leaves_out") or {}).get("responses") or []:
            if (isinstance(row, dict) and isinstance(row.get("operation"), str)
                    and _status(row.get("http_status")) is not None):
                out.add((_norm(row["operation"]), row["http_status"], row.get("outcome")))
    return out


def _body(row) -> dict | None:
    body = row.get("body") if isinstance(row, dict) else None
    return body if isinstance(body, dict) else None


def _literals(body: dict) -> dict:
    out = {}
    for key, value in body.items():
        if isinstance(value, str) and LITERAL.fullmatch(value) and value not in TYPE_WORDS:
            out.setdefault(key, set()).add(value)
    return out


def declared(package: dict) -> dict:
    """The ficha's structural API declarations of one A9 package."""
    from analysis.host import ficha_request_readiness as readiness
    deferred = _deferred(package)
    ops: dict = {}
    for rule in package.get("applicable_rules") or []:
        if not isinstance(rule, dict) or not isinstance(rule.get("rule_code"), str):
            continue
        config = rule.get("valor_config")
        for location, node in readiness._services(config):
            op = readiness._op(node) if node else None
            if op is None:
                continue
            op = _norm(op)
            entry = ops.setdefault(op, {"statuses": set(), "optional": set(), "exhaustive": False,
                                        "error_codes": {}, "bodies": {}, "request": None,
                                        "sources": set()})
            entry["sources"].add(rule["rule_code"] + "#" + (".".join(location) or "root"))
            rows = []
            if isinstance(node.get("responses"), list):
                entry["exhaustive"] = True
                rows += [r for r in node["responses"] if isinstance(r, dict)]
            if isinstance(node.get("response"), dict):
                rows.append(node["response"])
            if isinstance(node.get("errors"), list):
                rows += [r for r in node["errors"] if isinstance(r, dict)]
            elif isinstance(node.get("errors"), dict):
                rows += [{"http_status": int(k)} for k in node["errors"]
                         if isinstance(k, str) and k.isdigit()]
            if isinstance(node.get("rejection"), dict):
                rows.append(node["rejection"])
            if isinstance(node.get("responses_declared"), list):
                entry["exhaustive"] = True
                rows += [{"http_status": s} for s in node["responses_declared"]]
            for row in rows:
                status = _status(row.get("http_status"))
                if status is None:
                    continue
                if (op, status, row.get("outcome")) in deferred:
                    entry["optional"].add(status)
                    continue
                entry["statuses"].add(status)
                body = _body(row) or {}
                code = row.get("error_code", body.get("error_code"))
                if isinstance(code, str) and ERROR_CODE.fullmatch(code):
                    entry["error_codes"].setdefault(status, set()).add(code)
                if body:
                    slot = entry["bodies"].setdefault(status, {"keys": set(), "literals": {}})
                    slot["keys"].update(k for k, v in body.items() if v != "DENY")
                    for key, values in _literals(body).items():
                        slot["literals"].setdefault(key, set()).update(values)
            request = node.get("request")
            if isinstance(request, dict):
                required = request.get("schema_required", node.get("schema_required"))
                fields = request.get("body") if isinstance(request.get("body"), dict) else None
                if isinstance(required, list) or fields is not None:
                    entry["request"] = {
                        "required": sorted(required) if isinstance(required, list) else None,
                        "properties": sorted(fields) if fields is not None else None}
    errors = []
    try:
        sections = (package["programming_context_snapshot"]["decision_context"]["material_ledger"]
                    ["source_detail"]["a3_material_contract"]["contract_sections"])
    except (KeyError, TypeError):
        sections = {}
    for row in (sections or {}).get("errors") or []:
        if (isinstance(row, dict) and row.get("status") == "VIGENTE"
                and isinstance(row.get("error_code"), str)
                and _status(row.get("http_status")) is not None):
            errors.append({"error_code": row["error_code"], "http_status": row["http_status"]})
    return {
        "schema_version": SCHEMA,
        "operations": {op: {
            "statuses": sorted(e["statuses"]),
            "optional_statuses": sorted(e["optional"] - e["statuses"]),
            "exhaustive": e["exhaustive"],
            "error_codes": {str(s): sorted(c) for s, c in sorted(e["error_codes"].items())},
            "bodies": {str(s): {"keys": sorted(b["keys"]),
                                "literals": {k: sorted(v) for k, v in sorted(b["literals"].items())}}
                       for s, b in sorted(e["bodies"].items())},
            "request": e["request"],
            "sources": sorted(e["sources"])} for op, e in sorted(ops.items())},
        "errors": sorted(errors, key=lambda r: (r["error_code"], r["http_status"])),
    }


# --- contract side -----------------------------------------------------------

def _resolve(spec, node, depth=0):
    while isinstance(node, dict) and isinstance(node.get("$ref"), str) and depth < 32:
        target = spec
        for part in node["$ref"].lstrip("#/").split("/"):
            target = target.get(part, {}) if isinstance(target, dict) else {}
        node, depth = target, depth + 1
    return node if isinstance(node, dict) else {}


def _schema(spec, schema, depth=0) -> dict:
    """{property: allowed literals or None} and required, merged over allOf/oneOf/anyOf."""
    schema = _resolve(spec, schema)
    props, required = {}, set()
    if depth > 16:
        return {"properties": props, "required": required}
    for key in ("allOf", "oneOf", "anyOf"):
        for part in schema.get(key) or []:
            sub = _schema(spec, part, depth + 1)
            for name, allowed in sub["properties"].items():
                if name in props and props[name] is not None and allowed is not None:
                    props[name] = props[name] | allowed
                elif name in props:
                    props[name] = None
                else:
                    props[name] = allowed
            if key == "allOf":
                required |= sub["required"]
    for name, prop in (schema.get("properties") or {}).items():
        prop = _resolve(spec, prop)
        allowed = None
        if isinstance(prop.get("enum"), list):
            allowed = {v for v in prop["enum"] if isinstance(v, str)}
        elif isinstance(prop.get("const"), str):
            allowed = {prop["const"]}
        props[name] = allowed
    required |= {r for r in schema.get("required") or [] if isinstance(r, str)}
    return {"properties": props, "required": required}


def contract_operations(spec: dict) -> dict:
    out = {}
    for route, methods in (spec.get("paths") or {}).items():
        if not isinstance(methods, dict):
            continue
        for method in METHODS:
            op = methods.get(method)
            if not isinstance(op, dict):
                continue
            responses = {}
            for status, response in (op.get("responses") or {}).items():
                if not str(status).isdigit():
                    continue
                response = _resolve(spec, response)
                content = response.get("content") or {}
                media = content.get("application/json") if isinstance(content, dict) else None
                codes = response.get("x-error-codes")
                responses[int(status)] = {
                    "error_codes": {c for c in codes if isinstance(c, str)} if isinstance(codes, list) else set(),
                    "body": _schema(spec, media.get("schema")) if isinstance(media, dict) else None}
            body = None
            request = _resolve(spec, op.get("requestBody"))
            media = (request.get("content") or {}).get("application/json") if request else None
            if isinstance(media, dict):
                body = _schema(spec, media.get("schema"))
            out[method.upper() + " " + route] = {"responses": responses, "request": body}
    return out


def compare(specs: dict, decl: dict, *, operations_required: bool = True) -> list[dict]:
    """Differences between the ficha's declarations and the contract(s).

    ``specs`` maps a contract path to its parsed OpenAPI document. A declared
    operation is compared against the contract that has it; one that no
    contract has is a difference only with ``operations_required``."""
    served = {}
    primary = next(iter(specs), None)   # a missing operation or code is charged to it
    for path, spec in specs.items():   # callers give the authoritative contract first
        for op, row in contract_operations(spec).items():
            served.setdefault(op, (path, row))
    diffs = []

    def add(code, side, contract, op, status, detail):
        diffs.append({"code": code, "side": side, "contract": contract, "operation": op,
                      "status": status, "detail": detail})

    for op, want in sorted((decl.get("operations") or {}).items()):
        if op not in served:
            if operations_required:
                add("OPERACION_AUSENTE", "FALTA_EN_CONTRATO", primary, op, None,
                    "la ficha declara la operación (" + ", ".join(want["sources"]) + ")")
            continue
        path, have = served[op]
        statuses, optional = set(want["statuses"]), set(want["optional_statuses"])
        for status in sorted(statuses - set(have["responses"])):
            add("ESTADO_AUSENTE", "FALTA_EN_CONTRATO", path, op, status, "la ficha declara la respuesta")
        if want["exhaustive"]:
            for status in sorted(set(have["responses"]) - statuses - optional):
                add("ESTADO_NO_DECLARADO", "SOBRA_EN_CONTRATO", path, op, status,
                    "la ficha no declara esa respuesta")
        for status, codes in sorted(want["error_codes"].items()):
            got = have["responses"].get(int(status))
            if got is None:
                continue
            for code in sorted(set(codes) - got["error_codes"]):
                add("CODIGO_DE_ERROR_AUSENTE", "FALTA_EN_CONTRATO", path, op, int(status),
                    code + " no está en x-error-codes")
        for status, body in sorted(want["bodies"].items()):
            got = have["responses"].get(int(status))
            if got is None:
                continue
            schema = got["body"]
            if schema is None:
                add("CUERPO_AUSENTE", "FALTA_EN_CONTRATO", path, op, int(status),
                    "la ficha declara el cuerpo y el contrato no tiene application/json")
                continue
            for key in sorted(set(body["keys"]) - set(schema["properties"])):
                add("CAMPO_AUSENTE", "FALTA_EN_CONTRATO", path, op, int(status), key)
            for key in sorted(set(schema["properties"]) - set(body["keys"])):
                add("CAMPO_NO_DECLARADO", "SOBRA_EN_CONTRATO", path, op, int(status), key)
            for key, values in sorted(body["literals"].items()):
                allowed = schema["properties"].get(key)
                for value in sorted(set(values) - (allowed if allowed is not None else set(values))):
                    add("VALOR_NO_PERMITIDO", "FALTA_EN_CONTRATO", path, op, int(status),
                        key + "=" + value)
        request = want.get("request")
        if request:
            got = have["request"]
            if got is None:
                add("PETICION_AUSENTE", "FALTA_EN_CONTRATO", path, op, None,
                    "la ficha declara el cuerpo de la petición")
            else:
                if request["required"] is not None and set(request["required"]) != got["required"]:
                    add("PETICION_OBLIGATORIOS_DISTINTOS", "DISTINTO", path, op, None,
                        "ficha " + ",".join(request["required"]) + " / contrato "
                        + ",".join(sorted(got["required"])))
                if request["properties"] is not None:
                    for key in sorted(set(request["properties"]) - set(got["properties"])):
                        add("PETICION_CAMPO_AUSENTE", "FALTA_EN_CONTRATO", path, op, None, key)
                    for key in sorted(set(got["properties"]) - set(request["properties"])):
                        add("PETICION_CAMPO_NO_DECLARADO", "SOBRA_EN_CONTRATO", path, op, None, key)
    # Screen errors with an HTTP status: the contract answers each code with that status only.
    where = {}
    for op, (path, row) in served.items():
        for status, response in row["responses"].items():
            for code in response["error_codes"]:
                where.setdefault(code, set()).add((path, op, status))
    for row in decl.get("errors") or []:
        seen = where.get(row["error_code"], set())
        if not seen:
            if operations_required:
                add("CODIGO_DE_ERROR_AUSENTE", "FALTA_EN_CONTRATO", primary, None, row["http_status"],
                    row["error_code"] + " (error de la pantalla) no está en ningún x-error-codes")
            continue
        for path, op, status in sorted(seen):
            if status != row["http_status"]:
                add("CODIGO_DE_ERROR_EN_OTRO_ESTADO", "DISTINTO", path, op, status,
                    row["error_code"] + ": la ficha lo da con " + str(row["http_status"]))
    return sorted(diffs, key=lambda d: (str(d["contract"]), str(d["operation"]), d["status"] or 0,
                                        d["code"], d["detail"]))


def line(diff: dict) -> str:
    return ":".join(str(x) for x in (diff["code"], diff["side"], diff["contract"] or "-",
                                     diff["operation"] or "-", diff["status"] or "-", diff["detail"]))


# --- T7 ----------------------------------------------------------------------

def plan_contracts(root: Path, package: dict, lots: dict | None) -> tuple[dict, bool]:
    """The contracts T7 compares: those the plan reuses as is
    (``contract_reuse``); with no lot (every obligation reused), the
    versioned contracts that serve an operation the ficha declares. A contract
    a CONTRATO lot of the plan writes is checked by that lot's acceptance."""
    import contract_validate
    root = Path(root)
    written = {p for lot in (lots or {}).get("lots") or [] if lot.get("area") == "CONTRATO"
               for p in lot.get("write_paths") or []}
    paths = sorted({lot["contract_reuse"]["path"] for lot in (lots or {}).get("lots") or []
                    if isinstance(lot.get("contract_reuse"), dict)
                    and isinstance(lot["contract_reuse"].get("path"), str)} - written)
    required = bool(paths)
    if not (lots or {}).get("lots"):
        wanted = set((declared(package).get("operations") or {}))
        for spec_path in sorted((root / "contracts").glob("*.openapi.yaml")):
            spec = contract_validate.load(spec_path)
            if wanted & set(contract_operations(spec)):
                paths.append(spec_path.relative_to(root).as_posix())
        required = bool(paths)
    return {p: contract_validate.load(root / p) for p in paths}, required


def decisions(screen: str, diffs: list[dict]) -> list[dict]:
    """One BLOQUEA decision per contract that differs from the ficha."""
    by_contract = {}
    for diff in diffs:
        by_contract.setdefault(diff["contract"] or "-", []).append(diff)
    out = []
    for contract, rows in sorted(by_contract.items()):
        shown = "; ".join(line(d) for d in rows[:12]) + (f"; … ({len(rows)} en total)" if len(rows) > 12 else "")
        out.append({
            "code": f"REQUIRES_DECISION:{screen}:{contract}#CONTRATO_DIFIERE",
            "classification": CLASSIFICATION,
            "question": (f"El contrato `{contract}` difiere de lo que declara la ficha: {shown}. "
                         "¿Se corrige la ficha o se corrige el contrato?"),
            "options": ["CORREGIR_LA_FICHA", "CORREGIR_EL_CONTRATO"],
            "origin": {"ficha_path": contract, "source_refs": []},
            "file": contract if contract != "-" else "",
        })
    return out


def contracts_sha256(root: Path) -> str:
    """What a contract stop waits on: every versioned contract and this comparator."""
    root = Path(root)
    parts = []
    for path in sorted((root / "contracts").glob("*.openapi.yaml")) + [Path(__file__)]:
        try:
            parts.append(path.name + "=" + hashlib.sha256(path.read_bytes()).hexdigest())
        except OSError:
            parts.append(path.name + "=-")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()
