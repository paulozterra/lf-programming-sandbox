#!/usr/bin/env python3
"""CHG-0915: "ficha lista para programar" (warning mode).

Owner rule (02/12): what the screen contract (ficha) does not define is the
builder's decision; it can be neither reproached nor examined. This module
turns that rule into data:

* a closed, versioned vocabulary (``ficha_readiness_vocab_v1.json``) of what a
  ficha must define for every element the user sees or touches: each button
  or link (kind, behavior, target), the error block (reference, unknown code,
  grouping, announcement, focus, persistence, position) and the visible states;
* ``gaps(contract, rules)``: the exact list of what is missing, each gap with a
  stable code ``FICHA_INCOMPLETA:<pantalla>:<elemento>:<que falta>`` and a
  stable path ``ficha:<...>``;
* ``resolve(contract, path)``: the value a ``ficha:`` path names (used by the
  examiner validators, part B of the design).

The extension is optional: a ficha without these keys stays valid and simply
has gaps. Every declared structured value must cite what backs it: the rule
codes it comes from (``rule_refs``) or an owner decision (``decision_ref``).

Pure functions of the request's pinned A9 package (``analysis.json``): the
same bytes every time, so T7, the task-pack, the examiner brief, publish_exam
and T40 apply the same criterion. Never reads an exam.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    import ficha_request_readiness as rr
else:
    from analysis.host import ficha_request_readiness as rr

VOCAB_FILE = Path(__file__).with_name("ficha_readiness_vocab_v1.json")
GAPS_SCHEMA = "LF_FICHA_GAPS_V1"
CODE = "FICHA_INCOMPLETA"
SECTIONS_PATH = ("programming_context_snapshot", "decision_context", "material_ledger",
                 "source_detail", "a3_material_contract", "contract_sections")
ROUTE = re.compile(r"/[A-Za-z0-9/_?=&.-]*\Z")
TOKEN = re.compile(r"[A-Za-z0-9_.-]+\Z")
AREA = "FRONTEND"


class FichaPathError(KeyError):
    pass


def vocabulary() -> dict:
    return json.loads(VOCAB_FILE.read_text("utf-8"))


def vocabulary_sha256() -> str:
    return hashlib.sha256(VOCAB_FILE.read_bytes()).hexdigest()


def contract_sections(package: dict) -> dict:
    node = package
    for key in SECTIONS_PATH:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def rule_index(package: dict) -> dict:
    """{source_ref: rule_code} of the request's applicable rules."""
    out = {}
    for row in package.get("applicable_rules") or []:
        if isinstance(row, dict) and isinstance(row.get("rule_code"), str):
            out[str(row.get("source_ref"))] = row["rule_code"]
    return out


def error_rules(package: dict, vocab: dict | None = None) -> set:
    """Rule codes whose category governs every error (vocabulary)."""
    categories = set((vocab or vocabulary())["error_rule_categories"])
    return {row["rule_code"] for row in package.get("applicable_rules") or []
            if isinstance(row, dict) and isinstance(row.get("rule_code"), str)
            and row.get("categoria") in categories}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _screen(contract: dict) -> str:
    code = _dict(contract.get("metadata")).get("screen_code")
    return code if isinstance(code, str) and TOKEN.fullmatch(code) else "PANTALLA"


def _composition_elements(contract: dict) -> set:
    found = set()
    for region in _list(_dict(_dict(contract.get("visual")).get("composition")).get("regions")):
        for item in _list(_dict(region).get("elements")):
            code = item.get("code") if isinstance(item, dict) else item
            if isinstance(code, str):
                found.add(code)
    return found


class _Collector:
    def __init__(self, screen: str, names: dict):
        self.screen, self.names, self.rows = screen, names, []

    def add(self, element: str, missing: str, path: str, rule_refs=()):
        self.rows.append({
            "code": f"{CODE}:{self.screen}:{element}:{missing}",
            "screen": self.screen, "element": element, "missing": missing,
            "path": "ficha:" + path, "areas": [AREA],
            "rule_refs": sorted(set(rule_refs))})


def _backing(entry: dict, known_rules: set) -> str | None:
    """None when the entry cites valid backing, else the missing word."""
    refs, decision = entry.get("rule_refs"), entry.get("decision_ref")
    if isinstance(decision, str) and decision.strip():
        return None
    if isinstance(refs, list) and refs and all(isinstance(r, str) and r in known_rules for r in refs):
        return None
    return "respaldo" if not refs else "respaldo_invalido"


