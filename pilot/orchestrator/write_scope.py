"""CHG-0967: the ficha and the technical profile against what the lots may write.

Owner decision 14/12/2026 (point 5). Two mechanical checks of a NEW request's
analysis, after its lots are planned and before any template, exam or attempt
exists:

* ``obligations``: a file or location that the technical profile (a file name
  between backticks in a point's text) or a ficha rule (any text of its
  configuration) requires, which no lot of the plan may write, is a BLOQUEA
  decision (``OBLIGACION_FUERA_DE_ALCANCE``). T7 stops the request with the
  same brake and PG-10 packet as CHG-0949 to CHG-0951. Which files exist,
  where they live and which areas could write them is the vocabulary
  ``write_scope_v1.json``; a profile file name it does not know fails its test.
* ``reserved_key_warnings``: the key names the ficha controls read
  (``operations``, ``protected_operations``…) used with another shape. A
  warning only: the control would silently ignore them.

* ``routes`` (CHG-0977, owner decision 15/12/2026): every route the ficha
  requires a FRONTEND lot to publish (the screen's own route, its entries and
  the provisional destinations of P3.4; ``frontend_routes.declared``) whose
  page does not exist yet must be in the write scope of a FRONTEND lot of the
  plan. Otherwise a BLOQUEA decision (``RUTA_FUERA_DE_ALCANCE``), same brake.

* ``screen_rules`` (CHG-0971, owner decision 15/12/2026, audit of req-1364
  ``F-LOTS-BROWSER-RULES-IN-BACKEND``): a rule whose behaviour runs on the
  screen must reach a FRONTEND lot, and one the ficha declares FRONTEND-only
  must not reach a lot of another area. Otherwise a BLOQUEA decision
  (``REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND``), same brake.

Pure functions of (profile, vocabulary, analysis package, lot plan, checkout):
nothing is read from GitHub, no exam, no oracle.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The Worker's own path matcher (read only; vendor/ is never changed).
_VENDOR = str(HERE.parents[1] / "vendor/programming-agent/src")
if _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)
VOCABULARY = HERE / "write_scope_v1.json"
SCHEMA = "LF_WRITE_SCOPE_OBLIGATIONS_V1"
CLASSIFICATION = "OBLIGACION_FUERA_DE_ALCANCE"
WARNING = "NOMBRE_RESERVADO_OTRO_SENTIDO"
ROUTE_CLASSIFICATION = "RUTA_FUERA_DE_ALCANCE"
SCREEN_RULE_CLASSIFICATION = "REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND"
ROUTE_KIND_TEXT = {"SCREEN": "la ruta de la pantalla", "ENTRY": "una ruta de entrada propia",
                   "PROVISIONAL": "un destino que debe existir con su vista provisional (P3.4)"}
BACKTICK = re.compile(r"`([^`]+)`")
PLACEHOLDER = re.compile(r"<[^<>/]+>")
SHAPES = ("OPERATION_LIST", "BOOLEAN", "ROW_LIST", "NON_EMPTY_LIST")


class WriteScopeError(ValueError):
    pass


def vocabulary(path: Path = VOCABULARY) -> dict:
    if path.is_symlink():
        raise WriteScopeError("WRITE_SCOPE_VOCABULARY_INVALID")
    doc = json.loads(path.read_text("utf-8"))
    if doc.get("schema_version") != SCHEMA or not isinstance(doc.get("files"), dict) \
            or not isinstance(doc.get("reserved_keys"), dict):
        raise WriteScopeError("WRITE_SCOPE_VOCABULARY_INVALID")
    for name, entry in doc["files"].items():
        if (not isinstance(entry, dict) or not isinstance(entry.get("path"), str)
                or not isinstance(entry.get("areas"), list) or not entry["areas"]):
            raise WriteScopeError("WRITE_SCOPE_VOCABULARY_INVALID")
    for key, entry in doc["reserved_keys"].items():
        if (not isinstance(entry, dict) or entry.get("shape") not in SHAPES
                or not isinstance(entry.get("read_with", ""), str)):
            raise WriteScopeError("WRITE_SCOPE_VOCABULARY_INVALID")
    return doc


def vocabulary_sha256(path: Path = VOCABULARY) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def glob(path: str) -> str:
    """A vocabulary path as a write pattern: ``<…>`` is any one segment."""
    return PLACEHOLDER.sub("*", path)


def _name_pattern(name: str) -> re.Pattern:
    parts = PLACEHOLDER.split(name)
    body = r"[A-Za-z0-9_.-]+".join(re.escape(p) for p in parts)
    return re.compile(r"(?<![A-Za-z0-9_./-])" + body + r"(?![A-Za-z0-9_/-]|\.[A-Za-z0-9])")


def file_tokens(text: str) -> list[str]:
    """What a profile point names between backticks that looks like a file."""
    return [t for t in BACKTICK.findall(text or "")
            if re.fullmatch(r"[A-Za-z0-9_<>./-]*[A-Za-z0-9_>-]\.[A-Za-z]{2,10}", t)
            and not t.startswith(("@", "."))]


def lot_writes(lots: dict) -> list[tuple[str, str, str]]:
    """(lot id, area, write path or pattern) of every lot of the plan."""
    rows = []
    for lot in (lots or {}).get("lots") or []:
        if not isinstance(lot, dict):
            continue
        for path in lot.get("write_paths") or lot.get("write_path_patterns") or []:
            if isinstance(path, str):
                rows.append((str(lot.get("id")), str(lot.get("area")), path))
    return rows


def writable(target: str, writes: list[tuple[str, str, str]]) -> list[str]:
    """The lots whose write scope covers ``target`` (a vocabulary path)."""
    from programming_agent_runner.worker_spec import path_matches_pattern
    pattern = glob(target)
    return sorted({lot for lot, _, path in writes
                   if path_matches_pattern(path, pattern) or path_matches_pattern(pattern, path)})


def has_parameters(package: dict) -> bool:
    """The analysis carries approved policy parameters (A3)."""
    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "approved_policy_objects" and isinstance(value, list) and any(
                        isinstance(o, dict) and o.get("parameter_values") for o in value):
                    return True
                if isinstance(value, (dict, list)) and walk(value):
                    return True
        elif isinstance(node, list):
            return any(walk(v) for v in node if isinstance(v, (dict, list)))
        return False
    return walk(package)


def _strings(node, path=()):
    if isinstance(node, dict):
        for key in sorted(node, key=str):
            yield from _strings(node[key], path + (str(key),))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _strings(value, path + (str(i),))
    elif isinstance(node, str):
        yield path, node


def _rules(package: dict):
    for row in package.get("applicable_rules") or []:
        if isinstance(row, dict) and isinstance(row.get("rule_code"), str):
            yield row["rule_code"], row.get("valor_config"), row.get("source_ref")


def obligations(profile: dict, profile_path: str, package: dict, lots: dict,
                vocab: dict | None = None) -> list[dict]:
    """Every obligation that applies to this plan: who requires it, the path,
    and the lots that may write it (empty: out of scope)."""
    vocab = vocab or vocabulary()
    files = vocab["files"]
    writes = lot_writes(lots)
    areas = {area for _, area, _ in writes}
    params = has_parameters(package)
    found = {}

    def add(origin, ref, name, source_refs=()):
        entry = files[name]
        if not areas & set(entry["areas"]):
            return   # no lot of an area that could write it: not this plan's file
        key = (ref, name)
        found[key] = {"origin": origin, "reference": ref, "file": name, "path": entry["path"],
                      "areas": sorted(entry["areas"]), "lots": writable(entry["path"], writes),
                      "source_refs": sorted(set(source_refs))}

    for point in (profile or {}).get("points") or []:
        if not isinstance(point, dict):
            continue
        when = (vocab.get("profile_points") or {}).get(point.get("id"), {}).get("applies_when")
        if when == "PARAMETERS" and not params:
            continue
        for token in file_tokens(point.get("text")):
            if token in files:
                add("PERFIL", f"perfil:{profile_path}#{point['id']}", token)
    patterns = {name: _name_pattern(name) for name in files}
    for code, config, source_ref in _rules(package):
        for path, text in _strings(config):
            for name, pattern in patterns.items():
                if pattern.search(text):
                    add("FICHA", f"ficha:rules/{code}/config/" + "/".join(path), name,
                        [source_ref] if isinstance(source_ref, str) else ())
    return [found[k] for k in sorted(found)]


def decisions(screen: str, found: list[dict]) -> list[dict]:
    """The BLOQUEA decisions (A9 ``decisions_pending`` shape) of the
    obligations no lot may write."""
    result = []
    for row in found:
        if row["lots"]:
            continue
        ref = row["reference"]
        where = ref.split(":", 1)[1]
        anchor = ("PERFIL-" + where.rsplit("#", 1)[1] if row["origin"] == "PERFIL"
                  else where.removeprefix("rules/").replace("/config/", "#", 1))
        result.append({
            "code": f"REQUIRES_DECISION:{screen}:{anchor}#{row['file']}",
            "classification": CLASSIFICATION,
            "question": (f"{'El perfil técnico' if row['origin'] == 'PERFIL' else 'La ficha'} exige "
                         f"`{row['path']}`, pero ningún lote del plan puede escribirlo "
                         f"(lotes de {', '.join(row['areas'])} sin esa ruta en su alcance). "
                         "¿Se corrige la obligación o se amplía el alcance de un lote?"),
            "options": ["CORREGIR_" + row["origin"], "AMPLIAR_ALCANCE_DE_UN_LOTE"],
            "origin": {"ficha_path": ref, "source_refs": row["source_refs"]},
            "file": row["path"],
        })
    return sorted(result, key=lambda d: d["code"])


def _frontend_requirements(package: dict, lots: dict) -> set[str]:
    """The requirement ids of the plan's FRONTEND lots, with the source ids
    their area-projected requirements derive from."""
    ids = {rid for lot in (lots or {}).get("lots") or [] if isinstance(lot, dict)
           and lot.get("area") == "FRONTEND" for rid in lot.get("requirement_ids") or []
           if isinstance(rid, str)}
    for row in package.get("requirements") or []:
        if isinstance(row, dict) and row.get("requirement_id") in ids \
                and isinstance(row.get("derived_from_requirement_id"), str):
            ids.add(row["derived_from_requirement_id"])
    return ids


def routes(package: dict, lots: dict, *, root: Path | None = None) -> list[dict]:
    """CHG-0977: the routes the ficha requires the plan's FRONTEND lots to
    publish, the page of each and the FRONTEND lots that may write it (empty:
    out of scope). A page that already exists in ``root`` is not required."""
    from pilot.orchestrator import frontend_routes
    from programming_agent_runner.worker_spec import path_matches_pattern
    writes = [(lot, path) for lot, area, path in lot_writes(lots) if area == "FRONTEND"]
    if not writes:
        return []
    out = []
    for row in frontend_routes.declared(package, _frontend_requirements(package, lots), root=root):
        if root is not None and (Path(root) / row["path"]).exists():
            continue
        out.append({**row, "lots": sorted({lot for lot, path in writes
                                           if path_matches_pattern(row["path"], path)})})
    return out


SPLIT_CLASSIFICATION = "REPARTO_INSUFICIENTE"
SPLIT_REASON_TEXT = {
    "NO_DIVISIBLE": ("solo se reparte por componente un lote FRONTEND de una pantalla con especificación "
                     "visual; este no lo es"),
    "NINGUN_REPARTO_CABE": ("ningún reparto por componente deja todas sus partes dentro del presupuesto: lo de "
                            "toda la pantalla ya no cabe"),
}


def split_decisions(screen: str, insufficient: list[dict]) -> list[dict]:
    """CHG-1047: a lot whose context does not fit and cannot be split so that
    every part fits: the owner decides (PG-04 C6 / PG-07 C3)."""
    result = []
    for row in insufficient:
        result.append({
            "code": f"REQUIRES_DECISION:{screen}:REPARTO#{row['lot_id']}",
            "classification": SPLIT_CLASSIFICATION,
            "question": (f"El contexto del lote {row['area']} `{row['lot_id']}` no cabe en su presupuesto "
                         f"(`{row['measure']}`) y {SPLIT_REASON_TEXT[row['reason']]}. ¿Cómo se sigue?"),
            "options": ["RECORTAR_EL_ALCANCE_EN_LA_FICHA", "REPARTO_MANUAL_DEL_OWNER",
                        "REFERENCIA_BAJO_DEMANDA_DE_LO_COMUN"],
            "origin": {"ficha_path": "ficha:", "source_refs": []},
            "file": row["lot_id"],
        })
    return sorted(result, key=lambda d: d["code"])


def route_decisions(screen: str, found: list[dict]) -> list[dict]:
    """The BLOQUEA decisions of the routes no FRONTEND lot may publish."""
    result = []
    for row in found:
        if row["lots"]:
            continue
        result.append({
            "code": f"REQUIRES_DECISION:{screen}:RUTA#{row['route']}",
            "classification": ROUTE_CLASSIFICATION,
            "question": (f"La ficha exige que el lote FRONTEND publique `{row['route']}` "
                         f"({ROUTE_KIND_TEXT[row['kind']]}), pero ningún lote FRONTEND del plan puede "
                         f"escribir `{row['path']}`. ¿Se corrige la ficha o el armado del lote?"),
            "options": ["CORREGIR_FICHA", "CORREGIR_ARMADO_DEL_LOTE"],
            "origin": {"ficha_path": row["reference"], "source_refs": []},
            "file": row["path"],
        })
    return sorted(result, key=lambda d: d["code"])


def _contract_sections(package: dict) -> dict:
    try:
        sections = (package["programming_context_snapshot"]["decision_context"]["material_ledger"]
                    ["source_detail"]["a3_material_contract"]["contract_sections"])
    except (KeyError, TypeError):
        return {}
    return sections if isinstance(sections, dict) else {}


def screen_rules(package: dict, lots: dict) -> list[dict]:
    """CHG-0971: the rules whose behaviour runs on the screen, the analysis
    areas that own each (``material_fronts``, planned or reused) and the
    lots of the plan that carry each (a lot carries a rule when one of its
    requirements comes from it, area-projected clones included).

    A rule runs on the screen when the ficha declares ``obligation_areas``
    with FRONTEND, or, if it declares none, when a field of the screen
    contract names it (a field's behaviour is what the user sees and types).
    A declaration without FRONTEND says it never runs on the screen. Rules
    linked only to errors or other sections are not inferred here: their area
    is ambiguous (see the CHG's proposal). Only rules the analysis carries
    are checked; a rule it drops is another control's finding.

    It stops when no FRONTEND front of the analysis owns the rule (a reused
    FRONTEND part counts: it is already on the screen), or when a DATA or
    BACKEND lot of the plan carries a FRONTEND-only rule."""
    from analysis.a9.front_bindings import obligation_areas
    by_ref, declared = {}, {}
    for row in package.get("applicable_rules") or []:
        if not isinstance(row, dict) or not isinstance(row.get("rule_code"), str):
            continue
        code = row["rule_code"]
        by_ref[code] = code
        if isinstance(row.get("source_ref"), str):
            by_ref[row["source_ref"]] = code
        areas = obligation_areas(row.get("valor_config"))
        if areas is not None:
            declared[code] = areas
    screen = {}
    for code, areas in declared.items():
        if "FRONTEND" in areas:
            screen[code] = "DECLARED"
    for field in _contract_sections(package).get("fields") or []:
        for ref in (field.get("rule_refs") or []) if isinstance(field, dict) else []:
            code = by_ref.get(ref)
            if code and code not in declared:
                screen.setdefault(code, "FIELD")
    source = {row["requirement_id"]: row.get("source_requirement_id")
              for row in package.get("requirements") or []
              if isinstance(row, dict) and isinstance(row.get("requirement_id"), str)}
    owners = {}
    for front in package.get("material_fronts") or []:
        if not isinstance(front, dict):
            continue
        for rid in front.get("requirement_ids") or []:
            code = source.get(rid)
            if code in screen:
                owners.setdefault(code, set()).add(str(front.get("execution_area")))
    carriers = {}
    for lot in (lots or {}).get("lots") or []:
        if not isinstance(lot, dict):
            continue
        for rid in lot.get("requirement_ids") or []:
            code = source.get(rid)
            if code in screen:
                carriers.setdefault(code, set()).add((str(lot.get("id")), str(lot.get("area"))))
    out = []
    for code in sorted(set(owners) | set(carriers)):
        held = carriers.get(code, set())
        front = sorted(lot for lot, area in held if area == "FRONTEND")
        only = declared.get(code) == ["FRONTEND"]
        # The CONTRATO lot (the API contract) carries every requirement of
        # the screen by design; only the other implementation areas count.
        foreign = sorted(lot for lot, area in held if area in ("DATA", "BACKEND")) if only else []
        in_frontend = "FRONTEND" in owners.get(code, set())
        out.append({"rule": code, "basis": screen[code], "areas": sorted(owners.get(code, set())),
                    "frontend_lots": front, "frontend_owned": in_frontend,
                    "foreign_lots": foreign, "ok": in_frontend and not foreign})
    return out


def screen_rule_decisions(screen: str, found: list[dict]) -> list[dict]:
    """The BLOQUEA decisions of screen rules outside the FRONTEND lots."""
    result = []
    for row in found:
        if row["ok"]:
            continue
        where = []
        if not row["frontend_owned"]:
            where.append("el análisis no la asigna al FRONTEND (" + (", ".join(row["areas"]) or "ningún área")
                         + ")")
        if row["foreign_lots"]:
            where.append("la llevan lotes sin archivos de pantalla (" + ", ".join(row["foreign_lots"]) + ")")
        basis = ("la ficha la declara en FRONTEND" if row["basis"] == "DECLARED"
                 else "un campo de la pantalla la nombra")
        result.append({
            "code": f"REQUIRES_DECISION:{screen}:{row['rule']}#REGLA_DE_PANTALLA",
            "classification": SCREEN_RULE_CLASSIFICATION,
            "question": (f"`{row['rule']}` describe comportamiento de la pantalla ({basis}), pero "
                         + " y ".join(where) + ". ¿Se declara su área en la ficha "
                         "(`obligation_areas`) o se corrige el reparto del plan?"),
            "options": ["DECLARAR_AREA_EN_LA_FICHA", "CORREGIR_REPARTO_DEL_PLAN"],
            "origin": {"ficha_path": "effective_rules.json#" + row["rule"], "source_refs": []},
            "file": "",
        })
    return sorted(result, key=lambda d: d["code"])


def _shape_ok(shape: str, value) -> bool:
    if shape == "OPERATION_LIST":
        from analysis.host.ficha_request_readiness import OPERATION
        return isinstance(value, list) and all(isinstance(i, str) and OPERATION.fullmatch(i)
                                               for i in value)
    if shape == "BOOLEAN":
        return isinstance(value, bool)
    if shape == "ROW_LIST":
        return isinstance(value, list) and all(isinstance(i, dict) for i in value)
    return isinstance(value, list) and bool(value)


def _keys(node, keys, path=()):
    if isinstance(node, dict):
        for key in sorted(node, key=str):
            value = node[key]
            if key in keys:
                yield path + (str(key),), key, value, node
            if isinstance(value, (dict, list)):
                yield from _keys(value, keys, path + (str(key),))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            if isinstance(value, (dict, list)):
                yield from _keys(value, keys, path + (str(i),))


def reserved_key_warnings(package: dict, vocab: dict | None = None) -> list[str]:
    """``NOMBRE_RESERVADO_OTRO_SENTIDO:<rule>:<path>:<expected shape>``, sorted."""
    vocab = vocab or vocabulary()
    reserved = vocab["reserved_keys"]
    out = set()
    for code, config, _ in _rules(package):
        for path, key, value, parent in _keys(config, set(reserved)):
            sibling = reserved[key].get("read_with")
            if sibling and sibling not in parent:
                continue   # the control does not read it there
            shape = reserved[key]["shape"]
            if not _shape_ok(shape, value):
                out.add(f"{WARNING}:{code}:ficha:rules/{code}/config/{'/'.join(path)}:{shape}")
    return sorted(out)
