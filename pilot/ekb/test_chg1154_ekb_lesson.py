"""CHG-1154: the lesson AVISO_ATADO_A_MINUTOS_DESDE_EL_COMMIT in the route error catalogue.

The programmer wake step relabelled a ready lot only within 30 minutes of its
registration commit, so every lot but a request's first was left to the
hourly run (req1571frontend4, 22/12/2026). The lesson is catalogued here; the
coordinator registers it in the EKB (never this test). Reads only this
checkout and main pinned before the change.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pilot import pinned_repo

ROOT = Path(__file__).resolve().parents[2]
CATALOG = "pilot/ekb/route_error_catalog.json"
CODE = "AVISO_ATADO_A_MINUTOS_DESDE_EL_COMMIT"
PRE = "35a37cd0734ecf9eb1a08141e8180d0741da523b"   # main before CHG-1154


def _route_ekb():
    sys.path.insert(0, str(ROOT / "pilot/ekb"))
    import route_ekb as r
    return r


def test_the_lesson_is_appended_and_every_code_before_it_stays_byte_for_byte():
    r = _route_ekb()
    before = pinned_repo.read_json(CATALOG, PRE)["entries"]
    catalog = r.load_catalog()
    # later lessons (CHG-1080 on) come after this one (their own tests)
    assert list(catalog)[:len(before) + 1] == list(before) + [CODE]
    for code, entry in before.items():
        assert json.dumps(catalog[code], ensure_ascii=False) == json.dumps(entry, ensure_ascii=False), code


def test_the_lesson_is_what_the_governed_writer_accepts_and_reaches_no_builder_lot():
    r = _route_ekb()
    before = pinned_repo.read_json(CATALOG, PRE)["entries"]
    catalog, cfg = r.load_catalog(), r.load_config()
    entry = catalog[CODE]
    assert set(entry) == set(catalog["REGRESION_CAPACIDAD_EN_USO"])
    assert entry["root_cause_family"] == "R2_NO_VE" and entry["aplicabilidad"]["role"] == ["Route"]
    assert r._valid_tags(entry["aplicabilidad"])
    writable = {**r._writable(entry), "codigo": r.route_code(CODE), "evidencia": "run 51241401100; CHG-1154"}
    assert r.validate_entry(writable, cfg)["codigo"] == "LF-ROUTE-AVISO-ATADO-A-MINUTOS-DESDE-EL-COMMIT"
    assert all(r.is_clean(entry[f]) for f in r.WRITE_TEXT)
    for area, skills in (("FRONTEND", ["NEXTJS"]), ("BACKEND", ["SPRINGBOOT_EXP"]), ("DATA", ["FLYWAY_EXP"]),
                         ("CONTRATO", ["SPRINGBOOT_EXP"]), ("INFRA", [])):
        profile = r.lot_profile(area, skills)
        assert r.select_codes(catalog, profile) == r.select_codes(before, profile), area
    titles = [catalog[c]["titulo"] for c in catalog]
    assert len(titles) == len(set(titles))
