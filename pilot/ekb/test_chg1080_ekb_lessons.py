"""CHG-1080: two lessons in the route error catalogue, catalogued only.

MEDIDA_DE_TIEMPO_SOBRE_PAGINA_SIMPLE: the visual gate's time was measured on
simple pages and the Home's real suite did not fit in its cap in the
examiner's session (#1599). COMPUERTA_RED_FUERA_DE_LA_APP_INCOMPLETA: the
gate's network block let redirects out and hung on a WebSocket from outside.
The coordinator registers them in the EKB with the owner's yes (never this
test). Reads only this checkout and main pinned before the change.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pilot import pinned_repo

ROOT = Path(__file__).resolve().parents[2]
CATALOG = "pilot/ekb/route_error_catalog.json"
CODES = ["MEDIDA_DE_TIEMPO_SOBRE_PAGINA_SIMPLE", "COMPUERTA_RED_FUERA_DE_LA_APP_INCOMPLETA"]
PRE = "62557bf324901661a611115cd7ce12737c2b9e1e"   # main before CHG-1080


def _route_ekb():
    sys.path.insert(0, str(ROOT / "pilot/ekb"))
    import route_ekb as r
    return r


def test_the_lessons_are_appended_and_every_code_before_them_stays_byte_for_byte():
    r = _route_ekb()
    before = pinned_repo.read_json(CATALOG, PRE)["entries"]
    catalog = r.load_catalog()
    assert list(catalog)[:len(before) + len(CODES)] == list(before) + CODES
    for code, entry in before.items():
        assert json.dumps(catalog[code], ensure_ascii=False) == json.dumps(entry, ensure_ascii=False), code


def test_the_lessons_are_what_the_governed_writer_accepts_and_reach_no_builder_lot():
    r = _route_ekb()
    before = pinned_repo.read_json(CATALOG, PRE)["entries"]
    catalog, cfg = r.load_catalog(), r.load_config()
    for code in CODES:
        entry = catalog[code]
        assert set(entry) == set(catalog["REGRESION_CAPACIDAD_EN_USO"])
        assert r._valid_tags(entry["aplicabilidad"])
        writable = {**r._writable(entry), "codigo": r.route_code(code), "evidencia": "PR #1599; CHG-1080"}
        assert r.validate_entry(writable, cfg)["codigo"] == "LF-ROUTE-" + code.replace("_", "-")
        assert all(r.is_clean(entry[f]) for f in r.WRITE_TEXT)
    for area, skills in (("FRONTEND", ["NEXTJS"]), ("BACKEND", ["SPRINGBOOT_EXP"]), ("DATA", ["FLYWAY_EXP"]),
                         ("CONTRATO", ["SPRINGBOOT_EXP"]), ("INFRA", [])):
        profile = r.lot_profile(area, skills)
        assert r.select_codes(catalog, profile) == r.select_codes(before, profile), area
    titles = [catalog[c]["titulo"] for c in catalog]
    assert len(titles) == len(set(titles))
