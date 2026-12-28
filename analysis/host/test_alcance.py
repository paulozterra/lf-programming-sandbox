"""alcance.json (SBX_FICHA_ALCANCE_V1): the analyst's scope over A3, A4, A5, A8, A9.

Fichas are copied to tmp_path; the alcance documents are built here with
invented SBX- codes of the copied ficha. Nothing real.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from copy import deepcopy
from pathlib import Path

import pytest

from analysis.a9.package import build
from analysis.host import alcance
from analysis.host import req1323_ficha
from analysis.host.fixture_readback_host import FixtureBlocked, FixtureHost
from analysis.host.run_a1_a8_fixture import run_f3
from analysis.host.run_a1_a9_fixture import make_rule_sources

ROOT = Path(__file__).resolve().parents[2]
COLAB = ROOT / "analysis/fixtures/sbx_colab_list"
COLAB_TEXT = "modifica SBX-COLAB-LIST"
SALY = req1323_ficha.fixtures() / "sbx_saly_login"
SALY_TEXT = "modifica SBX-SALY-LOGIN"
EXAMPLE = Path(__file__).with_name("alcance_v1_example.json")


def _doc(fixture_id: str) -> dict:
    return {
        "schema_version": alcance.SCHEMA_VERSION, "imitates": alcance.IMITATES,
        "fixture_id": fixture_id,
        "entrega": {"estado": "CON_VACIOS", "huella_sha256": "0" * 64,
                    "leido_en": "2026-12-28", "revision_independiente": "APROBADA"},
        "grupos": {g: [] for g in alcance.GROUPS},
        "fuera": [], "pendientes": [],
        "dimensiones": [{"codigo": "ALCANCE", "respuesta": "DEFINIDA", "pendientes": []}],
        "puentes": 0, "preguntas_abiertas": 0,
    }


def colab_doc() -> dict:
    doc = _doc("SBX-COLAB-LIST")
    doc["grupos"].update({
        "cambia": [{"regla": "SBX-COLAB-R-DATA-COLLABORATORS", "modo": "DIFERENCIA",
                    "comprobada": True, "campos": ["valor_config"]},
                   {"regla": "SBX-COLAB-R-UI-BULK-BUTTON", "modo": "COMPLETA",
                    "comprobada": True, "campos": []}],
        "sigue_igual": [{"regla": "SBX-COLAB-R-DATA-COMPANIES", "falta": None},
                        {"regla": "SBX-COLAB-R-SESSION-REQUIRED", "falta": "PONER_EN_USO"}],
        "sin_comprobar": [{"regla": "SBX-COLAB-R-ISOLATION"}],
        "por_retirar": [{"regla": "SBX-COLAB-R-UI-TABLE"}],
        "en_espera": [{"regla": "SBX-COLAB-R-UI-ROUTE", "por": ["SBX-COLAB-P-RUTA"]}],
    })
    doc["fuera"] = ["SBX-COLAB-R-LIST-OWN-COMPANY"]
    doc["pendientes"] = [
        {"codigo": "SBX-COLAB-P-RUTA", "define": "DUENO", "frena": ["SBX-COLAB-R-UI-ROUTE"],
         "cubre": []},
        {"codigo": "SBX-COLAB-P-ESTADOS", "define": "UI", "frena": [],
         "cubre": ["FICHA_INCOMPLETA:SBX-COLAB-LIST:estados_visibles:EMPTY"]},
    ]
    return doc


def scoped(tmp_path: Path, source: Path, doc: dict | None, raw: bytes | None = None) -> Path:
    """A copy of ``source`` with ``doc`` pinned as its alcance.json."""
    dest = tmp_path / source.name
    shutil.copytree(source, dest)
    if doc is None and raw is None:
        return dest
    raw = raw if raw is not None else (json.dumps(doc, ensure_ascii=False, sort_keys=True,
                                                  indent=2) + "\n").encode("utf-8")
    (dest / alcance.FILE).write_bytes(raw)
    pin = json.loads((dest / "SOURCE_PIN.json").read_text("utf-8"))
    pin["files"].append({"file": alcance.FILE, "imitates": alcance.IMITATES,
                         "sha256": hashlib.sha256(raw).hexdigest()})
    (dest / "SOURCE_PIN.json").write_text(json.dumps(pin, sort_keys=True, indent=2) + "\n")
    return dest


def package(fixture: Path, text: str, gate: bool = False):
    source = run_f3(fixtures=fixture, request=text, decision_gate=gate)
    source["rule_sources"] = make_rule_sources(fixture, request=text)
    return source, build(source, (text + "\n").encode("utf-8"))


# ------------------------------------------------------------------ format

def test_shape_agrees_with_the_json_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(alcance.SCHEMA_PATH.read_text("utf-8"))
    example = json.loads(EXAMPLE.read_text("utf-8"))
    jsonschema.validate(example, schema)
    alcance.shape(example)
    bad = []
    for mutate in (
        lambda d: d.update(extra=1),
        lambda d: d["grupos"]["cambia"][0].update(motivo="texto libre"),
        lambda d: d["grupos"]["cambia"][0].update(regla="regla real 12"),
        lambda d: d["grupos"]["cambia"][0].update(modo="PARCIAL"),
        lambda d: d["grupos"]["en_espera"][0].update(por=[]),
        lambda d: d["pendientes"][0].update(define="Producto"),
        lambda d: d["pendientes"][1].update(cubre=["HUECO:SBX-DEMO"]),
        lambda d: d["entrega"].update(huella_sha256="xyz"),
        lambda d: d.update(puentes=-1),
    ):
        doc = deepcopy(example)
        mutate(doc)
        assert not jsonschema.Draft202012Validator(schema).is_valid(doc)
        with pytest.raises(alcance.AlcanceInvalido):
            alcance.shape(doc)
        bad.append(doc)
    assert len(bad) == 9


def test_without_alcance_nothing_changes():
    source, built = package(COLAB, COLAB_TEXT)
    assert "alcance" not in built and "alcance" not in source
    assert "alcance_ref" not in source["stages"]["A3"]
    assert "alcance_obligations" not in source["stages"]["A4"]
    assert "alcance_partial_stops" not in source["a8"]
    assert FixtureHost(COLAB).alcance is None


# ------------------------------------------------------------------ stages

def test_only_cambia_is_built(tmp_path):
    fixture = scoped(tmp_path, COLAB, colab_doc())
    source, built = package(fixture, COLAB_TEXT)
    a3 = source["stages"]["A3"]
    assert sorted(r["rule_code"] for r in a3["policy_scope_clear_rule_candidates"]) == [
        "SBX-COLAB-R-DATA-COLLABORATORS", "SBX-COLAB-R-UI-BULK-BUTTON"]
    reasons = {r["rule_code"]: r["exclusion_reason"] for r in a3["excluded_rule_items"]}
    assert reasons == {
        "SBX-COLAB-R-DATA-COMPANIES": "ALCANCE_SIGUE_IGUAL",
        "SBX-COLAB-R-SESSION-REQUIRED": "ALCANCE_SIGUE_IGUAL",
        "SBX-COLAB-R-ISOLATION": "ALCANCE_SIN_COMPROBAR",
        "SBX-COLAB-R-UI-ROUTE": "ALCANCE_EN_ESPERA",
        "SBX-COLAB-R-LIST-OWN-COMPANY": "ALCANCE_FUERA",
        "SBX-COLAB-R-UI-TABLE": "ALCANCE_POR_RETIRAR",
    }
    actions = {r["rule_code"]: r["change_action"] for r in source["stages"]["A4"]["alcance_obligations"]}
    assert actions == {"SBX-COLAB-R-DATA-COLLABORATORS": "MODIFY",
                       "SBX-COLAB-R-UI-BULK-BUTTON": "CREATE"}
    # por_retirar is a DELETE the route cannot build: never a requirement.
    assert source["stages"]["A4"]["alcance_deletions_not_built"] == [
        {"rule_code": "SBX-COLAB-R-UI-TABLE", "change_action": "DELETE", "group": "por_retirar",
         "route_support": "SIN_SOPORTE"}]
    assert {r["source_requirement_id"] for r in built["requirements"]} == set(actions)
    profiles = {p["rule_code"]: p["implementation_scope"]
                for p in source["stages"]["A5"]["rule_profiles"]["rules"]}
    assert {c for c, s in profiles.items() if s == "APPROVED_SCOPE"} == set(actions)
    # A8: the stop is partial and declared; the request still stops on its evidence.
    assert source["a8"]["alcance_partial_stops"] == [
        {"rule_code": "SBX-COLAB-R-UI-ROUTE", "group": "en_espera", "por": ["SBX-COLAB-P-RUTA"]}]
    assert source["a8"]["decision"] == "STOP"
    section = built["alcance"]
    assert section["owner_decisions"] == [{"codigo": "SBX-COLAB-P-RUTA",
                                           "frena": ["SBX-COLAB-R-UI-ROUTE"]}]
    assert section["context_rules"] == ["SBX-COLAB-R-DATA-COMPANIES", "SBX-COLAB-R-SESSION-REQUIRED"]
    assert section["huecos_declarados"] == [{
        "code": "FICHA_INCOMPLETA:SBX-COLAB-LIST:estados_visibles:EMPTY",
        "severity": "AVISA", "still_blocks": False, "declared_by": ["SBX-COLAB-P-ESTADOS"]}]
    assert section["cubre_inexistente"] == []
    # An AVISA gap nobody declared is SIN_DEFINIR by default; no decision.
    undefined = {r["code"]: r for r in section["huecos_sin_definir"]}
    assert "FICHA_INCOMPLETA:SBX-COLAB-LIST:estados_visibles:EMPTY" not in undefined
    assert "FICHA_INCOMPLETA:SBX-COLAB-LIST:estados_visibles:LOCKED" in undefined
    assert all(r["state"] == "SIN_DEFINIR" and r["severity"] == "AVISA" for r in undefined.values())
    assert built["package_readiness_candidate"] == "READY_CANDIDATE"


def test_frena_takes_a_cambia_rule_out_too(tmp_path):
    doc = colab_doc()
    doc["pendientes"][0]["frena"].append("SBX-COLAB-R-UI-BULK-BUTTON")
    source, built = package(scoped(tmp_path, COLAB, doc), COLAB_TEXT)
    assert {r["source_requirement_id"] for r in built["requirements"]} == {
        "SBX-COLAB-R-DATA-COLLABORATORS"}
    stops = {r["rule_code"]: r for r in source["a8"]["alcance_partial_stops"]}
    assert stops["SBX-COLAB-R-UI-BULK-BUTTON"] == {
        "rule_code": "SBX-COLAB-R-UI-BULK-BUTTON", "group": "cambia", "por": ["SBX-COLAB-P-RUTA"]}


def test_por_retirar_pauses_a_new_request(tmp_path):
    source, built = package(scoped(tmp_path, COLAB, colab_doc()), COLAB_TEXT, gate=True)
    assert [d["code"] for d in source["ficha_decisions_pending"]] == [
        "REQUIRES_DECISION:SBX-COLAB-LIST:ALCANCE#por_retirar_sin_soporte/SBX-COLAB-R-UI-TABLE"]
    assert source["a8"]["decision"] == "REQUIRES_DECISION"
    assert built["package_readiness_candidate"] == "REQUIRES_DECISION"
    assert "SBX-COLAB-R-UI-TABLE" not in {r["source_requirement_id"] for r in built["requirements"]}


def without_deletions() -> dict:
    doc = colab_doc()
    doc["fuera"] += [r["regla"] for r in doc["grupos"]["por_retirar"]]
    doc["grupos"]["por_retirar"] = []
    return doc


def test_gated_and_gate_less_packages_are_the_same(tmp_path):
    fixture = scoped(tmp_path, COLAB, without_deletions())
    _, plain = package(fixture, COLAB_TEXT)
    gated_source, gated = package(fixture, COLAB_TEXT, gate=True)
    assert gated_source["ficha_decisions_pending"] == []
    assert gated == plain


def test_a_cubre_never_lifts_a_bloquea_gap_or_a_pending_value(tmp_path):
    """Saly login (req-1323 pin): a BLOQUEA gap and a pending value declared in
    cubre still pause the request (Paulo 28/12/2026); a DUENO pendiente
    takes its rule out, and with it that rule's pending value."""
    host = FixtureHost(SALY)
    data = host.read_all(SALY_TEXT)
    doc = _doc("SBX-SALY-LOGIN")
    held = "SBX-SALY-LOGIN-R-AUTH-MFA-BEFORE-SESSION"
    for row in data["direct_rules.json"]["linked_rules"]:
        if row["code"] == held:
            doc["grupos"]["en_espera"].append({"regla": held, "por": ["SBX-SALY-LOGIN-P-MFA"]})
        else:
            doc["grupos"]["cambia"].append({"regla": row["code"], "modo": "DIFERENCIA",
                                            "comprobada": True, "campos": []})
    gap = "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-R-DATA-ACCOUNTS#seed.3:cuenta_sin_contrasena"
    pending = "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#lock_seconds:valor_pendiente"
    doc["pendientes"] = [
        {"codigo": "SBX-SALY-LOGIN-P-MFA", "define": "DUENO", "frena": [held], "cubre": []},
        {"codigo": "SBX-SALY-LOGIN-P-SEED", "define": "DATOS", "frena": [], "cubre": [gap, pending]},
    ]
    before, _ = package(SALY, SALY_TEXT, gate=True)
    source, built = package(scoped(tmp_path, SALY, doc), SALY_TEXT, gate=True)
    codes_before = {d["code"] for d in before["ficha_decisions_pending"]}
    codes = {d["code"] for d in source["ficha_decisions_pending"]}
    assert "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-R-DATA-ACCOUNTS#seed.3/cuenta_sin_contrasena" in codes_before
    mfa = "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-R-AUTH-MFA-BEFORE-SESSION#sandbox_policy"
    assert mfa in codes_before
    assert codes == codes_before - {mfa}
    assert source["a8"]["decision"] == "REQUIRES_DECISION"
    declared = {r["code"]: r for r in built["alcance"]["huecos_declarados"]}
    assert set(declared) == {gap, pending}
    assert all(r["still_blocks"] for r in declared.values())
    # BLOQUEA gaps are never SIN_DEFINIR by default (owner decision 13/12/2026).
    assert all(r["severity"] == "AVISA" for r in built["alcance"]["huecos_sin_definir"])
    assert held not in {r["source_requirement_id"] for r in built["requirements"]}


