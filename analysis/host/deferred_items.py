#!/usr/bin/env python3
"""Deferred items of a ficha ("huecos diferidos", owner decision 14/12/2026).

A ficha may leave a part for later: Análisis (or the owner) defines it in a
later ``modifica`` request with the updated ficha. A deferred part is not
built in this request, and neither is what depends on it; the analysis does
not stop on it, GPT does not program it and the examiner does not examine it.

The mark lives inside the pinned ficha (SHA in ``SOURCE_PIN.json``), in
``decision_asof.json`` under the optional key ``deferred``::

    "deferred": [{
      "code": "DIFERIDO:<pantalla>:<TEMA>",
      "topic": "texto corto",
      "defined_by": "ANALISIS" | "OWNER",
      "owner_decision_date": "AAAA-MM-DD",
      "reason": "por qué se deja para después",
      "leaves_out": {
        "rules": [<código de regla>], "elements": [<código>], "states": [<código>],
        "errors": [<error_code>],
        "responses": [{"operation": "<MÉTODO> <ruta>", "http_status": <int>,
                       "outcome": "<OUTCOME>"}]
      }
    }]

A ficha without the key reads exactly as before (rule 8). ``apply`` removes
what each valid entry leaves out from the readback (all consumers then see
the ficha without it) and checks coherence. What the check finds BLOQUEA a new
request (``decisions``):

* an entry that does not follow the shape above (``diferido_invalido``);
* an entry that cites a code the ficha does not have (``codigo_inexistente``);
* an L1 minimum of the standards catalogue, deferred directly or through a
  deferred rule that cites it (``minimo_l1``): the floor nobody lowers;
* something left in the ficha that names a deferred item
  (``referencia_a_diferido``);
* a response, error, state or element left in the ficha that only a
  deferred item names (``depende_de_diferido``): it exists only because of it.

Pure functions of the pinned bytes; never reads an exam.
"""
from __future__ import annotations

import importlib.util
import json
import re
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILE = "decision_asof.json"
KEY = "deferred"
SCHEMA = "LF_FICHA_DEFERRED_V1"
CLASSIFICATION = "FICHA_DIFERIDO_INCOHERENTE"
SEVERITY = "DIFERIDO"
DEFINED_BY = ("ANALISIS", "OWNER")
KINDS = ("rules", "elements", "states", "errors", "responses")
ENTRY_KEYS = {"code", "topic", "defined_by", "owner_decision_date", "reason", "leaves_out"}
RESPONSE_KEYS = {"operation", "http_status", "outcome"}
TOPIC = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,47}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,120}\Z")
DATE = re.compile(r"20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])\Z")
OPERATION = re.compile(r"(GET|POST|PUT|PATCH|DELETE) /[A-Za-z0-9/_{}.-]*\Z")
STD = re.compile(r"STD-([A-Z]+)-([0-9]{2})(?:\.\.([0-9]{2}))?")
TEXT_MAX = 600
# Files whose content is the ficha; decision_asof.json holds the mark itself
# and semantic_signals.json is derived from the request, not ficha content.
SCANNED = ("screen_contract.json", "direct_rules.json", "effective_rules.json", "policies.json",
           "elements.json", "states.json", "variants.json", "relations.json", "inventory.json")


# ------------------------------------------------------------------ helpers

def _list(value) -> list:
    return value if isinstance(value, list) else []


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _bounded(token: str) -> re.Pattern:
    return re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(token) + r"(?![A-Za-z0-9_-])")


def _strings(node, skip=None, path=()):
    """(path, text) of every string (values and keys), skipping the dicts for
    which ``skip(dict)`` is true."""
    if isinstance(node, dict):
        if skip is not None and skip(node):
            return
        for key, value in node.items():
            yield path + (str(key),), str(key)
            yield from _strings(value, skip, path + (str(key),))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _strings(value, skip, path + (str(i),))
    elif isinstance(node, str):
        yield path, node


def _operations(node):
    """Every dict of a rule configuration that declares an operation (method +
    route) and a ``responses`` list, with its operation text."""
    if isinstance(node, dict):
        method, route = node.get("method"), node.get("route")
        if isinstance(method, str) and isinstance(route, str) and isinstance(node.get("responses"), list):
            yield f"{method.upper()} {route}", node
        for value in node.values():
            yield from _operations(value)
    elif isinstance(node, list):
        for value in node:
            yield from _operations(value)


