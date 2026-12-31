#!/usr/bin/env python3
"""Alcance de una ficha (``alcance.json``, formato ``SBX_FICHA_ALCANCE_V1``).

Es la proyección saneada de ``cambios_y_pendientes.json`` del analista de
fichas (PROGRAMMING_ANALYSIS_LF v0.7): dice qué regla se programa y qué está
frenado, solo con códigos ``SBX-`` y sin textos. La escribe el derivador de
fichas; va al lado de la ficha en ``analysis/fixtures/sbx_<slug>/alcance.json``
y entra en ``SOURCE_PIN.json`` como la última entrada, con su sha256.

Sin ``alcance.json`` la ruta se comporta como antes, byte por byte: todas las
reglas vigentes son obligación (regla 8). Con él:

* A3 toma la vigencia de los grupos. Solo ``cambia`` queda como candidata de
  alcance; ``sigue_igual``, ``sin_comprobar``, ``por_retirar``,
  ``en_espera``, ``fuera`` y lo que frena un pendiente pasan a
  ``excluded_rule_items`` con ``exclusion_reason`` ``ALCANCE_<GRUPO>``.
* A4 lleva ``alcance_obligations``: ``CREATE`` (``cambia`` COMPLETA) o
  ``MODIFY`` (``cambia`` DIFERENCIA), y ``alcance_deletions_not_built``: cada
  ``por_retirar`` como ``DELETE`` que no se construye. El resto de la ruta no
  sabe llevar un retiro, así que un pedido nuevo con ``por_retirar`` se pausa
  con ``REQUIRES_DECISION``.
* A5: los pendientes con ``define = DUENO`` son las decisiones del dueño de
  esas reglas; como sus reglas salen del alcance, no se detectan otras.
* A8 lleva ``alcance_partial_stops``: ``en_espera`` y ``frena`` frenan solo
  esas reglas, no todo el pedido.
* A9: los huecos ``FICHA_INCOMPLETA`` que nombra algún ``cubre`` salen como
  declarados (``alcance.huecos_declarados``). Declarar no libera: un hueco
  BLOQUEA o un valor pendiente declarado sigue pausando el pedido nuevo
  (``still_blocks``; decisión de Paulo del 28/12/2026). Un
  hueco AVISA que nadie declaró queda ``SIN_DEFINIR`` por defecto
  (``alcance.huecos_sin_definir``): la ficha no vuelve al analista. Un BLOQUEA
  no declarado sigue deteniendo el pedido nuevo (decisión del 13/12/2026).

Lo que comprueba (``SBX_ALCANCE_INVALIDO:<motivo>`` cierra la lectura):

1. cada código de ``direct_rules.json`` ``linked_rules`` está en un solo
   lugar (uno de los cinco grupos o ``fuera``) y ningún código del alcance
   falta en la ficha (``linked_rules`` o ``effective_rules.json``);
2. todo código en ``frena`` o en ``por`` existe en ``pendientes`` y todo
   ``en_espera`` tiene su pendiente;
3. ``cubre`` solo nombra huecos que el validador de fichas produce sobre la
   ficha (lo revisa A9: un ``cubre`` que no aparece BLOQUEA con
   ``REQUIRES_DECISION`` en un pedido nuevo);
5. ningún campo lleva texto libre: claves cerradas y patrones del esquema
   ``alcance_v1.schema.json``.

El estado de la entrega (``entrega.estado``) se guarda pero no se usa como
puerta: la puerta de estado del paso 1 queda para después del puente a Saly.
Funciones puras de los bytes fijados; no lee exámenes ni Supabase.
"""
from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path

FILE = "alcance.json"
SCHEMA_VERSION = "SBX_FICHA_ALCANCE_V1"
IMITATES = "cambios_y_pendientes.json (PROGRAMMING_ANALYSIS_LF v0.7), saneado"
SCHEMA_PATH = Path(__file__).resolve().with_name("alcance_v1.schema.json")
REPORT = "SBX_FICHA_ALCANCE_REPORT_V1"
BLOCK = "SBX_ALCANCE_INVALIDO"
CLASSIFICATION = "FICHA_ALCANCE_INCOHERENTE"