def test_a_cubre_the_validator_does_not_produce_blocks_a_new_request(tmp_path):
    doc = colab_doc()
    doc["pendientes"][1]["cubre"].append("FICHA_INCOMPLETA:SBX-COLAB-LIST:no_existe:nada")
    fixture = scoped(tmp_path, COLAB, doc)
    source, built = package(fixture, COLAB_TEXT, gate=True)
    assert [d["code"] for d in source["ficha_decisions_pending"]] == [
        "REQUIRES_DECISION:SBX-COLAB-LIST:ALCANCE#cubre_inexistente/"
        "FICHA_INCOMPLETA_SBX-COLAB-LIST_no_existe_nada",
        "REQUIRES_DECISION:SBX-COLAB-LIST:ALCANCE#por_retirar_sin_soporte/SBX-COLAB-R-UI-TABLE"]
    assert source["a8"]["decision"] == "REQUIRES_DECISION"
    assert built["alcance"]["cubre_inexistente"] == [
        {"pendiente": "SBX-COLAB-P-ESTADOS", "code": "FICHA_INCOMPLETA:SBX-COLAB-LIST:no_existe:nada"}]


# ------------------------------------------------------------------ checks

@pytest.mark.parametrize("mutate, motive", [
    (lambda d: d["fuera"].remove("SBX-COLAB-R-LIST-OWN-COMPANY"), "regla_sin_grupo:SBX-COLAB-R-LIST-OWN-COMPANY"),
    (lambda d: d["fuera"].append("SBX-COLAB-R-UI-TABLE"), "regla_repetida:SBX-COLAB-R-UI-TABLE"),
    (lambda d: d["fuera"].append("SBX-COLAB-R-NO-EXISTE"), "regla_inexistente:SBX-COLAB-R-NO-EXISTE"),
    (lambda d: d["grupos"]["en_espera"][0].update(por=["SBX-COLAB-P-OTRO"]), "por_sin_pendiente:SBX-COLAB-P-OTRO"),
    (lambda d: d["pendientes"][0].update(frena=["SBX-COLAB-R-NO-EXISTE"]),
     "frena_regla_inexistente:SBX-COLAB-R-NO-EXISTE"),
    (lambda d: d["dimensiones"][0].update(pendientes=["SBX-COLAB-P-OTRO"]),
     "dimension_sin_pendiente:SBX-COLAB-P-OTRO"),
    (lambda d: d.update(fixture_id="SBX-OTRA-PANTALLA"), "fixture_id"),
    (lambda d: d["grupos"]["cambia"][0].update(motivo="por qué"), "forma:grupos.cambia.0"),
])
def test_an_incoherent_alcance_closes_the_readback(tmp_path, mutate, motive):
    doc = colab_doc()
    mutate(doc)
    with pytest.raises(FixtureBlocked) as exc:
        FixtureHost(scoped(tmp_path, COLAB, doc)).read_all(COLAB_TEXT)
    assert exc.value.code == alcance.BLOCK + ":" + motive


