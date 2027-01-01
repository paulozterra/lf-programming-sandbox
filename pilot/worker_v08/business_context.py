"""T33: business rules and screen material travel inside every lot's context.

Before T33 the builder received only requirement IDs plus the OpenAPI
contract; rule texts, values, screen copy, validations and visual tokens
stayed in pilot/runs/<slug>/analysis.json. This module projects, for one
lot, exactly the A9 requirements of that lot and the A3 screen contract
sections that its area consumes. It never invents content: everything is
copied from the run's own A9 package, and a missing or ambiguous source
fails closed.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path, storage

import json
from pathlib import Path
import re

RUN = re.compile(r"pilot/runs/([a-z][a-z0-9_-]{0,63})/reuse_assessment[.]json\Z")
REQ = re.compile(r"REQ-[A-Za-z0-9_-]+\Z")

# Screen sections each area needs; values are copied verbatim.
SECTIONS = {
    "FRONTEND": ("fields", "errors", "visual", "context"),
    "BACKEND": ("fields", "errors"),
    "CONTRATO": ("fields", "errors"),
    "DATA": (),
    "INFRA": (),
}
CONTRACT_PATH = ("programming_context_snapshot", "decision_context",
                 "material_ledger", "source_detail", "a3_material_contract",
                 "contract_sections")


class BusinessContextBlocked(ValueError):
    pass


def _fail(code: str):
    raise BusinessContextBlocked(code)


def run_slug(context_paths) -> str | None:
    slugs = {m.group(1) for p in context_paths if isinstance(p, str)
             for m in [RUN.fullmatch(p)] if m}
    if len(slugs) > 1:
        _fail("CONTEXTO_NEGOCIO_RUN_AMBIGUO")
    return next(iter(slugs), None)


def _contract_sections(package: dict) -> dict:
    node = package
    for key in CONTRACT_PATH:
        if not isinstance(node, dict) or key not in node:
            return {}
        node = node[key]
    if not isinstance(node, dict):
        _fail("CONTEXTO_NEGOCIO_PANTALLA_INVALIDA")
    return node


REEXAMINED_FILE = "reglas_reexaminadas.json"
REEXAMINED_LIST = "reglas_reexaminadas_lista.json"
REEXAMINED_LIST_NOTE = ("CHG-1112: el lote no cupo con el texto de estas reglas en el contexto; "
                        "aquí va su lista (código y título) y el texto completo está en "
                        "reglas_reexaminadas.json por referencia (ver referencias_indice.json). Léelo: "
                        "su examen las vuelve a examinar y deben seguir cumpliéndose tal cual.")
REEXAMINED_NOTE = ("CHG-1112: reglas que ya se cumplían con el código reutilizado y que este "
                   "lote reescribe (sus archivos están en tu escritura). Su examen las vuelve a "
                   "examinar: deben seguir cumpliéndose tal cual; no las cambies ni las quites.")


def material(root: Path, slug: str, requirement_ids: list[str], area: str,
             task_spec: dict | None = None, *, visual_capped: bool = True,
             reexamined_ids: list[str] | None = None) -> dict:
    """Return {name: bytes} for the lot, or {} when the run has no A9 package.
    ``task_spec`` (the lot's registered template) only adds the screen's
    visual spec when the lot runs the visual suite (CHG-1009).
    ``reexamined_ids`` (CHG-1112, the lot's reexamined_requirement_ids) adds
    reglas_reexaminadas.json: compact, the text of the reused rules the lot's
    exam examines again. A file of its own, so every other file stays
    byte-identical and it can travel by reference (CHG-1049) when the lot
    does not fit. None: the same files as before."""
    if area not in SECTIONS:
        _fail("CONTEXTO_NEGOCIO_AREA_INVALIDA")
    if (not isinstance(requirement_ids, list) or not requirement_ids
            or any(not isinstance(r, str) or not REQ.fullmatch(r) for r in requirement_ids)):
        _fail("CONTEXTO_NEGOCIO_REQUISITOS_INVALIDOS")
    if reexamined_ids is not None and (
            not isinstance(reexamined_ids, list) or not reexamined_ids
            or any(not isinstance(r, str) or not REQ.fullmatch(r) for r in reexamined_ids)
            or len(set(reexamined_ids)) != len(reexamined_ids)
            or set(reexamined_ids) & set(requirement_ids)):
        _fail("CONTEXTO_NEGOCIO_REEXAMINADAS_INVALIDAS")
    file = storage_path("requests_root", root=Path(root)) / slug / "analysis.json"
    if not file.exists():
        return {}
    if file.is_symlink() or not file.is_file():
        _fail("CONTEXTO_NEGOCIO_PAQUETE_INVALIDO")
    package = json.loads(file.read_text("utf-8"))
    requirements = package.get("requirements")
    rules = package.get("applicable_rules", [])
    if not isinstance(requirements, list) or not isinstance(rules, list):
        _fail("CONTEXTO_NEGOCIO_PAQUETE_INVALIDO")
    by_id = {}
    for row in requirements:
        if isinstance(row, dict) and isinstance(row.get("requirement_id"), str):
            if row["requirement_id"] in by_id:
                _fail("CONTEXTO_NEGOCIO_REQUISITO_DUPLICADO")
            by_id[row["requirement_id"]] = row
    items = []
    for rid in requirement_ids:
        req = by_id.get(rid)
        if req is None:
            _fail("CONTEXTO_NEGOCIO_REQUISITO_AUSENTE:" + rid)
        source = req.get("source_requirement_id")
        linked = [r for r in rules if isinstance(r, dict)
                  and (r.get("requirement_id") == rid
                       or (source and r.get("rule_code") == source))]
        items.append({
            "requirement_id": rid,
            "rule_code": source,
            "outcome": req.get("outcome"),
            "acceptance_checks": req.get("acceptance_checks", []),
            "evidence_refs": req.get("evidence_refs", []),
            "rules": [{k: r.get(k) for k in ("rule_code", "titulo", "categoria",
                                             "valor_config", "source_ref", "source_status")}
                      for r in linked],
        })
    out = {"reglas_negocio.json": {
        "schema_version": "LF_LOT_BUSINESS_RULES_V1",
        "note": ("Reglas de negocio del lote copiadas del paquete A9 del pedido. "
                 "Son obligatorias y prevalecen sobre cualquier suposición; "
                 "las reglas técnicas (STD-*) están en lf_rules.md."),
        "run": slug, "area": area, "requirements": items}}
    if reexamined_ids is not None:
        # CHG-1112: compact (the statement and its checks, no values or
        # sources): the lot's context has no room for the full entries.
        again = []
        for rid in reexamined_ids:
            req = by_id.get(rid)
            if req is None:
                _fail("CONTEXTO_NEGOCIO_REQUISITO_AUSENTE:" + rid)
            source = req.get("source_requirement_id")
            titles = sorted({r.get("titulo") for r in rules if isinstance(r, dict)
                             and isinstance(r.get("titulo"), str)
                             and (r.get("requirement_id") == rid
                                  or (source and r.get("rule_code") == source))})
            outcome = req.get("outcome")
            if not isinstance(outcome, str) or not outcome.strip():
                _fail("CONTEXTO_NEGOCIO_REEXAMINADA_SIN_TEXTO:" + rid)
            checks = [c for c in req.get("acceptance_checks", [])
                      if isinstance(c, str) and c != outcome]
            again.append({"requirement_id": rid, "rule_code": source, "titulos": titles,
                          "outcome": outcome, "acceptance_checks": checks})
        out[REEXAMINED_FILE] = {"schema_version": "LF_LOT_REEXAMINED_RULES_V1",
                                "note": REEXAMINED_NOTE, "run": slug, "area": area,
                                "requirements": again}
    sections = _contract_sections(package)
    wanted = {k: sections[k] for k in SECTIONS[area] if k in sections}
    if wanted:
        out["pantalla.json"] = {
            "schema_version": "LF_LOT_SCREEN_MATERIAL_V1",
            "note": ("Ficha de la pantalla (textos, campos, validaciones, errores y, "
                     "en FRONTEND, tokens visuales y variantes) copiada del paquete A9. "
                     "Usar estos textos y valores tal cual; no inventar otros."),
            "run": slug, "area": area, "sections": wanted}
    undefined = undefined_material(file.parent, slug, area)
    if undefined is not None:
        out["no_definido.json"] = undefined
    deferred = deferred_material(package, slug, area)
    if deferred is not None:
        out["diferido.json"] = deferred
    inherited = inherited_material(Path(root), task_spec, slug, requirement_ids, area)
    if inherited is not None:
        out[INHERITED_FILE] = inherited
    visual = visual_material(Path(root), task_spec, slug, area, capped=visual_capped)
    if visual is not None:
        out["especificacion_visual.json"] = visual
    return {name: (visual_bytes(doc) if name == "especificacion_visual.json" else
                   inherited_bytes(doc) if name == INHERITED_FILE else
                   (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))
            for name, doc in out.items()}


def reexamined_list(raw: bytes) -> bytes:
    """CHG-1112 (owner, 21/12/2026): when reglas_reexaminadas.json goes by
    reference (CHG-1049), the context keeps its list: each rule's code and
    titles, derived from those same bytes."""
    try:
        doc = json.loads(raw.decode("utf-8"))
        rows = [{"requirement_id": r["requirement_id"], "rule_code": r["rule_code"],
                 "titulos": r["titulos"]} for r in doc["requirements"]]
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        _fail("CONTEXTO_NEGOCIO_REEXAMINADAS_INVALIDAS")
    if doc.get("schema_version") != "LF_LOT_REEXAMINED_RULES_V1" or not rows:
        _fail("CONTEXTO_NEGOCIO_REEXAMINADAS_INVALIDAS")
    out = {"schema_version": "LF_LOT_REEXAMINED_RULES_LIST_V1", "note": REEXAMINED_LIST_NOTE,
           "run": doc.get("run"), "area": doc.get("area"), "requirements": rows}
    return (json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


UNDEFINED_NOTE = ("Esto no lo define la ficha: lo decides tú; no se examina. Elige una solución "
                  "razonable, coherente con la ficha y con los estándares, y no la presentes como "
                  "requisito.")
UNDEFINED_MAX_BYTES = 16_000


def undefined_material(folder: Path, slug: str, area: str) -> dict | None:
    """CHG-0915: the lot's "no definido" list, only for requests whose T7 wrote
    ficha_gaps.json (older registrations stay byte-identical)."""
    stored = folder / "ficha_gaps.json"
    if not stored.exists():
        return None
    if stored.is_symlink() or not stored.is_file():
        _fail("CONTEXTO_NEGOCIO_FICHA_GAPS_INVALIDO")
    try:
        doc = json.loads(stored.read_text("utf-8"))
    except (OSError, ValueError):
        _fail("CONTEXTO_NEGOCIO_FICHA_GAPS_INVALIDO")
    if not isinstance(doc, dict) or doc.get("schema_version") != "LF_FICHA_GAPS_V1" \
            or not isinstance(doc.get("gaps"), list):
        _fail("CONTEXTO_NEGOCIO_FICHA_GAPS_INVALIDO")
    rows = [{k: g.get(k) for k in ("code", "element", "missing", "path")}
            for g in doc["gaps"] if isinstance(g, dict) and area in (g.get("areas") or [])]
    if not rows:
        return None
    material_doc = {"schema_version": "LF_LOT_UNDEFINED_V1", "note": UNDEFINED_NOTE,
                    "run": slug, "area": area, "screen": doc.get("screen"), "undefined": rows}
    size = len(json.dumps(material_doc, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"))
    if size > UNDEFINED_MAX_BYTES:
        _fail("CONTEXTO_NEGOCIO_NO_DEFINIDO_EXCEDE")
    return material_doc


DEFERRED_NOTE = ("No implementar en este pedido: la ficha deja esto para después (decisión del owner "
                 "del 14/12/2026). Ni a medias ni con un valor inventado, y tampoco lo que depende de "
                 "ello (errores, respuestas, elementos, estados, textos). Volverá en un pedido "
                 "`modifica` con la ficha actualizada. No se examina.")


def deferred_material(package: dict, slug: str, area: str) -> dict | None:
    """Owner decision 14/12/2026: the lot's "no implementar en este pedido"
    list, only when the request's A9 package defers something (older
    registrations stay byte-identical)."""
    items = package.get("deferred_items")
    if not items:
        return None
    if not isinstance(items, list):
        _fail("CONTEXTO_NEGOCIO_DIFERIDO_INVALIDO")
    from analysis.host import deferred_items
    rows = [{k: row[k] for k in ("code", "topic", "defined_by", "owner_decision_date", "leaves_out")}
            for row in deferred_items.summary(items)]
    if not rows:
        _fail("CONTEXTO_NEGOCIO_DIFERIDO_INVALIDO")
    return {"schema_version": "LF_LOT_DEFERRED_V1", "note": DEFERRED_NOTE,
            "run": slug, "area": area, "no_implementar_en_este_pedido": rows}


INHERITED_FILE = "defectos_heredados.json"
INHERITED_NOTE = ("Defectos que una auditoría anterior midió en archivos que este lote escribe y que siguen "
                  "abiertos (CHG-1238). Corrige cada uno: lo obligatorio es `expected`, siempre dentro de la regla "
                  "de la ficha. `proposed_correction` es una propuesta del auditor que nadie ejecutó: puedes "
                  "resolverlo de otra forma. Antes de entregar, comprueba con `auditor_test` que cada defecto ya no "
                  "se reproduce. `proposed_files_outside_the_lot` lista archivos que no puedes escribir: corrige "
                  "desde los tuyos y, si no es posible, dilo en tu informe; no los modifiques.")
_INHERITED_TEXTS = ("defect", "root_cause", "expected", "proposed_correction")
# Over this size the two advisory texts stay in the audit report (`report`):
# the context is for the lot; what happens, what is expected and the test stay.
INHERITED_MAX_BYTES = 12_000


def inherited_bytes(doc: dict) -> bytes:
    """Compact, one line: these texts compete with the lot's code for room."""
    return (json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def inherited_material(root: Path, task_spec: dict | None, slug: str, requirement_ids: list[str],
                       area: str) -> dict | None:
    """CHG-1238: the lot's inherited audit defects with the auditor's text, only
    for a request whose T7 receipt records the policy (older registrations stay
    byte-identical). A text the Worker's secret scanner would refuse is left
    out and says so: it never stops the registration."""
    if not isinstance(task_spec, dict):
        return None
    file = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if not file.exists():
        return None
    if file.is_symlink() or not file.is_file():
        _fail("CONTEXTO_NEGOCIO_DEFECTOS_INVALIDO")
    from pilot.orchestrator import inherited_defects, visual_defects
    try:
        rows = inherited_defects.lot_details(
            root, json.loads(file.read_text("utf-8")), area=area, requirement_ids=requirement_ids,
            write_paths=task_spec.get("write_path_patterns"))
    except (OSError, ValueError) as exc:   # InheritedDefectsInvalid is a ValueError
        _fail("CONTEXTO_NEGOCIO_DEFECTOS_INVALIDO:" + str(exc)[:120])
    if not rows:
        return None
    from pilot.worker_v08.worker_context_safety import secret_text_reason
    for row in rows:
        if secret_text_reason(inherited_bytes(row).decode("utf-8")) is not None:
            for key in _INHERITED_TEXTS:
                row[key] = None
            row["auditor_test"] = None
            row["text_omitted"] = "El texto parece contener un secreto: léelo en `report`, por su id."
    doc = {"schema_version": "LF_LOT_INHERITED_DEFECTS_V1", "note": INHERITED_NOTE,
           "run": slug, "area": area, "defects": rows}
    # CHG-1247: the UX review's values give way first, the longest row first,
    # so they never take the place of an auditor's proposed correction.
    visual = [r for r in rows if visual_defects.is_visual(r["finding"])]
    if visual and len(inherited_bytes(doc)) > INHERITED_MAX_BYTES:
        doc["note"] += (" Por tamaño, uno o más defectos `F-UXREV-` van sin sus valores: están en el informe "
                        "`report`, buscando el id del defecto.")
        for row in sorted(visual, key=lambda r: (-len(inherited_bytes(r)), r["finding"])):
            visual_defects.shorten(row)
            if len(inherited_bytes(doc)) <= INHERITED_MAX_BYTES:
                break
    if len(inherited_bytes(doc)) > INHERITED_MAX_BYTES:
        for row in rows:
            row["root_cause"] = row["proposed_correction"] = None
        doc["note"] += (" Por tamaño, `root_cause` y `proposed_correction` no van aquí: están en el informe "
                        "`report`, buscando el id del defecto.")
    return doc


VISUAL_NOTE = ("Especificación visual de la pantalla (CHG-1009), derivada del prototipo privado: composición por "
               "tamaño de pantalla y tema, escala, anatomía y estados de cada componente, ganchos data-sbx-el, "
               "activos y requisitos visuales. Es obligatoria como pantalla.json: usar estos valores tal cual y "
               "poner en cada elemento su gancho data-sbx-el. Los criterios medibles (con su tolerancia) son los "
               "casos de suite: todos, agrupados por selector, con tamaño de pantalla y tema; corren como pruebas "
               "visibles (frontend-visual-suite, archivo suite_path) sobre la página real. Un activo cuyo approval "
               "no es APPROVED no se usa: va su fallback.")
VISUAL_SCHEMA = "LF_LOT_VISUAL_SPEC_V2"
VISUAL_PART_NOTE = ("Este lote es una parte de la pantalla (CHG-1047, reparto por componente): aquí van tus "
                    "componentes (composición, anatomía y sus casos medibles, completos); los demás se nombran "
                    "en other_regions. La prueba visual corre los casos de gate_elements: los tuyos y los de las "
                    "partes anteriores, que ya pasan en main y no debes romper.")
VISUAL_MAX_BYTES = 48_000
# CHG-1077 (owner decision 21/12/2026): a suite with states (gate steps:
# mocks, fills, clicks) or with the new assertions (font, asset, alpha,
# relative, round, inside_viewport) travels whole: every case exactly as in
# visual_tests.json, readable, no compact rewriting. Its size is the route's
# business: it splits the lot by component when a part fits, otherwise it
# sends pantalla.json and especificacion_visual.json by reference
# (CHG-1047/1049). A suite without them keeps the V2 form, byte for byte.
VISUAL_SCHEMA_FULL = "LF_LOT_VISUAL_SPEC_FULL_V1"
VISUAL_NOTE_FULL = (" Forma completa (CHG-1077): suite.cases trae cada caso de la suite tal cual está en suite_path, "
                    "con su id, selector (gancho data-sbx-el o data-sbx-part=\"<elemento>:<PARTE>\"), tamaño de "
                    "pantalla, tema, sus pasos (setup: mocks de la API, llenado, clics, esperas), que la prueba corre "
                    "antes de medir, y sus aserciones con tolerancia; los tamaños de borde (edge_viewports) prueban "
                    "que nada se sale de la ventana.")
NEW_CASE_KEYS = ("setup", "font", "asset", "alpha", "relative", "round", "inside_viewport")
VISUAL_NOTE_PRECONDITION = (" Precondición (CHG-1079): la pantalla exige sesión; suite.precondition (copia de "
                            "spec.precondition) dice qué escribe la prueba en sessionStorage/localStorage y qué "
                            "responde la API local antes de cargar la página en cada caso; un estado con su propio "
                            "mock responde por encima. Datos ficticios tomados de la ficha. La regla de sesión sigue "
                            "obligatoria: sin token la página va al login, y eso no se afloja para pasar la suite.")


def visual_material(root: Path, task_spec: dict | None, slug: str, area: str, *,
                    capped: bool = True) -> dict | None:
    """CHG-1009 (owner decision 16/12/2026, row 16): the lot's visual spec,
    only for a FRONTEND lot whose registered template runs the screen's visual
    suite (frontend-visual-suite, CHG-1006: ENFORCED stage and a request after
    the cut). Every other lot stays byte-identical. The measurable criteria are
    left out here: they already travel as the suite (no duplicate bytes in the
    context budget); the rest of the spec is copied verbatim, with its sha256.
    The spec is public derived material (rule 3); the prototype never is."""
    if area != "FRONTEND" or task_spec is None:
        return None
    if not isinstance(task_spec, dict):
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
    from pilot.ux import visual_ledger, visual_spec, visual_tests
    try:
        scope = visual_ledger.gate_scope(task_spec)
    except (AttributeError, TypeError):
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
    if scope is None:
        return None
    suite = scope["suite"]
    spec_path = Path(suite).parent / visual_spec.SPEC_FILE
    spec_file, suite_file = root / spec_path, root / suite
    if any(p.is_symlink() or not p.is_file() for p in (spec_file, suite_file)):
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_AUSENTE")
    raw = spec_file.read_bytes()
    try:
        spec = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
    if visual_spec.validate(spec) or visual_spec.public_safety(spec):
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
    try:
        expected = visual_tests.suite_text(visual_tests.generate(spec)).encode("utf-8")
    except visual_tests.VisualTestsBlocked:
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
    if suite_file.read_bytes() != expected:
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_DESALINEADA")
    import hashlib
    cases = json.loads(expected.decode("utf-8"))
    shown = {k: v for k, v in spec.items() if k != "criteria"}
    part = {}
    if scope["part_elements"] is not None:
        # CHG-1047: a part of a lot split by component: its own components and
        # their cases; the earlier parts' cases run as regression (on main).
        from pilot.orchestrator import lot_split
        known = {e for _, members in lot_split.components(spec) for e in members}
        if not set(scope["part_elements"]) <= known:
            _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
        shown, own = lot_split.part_material(spec, cases["cases"], scope["part_elements"])
        cases = {**cases, "cases": own}
        part = {"part": {"note": VISUAL_PART_NOTE, "elements": list(scope["part_elements"]),
                         "gate_elements": scope["elements"] or "ALL"}}
    pre = "precondition" in cases
    full = pre or any(k in case for case in cases["cases"] for k in NEW_CASE_KEYS)
    doc = {"schema_version": VISUAL_SCHEMA_FULL if full else VISUAL_SCHEMA,
           "note": VISUAL_NOTE + (VISUAL_NOTE_FULL if full else "") + (VISUAL_NOTE_PRECONDITION if pre else ""),
           "run": slug, "area": area,
           "fixture": spec["fixture"], "spec_path": spec_path.as_posix(),
           "spec_sha256": hashlib.sha256(raw).hexdigest(), "suite_path": suite,
           "suite_sha256": hashlib.sha256(expected).hexdigest(),
           "criteria_in_suite": len(spec["criteria"]),
           "spec": shown, **part,
           "suite": _full_suite(cases) if full else _compact_suite(cases, spec)}
    # CHG-1049: the cap protects the model's context; a spec read by exact
    # reference (capped=False, only for a lot the plan marks) is not in it.
    if capped and len(visual_bytes(doc)) > VISUAL_MAX_BYTES:
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE")
    return doc


def _compact_suite(suite: dict, spec: dict) -> dict:
    """CHG-1061: every case of the visible suite, grouped by selector, with
    the screen size named by its spec code. Nothing is left out: each case
    keeps its id, theme, computed styles and box with tolerance; only the
    repeated page path and the derived_from note are not repeated."""
    codes = {(v["width"], v["height"]): v["code"] for v in spec["viewports"]}
    paths = sorted({c["path"] for c in suite["cases"]})
    by_selector: dict = {}
    for case in suite["cases"]:
        size = (case["viewport"]["width"], case["viewport"]["height"])
        if size not in codes or len(paths) != 1:
            _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
        row = {"id": case["id"], "viewport": codes[size], "color_scheme": case["color_scheme"]}
        row.update({k: case[k] for k in ("css", "box") if k in case})
        by_selector.setdefault(case["selector"], []).append(row)
    return {"path": paths[0], "covers": suite["covers"], "cases": len(suite["cases"]),
            "by_selector": by_selector}


def _full_suite(suite: dict) -> dict:
    """CHG-1077: the full form (see VISUAL_SCHEMA_FULL): every case verbatim."""
    paths = sorted({c["path"] for c in suite["cases"]})
    if len(paths) != 1:
        _fail("CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_INVALIDA")
    out = {"path": paths[0], "covers": suite["covers"], "cases": list(suite["cases"])}
    if "precondition" in suite:
        out["precondition"] = suite["precondition"]
    return out


def visual_bytes(doc: dict) -> bytes:
    """CHG-1061: the visual material is written compact (no indentation)."""
    return (json.dumps(doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            + "\n").encode("utf-8")