GROUPS = ("cambia", "sigue_igual", "sin_comprobar", "por_retirar", "en_espera")
# Only cambia is built. por_retirar is a DELETE the rest of the route (plan,
# exam, worker) cannot carry yet: it never becomes a requirement and it
# pauses a new request (REQUIRES_DECISION) until the route supports it.
OBLIGATION_GROUPS = ("cambia",)
ESTADOS = ("FICHA_LISTA", "CON_VACIOS", "LISTA_PARA_PRUEBAS", "CON_PREGUNTAS",
           "CON_CORRECCIONES", "FALTA_REVISION", "ENTRADA_INVALIDA")
REVISION = ("APROBADA", "CON_OBSERVACIONES", "NO_HECHA")
DEFINE = ("DUENO", "PRODUCTO", "PROCESOS", "DATOS", "SEGURIDAD", "UI", "ANALISTA",
          "QUIEN_PROGRAMA")
DIMENSIONES = ("ALCANCE", "REGLAS", "RECORRIDO", "VISUAL", "ACCESIBILIDAD", "DATOS",
               "SEGURIDAD", "SERVICIOS", "RAPIDEZ_Y_FALLAS", "PUESTA_EN_MARCHA")
RESPUESTAS = ("DEFINIDA", "FALTA", "NO_APLICA")
MODOS = {"COMPLETA": "CREATE", "DIFERENCIA": "MODIFY"}