def _rule_configs(data: dict):
    for row in _list(_dict(data.get("effective_rules.json")).get("rules")):
        if isinstance(row, dict):
            yield row.get("code"), row.get("config")
    for row in _list(_dict(data.get("direct_rules.json")).get("valor_config")):
        if isinstance(row, dict):
            yield row.get("code"), row.get("valor_config")


def _contract(data: dict) -> dict:
    return _dict(_dict(data.get("screen_contract.json")).get("contract"))


def _matches(response: dict, wanted: dict) -> bool:
    return (response.get("http_status") == wanted["http_status"]
            and ("outcome" not in wanted or response.get("outcome") == wanted["outcome"]))


def l1_minimums(root: Path | None = None) -> set:
    """The L1 floor of the standards catalogue: every rule of an L1 domain and
    every non-waivable rule (policy invariants of C8)."""
    base = Path(root) if root is not None else ROOT
    catalog = json.loads((base / "standards/catalog.json").read_text("utf-8"))
    levels = {d.get("id"): d.get("level") for d in _list(catalog.get("domains")) if isinstance(d, dict)}
    out = {r["id"] for r in _list(catalog.get("rules"))
           if isinstance(r, dict) and isinstance(r.get("id"), str) and levels.get(r.get("domain")) == "L1"}
    spec = importlib.util.spec_from_file_location(
        "sbx_policy_invariants", base / "standards/tools/policy_invariants.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return out | set(module.NON_WAIVABLE)


def _std_codes(text: str) -> set:
    out = set()
    for match in STD.finditer(text):
        domain, first, last = match.group(1), int(match.group(2)), match.group(3)
        for n in range(first, (int(last) if last else first) + 1):
            out.add(f"STD-{domain}-{n:02d}")
    return out


# ------------------------------------------------------------------ the mark

def declared(data: dict) -> list:
    """The raw ``deferred`` list of the ficha (absent key: [])."""
    mark = _dict(data.get(FILE))
    return mark[KEY] if KEY in mark else []


def _entry_problems(entry, screen: str) -> list[str]:
    """The fields of one entry that break the shape (empty: valid)."""
    if not isinstance(entry, dict):
        return ["entrada"]
    bad = sorted(k for k in set(entry) - ENTRY_KEYS)
    for key in sorted(ENTRY_KEYS - set(entry)):
        bad.append(key)
    code = entry.get("code")
    if not (isinstance(code, str) and code.startswith(f"DIFERIDO:{screen}:")
            and TOPIC.fullmatch(code[len(f"DIFERIDO:{screen}:"):])):
        bad.append("code")
    for key in ("topic", "reason"):
        value = entry.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > TEXT_MAX:
            bad.append(key)
    if entry.get("defined_by") not in DEFINED_BY:
        bad.append("defined_by")
    if not (isinstance(entry.get("owner_decision_date"), str) and DATE.fullmatch(entry["owner_decision_date"])):
        bad.append("owner_decision_date")
    leaves = entry.get("leaves_out")
    if not isinstance(leaves, dict) or not leaves or set(leaves) - set(KINDS):
        bad.append("leaves_out")
    else:
        for kind, items in leaves.items():
            if not isinstance(items, list) or len(items) > 50:
                bad.append("leaves_out." + kind)
            elif kind == "responses":
                if not all(isinstance(r, dict) and {"operation", "http_status"} <= set(r) <= RESPONSE_KEYS
                           and isinstance(r["operation"], str) and OPERATION.fullmatch(r["operation"])
                           and type(r["http_status"]) is int and 100 <= r["http_status"] <= 599
                           and (isinstance(r.get("outcome"), str) and TOKEN.fullmatch(r["outcome"])
                                if "outcome" in r else True) for r in items):
                    bad.append("leaves_out.responses")
            elif not all(isinstance(c, str) and TOKEN.fullmatch(c) for c in items):
                bad.append("leaves_out." + kind)
        if not any(leaves.get(k) for k in KINDS):
            bad.append("leaves_out")
    return sorted(set(bad))


# ------------------------------------------------------------------ apply

def _present(data: dict) -> dict:
    """Codes present in the readback, by kind."""
    contract = _contract(data)
    context = _dict(contract.get("context"))
    rules = {r.get("code") for r in _list(_dict(data.get("direct_rules.json")).get("linked_rules"))
             if isinstance(r, dict)}
    rules |= {r.get("code") for r in _list(_dict(data.get("effective_rules.json")).get("rules"))
              if isinstance(r, dict)}
    rules |= {r.get("code") for r in _list(contract.get("rules")) if isinstance(r, dict)}
    elements = {e.get("code") for e in _list(context.get("elements")) if isinstance(e, dict)}
    elements |= {e.get("code") for e in _list(_dict(data.get("elements.json")).get("elements"))
                 if isinstance(e, dict)}
    states = {s.get("code") for s in _list(context.get("states")) if isinstance(s, dict)}
    states |= {s.get("code") for s in _list(_dict(data.get("states.json")).get("states"))
               if isinstance(s, dict)}
    errors = {e.get("error_code") for e in _list(contract.get("errors")) if isinstance(e, dict)}
    return {"rules": rules - {None}, "elements": elements - {None}, "states": states - {None},
            "errors": errors - {None}}


def _remove(data: dict, leaves: dict) -> tuple[dict, list]:
    """Remove one entry's items from ``data`` in place; returns (removed
    material by kind, unmatched response citations)."""
    rules, elements = set(leaves.get("rules") or ()), set(leaves.get("elements") or ())
    states, errors = set(leaves.get("states") or ()), set(leaves.get("errors") or ())
    removed = {k: [] for k in KINDS}
    direct = _dict(data.get("direct_rules.json"))
    effective = _dict(data.get("effective_rules.json"))
    contract = _contract(data)
    context = _dict(contract.get("context"))

    def split(container: dict, key: str, field: str, codes: set, kind: str):
        rows = container.get(key)
        if not isinstance(rows, list) or not codes:
            return
        keep = []
        for row in rows:
            if isinstance(row, dict) and row.get(field) in codes:
                removed[kind].append(row)
            else:
                keep.append(row)
        container[key] = keep

    split(direct, "linked_rules", "code", rules, "rules")
    split(direct, "valor_config", "code", rules, "rules")
    split(effective, "rules", "code", rules, "rules")
    split(contract, "rules", "code", rules, "rules")
    split(_dict(data.get("elements.json")), "elements", "code", elements, "elements")
    split(context, "elements", "code", elements, "elements")
    split(_dict(data.get("states.json")), "states", "code", states, "states")
    split(context, "states", "code", states, "states")
    split(contract, "errors", "error_code", errors, "errors")
    unmatched = []
    for wanted in leaves.get("responses") or ():
        hit = False
        for _, config in _rule_configs(data):
            for operation, node in _operations(config):
                if operation != wanted["operation"]:
                    continue
                keep = []
                for response in node["responses"]:
                    if isinstance(response, dict) and _matches(response, wanted):
                        removed["responses"].append({"operation": operation, **response})
                        hit = True
                    else:
                        keep.append(response)
                node["responses"] = keep
        if not hit:
            unmatched.append(wanted)
    return removed, unmatched


def _response_label(r: dict) -> str:
    return f"{r['operation']} {r['http_status']}" + (f" {r['outcome']}" if r.get("outcome") else "")


def apply(data: dict, screen: str, root: Path | None = None) -> tuple[dict, dict | None]:
    """(readback without the deferred items, report). A ficha without the mark
    returns ``data`` itself and ``None`` (byte-for-byte as before)."""
    entries = declared(data)
    if entries == []:
        return data, None
    out = deepcopy(data)
    report = {"schema_version": SCHEMA, "screen": screen, "items": [], "problems": []}
    if not isinstance(entries, list):
        report["problems"].append({"entry": f"DIFERIDO:{screen}:LISTA", "motive": "diferido_invalido",
                                   "item": KEY, "path": f"ficha:{FILE}/{KEY}"})
        return out, report
    present = _present(data)
    floor = l1_minimums(root)
    seen = set()
    valid = []
    for index, entry in enumerate(entries):
        bad = _entry_problems(entry, screen)
        code = entry.get("code") if isinstance(entry, dict) and isinstance(entry.get("code"), str) \
            and TOKEN.fullmatch(entry["code"].replace(":", "_")) else f"DIFERIDO:{screen}:ENTRADA-{index}"
        if not bad and code in seen:
            bad = ["code_repetido"]
        if bad:
            report["problems"] += [{"entry": code, "motive": "diferido_invalido", "item": b,
                                    "path": f"ficha:{FILE}/{KEY}/{index}"} for b in bad]
            continue
        seen.add(code)
        valid.append(entry)
    removed_all = {k: [] for k in KINDS}
    for entry in valid:
        leaves = entry["leaves_out"]
        problems = []
        for kind in ("rules", "elements", "states", "errors"):
            for item in leaves.get(kind) or ():
                if item.startswith("STD-"):
                    if item in floor:
                        problems.append(("minimo_l1", item))
                    else:
                        problems.append(("codigo_inexistente", item))
                elif item not in present[kind]:
                    problems.append(("codigo_inexistente", item))
        removed, unmatched = _remove(out, leaves)
        problems += [("codigo_inexistente", _response_label(r)) for r in unmatched]
        for row in removed["rules"]:
            for std in sorted(_std_codes(json.dumps(row, ensure_ascii=False)) & floor):
                problems.append(("minimo_l1", std))
        for kind in KINDS:
            removed_all[kind] += removed[kind]
        report["items"].append({
            "code": entry["code"], "topic": entry["topic"], "defined_by": entry["defined_by"],
            "owner_decision_date": entry["owner_decision_date"], "reason": entry["reason"],
            "leaves_out": {k: deepcopy(leaves[k]) for k in KINDS if leaves.get(k)},
        })
        for motive, item in sorted(set(problems)):
            report["problems"].append({"entry": entry["code"], "motive": motive, "item": item,
                                       "path": f"ficha:{FILE}/{KEY}/{entry['code']}"})
    _coherence(out, removed_all, report, valid)
    report["problems"] = sorted({(p["entry"], p["motive"], p["item"]): p
                                 for p in report["problems"]}.values(),
                                key=lambda p: (p["entry"], p["motive"], p["item"]))
    return out, report


def _owner(valid: list, kind: str, token: str) -> str:
    for entry in valid:
        leaves = entry["leaves_out"]
        if kind == "responses" and any(r.get("outcome") == token for r in leaves.get("responses") or ()):
            return entry["code"]
        if token in (leaves.get(kind) or ()):
            return entry["code"]
    return valid[0]["code"] if valid else ""


def _coherence(out: dict, removed: dict, report: dict, valid: list) -> None:
    """What is left must not name what was deferred, and nothing left may
    exist only because of a deferred item."""
    if not valid:
        return
    # 1. references from what is left to what was deferred
    deferred = []   # (kind, token)
    for kind, field in (("rules", "code"), ("elements", "code"), ("states", "code"), ("errors", "error_code")):
        for row in removed[kind]:
            if isinstance(row.get(field), str):
                deferred.append((kind, row[field]))
            if kind == "rules":
                for ref in ("source_ref", "association_ref"):
                    if isinstance(row.get(ref), str):
                        deferred.append((kind + ":" + row[field], row[ref]))
    outcomes = sorted({r["outcome"] for r in removed["responses"] if isinstance(r.get("outcome"), str)})
    left = [(name, out.get(name)) for name in SCANNED if name in out]
    for kind, token in sorted(set(deferred)):
        pattern = _bounded(token)
        hit = _first(left, pattern)
        if hit:
            owner_kind, _, code = kind.partition(":")
            report["problems"].append({"entry": _owner(valid, owner_kind, code or token),
                                       "motive": "referencia_a_diferido", "item": code or token,
                                       "path": hit})
    for outcome in outcomes:
        pattern = _bounded(outcome)
        hit = _first(left, pattern, skip=lambda d: d.get("outcome") == outcome and "http_status" in d)
        if hit:
            report["problems"].append({"entry": _owner(valid, "responses", outcome),
                                       "motive": "referencia_a_diferido", "item": outcome, "path": hit})
    # 2. what is left and only a deferred item names
    text = json.dumps(removed, ensure_ascii=False, sort_keys=True)
    contract = _contract(out)
    context = _dict(contract.get("context"))
    candidates = []
    for _, config in _rule_configs(out):
        for operation, node in _operations(config):
            for r in node["responses"]:
                if isinstance(r, dict) and isinstance(r.get("outcome"), str):
                    candidates.append(("respuesta", r["outcome"],
                                       lambda d, o=r["outcome"]: d.get("outcome") == o and "http_status" in d))
    for e in _list(contract.get("errors")):
        if isinstance(e, dict) and isinstance(e.get("error_code"), str):
            candidates.append(("error", e["error_code"], lambda d, c=e["error_code"]: d.get("error_code") == c))
    for key in ("states", "elements"):
        for s in _list(context.get(key)):
            if isinstance(s, dict) and isinstance(s.get("code"), str):
                candidates.append((key, s["code"], lambda d, c=s["code"]: d.get("code") == c))
    for _, token, own in sorted({(k, t): (k, t, o) for k, t, o in candidates}.values(), key=lambda x: x[:2]):
        pattern = _bounded(token)
        if not pattern.search(text):
            continue
        if _first(left, pattern, skip=own):
            continue
        report["problems"].append({"entry": valid[0]["code"] if len(valid) == 1 else
                                   _named_by(valid, removed, pattern),
                                   "motive": "depende_de_diferido", "item": token,
                                   "path": _first(left, pattern) or "ficha:"})


def _named_by(valid: list, removed: dict, pattern: re.Pattern) -> str:
    for entry in valid:
        codes = {c for k in ("rules", "elements", "states", "errors") for c in entry["leaves_out"].get(k) or ()}
        rows = [r for k in KINDS for r in removed[k]
                if r.get("code") in codes or r.get("error_code") in codes]
        if pattern.search(json.dumps(rows, ensure_ascii=False)):
            return entry["code"]
    return valid[0]["code"]


def _first(left, pattern: re.Pattern, skip=None) -> str | None:
    for name, node in left:
        for path, text in _strings(node, skip):
            if pattern.search(text):
                return "ficha:" + name + "/" + "/".join(path)
    return None


# ------------------------------------------------------------------ outputs

QUESTIONS = {
    "diferido_invalido": "La entrada `{entry}` de `deferred` no cumple la forma (falta o sobra `{item}`). "
                         "¿Cómo queda la marca de lo diferido?",
    "codigo_inexistente": "La entrada `{entry}` deja fuera `{item}`, que la ficha no tiene. ¿Qué código "
                          "quería dejar para después?",
    "minimo_l1": "La entrada `{entry}` deja para después `{item}`, un mínimo L1 del catálogo de estándares: "
                 "nadie lo rebaja ni lo difiere. ¿Qué se construye en este pedido para cumplirlo?",
    "referencia_a_diferido": "La ficha sigue nombrando `{item}`, que `{entry}` deja para después ({path}). "
                             "¿Se difiere también lo que lo nombra o se quita la referencia?",
    "depende_de_diferido": "`{item}` sigue en la ficha, pero solo lo nombra lo que `{entry}` deja para "
                           "después ({path}). ¿Se difiere también o qué lo sostiene en este pedido?",
}


def decisions(report: dict | None) -> list[dict]:
    """The BLOQUEA decisions of an incoherent mark (decisions_pending shape)."""
    if not report:
        return []
    screen = report["screen"]
    out = {}
    for p in report["problems"]:
        topic = p["entry"].rpartition(":")[2]
        item = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(p["item"]))[:120]
        code = f"REQUIRES_DECISION:{screen}:DIFERIDO-{topic}#{p['motive']}/{item}"
        out[code] = {
            "code": code, "screen": screen, "owner_ref": p["entry"], "owner_kind": "DIFERIDO",
            "key": p["motive"], "value": p["item"],
            "origin": {"ficha_path": p["path"], "source_refs": []},
            "question": QUESTIONS[p["motive"]].format(**p),
            "options": [], "classification": CLASSIFICATION,
        }
    return [out[k] for k in sorted(out)]