def test_an_alcance_without_obligations_closes_the_readback(tmp_path):
    doc = colab_doc()
    moved = doc["grupos"]["cambia"]
    doc["grupos"]["cambia"] = []
    doc["fuera"] += [r["regla"] for r in moved]
    with pytest.raises(FixtureBlocked) as exc:
        FixtureHost(scoped(tmp_path, COLAB, doc)).read_all(COLAB_TEXT)
    assert exc.value.code == alcance.BLOCK + ":sin_obligaciones"


def test_alcance_is_sha_pinned(tmp_path):
    fixture = scoped(tmp_path, COLAB, colab_doc())
    (fixture / alcance.FILE).write_bytes((fixture / alcance.FILE).read_bytes() + b" ")
    with pytest.raises(FixtureBlocked) as exc:
        FixtureHost(fixture).read_all(COLAB_TEXT)
    assert exc.value.code == "SBX_FIXTURE_SHA256_MISMATCH:" + alcance.FILE


def test_an_unpinned_alcance_is_not_read(tmp_path):
    fixture = scoped(tmp_path, COLAB, None)
    (fixture / alcance.FILE).write_text(json.dumps(colab_doc()))
    host = FixtureHost(fixture)
    host.read_all(COLAB_TEXT)
    assert host.alcance is None


