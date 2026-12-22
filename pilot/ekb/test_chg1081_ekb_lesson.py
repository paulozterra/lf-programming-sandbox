"""CHG-1081: the lesson EXAMEN_SIN_SERVICIO_DE_OTRA_PANTALLA in the route error
catalogue, catalogued only.

The Home's exam (#1599) could not simulate the session, a service of the
login's contract, so only 3 of the lot's 16 rules could be examined. The
coordinator registers it in the EKB with the owner's yes (never this test).
Reads only this checkout and main pinned before the change.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pilot import pinned_repo

ROOT = Path(__file__).resolve().parents[2]
CATALOG = "pilot/ekb/route_error_catalog.json"
CODE = "EXAMEN_SIN_SERVICIO_DE_OTRA_PANTALLA"
PRE = "62557bf324901661a611115cd7ce12737c2b9e1e"   # main before CHG-1081


def _route_ekb():
    sys.path.insert(0, str(ROOT / "pilot/ekb"))
    import route_ekb as r
    return r


def test_the_lesson_is_added_and_every_code_before_it_stays_byte_for_byte():
    r = _route_ekb()
    before = pinned_repo.read_json(CATALOG, PRE)["entries"]
    catalog = r.load_catalog()
    assert list(catalog)[:len(before)] == list(before) and CODE in list(catalog)[len(before):]
    for code, entry in before.items():
        assert json.dumps(catalog[code], ensure_ascii=False) == json.dumps(entry, ensure_ascii=False), code


def test_the_lesson_is_what_the_governed_writer_accepts_and_reaches_no_builder_lot():
    r = _route_ekb()
    before = pinned_repo.read_json(CATALOG, PRE)["entries"]
    catalog, cfg = r.load_catalog(), r.load_config()
    entry = catalog[CODE]
    assert set(entry) == set(catalog["REGRESION_CAPACIDAD_EN_USO"])
    assert r._valid_tags(entry["aplicabilidad"])
    writable = {**r._writable(entry), "codigo": r.route_code(CODE), "evidencia": "PR #1599; CHG-1081"}
    assert r.validate_entry(writable, cfg)["codigo"] == "LF-ROUTE-EXAMEN-SIN-SERVICIO-DE-OTRA-PANTALLA"
    assert all(r.is_clean(entry[f]) for f in r.WRITE_TEXT)
    for area, skills in (("FRONTEND", ["NEXTJS"]), ("BACKEND", ["SPRINGBOOT_EXP"]), ("DATA", ["FLYWAY_EXP"]),
                         ("CONTRATO", ["SPRINGBOOT_EXP"]), ("INFRA", [])):
        profile = r.lot_profile(area, skills)
        assert r.select_codes(catalog, profile) == r.select_codes(before, profile), area
    titles = [catalog[c]["titulo"] for c in catalog]
    assert len(titles) == len(set(titles))