def package_items(report: dict | None, covers: dict | None = None) -> list[dict]:
    """The package's ``deferred_items`` (empty without a mark)."""
    if not report:
        return []
    covers = covers or {}
    return [{**item, "covers": list(covers.get(item["code"], []))} for item in report["items"]]


def attribute(items: list[dict], rows: list[dict]) -> dict:
    """{entry code: [{code, severity_without_deferral}]}: each gap or decision
    the deferral absorbed, attributed to the entry whose items it names."""
    out = {item["code"]: [] for item in items}
    for row in rows:
        text = json.dumps(row, ensure_ascii=False, sort_keys=True)
        owners = [item["code"] for item in items
                  if any(_bounded(c).search(text) for k in ("rules", "elements", "states", "errors")
                         for c in item["leaves_out"].get(k) or ())
                  or any(r.get("outcome") and _bounded(r["outcome"]).search(text)
                         for r in item["leaves_out"].get("responses") or ())]
        for owner in owners or [items[0]["code"]] if items else []:
            out[owner].append({"code": row["code"], "severity_without_deferral": row["severity"]})
    return {k: sorted({r["code"]: r for r in v}.values(), key=lambda r: r["code"]) for k, v in out.items()}


def excluded_rules(items) -> set:
    return {c for item in items or () for c in _dict(item.get("leaves_out")).get("rules") or ()}