REGLA = re.compile(r"SBX-[A-Z0-9]+(-[A-Z0-9]+)+\Z")
PENDIENTE = re.compile(r"(SBX-[A-Z0-9]+(-[A-Z0-9]+)+|DEVUELTA:SBX-[A-Z0-9-]+|MODULO_SIN_FICHA)\Z")
CUBRE = re.compile(r"FICHA_INCOMPLETA:SBX-[A-Z0-9-]+(:.+)?\Z")
CAMPO = re.compile(r"[a-z_]+\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
DATE = re.compile(r"20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])\Z")

TOP = {"schema_version", "imitates", "fixture_id", "entrega", "grupos", "fuera",
       "pendientes", "dimensiones", "puentes", "preguntas_abiertas"}
ROW_KEYS = {
    "cambia": {"regla", "modo", "comprobada", "campos"},
    "sigue_igual": {"regla", "falta"},
    "sin_comprobar": {"regla"},
    "por_retirar": {"regla"},
    "en_espera": {"regla", "por"},
}


class AlcanceInvalido(ValueError):
    def __init__(self, motive: str):
        self.motive = motive
        super().__init__(BLOCK + ":" + motive)


def _fail(motive: str):
    raise AlcanceInvalido(motive)


def _keys(obj, keys: set, where: str) -> None:
    if not isinstance(obj, dict) or set(obj) != keys:
        _fail("forma:" + where)


def _match(pattern: re.Pattern, value, where: str) -> None:
    if not isinstance(value, str) or not pattern.match(value):
        _fail("patron:" + where)


def _int(value, where: str) -> None:
    if type(value) is not int or value < 0:
        _fail("forma:" + where)


def shape(doc) -> None:
    """Rule 5: closed keys and the schema's patterns and enums (the same
    constraints as ``alcance_v1.schema.json``, without a jsonschema runtime)."""
    _keys(doc, TOP, "raiz")
    if doc["schema_version"] != SCHEMA_VERSION:
        _fail("forma:schema_version")
    if doc["imitates"] != IMITATES:
        _fail("forma:imitates")
    _match(REGLA, doc["fixture_id"], "fixture_id")
    entrega = doc["entrega"]
    _keys(entrega, {"estado", "huella_sha256", "leido_en", "revision_independiente"}, "entrega")
    if entrega["estado"] not in ESTADOS:
        _fail("forma:entrega.estado")
    _match(SHA, entrega["huella_sha256"], "entrega.huella_sha256")
    _match(DATE, entrega["leido_en"], "entrega.leido_en")
    if entrega["revision_independiente"] not in REVISION:
        _fail("forma:entrega.revision_independiente")
    grupos = doc["grupos"]
    _keys(grupos, set(GROUPS), "grupos")
    for group in GROUPS:
        rows = grupos[group]
        if not isinstance(rows, list):
            _fail("forma:grupos." + group)
        for i, row in enumerate(rows):
            where = f"grupos.{group}.{i}"
            _keys(row, ROW_KEYS[group], where)
            _match(REGLA, row["regla"], where + ".regla")
            if group == "cambia":
                if row["modo"] not in MODOS:
                    _fail("forma:" + where + ".modo")
                if type(row["comprobada"]) is not bool:
                    _fail("forma:" + where + ".comprobada")
                if not isinstance(row["campos"], list):
                    _fail("forma:" + where + ".campos")
                for campo in row["campos"]:
                    _match(CAMPO, campo, where + ".campos")
            elif group == "sigue_igual":
                if row["falta"] not in (None, "PONER_EN_USO"):
                    _fail("forma:" + where + ".falta")
            elif group == "en_espera":
                if not isinstance(row["por"], list) or not row["por"]:
                    _fail("forma:" + where + ".por")
                for code in row["por"]:
                    _match(PENDIENTE, code, where + ".por")
    if not isinstance(doc["fuera"], list):
        _fail("forma:fuera")
    for i, code in enumerate(doc["fuera"]):
        _match(REGLA, code, f"fuera.{i}")
    if not isinstance(doc["pendientes"], list):
        _fail("forma:pendientes")
    for i, row in enumerate(doc["pendientes"]):
        where = f"pendientes.{i}"
        _keys(row, {"codigo", "define", "frena", "cubre"}, where)
        _match(PENDIENTE, row["codigo"], where + ".codigo")
        if row["define"] not in DEFINE:
            _fail("forma:" + where + ".define")
        for key, pattern in (("frena", REGLA), ("cubre", CUBRE)):
            if not isinstance(row[key], list):
                _fail("forma:" + where + "." + key)
            for code in row[key]:
                _match(pattern, code, where + "." + key)
    if not isinstance(doc["dimensiones"], list):
        _fail("forma:dimensiones")
    for i, row in enumerate(doc["dimensiones"]):
        where = f"dimensiones.{i}"
        _keys(row, {"codigo", "respuesta", "pendientes"}, where)
        if row["codigo"] not in DIMENSIONES:
            _fail("forma:" + where + ".codigo")
        if row["respuesta"] not in RESPUESTAS:
            _fail("forma:" + where + ".respuesta")
        if not isinstance(row["pendientes"], list):
            _fail("forma:" + where + ".pendientes")
        for code in row["pendientes"]:
            _match(PENDIENTE, code, where + ".pendientes")
    _int(doc["puentes"], "puentes")
    _int(doc["preguntas_abiertas"], "preguntas_abiertas")


def _codes(rows) -> list:
    return [r.get("code") for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def check(doc: dict, data: dict, fixture_id: str) -> dict:
    """Shape + rules 1 and 2 against the pinned readback; returns the report
    the stages use. Raises ``AlcanceInvalido``."""
    shape(doc)
    if doc["fixture_id"] != fixture_id:
        _fail("fixture_id")
    linked = _codes((data.get("direct_rules.json") or {}).get("linked_rules"))
    known = set(linked) | set(_codes((data.get("effective_rules.json") or {}).get("rules")))
    place: dict[str, str] = {}
    for group in GROUPS:
        for row in doc["grupos"][group]:
            if row["regla"] in place:
                _fail("regla_repetida:" + row["regla"])
            place[row["regla"]] = group
    for code in doc["fuera"]:
        if code in place:
            _fail("regla_repetida:" + code)
        place[code] = "fuera"
    for code in sorted(place):
        if code not in known:
            _fail("regla_inexistente:" + code)
    for code in linked:
        if code not in place:
            _fail("regla_sin_grupo:" + str(code))
    pendientes = {}
    for row in doc["pendientes"]:
        if row["codigo"] in pendientes:
            _fail("pendiente_repetido:" + row["codigo"])
        pendientes[row["codigo"]] = row
    for row in doc["pendientes"]:
        for code in row["frena"]:
            if code not in place:
                _fail("frena_regla_inexistente:" + code)
    for row in doc["grupos"]["en_espera"]:
        for code in row["por"]:
            if code not in pendientes:
                _fail("por_sin_pendiente:" + code)
    for row in doc["dimensiones"]:
        for code in row["pendientes"]:
            if code not in pendientes:
                _fail("dimension_sin_pendiente:" + code)
    frena = sorted({c for row in doc["pendientes"] for c in row["frena"]})
    obligations = []
    for group in OBLIGATION_GROUPS:
        for row in doc["grupos"][group]:
            if row["regla"] in frena:
                continue
            action = MODOS[row["modo"]] if group == "cambia" else "DELETE"
            obligations.append({"rule_code": row["regla"], "change_action": action,
                                "group": group,
                                **({"modo": row["modo"], "comprobada": row["comprobada"],
                                    "campos": list(row["campos"])} if group == "cambia" else {})})
    if not obligations:
        _fail("sin_obligaciones")
    deletions = [{"rule_code": row["regla"], "change_action": "DELETE", "group": "por_retirar",
                  "route_support": "SIN_SOPORTE"}
                 for row in doc["grupos"]["por_retirar"]]
    out_of_scope = {code: ("FRENA" if code in frena and group in OBLIGATION_GROUPS else group.upper())
                    for code, group in place.items()
                    if group not in OBLIGATION_GROUPS or code in frena}
    stops = []
    for row in doc["grupos"]["en_espera"]:
        stops.append({"rule_code": row["regla"], "group": "en_espera", "por": list(row["por"])})
    for code in frena:
        por = sorted(r["codigo"] for r in doc["pendientes"] if code in r["frena"])
        if place[code] != "en_espera":
            stops.append({"rule_code": code, "group": place[code], "por": por})
        else:
            stop = next(s for s in stops if s["rule_code"] == code)
            stop["por"] = sorted(set(stop["por"]) | set(por))
    return {
        "schema_version": REPORT, "file": FILE, "fixture_id": fixture_id,
        "entrega": deepcopy(doc["entrega"]),
        "obligations": sorted(obligations, key=lambda r: r["rule_code"]),
        "deletions": sorted(deletions, key=lambda r: r["rule_code"]),
        "out_of_scope": dict(sorted(out_of_scope.items())),
        "context_rules": sorted(r["regla"] for r in doc["grupos"]["sigue_igual"]),
        "partial_stops": sorted(stops, key=lambda r: r["rule_code"]),
        "owner_decisions": [{"codigo": r["codigo"], "frena": list(r["frena"])}
                            for r in doc["pendientes"] if r["define"] == "DUENO"],
        "covers": {r["codigo"]: list(r["cubre"]) for r in doc["pendientes"] if r["cubre"]},
        "puentes": doc["puentes"], "preguntas_abiertas": doc["preguntas_abiertas"],
    }


# ------------------------------------------------------------------ stages

def filter_signals(signals: dict, report: dict | None) -> None:
    """Drop the request-derived source obligations of out-of-scope rules (in
    place), so A6 compares against the same set A3 approves."""
    if not report or not isinstance(signals, dict):
        return
    rows = signals.get("source_obligations")
    if isinstance(rows, list):
        signals["source_obligations"] = [
            o for o in rows
            if not (isinstance(o, dict) and o.get("source_requirement_id") in report["out_of_scope"])]


def apply_a3(a3: dict, report: dict | None) -> dict:
    """A3 takes currentness from the groups: out-of-scope candidates move to
    ``excluded_rule_items`` with ``ALCANCE_<GRUPO>``. Without a report, A3 is
    returned untouched."""
    if not report or a3.get("status") == "BLOCKED":
        return a3
    out = report["out_of_scope"]
    keep, moved = [], []
    for row in a3.get("policy_scope_clear_rule_candidates", []):
        if isinstance(row, dict) and row.get("rule_code") in out:
            moved.append({**deepcopy(row), "exclusion_reason": "ALCANCE_" + out[row["rule_code"]]})
        else:
            keep.append(row)
    a3["policy_scope_clear_rule_candidates"] = keep
    a3["excluded_rule_items"] = list(a3.get("excluded_rule_items", [])) + moved
    a3["alcance_ref"] = {"file": FILE, "huella_sha256": report["entrega"]["huella_sha256"],
                         "moved_out_of_scope": sorted(r["rule_code"] for r in moved)}
    return a3


def apply_a4(a4: dict, report: dict | None) -> dict:
    """A4 carries the per-rule action of the obligations it may build."""
    if not report or a4.get("status") == "BLOCKED":
        return a4
    a4["alcance_obligations"] = deepcopy(report["obligations"])
    a4["alcance_deletions_not_built"] = deepcopy(report["deletions"])
    return a4


def apply_a8(a8: dict, report: dict | None) -> dict:
    """Declared partial stops: only those rules, not the whole request."""
    if report:
        a8["alcance_partial_stops"] = deepcopy(report["partial_stops"])
    return a8


def split_gaps(rows: list[dict], report: dict | None) -> tuple[list[dict], list[dict]]:
    """(gaps left, gaps a ``cubre`` declares)."""
    if not report:
        return list(rows), []
    covered = {c for codes in report["covers"].values() for c in codes}
    return ([r for r in rows if r.get("code") not in covered],
            [r for r in rows if r.get("code") in covered])


def unknown_covers(rows: list[dict], report: dict | None) -> list[tuple[str, str]]:
    """Rule 3: (pendiente, hueco) pairs whose ``cubre`` the validator does not
    produce on the ficha."""
    if not report:
        return []
    produced = {r.get("code") for r in rows}
    return [(p, c) for p, codes in sorted(report["covers"].items()) for c in codes
            if c not in produced]


def decisions(report: dict | None, unknown: list[tuple[str, str]]) -> list[dict]:
    """BLOQUEA decisions (decisions_pending shape): rule-3 violations and each
    por_retirar rule, which the route cannot build as a DELETE yet."""
    if not report:
        return []
    screen = report["fixture_id"]
    out = []
    for row in report["deletions"]:
        rule = row["rule_code"]
        out.append({
            "code": f"REQUIRES_DECISION:{screen}:ALCANCE#por_retirar_sin_soporte/{rule}",
            "screen": screen, "owner_ref": rule, "owner_kind": "ALCANCE",
            "key": "por_retirar_sin_soporte", "value": rule,
            "origin": {"ficha_path": f"ficha:{FILE}/grupos/por_retirar/{rule}",
                       "source_refs": []},
            "question": (f"El alcance pide retirar `{rule}`, pero la ruta todavía no sabe "
                         "construir un retiro. ¿Se deja fuera de este pedido o se espera?"),
            "options": [], "classification": CLASSIFICATION,
        })
    for pendiente, gap in unknown:
        item = re.sub(r"[^A-Za-z0-9_.-]+", "_", gap)[:120]
        out.append({
            "code": f"REQUIRES_DECISION:{screen}:ALCANCE#cubre_inexistente/{item}",
            "screen": screen, "owner_ref": pendiente, "owner_kind": "ALCANCE",
            "key": "cubre_inexistente", "value": gap,
            "origin": {"ficha_path": f"ficha:{FILE}/pendientes/{pendiente}/cubre",
                       "source_refs": []},
            "question": (f"El pendiente `{pendiente}` declara el hueco `{gap}`, que el validador "
                         "de fichas no produce sobre esta ficha. ¿Qué hueco quería declarar?"),
            "options": [], "classification": CLASSIFICATION,
        })
    return sorted(out, key=lambda d: d["code"])


def undefined_gaps(rows: list[dict], report: dict | None) -> list[dict]:
    """Owner decision 28/12/2026: a gap the validator finds and no ``cubre``
    declares is SIN_DEFINIR by default, not a reason to send the ficha back
    to the analyst. Only AVISA gaps: a BLOQUEA gap still stops a new request
    (owner decision 13/12/2026)."""
    left, _ = split_gaps(rows, report)
    return [r for r in left if r.get("severity") == "AVISA"]


def package_section(report: dict, declared: list[dict], unknown: list[tuple[str, str]],
                    undefined: list[dict] | None = None) -> dict:
    """The package's ``alcance`` (only when the ficha has ``alcance.json``)."""
    owner = {}
    for pendiente, codes in report["covers"].items():
        for code in codes:
            owner.setdefault(code, []).append(pendiente)
    return {
        "schema_version": REPORT, "file": FILE,
        "entrega": deepcopy(report["entrega"]),
        "obligations": deepcopy(report["obligations"]),
        "deletions": deepcopy(report["deletions"]),
        "out_of_scope": deepcopy(report["out_of_scope"]),
        "context_rules": list(report["context_rules"]),
        "partial_stops": deepcopy(report["partial_stops"]),
        "owner_decisions": deepcopy(report["owner_decisions"]),
        "huecos_declarados": [{"code": r["code"], "severity": r.get("severity"),
                               "still_blocks": (r.get("severity") == "BLOQUEA"
                                                or r.get("missing") == "valor_pendiente"),
                               "declared_by": sorted(owner.get(r["code"], []))}
                              for r in sorted(declared, key=lambda r: r["code"])],
        "huecos_sin_definir": [{"code": r["code"], "severity": r.get("severity"),
                                "state": "SIN_DEFINIR"}
                               for r in sorted(undefined or [], key=lambda r: r["code"])],
        "cubre_inexistente": [{"pendiente": p, "code": c} for p, c in unknown],
        "puentes": report["puentes"], "preguntas_abiertas": report["preguntas_abiertas"],
    }
