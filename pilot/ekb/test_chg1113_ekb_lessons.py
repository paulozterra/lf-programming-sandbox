"""CHG-1113: seven lesson codes added to the route error catalogue.

The 48 codes that were on main stay byte for byte (main pinned to a commit,
CHG-0972); the new ones are route or examiner codes, so the codes a lot's
ekb.md selects do not change; each one is what the governed writer accepts,
with a reference-only evidence ready for route-ekb-register.yml. Offline: no
EKB, no network.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
import route_ekb as r  # noqa: E402
from pilot import pinned_repo  # noqa: E402

MAIN_6044117 = "6044117f844f71a139c2c6573f69e648cc052171"
CATALOG = "pilot/ekb/route_error_catalog.json"
NEW = {
    "LOTE_CONTEXTO_EXCEDE": "PR #1545; PR #1559; PR #1562; PR #1563; CHG-1046; CHG-1049",
    "REUSO_REESCRITO_SIN_REEXAMEN": "PR #1564; CHG-1112; lote req-1520",
    "SERVICIO_DUPLICADO_OTRA_PANTALLA": "PR #1560; CHG-1111",
    "CRITERIO_VISUAL_SOLO_REVIEW": "PR #1566; CHG-1077; PR #1555",
    "RECLAMO_EXAMINADOR_HUERFANO": "PR #1543; CHG-1045",
    "CIERRE_PEDIDO_ETIQUETA_MANUAL": "PR #1558; CHG-1110",
    "CHECKS_SOLO_PRIMERA_PAGINA": "PR #1558",
}
LOTS = (("BACKEND", ["SPRINGBOOT_EXP", "KAFKA_EXP"]), ("BACKEND", ["SPRINGBOOT_EXP"]),
        ("FRONTEND", ["NEXTJS"]), ("DATA", ["FLYWAY_EXP"]), ("CONTRATO", ["SPRINGBOOT_EXP"]),
        ("INFRA", []))


def _before() -> dict:
    return pinned_repo.read_json(CATALOG, MAIN_6044117)["entries"]


def test_the_48_codes_of_main_stay_byte_for_byte_and_in_order():
    before, now = _before(), r.load_catalog()
    assert len(before) == 48
    assert list(now)[:48] == list(before)
    for code, entry in before.items():
        assert json.dumps(now[code], ensure_ascii=False, indent=2) == json.dumps(
            entry, ensure_ascii=False, indent=2), code
    # CHG-1079 adds its own lesson after these seven (test_chg1079_session_gate).
    assert list(now)[48:48 + len(NEW)] == list(NEW)


def test_every_new_code_is_what_the_governed_writer_accepts():
    catalog, cfg = r.load_catalog(), r.load_config()
    for code, reference in NEW.items():
        entry = catalog[code]
        assert set(entry) == set(catalog["REGRESION_CAPACIDAD_EN_USO"]), code
        assert r._valid_tags(entry["aplicabilidad"]), code
        writable = {**r._writable(entry), "codigo": r.route_code(code), "evidencia": reference}
        assert r.validate_entry(writable, cfg)["codigo"] == "LF-ROUTE-" + code.replace("_", "-")
        assert r.EVIDENCE_REF.fullmatch(reference) and r.ROUTE_CODE.fullmatch(code)
        assert all(r.is_clean(entry[f]) for f in r.WRITE_TEXT), code


def test_the_lot_lookup_selects_the_same_codes_as_before():
    before, now = _before(), r.load_catalog()
    for area, skills in LOTS:
        profile = r.lot_profile(area, skills)
        assert r.select_codes(now, profile) == r.select_codes(before, profile), area
    for code in NEW:
        assert "Builder" not in now[code]["aplicabilidad"]["role"], code


def test_the_examples_of_the_request_are_not_duplicated():
    catalog = r.load_catalog()
    for kept in ("GH_CHECK_STUCK_INPROGRESS_SUCCESS", "BRANCH_CONFLICT",
                 "MODIFY_RETAINED_BEHAVIOR_UNPROTECTED", "WATCHDOG_DROPS_REQUEST_FAILURE"):
        assert kept in catalog and kept not in NEW
    titles = [catalog[c]["titulo"] for c in catalog]
    assert len(titles) == len(set(titles))