def excluded_refs(items) -> list[str]:
    """``ficha:`` references and rule codes of the deferred items (for the
    examiner's derivation control and the lot material)."""
    refs = set()
    for item in items or ():
        leaves = _dict(item.get("leaves_out"))
        for code in leaves.get("rules") or ():
            refs.add("rule:" + code)
        for code in leaves.get("elements") or ():
            refs.add("ficha:elements/" + code)
        for code in leaves.get("states") or ():
            refs.add("ficha:states/" + code)
        for code in leaves.get("errors") or ():
            refs.add("ficha:errors/" + code)
        for r in leaves.get("responses") or ():
            refs.add("response:" + _response_label(r))
    return sorted(refs)


def summary(items) -> list[dict]:
    """Compact view of the package's deferred items (gap list, notices,
    decision packet, examiner brief and builder material)."""
    out = []
    for item in items or ():
        if not isinstance(item, dict) or not isinstance(item.get("code"), str):
            continue
        leaves, covers = item.get("leaves_out"), _list(item.get("covers"))
        out.append({"code": item["code"], "topic": item.get("topic"),
                    "defined_by": item.get("defined_by"),
                    "owner_decision_date": item.get("owner_decision_date"),
                    "reason": item.get("reason"),
                    # A summary is already a summary (idempotent).
                    "leaves_out": ([x for x in leaves if isinstance(x, str)] if isinstance(leaves, list)
                                   else excluded_refs([item])),
                    "covers": [c.get("code") if isinstance(c, dict) else c for c in covers
                               if isinstance(c, (dict, str))]})
    return out


