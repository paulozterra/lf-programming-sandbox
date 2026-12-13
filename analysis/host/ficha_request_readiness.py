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


# ------------------------------------------------------------------ checklist (owner 13/12/2026, point 3)
# Mechanical BLOQUEA checks over the same explicit declarations: never a
# service, account or integration inferred from prose.

STATUS = re.compile(r"[1-5][0-9][0-9]\Z")


def _op(node):
    if _operation(node.get("operation")):
        method, path = node["operation"].split(None, 1)
        return f"{method.upper()} {path}"
    method = node.get("method")
    route = next((node[k] for k in ("route", "path")
                  if isinstance(node.get(k), str) and node[k].startswith("/api/")), None)
    if isinstance(method, str) and HTTP.fullmatch(method) and route:
        return f"{method.upper()} {route}"
    return None


def _http(value):
    return type(value) is int and 100 <= value <= 599


def _response_gaps(node):
    """(missing, path) of a service's response declarations."""
    responses, response = node.get("responses"), node.get("response")
    if responses is None and response is None:
        yield "servicio_sin_respuesta", "responses"
        return
    if responses is not None:
        if not isinstance(responses, list) or not responses:
            yield "servicio_sin_respuesta", "responses"
        else:
            for i, row in enumerate(responses):
                label = (row.get("outcome") if isinstance(row, dict)
                         and isinstance(row.get("outcome"), str) and TOKEN.fullmatch(row["outcome"])
                         else str(i))
                if not isinstance(row, dict) or not _http(row.get("http_status")):
                    yield "respuesta_sin_http", f"responses/{label}/http_status"
    if response is not None and not (isinstance(response, dict) and _http(response.get("http_status"))):
        yield "respuesta_sin_http", "response/http_status"
    errors = node.get("errors")
    if isinstance(errors, dict):
        for key in sorted(errors, key=str):
            if not (isinstance(key, str) and STATUS.fullmatch(key)):
                yield "respuesta_sin_http", f"errors/{key}"
    elif isinstance(errors, list):
        for i, row in enumerate(errors):
            if not isinstance(row, dict) or not _http(row.get("http_status")):
                yield "respuesta_sin_http", f"errors/{i}/http_status"


def _find(node, keys, path=()):
    if isinstance(node, dict):
        for key in sorted(node, key=str):
            value = node[key]
            if key in keys:
                yield path, node, key, value
            if isinstance(value, (dict, list)):
                yield from _find(value, keys, path + (str(key),))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            if isinstance(value, (dict, list)):
                yield from _find(value, keys, path + (str(i),))


def _rows(rules):
    for row in rules or ():
        if not isinstance(row, dict):
            continue
        code = row.get("rule_code", row.get("code"))
        if isinstance(code, str) and TOKEN.fullmatch(code):
            yield code, row.get("valor_config", row.get("config"))


def _transports(rules, lists):
    """{operation: [covering transport]} from explicit operation lists."""
    covered = {}
    for code, config in _rows(rules):
        for path, parent, key, value in _find(config, set(lists)):
            if not isinstance(value, list):
                continue
            for item in value:
                if _operation(item):
                    method, route = item.split(None, 1)
                    covered.setdefault(f"{method.upper()} {route}", []).append(
                        {"rule": code, "path": path, "transport": parent})
    return covered


def _secured(node, transports):
    auth = isinstance(node.get("auth"), str) and bool(node["auth"].strip())
    header = any(isinstance(t["transport"].get("request_header"), str)
                 and t["transport"]["request_header"].strip() for t in transports)
    rejection = (bool(node.get("rejection"))
                 or (isinstance(node.get("errors"), dict) and "401" in node["errors"])
                 or any(isinstance(t["transport"].get("rejection"), dict)
                        and _http(t["transport"]["rejection"].get("http_status")) for t in transports))
    return (auth or header) and rejection


def checklist_gaps(screen, rules, vocab):
    """BLOQUEA rows of the checklist: responses and HTTP codes of every case,
    security of protected operations, test accounts' password mechanism and
    integrations backed by a service. Sorted by code, stable paths."""
    result = {}

    def add(code, element, missing, path, areas):
        gap = f"FICHA_INCOMPLETA:{screen}:{element}:{missing}"
        result[gap] = {"code": gap, "screen": screen, "element": element, "missing": missing,
                       "path": path, "areas": sorted(areas), "rule_refs": [code]}

    rules = list(rules or ())
    transports = _transports(rules, vocab["operation_lists"])
    declared = set()
    flags = set(vocab["session_flags"])
    for code, config in _rows(rules):
        for location, node in _services(config):
            service = ".".join(location) if location else "root"
            element = f"{code}#{service}"
            prefix = f"ficha:rules/{code}/config/" + ("/".join(location) + "/" if location else "")
            op = _op(node) if node else None
            if op:
                declared.add(op)
            for missing, path in _response_gaps(node):
                add(code, element, missing, prefix + path, AREAS)
            protected = (bool(node.get("auth")) or op in transports
                         or any(node.get(f) is True for f in flags))
            if protected and not _secured(node, transports.get(op, [])):
                add(code, element, "operacion_protegida_sin_seguridad", prefix + "auth", AREAS)
        marker = vocab["password_marker"]
        for path, parent, key, seed in _find(config, {"seed"}):
            columns = parent.get("columns")
            if not isinstance(seed, list) or not isinstance(columns, dict):
                continue
            if not any(marker in str(c).lower() for c in columns):
                continue
            default = any(marker in str(k).lower() and v for k, v in config.items()
                          if isinstance(config, dict) and k.startswith("default"))
            for i, row in enumerate(seed):
                if not isinstance(row, dict) or default:
                    continue
                if any(marker in str(k).lower() and v not in (None, "", []) for k, v in row.items()):
                    continue
                # By position: an account's e-mail is not a stable code token.
                add(code, f"{code}#seed.{i}", "cuenta_sin_contrasena",
                    f"ficha:rules/{code}/config/" + "/".join(path + ("seed", str(i))), ["BACKEND", "DATA"])
    for code, config in _rows(rules):
        for path, parent, key, consumers in _find(config, {"consumers"}):
            if not isinstance(consumers, list) or not consumers:
                continue
            own = any(True for _ in _services(parent))
            listed = {f"{i.split(None, 1)[0].upper()} {i.split(None, 1)[1]}"
                      for _, _, _, items in _find(parent, set(vocab["operation_lists"]))
                      if isinstance(items, list) for i in items if _operation(i)}
            if not own and not (listed & declared):
                add(code, f"{code}#{'.'.join(path + ('consumers',))}", "integracion_sin_servicio",
                    f"ficha:rules/{code}/config/" + "/".join(path + ("consumers",)), ["BACKEND", "CONTRATO"])
    return [result[key] for key in sorted(result)]