def _interaction(out: _Collector, element: str, path: str, entry, vocab: dict, fields: set,
                 elements: set, known_rules: set, refs: list, what: str) -> None:
    names = out.names
    if not isinstance(entry, dict):
        out.add(element, names[what], path, refs)
        return
    kind, behavior, target = entry.get("kind"), entry.get("behavior"), entry.get("target")
    if kind is None:
        out.add(element, f"{names[what]}.{names['kind']}", path + "/kind", refs)
    elif kind not in vocab["kinds"]:
        out.add(element, f"{names[what]}.{names['kind']}.valor_no_valido", path + "/kind", refs)
    rule = vocab["behaviors"].get(behavior)
    if behavior is None:
        out.add(element, f"{names[what]}.{names['behavior']}", path + "/behavior", refs)
    elif rule is None:
        out.add(element, f"{names[what]}.{names['behavior']}.valor_no_valido", path + "/behavior", refs)
    else:
        valid = {"none": target is None,
                 "field": isinstance(target, str) and target in fields,
                 "route": isinstance(target, str) and ROUTE.fullmatch(target) is not None,
                 "element_optional": target is None or (isinstance(target, str) and target in elements),
                 }[rule]
        if not valid:
            missing = "objetivo" if target is None else "objetivo.valor_no_valido"
            out.add(element, f"{names[what]}.{missing}", path + "/target", refs)
    backing = _backing(entry, known_rules)
    if backing:
        out.add(element, f"{names[what]}.{backing}", path, refs)


def gaps(contract: dict, rules_by_ref: dict, vocab: dict | None = None,
         error_rule_codes=(), service_rules=()) -> list[dict]:
    """Every gap of the ficha against the vocabulary, sorted by code. Error
    gaps link the error's own rules plus ``error_rule_codes`` (the rules of
    the vocabulary's error categories), so a case that cites only one of
    those rules is recognised as resting on an undefined part (part B of the design)."""
    vocab = vocab or vocabulary()
    names = vocab["missing_names"]
    out = _Collector(_screen(contract), names)
    context = _dict(contract.get("context"))
    known_rules = set(rules_by_ref.values())
    fields = {f.get("field_code") for f in _list(contract.get("fields")) if isinstance(f, dict)}
    elements = [e for e in _list(context.get("elements")) if isinstance(e, dict)]
    element_codes = {e.get("code") for e in elements}
    errors = [e for e in _list(contract.get("errors")) if isinstance(e, dict)]
    interactive = set(vocab["roles"]["interactive"])
    known_roles = interactive | set(vocab["roles"]["non_interactive"])

    if not elements:
        out.add("pantalla", "inventario_elementos", "elements")
    for element in elements:
        code = element.get("code")
        if not isinstance(code, str) or not TOKEN.fullmatch(code):
            continue
        role = element.get("role")
        if role not in known_roles:
            out.add(code, "rol_no_clasificado", f"elements/{code}/role")
            continue
        if role in interactive:
            _interaction(out, code, f"elements/{code}/interaction", element.get("interaction"),
                         vocab, fields, element_codes, known_rules, [], "interaction")

    general = sorted(set(error_rule_codes))
    error_rules = set(general)
    for error in errors:
        code = error.get("error_code")
        if not isinstance(code, str) or not TOKEN.fullmatch(code):
            continue
        refs = [rules_by_ref[r] for r in _list(error.get("rule_refs")) if r in rules_by_ref] + general
        error_rules.update(refs)
        if error.get("action_label"):
            _interaction(out, code, f"errors/{code}/action", error.get("action"),
                         vocab, fields, element_codes, known_rules, refs, "action")

    if errors:
        presentation = context.get("error_presentation")
        spec = vocab["error_presentation"]
        error_codes = {e.get("error_code") for e in errors}
        if not isinstance(presentation, dict):
            presentation = {}
            absent = True
        else:
            absent = False
        for key in ("reference_source", "unknown_code_error", "grouping", "announce", "focus",
                    "persistence", "position"):
            value = presentation.get(key)
            path = f"error_presentation/{key}"
            if key == "position":
                derivable = any(e.get("role") == "FORM_ERROR" and e.get("code") in
                                _composition_elements(contract) for e in elements)
                if value is None and not derivable:
                    out.add("presentacion_error", names[key], path, error_rules)
                continue
            if value is None:
                out.add("presentacion_error", names[key], path, error_rules)
            elif key == "unknown_code_error":
                if value not in error_codes:
                    out.add("presentacion_error", names[key] + ".valor_no_valido", path, error_rules)
            elif value not in spec[key]:
                out.add("presentacion_error", names[key] + ".valor_no_valido", path, error_rules)
        if not absent:
            backing = _backing(presentation, known_rules)
            if backing:
                out.add("presentacion_error", backing, "error_presentation", error_rules)

    declared = {}
    for state in _list(context.get("visible_states")):
        if isinstance(state, dict) and state.get("kind") in vocab["visible_state_kinds"]:
            declared.setdefault(state["kind"], state)
    for kind in vocab["visible_state_kinds"]:
        state, path = declared.get(kind), f"visible_states/{kind}"
        if state is None:
            out.add("estados_visibles", kind, path)
            continue
        if not isinstance(state.get("applies"), bool):
            out.add("estados_visibles", kind + ".aplica", path + "/applies")
        elif state["applies"] and not (state.get("label") or state.get("elements")):
            out.add("estados_visibles", kind + "." + names["content"], path)
        backing = _backing(state, known_rules)
        if backing:
            out.add("estados_visibles", kind + "." + backing, path)

    out.rows.extend(rr.service_gaps(out.screen, service_rules))
    unique = {row["code"]: row for row in out.rows}
    return [unique[k] for k in sorted(unique)]