def markdown(items, lead: str) -> list[str]:
    """Markdown lines of the deferred items under one lead sentence."""
    rows = summary(items)
    if not rows:
        return []
    lines = [lead, ""]
    for row in rows:
        lines.append(f"- `{row['code']}` — {row['topic']} (lo define {row['defined_by']}; decisión del "
                     f"owner del {row['owner_decision_date']}). {row['reason']}")
        lines += [f"  - fuera de alcance: `{ref}`" for ref in row["leaves_out"]]
        if row["covers"]:
            lines.append("  - huecos que quedan como DIFERIDO: " + ", ".join(f"`{c}`" for c in row["covers"]))
    lines.append("")
    return lines


def tokens(items) -> list[str]:
    """Every identifier a deferred item takes out of the request: rule,
    element, state and error codes, and response outcomes."""
    out = set()
    for item in items or ():
        leaves = _dict(_dict(item).get("leaves_out"))
        for kind in ("rules", "elements", "states", "errors"):
            out.update(c for c in leaves.get(kind) or () if isinstance(c, str))
        out.update(r["outcome"] for r in leaves.get("responses") or ()
                   if isinstance(r, dict) and isinstance(r.get("outcome"), str))
    return sorted(out)


def cites(text: str, deferred_tokens) -> str | None:
    """The deferred identifier a citation names, if any."""
    for token in deferred_tokens or ():
        if _bounded(token).search(text):
            return token
    return None
