"""D15 (point 1): the sandbox technical profile v1, versioned and pinned.

The profile the owner approved on 13/12/2026 lives in
analysis/profile/sandbox_technical_profile_v1.json: one record per point
(P1.1...P4) with its approved text, its origin and its approval date. Its .md
view is generated from the JSON and is the approved text byte for byte. A new
request without a current profile stops with
REQUIRES_DECISION:PERFIL_TECNICO_AUSENTE; the gate-less replays (PG-06, the
auto-integration content check) never read it and their A9 package is the
same byte for byte.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from analysis.host import req1323_ficha
from analysis.host import technical_profile as tp
from analysis.host.run_a1_a8_fixture import run_f3
from analysis.a9.package import build

ROOT = Path(__file__).resolve().parents[2]
COLAB = ROOT / "analysis/fixtures/sbx_colab_list"
# The ficha req-1323 pinned, with pending values (rule 8, CHG-0956: the live one is v6).
SALY = req1323_ficha.fixtures() / "sbx_saly_login"
# sha256 of the owner-approved text (perfil-tecnico-sandbox-v1-aprobado-20261213.md).
APPROVED_SHA256 = "3324946f303d861737e284a7ce814ca5a8fe27895c19f06c304d094319e58845"
V1 = "analysis/profile/sandbox_technical_profile_v1.json"
# CHG-0968: sha256 of the owner-approved changes (perfil-tecnico-sandbox-v1.1-aprobado-20261214.md).
APPROVED_V1_1_SHA256 = "83a5982314fb101321d18b3f9c7f2bf46fb19f65fb6bb6fec7296e90e12e00cd"
V1_1 = "analysis/profile/sandbox_technical_profile_v1_1.json"
V1_1_SHA256 = "b29a293c2945827043dc07d160a43f789153c6c45e27cfe0a0d759cb7e79b885"
# CHG-1051: sha256 of the document the owner approved P3.5's extension in
# (prompt-constructor-ficha-login-v6-4-20261216.md, 6112 bytes, 16/12/2026).
APPROVED_V1_2_SHA256 = "44b575002f2cf7cc2b93eaeebc58dcbf095e1cd2e335ab93d5f4fc6757dffe2d"
V1_2 = "analysis/profile/sandbox_technical_profile_v1_2.json"
V1_2_SHA256 = "8ad1eed8a2e957bafd338aa58a0e5fa9764fa8baba5ddfa3b96a9fac3b7bd165"
# CHG-1058: sha256 of the document with the owner's decisions of 17/12/2026
# (decision-owner-home-y-visual-20261217.md, 2682 bytes): P3.4 and P3.9.
APPROVED_V1_3_SHA256 = "5829b4266f972d879f191f4a4129b21e6adf15b4141feec93fc30cf7587d04fd"


def _doc() -> dict:
    return json.loads((ROOT / tp.PATH).read_text("utf-8"))


def _root_with(tmp_path: Path, doc=None, *, raw: bytes | None = None, schema=True) -> Path:
    root = tmp_path / "root"
    (root / "analysis/profile").mkdir(parents=True)
    if schema:
        shutil.copyfile(ROOT / tp.SCHEMA_PATH, root / tp.SCHEMA_PATH)
    if raw is not None:
        (root / tp.PATH).write_bytes(raw)
    elif doc is not None:
        (root / tp.PATH).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return root


def test_profile_is_current_and_its_view_is_the_approved_text():
    pin, reason = tp.check(ROOT)
    assert reason is None
    raw = (ROOT / tp.PATH).read_bytes()
    assert pin == {"schema_version": tp.PIN_VERSION, "path": tp.PATH,
                   "sha256": hashlib.sha256(raw).hexdigest(),
                   "profile": "sandbox_technical_profile_v1_3", "version": "1.3"}
    doc = _doc()
    view = (ROOT / tp.VIEW_PATH).read_bytes()
    assert view == tp.render(doc)
    assert hashlib.sha256(view).hexdigest() == doc["approved_text"]["view_sha256"]
    assert doc["approved_text"]["sha256"] == APPROVED_V1_3_SHA256
    assert doc["approved_text"]["bytes"] == 2682
    assert doc["approved_text"]["base"] == "prompt-constructor-ficha-login-v6-4-20261216.md"
    assert doc["content_sha256"] == tp.content_sha256(doc)
    assert tp.main(["--check"]) == 0


def test_v1_stays_in_the_repository_and_verifiable():
    """Admitted requests keep their v1 pin (rule 8): the file is unchanged."""
    pin, reason = tp.check(ROOT, path=V1)
    assert reason is None
    assert pin == {"schema_version": tp.PIN_VERSION, "path": V1,
                   "sha256": "a610710a198ba103ea690c7c778c846ad8ff5765da1a8384ca9c8420dd67b147",
                   "profile": "sandbox_technical_profile_v1", "version": 1}
    v1 = json.loads((ROOT / V1).read_text("utf-8"))
    view = (ROOT / tp.VERSIONS[V1][1]).read_bytes()
    assert view == tp.render(v1) and hashlib.sha256(view).hexdigest() == APPROVED_SHA256
    assert tp.check(ROOT, path="analysis/profile/otro.json") == (None, tp.ABSENT)


def test_v1_1_stays_in_the_repository_and_verifiable():
    """CHG-1051: requests admitted with v1.1 keep that pin (rule 8)."""
    pin, reason = tp.check(ROOT, path=V1_1)
    assert reason is None
    assert pin == {"schema_version": tp.PIN_VERSION, "path": V1_1, "sha256": V1_1_SHA256,
                   "profile": "sandbox_technical_profile_v1_1", "version": "1.1"}
    v11 = json.loads((ROOT / V1_1).read_text("utf-8"))
    assert v11["approved_text"]["sha256"] == APPROVED_V1_1_SHA256
    assert (ROOT / tp.VERSIONS[V1_1][1]).read_bytes() == tp.render(v11)


def test_v1_1_changes_only_p21_and_p22():
    v1, v11 = (json.loads((ROOT / V1).read_text("utf-8")),
               json.loads((ROOT / V1_1).read_text("utf-8")))
    for key in ("schema_version", "status", "approved_by", "preamble", "sections"):
        assert v11[key] == v1[key], key
    # The title the owner approved for v1.1 (14/12/2026).
    assert v11["title"] == ("Perfil técnico del sandbox v1.1 · APROBADO por el owner "
                            "(13/12/2026; P2.1 y P2.2 corregidos el 14/12/2026)")
    old, new = {p["id"]: p for p in v1["points"]}, {p["id"]: p for p in v11["points"]}
    assert list(old) == list(new)
    assert sorted(k for k in old if old[k] != new[k]) == ["P2.1", "P2.2"]
    for key in ("P2.1", "P2.2"):
        assert new[key]["approved_on"] == "2026-12-14"
    lines_old = (ROOT / tp.VERSIONS[V1][1]).read_bytes().splitlines()
    lines_new = (ROOT / tp.VERSIONS[V1_1][1]).read_bytes().splitlines()
    assert len(lines_old) == len(lines_new)
    changed = [b for a, b in zip(lines_old, lines_new) if a != b]
    assert changed[0] == ("# " + v11["title"]).encode("utf-8")
    assert [x.split(b" | ", 1)[0] for x in changed[1:]] == [b"| P2.1", b"| P2.2"]
    # P2.1 no longer requires the Spring properties file (CHG-0967 reads backticked names).
    assert "application.properties" not in new["P2.1"]["text"]
    assert "@Value(" in new["P2.1"]["text"] and "@Value(" in new["P2.2"]["text"]


def test_v1_2_changes_only_p35_and_keeps_its_text():
    """CHG-1051 (owner, 16/12/2026): P3.5 is extended, never rewritten: a 502 or
    504 reaching the client is the ficha's network error, with no reference code.
    The other 5xx points (P2.11: 503; P3.6: unknown code) do not change."""
    v11, v12 = json.loads((ROOT / V1_1).read_text("utf-8")), json.loads((ROOT / V1_2).read_text("utf-8"))
    for key in ("schema_version", "status", "approved_by", "preamble", "sections"):
        assert v12[key] == v11[key], key
    assert v12["title"] == ("Perfil técnico del sandbox v1.2 · APROBADO por el owner (13/12/2026; "
                            "P2.1 y P2.2 corregidos el 14/12/2026; P3.5 ampliado el 16/12/2026)")
    old, new = {p["id"]: p for p in v11["points"]}, {p["id"]: p for p in v12["points"]}
    assert list(old) == list(new)
    assert sorted(k for k in old if old[k] != new[k]) == ["P3.5"]
    p35 = new["P3.5"]
    assert p35["text"].startswith(old["P3.5"]["text"] + ". ")
    assert "502 o 504" in p35["text"] and "sin código de referencia" in p35["text"]
    assert p35["approved_on"] == "2026-12-16" and p35["origin_classes"] == ["REV", "OWNER"]
    lines_old = (ROOT / tp.VERSIONS[V1_1][1]).read_bytes().splitlines()
    lines_new = (ROOT / tp.VERSIONS[V1_2][1]).read_bytes().splitlines()
    assert len(lines_old) == len(lines_new)
    changed = [b for a, b in zip(lines_old, lines_new) if a != b]
    assert changed[0] == ("# " + v12["title"]).encode("utf-8")
    assert [x.split(b" | ", 1)[0] for x in changed[1:]] == [b"| P3.5"]


def test_v1_2_stays_in_the_repository_and_verifiable():
    """CHG-1058: requests admitted with v1.2 keep that pin (rule 8)."""
    pin, reason = tp.check(ROOT, path=V1_2)
    assert reason is None
    assert pin == {"schema_version": tp.PIN_VERSION, "path": V1_2, "sha256": V1_2_SHA256,
                   "profile": "sandbox_technical_profile_v1_2", "version": "1.2"}
    v12 = json.loads((ROOT / V1_2).read_text("utf-8"))
    assert v12["approved_text"]["sha256"] == APPROVED_V1_2_SHA256
    assert (ROOT / tp.VERSIONS[V1_2][1]).read_bytes() == tp.render(v12)


def test_v1_3_changes_p34_and_adds_p39():
    """CHG-1058 (owner, 17/12/2026): P3.4's "Vista de referencia" links by
    session (to the default route with one, to the product's login without one,
    never to itself); P3.9 is new: the client logs out even when the server does
    not confirm it. Nothing else changes."""
    v12, v13 = json.loads((ROOT / V1_2).read_text("utf-8")), _doc()
    for key in ("schema_version", "status", "approved_by", "preamble", "sections"):
        assert v13[key] == v12[key], key
    assert v13["title"] == ("Perfil técnico del sandbox v1.3 · APROBADO por el owner (13/12/2026; "
                            "P2.1 y P2.2 corregidos el 14/12/2026; P3.5 ampliado el 16/12/2026; "
                            "P3.4 y P3.9 el 17/12/2026)")
    old, new = {p["id"]: p for p in v12["points"]}, {p["id"]: p for p in v13["points"]}
    assert [k for k in new if k not in old] == ["P3.9"]
    assert list(new).index("P3.9") == list(new).index("P3.8") + 1
    assert sorted(k for k in old if old[k] != new[k]) == ["P3.4"]
    p34, p39 = new["P3.4"], new["P3.9"]
    assert p34["text"].startswith('Una ruta de destino que aún no existe muestra una página "Vista de referencia"')
    assert '"Ir a Inicio"' in p34["text"] and '"Volver al inicio de sesión"' in p34["text"]
    assert "Nunca enlaza a la misma página" in p34["text"]
    assert p34["origin_classes"] == ["REV", "OWNER"] and p34["approved_on"] == "2026-12-17"
    assert "5xx o 401" in p39["text"] and "borra igual el token" in p39["text"] and "P2.7" in p39["text"]
    assert p39["origin_classes"] == ["OWNER"] and p39["approved_on"] == "2026-12-17"
    lines_old = (ROOT / tp.VERSIONS[V1_2][1]).read_bytes().splitlines()
    lines_new = (ROOT / tp.VIEW_PATH).read_bytes().splitlines()
    added = [x for x in lines_new if x not in lines_old]
    assert [x.split(b" | ", 1)[0] for x in added[1:]] == [b"| P3.4", b"| P3.9"]
    assert added[0] == ("# " + v13["title"]).encode("utf-8") and len(lines_new) == len(lines_old) + 1


def test_one_record_per_point_with_text_origin_and_approval_date():
    doc = _doc()
    ids = [p["id"] for p in doc["points"]]
    assert ids == ([f"P1.{i}" for i in range(1, 15)] + [f"P2.{i}" for i in range(1, 13)]
                   + [f"P3.{i}" for i in range(1, 10)] + ["P4"])
    assert {p["id"] for p in doc["points"] if p["approved_on"] != "2026-12-13"} == {
        "P2.1", "P2.2", "P3.4", "P3.5", "P3.9"}
    assert doc["approved_by"] == "OWNER" and doc["status"] == "APROBADO"
    for point in doc["points"]:
        assert point["section"] == point["id"].split(".")[0]
        assert point["origin_classes"] == tp.origin_classes(point["origin"])
    by_id = {p["id"]: p for p in doc["points"]}
    # P1.14 as the owner resolved it (13/12/2026): exception to that part of STD-API-05.
    assert "no exige ni examina" in by_id["P1.14"]["text"]
    assert by_id["P1.14"]["origin_classes"] == ["B2B", "OWNER"]
    assert "Retry-After" in by_id["P1.11"]["text"]
    # P4 has no origin in the approved text: null, never invented.
    assert by_id["P4"]["origin"] is None and by_id["P4"]["origin_classes"] == []
    # Every origin names at least one class, except P4.
    assert all(p["origin_classes"] for p in doc["points"] if p["id"] != "P4")


@pytest.mark.parametrize("case,reason", [
    ("absent", tp.ABSENT), ("symlink", tp.ABSENT), ("not_json", tp.UNREADABLE),
    ("no_schema", tp.UNREADABLE), ("schema", tp.INVALID), ("content_sha", tp.SHA_MISMATCH),
    ("text_changed", tp.SHA_MISMATCH), ("origin_classes", tp.INVALID),
])
def test_a_profile_that_is_not_current_gives_the_reason(tmp_path, case, reason):
    doc = _doc()
    if case == "absent":
        root = _root_with(tmp_path)
    elif case == "symlink":
        root = _root_with(tmp_path)
        os.symlink(ROOT / tp.PATH, root / tp.PATH)
    elif case == "not_json":
        root = _root_with(tmp_path, raw=b"{no")
    elif case == "no_schema":
        root = _root_with(tmp_path, doc, schema=False)
    elif case == "schema":
        doc["status"] = "BORRADOR"
        doc["content_sha256"] = tp.content_sha256(doc)
        root = _root_with(tmp_path, doc)
    elif case == "content_sha":
        doc["points"][0]["text"] += " (cambiado)"
        root = _root_with(tmp_path, doc)
    elif case == "text_changed":
        # Even with its own hash recomputed, the view no longer is the approved text.
        doc["points"][0]["text"] += " (cambiado)"
        doc["content_sha256"] = tp.content_sha256(doc)
        root = _root_with(tmp_path, doc)
    else:
        doc["points"][0]["origin_classes"] = ["OWNER"]
        doc["content_sha256"] = tp.content_sha256(doc)
        root = _root_with(tmp_path, doc)
    assert tp.check(root) == (None, reason)


def _gated(fixture: Path, text: str) -> tuple[dict, bytes]:
    raw = (text + "\n").encode("utf-8")
    source = run_f3(fixtures=fixture, request=text, decision_gate=True)
    return source, raw


def test_new_request_without_profile_stops_with_requires_decision(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "ROOT", _root_with(tmp_path))
    source, raw = _gated(COLAB, "modifica SBX-COLAB-LIST")
    assert source["technical_profile"] is None
    stop = source["a8"]
    assert stop["decision"] == "REQUIRES_DECISION"
    assert stop["blocking_code"] == tp.CODE
    codes = [d["code"] for d in source["ficha_decisions_pending"]]
    assert codes == [tp.CODE]
    decision = source["ficha_decisions_pending"][0]
    assert decision["value"] == tp.ABSENT and decision["classification"] == tp.CLASSIFICATION
    assert decision["origin"]["ficha_path"] == "perfil:" + tp.PATH


def test_without_profile_the_ficha_decisions_are_kept_and_d15_leads(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "ROOT", _root_with(tmp_path))
    source, _ = _gated(SALY, "modifica SBX-SALY-LOGIN")
    codes = [d["code"] for d in source["ficha_decisions_pending"]]
    assert tp.CODE in codes and len(codes) > 1
    assert source["a8"]["blocking_code"] == tp.CODE


def test_current_profile_is_pinned_and_the_package_is_the_gate_less_one():
    """A new request with a current profile: the pin is in memory only and the
    A9 package is byte for byte what PG-06 and the auto-integration regenerate."""
    text = "modifica SBX-COLAB-LIST"
    raw = (text + "\n").encode("utf-8")
    gated = run_f3(fixtures=COLAB, request=text, decision_gate=True)
    plain = run_f3(fixtures=COLAB, request=text)
    assert gated["technical_profile"] == tp.check(ROOT)[0]
    assert "technical_profile" not in plain
    from analysis.host.run_a1_a9_fixture import make_rule_sources
    for source in (gated, plain):
        source["rule_sources"] = make_rule_sources(COLAB, request=text)
    assert tp.canonical(build(gated, raw)) == tp.canonical(build(plain, raw))


def test_gate_less_replays_never_read_the_profile(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("a replay read the technical profile")
    monkeypatch.setattr(tp, "check", boom)
    run_f3(fixtures=COLAB, request="modifica SBX-COLAB-LIST")


def test_check_and_view_drift_are_reported(tmp_path, capsys):
    root = _root_with(tmp_path, raw=(ROOT / tp.PATH).read_bytes())
    assert tp.main(["--check", "--root", str(root)]) == 1
    assert "TECHNICAL_PROFILE:VIEW_DRIFT" in capsys.readouterr().out
    assert tp.main(["--write-view", "--root", str(root)]) == 0
    assert (root / tp.VIEW_PATH).read_bytes() == (ROOT / tp.VIEW_PATH).read_bytes()
    (root / tp.PATH).unlink()
    assert tp.main(["--check", "--root", str(root)]) == 1
    assert "PERFIL_TECNICO_AUSENTE:AUSENTE" in capsys.readouterr().out
