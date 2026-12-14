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
                   "profile": "sandbox_technical_profile_v1", "version": 1}
    doc = _doc()
    view = (ROOT / tp.VIEW_PATH).read_bytes()
    assert view == tp.render(doc)
    assert hashlib.sha256(view).hexdigest() == doc["approved_text"]["sha256"] == APPROVED_SHA256
    assert doc["content_sha256"] == tp.content_sha256(doc)
    assert tp.main(["--check"]) == 0


def test_one_record_per_point_with_text_origin_and_approval_date():
    doc = _doc()
    ids = [p["id"] for p in doc["points"]]
    assert ids == ([f"P1.{i}" for i in range(1, 15)] + [f"P2.{i}" for i in range(1, 13)]
                   + [f"P3.{i}" for i in range(1, 9)] + ["P4"])
    assert {p["approved_on"] for p in doc["points"]} == {"2026-12-13"}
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
