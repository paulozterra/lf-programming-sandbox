"""Warning-only checks for explicitly declared API request contracts.

No service is inferred from prose, responses, consumers or operation lists.
Legacy endpoint strings and method/path pairs are explicit declarations too.
Only pinned rule configuration is inspected; no exam or runtime is read.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HTTP = re.compile(r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE|CONNECT)\Z", re.I)
OPERATION = re.compile(r"(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE|CONNECT)\s+(/api/\S*)\Z", re.I)
TOKEN = re.compile(r"[A-Za-z0-9_.-]+\Z")
AREAS = ["BACKEND", "CONTRATO", "FRONTEND"]
INVALID_KEYS = {"malformed_request", "incomplete_request", "invalid_request",
                "invalid_request_handling", "missing_fields", "malformed_fields",
                "incomplete_fields", "invalid_fields", "empty_request"}
PAYLOAD_KEYS = {"request", "response", "responses", "body", "query", "schema",
                "invalid_request_handling", "not_defined"}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _operation(value):
    return isinstance(value, str) and OPERATION.fullmatch(value) is not None


def _service(node):
    method = node.get("method")
    return (_operation(node.get("operation"))
            or (isinstance(method, str) and HTTP.fullmatch(method)
                and any(isinstance(node.get(k), str) and node[k].startswith("/api/")
                        for k in ("route", "path"))))


def _services(node, path=()):
    """Yield (configuration path, service config), including named nested services."""
    if isinstance(node, dict):
        declared = _service(node)
        if declared:
            yield path, node
        for key, value in sorted(node.items()):
            if not isinstance(key, str) or not TOKEN.fullmatch(key):
                continue
            # Legacy single-operation declarations, not prose or operation lists.
            if (key == "endpoint" or key.endswith("_endpoint")) and _operation(value):
                if key == "endpoint" and not declared:
                    yield path, node
                elif key != "endpoint":
                    yield path + (key,), {}
            elif key not in PAYLOAD_KEYS and isinstance(value, (dict, list)):
                yield from _services(value, path + (key,))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            if isinstance(value, (dict, list)):
                yield from _services(value, path + (str(i),))


def _required(value):
    return isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value)


def _has_response(value):
    response = _mapping(value).get("server_response")
    return ((isinstance(response, str) and bool(response.strip()))
            or (isinstance(response, dict) and bool(response)))


def _declared(node, request, key):
    if key in request:
        return request[key], "request/" + key
    return node.get(key), key


def _gaps(node):
    request = _mapping(node.get("request"))
    explicit_none = ("body" in request and request["body"] is None
                     and "query" in request and request["query"] is None
                     and node.get("body") is None and node.get("query") is None)
    body = request.get("body") is not None or node.get("body") is not None
    query = request.get("query") is not None or node.get("query") is not None
    missing = []
    if body:
        required, path = _declared(node, request, "schema_required")
        if not _required(required):
            missing.append(path if "schema_required" in node or "schema_required" in request
                           else "request/schema_required")
    if query:
        required, path = _declared(node, request, "query_required")
        if not _required(required):
            missing.append("request/query_required" if "query" in request
                           and "query_required" not in node else path)
    if not body and not query and not explicit_none:
        missing.append("request")
    if missing:
        # A stable code per service and gap kind. For both body and query,
        # cite their common request parent; details remain in the pinned rule.
        yield "peticion_sin_obligatorios", missing[0] if len(missing) == 1 else "request"
    handling, handling_path = _declared(node, request, "invalid_request_handling")
    if (body or query) and not _has_response(handling):
        if "invalid_request_handling" not in node and "invalid_request_handling" not in request and body:
            handling_path = "request/invalid_request_handling"
        yield "peticion_invalida_sin_respuesta", handling_path + "/server_response"
    malformed = bool(INVALID_KEYS.intersection(node) or INVALID_KEYS.intersection(request))
    if malformed and (missing or explicit_none):
        yield "peticion_ambigua", "request"


def service_gaps(screen, rules):
    """Exact gap rows, using stable rule and structural service identifiers."""
    result = {}
    for row in rules or ():
        if not isinstance(row, dict):
            continue
        code = row.get("rule_code", row.get("code"))
        if not isinstance(code, str) or not TOKEN.fullmatch(code):
            continue
        config = row.get("valor_config", row.get("config"))
        for location, node in _services(config):
            service = ".".join(location) if location else "root"
            element = f"{code}#{service}"
            prefix = f"ficha:rules/{code}/config/" + ("/".join(location) + "/" if location else "")
            for missing, path in _gaps(node):
                gap_code = f"FICHA_INCOMPLETA:{screen}:{element}:{missing}"
                result[gap_code] = {"code": gap_code, "screen": screen, "element": element,
                                    "missing": missing, "path": prefix + path,
                                    "areas": list(AREAS), "rule_refs": [code]}
    return [result[key] for key in sorted(result)]


def fixture_rules(direct_text: str, effective_text: str | None = None):
    """Mirror direct readback's separate configs and effective rule readback.

    Effective definitions take precedence for the same code, as in the
    applicable rules of A9. The direct source also covers older fixtures.
    """
    direct = json.loads(direct_text)
    rows = {row["code"]: row for row in direct.get("valor_config", [])
            if isinstance(row, dict) and isinstance(row.get("code"), str)}
    if effective_text is not None:
        effective = json.loads(effective_text)
        rows.update({row["code"]: row for row in effective.get("rules", [])
                     if isinstance(row, dict) and isinstance(row.get("code"), str)
                     and isinstance(row.get("config", row.get("valor_config")), (dict, list))})
    return list(rows.values())


def fixture_rules_from_folder(folder: Path):
    effective = folder / "effective_rules.json"
    return fixture_rules((folder / "direct_rules.json").read_text("utf-8"),
                         effective.read_text("utf-8") if effective.is_file() else None)
