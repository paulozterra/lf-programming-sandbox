"""CHG-1078 (owner decision 21/12/2026, point 3): a reference view (P3.4) the
technical profile changed is rewritten by the screen's FRONTEND lot, with a
visible check derived from the ficha.

req-1520 (``sbx_saly_login`` v6.4, profile v1.3) left ``/saly-recuperar``
linking to Inicio without a session: the page was written by req-1364 under the
profile v1.1 and stayed protected. Synthetic roots for the mechanism; the real
inputs are read at fixed commits (CHG-0972) except the ficha v6.5 this change
writes, whose own test reads it live.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import frontend_routes, provisional_refresh as pr

ROOT = Path(__file__).resolve().parents[2]
V1_1 = "analysis/profile/sandbox_technical_profile_v1_1.json"
V1_3 = "analysis/profile/sandbox_technical_profile_v1_3.json"
SALY = ROOT / "analysis/fixtures/sbx_saly_login"
# main before this change: req-1520 closed, registry and pages as integrated.
MAIN_81963D3 = "81963d3aa9e7a7e86e2d4141323831e7e15a8849"
LINK = {"label": "Volver al inicio de sesión", "route": "/x-login"}
HOME = {"label": "Ir a Inicio", "route": "/x-inicio"}


def _pin(path):
    return {"schema_version": "SBX_TECHNICAL_PROFILE_PIN_V1", "path": path, "sha256": "0" * 64,
            "profile": "SANDBOX", "version": "1.3"}


VIEWS = {"profile_ref": "P3.4", "placeholder_title": "Vista de referencia",
         "link_without_session": LINK, "link_with_session": HOME, "self_link": "DENY"}


def _package(rules, screen="/x-login", views=VIEWS):
    context = {"route": screen, **({"provisional_views": views} if views is not None else {})}
    return {"applicable_rules": rules,
            "programming_context_snapshot": {"decision_context": {"material_ledger": {"source_detail": {
                "a3_material_contract": {"contract_sections": {"context": context}}}}}}}


def _rule(code, cfg):
    return {"rule_code": code, "requirement_id": "REQ-" + code, "valor_config": cfg}


def _root(tmp_path, *, writer_profile=V1_1, page_text="Vista de referencia", owned=None):
    for path in (V1_1, V1_3):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / path, tmp_path / path)
    page = tmp_path / frontend_routes.page_path("/x-ref")
    page.parent.mkdir(parents=True)
    page.write_text(f"<h1>{page_text}</h1>", "utf-8")
    digest = hashlib.sha256(page.read_bytes()).hexdigest()
    registry = tmp_path / pr.REGISTRY
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"entries": [
        {"request": "req-1", "status": "ATTESTED",
         "files": [{"path": frontend_routes.page_path("/x-ref"), "sha256": digest}]}]}), "utf-8")
    receipt = tmp_path / "pilot/runs/req-1/reuse_assessment.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({"technical_profile": _pin(writer_profile)}), "utf-8")
    if owned:
        contract = tmp_path / "analysis/fixtures/x_other/screen_contract.json"
        contract.parent.mkdir(parents=True)
        contract.write_text(json.dumps({"contract": {"context": {"route": owned}}}), "utf-8")
    return tmp_path


# The rule names the view and P3.4, as the ficha says it today: its content
# (its reuse fingerprint, CHG-0978) does not change.
ENTRY = {"route": "/x-ref", "destination_view": "muestra 'Vista de referencia' (P3.4)"}


def test_the_profile_changed_p34_between_v1_1_and_v1_3():
    assert pr.point_text(ROOT, V1_1) != pr.point_text(ROOT, V1_3)
    assert "Volver al inicio de sesión" in pr.point_text(ROOT, V1_3)


def test_reference_pages_are_the_p34_routes_of_any_rule_never_the_screen():
    package = _package([
        _rule("A", {"default_route": "/x-inicio", "missing_destination": "vista (P3.4)"}),
        _rule("B", {"missing_destination_routes": ["/x-uno", "/x-dos"], "note": "(P3.4)"}),
        _rule("C", dict(ENTRY)),
        _rule("D", {"route": "/x-otra"}),                       # no P3.4: an entry, not a view
        _rule("E", {"default_route": "/x-login", "missing_destination": "(P3.4)"}),  # the screen
        _rule("F", {"route": "/x-p34x", "note": "P3.45 no es P3.4x"}),
    ])
    assert [r["route"] for r in pr.reference_pages(package)] == [
        "/x-dos", "/x-inicio", "/x-ref", "/x-uno"]


def test_stale_when_the_writer_pinned_another_p34(tmp_path):
    root = _root(tmp_path)
    rows = pr.stale_pages(root, _package([_rule("C", dict(ENTRY))]), _pin(V1_3))
    assert [(r["route"], r["writer_profile"], r["profile"]) for r in rows] == [("/x-ref", V1_1, V1_3)]
    assert rows[0]["link_without_session"] == LINK and rows[0]["link_with_session"] == HOME


@pytest.mark.parametrize("change", ["same_profile", "unknown_writer", "replaced", "owned", "no_pin"])
def test_not_stale_keeps_todays_behavior(tmp_path, change):
    root = _root(tmp_path, writer_profile=V1_3 if change == "same_profile" else V1_1,
                 page_text="Pantalla propia" if change == "replaced" else "Vista de referencia",
                 owned="/x-ref" if change == "owned" else None)
    if change == "unknown_writer":
        (root / frontend_routes.page_path("/x-ref")).write_text("<h1>Vista de referencia</h1>\n", "utf-8")
    pin = None if change == "no_pin" else _pin(V1_3)
    assert pr.stale_pages(root, _package([_rule("C", dict(ENTRY))]), pin) == []


def test_a_stale_view_without_provisional_views_in_the_ficha_stops_the_planning(tmp_path):
    root = _root(tmp_path)
    with pytest.raises(pr.RefreshBlocked, match="FRONTEND_PROVISIONAL_LINKS_UNDECLARED:C"):
        pr.stale_pages(root, _package([_rule("C", dict(ENTRY))], views=None), _pin(V1_3))
    # Nothing stale, nothing asked: a ficha without the block plans as today.
    fresh = _root(tmp_path / "fresh", writer_profile=V1_3)
    assert pr.stale_pages(fresh, _package([_rule("C", dict(ENTRY))], views=None), _pin(V1_3)) == []


@pytest.mark.parametrize("bad", [{"link_without_session": {"label": "x'] a[href", "route": "/x-login"}},
                                 {"link_without_session": {"label": "ok", "route": "https://fuera"}},
                                 {"link_with_session": {"label": "ok"}}, {"self_link": "ALLOW"},
                                 {"placeholder_title": "<b>"}, {"profile_ref": "P3.5"}, {"extra": 1}])
def test_links_are_data_never_selectors_or_urls(bad):
    with pytest.raises(pr.RefreshBlocked, match="FRONTEND_PROVISIONAL_LINKS_INVALID:provisional_views"):
        pr.views_contract(_package([], views={**VIEWS, **bad}))


def test_only_requests_created_after_the_cut():
    cut = pr.config()[pr.CUT]
    assert not pr.applies(None) and not pr.applies("2026-12-20T03:44:50Z") and not pr.applies(cut)
    assert pr.applies("2026-12-31T00:00:00Z")


def test_visible_check_and_note_come_from_the_ficha():
    row = {"route": "/x-ref", "path": frontend_routes.page_path("/x-ref"), "link_without_session": LINK,
           "link_with_session": HOME}
    (check,) = pr.acceptance([row])
    assert check["name"] == "frontend-provisional-x-ref"
    assert check["argv"] == ["lf-python", "pilot/worker_v08/playwright_gate.py", "--path", "/x-ref",
                             "--selector", "body:not(:has(a[href='/x-ref'])) a[href='/x-login']",
                             "--text", "Volver al inicio de sesión"]
    note = pr.note([row, {**row, "route": "/x-dos"}])
    assert note.count("Volver al inicio de sesión") == 1 and len(note.encode()) < 300


def test_the_login_ficha_v6_5_declares_its_reference_views():
    """The ficha said 'con un enlace a /saly-inicio (P3.4)', against the
    profile v1.3; v6.5 states both links and the self-link ban once, for the
    screen, in its contract; its rules are main's (same reuse fingerprints)."""
    contract = json.loads((SALY / "screen_contract.json").read_text())["contract"]
    assert contract["context"]["provisional_views"] == {
        "profile_ref": "P3.4", "placeholder_title": "Vista de referencia",
        "link_without_session": {"label": "Volver al inicio de sesión", "route": "/saly-login"},
        "link_with_session": {"label": "Ir a Inicio", "route": "/saly-inicio"}, "self_link": "DENY"}
    assert "v6.5 (21/12/2026)" in contract["metadata"]["derived_from"]
    for name in ("direct_rules.json", "effective_rules.json"):
        assert (SALY / name).read_bytes() == pinned_repo.show(f"analysis/fixtures/sbx_saly_login/{name}", MAIN_81963D3)
    pin = json.loads((SALY / "SOURCE_PIN.json").read_text())
    for entry in pin["files"]:
        assert hashlib.sha256((SALY / entry["file"]).read_bytes()).hexdigest() == entry["sha256"]