def document(request: str, package: dict, *, include_service_requests: bool = True) -> dict:
    """The versioned gap list of one request (``ficha_gaps.json``)."""
    contract = contract_sections(package)
    return {"schema_version": GAPS_SCHEMA, "request": request, "screen": _screen(contract),
            "vocabulary": vocabulary()["schema_version"], "vocabulary_sha256": vocabulary_sha256(),
            "mode": vocabulary()["mode"],
            "source_snapshot_sha256": package.get("source_snapshot_sha256"),
            "gaps": gaps(contract, rule_index(package), error_rule_codes=error_rules(package),
                         service_rules=package.get("applicable_rules", []) if include_service_requests else ())}


def serialize(doc: dict) -> bytes:
    return (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def for_area(doc: dict, area: str) -> list[dict]:
    return [g for g in _list(_dict(doc).get("gaps")) if isinstance(g, dict)
            and area in _list(g.get("areas"))]


def request_gaps(folder: Path) -> dict | None:
    """The request's stored gap list, else computed from its pinned A9 package
    (requests admitted before CHG-0915), else None. Never writes."""
    stored = folder / "ficha_gaps.json"
    if stored.is_file() and not stored.is_symlink():
        doc = json.loads(stored.read_text("utf-8"))
        if isinstance(doc, dict) and doc.get("schema_version") == GAPS_SCHEMA:
            return doc
        raise ValueError("FICHA_GAPS_INVALID")
    analysis = folder / "analysis.json"
    if not analysis.is_file() or analysis.is_symlink():
        return None
    package = json.loads(analysis.read_text("utf-8"))
    # Historical fallback retains its original visual-only semantics; only new
    # admissions write service gaps. Stored receipts are never recalculated.
    return document(folder.name, package, include_service_requests=False)


# ------------------------------------------------------------------ paths

_KEYS = ("code", "error_code", "field_code", "kind", "region")


def resolve(contract: dict, path: str):
    """The value at ``ficha:<path>``. Lists are addressed by their element's
    code (``code``/``error_code``/``field_code``/``kind``/``region``), never by
    index. ``elements``, ``error_presentation`` and ``visible_states`` live in
    ``context``. Raises FichaPathError when the path names nothing."""
    if not isinstance(path, str) or not path.startswith("ficha:"):
        raise FichaPathError(path)
    parts = [p for p in path[len("ficha:"):].split("/")]
    if not parts or any(not p for p in parts):
        raise FichaPathError(path)
    if parts[0] in ("elements", "error_presentation", "visible_states", "states", "description",
                    "objective", "screen_name"):
        node = _dict(contract.get("context"))
    else:
        node = contract
    for part in parts:
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list):
            hits = [x for x in node if isinstance(x, dict) and any(x.get(k) == part for k in _KEYS)]
            hits += [x for x in node if isinstance(x, str) and x == part]
            if len(hits) != 1:
                raise FichaPathError(path)
            node = hits[0]
        else:
            raise FichaPathError(path)
    return node


# ------------------------------------------------------------------ fixtures (dry run)

def from_fixture(folder: Path) -> tuple[dict, dict, set]:
    """(contract_sections, rules_by_ref, error_rule_codes) read directly from a
    fixture folder, for the dry inventory (part E of the design). T7 always uses the
    pinned package."""
    return from_fixture_texts((folder / "screen_contract.json").read_text("utf-8"),
                              (folder / "direct_rules.json").read_text("utf-8"))


def from_fixture_texts(screen_text: str, direct_text: str) -> tuple[dict, dict, set]:
    """from_fixture on the two files' texts (e.g. read from a git commit)."""
    screen = json.loads(screen_text)
    direct = json.loads(direct_text)
    contract = {k: v for k, v in _dict(screen.get("contract")).items() if k not in ("rules", "policies")}
    linked = [r for r in _list(direct.get("linked_rules"))
              if isinstance(r, dict) and isinstance(r.get("code"), str)]
    rules = {str(r.get("source_ref")): r["code"] for r in linked}
    categories = set(vocabulary()["error_rule_categories"])
    return contract, rules, {r["code"] for r in linked if r.get("categoria") in categories}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fixture", type=Path, help="dry run on a fixture folder")
    group.add_argument("--analysis", type=Path, help="dry run on a request's analysis.json")
    args = parser.parse_args(argv)
    if args.fixture:
        contract, rules, general = from_fixture(args.fixture)
        rows = gaps(contract, rules, error_rule_codes=general,
                    service_rules=rr.fixture_rules_from_folder(args.fixture))
    else:
        package = json.loads(args.analysis.read_text("utf-8"))
        rows = document(args.analysis.parent.name, package)["gaps"]
    for row in rows:
        print(row["code"])
    print(f"FICHA_GAPS:{len(rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