def test_the_route_accepts_a_scoped_ficha_end_to_end(tmp_path):
    """run_f4 on a workspace whose catalogue carries the scoped ficha: CP3.2
    admission, with only the alcance's obligations as requirements."""
    from pilot.config.testing import install_project_config
    from analysis.host.run_a1_a9_fixture import run_f4
    root = tmp_path / "root"
    shutil.copytree(ROOT / "analysis/fixtures", root / "analysis/fixtures")
    shutil.rmtree(root / "analysis/fixtures" / COLAB.name)
    scoped(root / "analysis/fixtures", COLAB, colab_doc())
    install_project_config(root)
    for slug, text in (("alc-modifica", COLAB_TEXT), ("alc-implementa", "implementa SBX-COLAB-LIST")):
        run = root / "pilot/runs" / slug
        run.mkdir(parents=True)
        (run / "request.md").write_text(text + "\n", encoding="utf-8")
        result = run_f4(root, slug=slug)
        assert result["state"]["stage"] == "INTAKE_ACCEPTED"
        built = result["package"]
        assert {r["source_requirement_id"] for r in built["requirements"]} == {
            "SBX-COLAB-R-DATA-COLLABORATORS", "SBX-COLAB-R-UI-BULK-BUTTON"}
        assert built["alcance"]["file"] == alcance.FILE