def test_req1520_case_only_the_public_recovery_view_is_rewritten(tmp_path):
    """With main's registry, pages and rules (pinned) and the v6.5 views: /saly-inicio
    belongs to the Home ficha (its screen route), /saly-recuperar was written
    by req-1364 under v1.1 and is rewritten."""
    for path in (pr.REGISTRY, frontend_routes.page_path("/saly-recuperar"),
                 frontend_routes.page_path("/saly-inicio"), V1_1, V1_3,
                 "pilot/runs/req-1364/reuse_assessment.json",
                 "analysis/fixtures/sbx_saly_home/screen_contract.json",
                 "analysis/fixtures/sbx_saly_login/screen_contract.json"):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(pinned_repo.show(path, MAIN_81963D3))
    effective = {r["code"]: r["config"] for r in json.loads(pinned_repo.show(
        "analysis/fixtures/sbx_saly_login/effective_rules.json", MAIN_81963D3))["rules"]}
    views = json.loads((SALY / "screen_contract.json").read_text())["contract"]["context"]["provisional_views"]
    package = _package([_rule(code, effective[code]) for code in (
        "SBX-SALY-LOGIN-R-INT-POST-LOGIN-ROUTE", "SBX-SALY-LOGIN-R-RECOVERY-ENTRY")],
        screen="/saly-login", views=views)
    rows = pr.stale_pages(tmp_path, package, _pin(V1_3))
    assert [(r["route"], r["writer_profile"]) for r in rows] == [("/saly-recuperar", V1_1)]
    # The same pages under the v1.1 pin they were written with: nothing to do.
    assert pr.stale_pages(tmp_path, package, _pin(V1_1)) == []
