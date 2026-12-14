"""Owner decision 13/12/2026: pending ficha values stop the analysis.

Real cases (rule 8): the SBX-SALY-LOGIN ficha pinned by req-1323 stops with
REQUIRES_DECISION (its lockout policy says PENDIENTE_FICHA); SBX-COLAB-LIST,
without pending values, stays READY_CANDIDATE. Historical receipts are never
recalculated: req-1323's stored analysis replays byte for byte without the gate.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.a9 import pending_decisions as pd
from analysis.host import req1323_ficha
from analysis.host.fixture_readback_host import FixtureHost
from analysis.host.run_a1_a9_fixture import run_f4

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "analysis/fixtures"
# The ficha req-1323 pinned (rule 8, CHG-0956): the live sbx_saly_login is v6.
SALY = req1323_ficha.fixtures() / "sbx_saly_login"
LOCKOUT = "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#max_failed_attempts"


def _request(tmp_path: Path, text: str, slug: str = "req-990001") -> Path:
    folder = tmp_path / "pilot/runs" / slug
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(text + "\n", "utf-8")
    return folder


def _package(tmp_path, text, **kw):
    return run_f4(tmp_path, slug="req-990001", **kw)["package"]


def test_markers_are_whole_values_never_prose():
    assert pd.is_marker("PENDIENTE_FICHA")
    assert pd.is_marker("PENDIENTE_DECISION_OWNER")
    assert pd.is_marker("PENDIENTE")
    assert pd.is_marker(" TBD ")
    assert pd.is_marker("Por decidir")
    # Data labels and prose are not markers.
    assert not pd.is_marker("Pendiente")
    assert not pd.is_marker("la decisión está pendiente del owner")
    assert not pd.is_marker("PENDIENTES de pago")
    assert not pd.is_marker(None)
    assert not pd.is_marker(3)


def test_saly_login_pending_values_are_decisions():
    pinned = FixtureHost(SALY).read_all("modifica SBX-SALY-LOGIN")
    applicable = [r["code"] for r in pinned["effective_rules.json"]["rules"]]
    rows = pd.detect(pinned, applicable, "SBX-SALY-LOGIN")
    codes = [r["code"] for r in rows]
    assert LOCKOUT in codes
    assert "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#lock_seconds" in codes
    assert codes == sorted(codes)
    lockout = next(r for r in rows if r["code"] == LOCKOUT)
    assert lockout["origin"]["ficha_path"] == (
        "ficha:policies/SBX-SALY-LOGIN-P-LOCKOUT/parameters/max_failed_attempts")
    assert lockout["origin"]["source_refs"]
    assert lockout["value"] == "PENDIENTE_FICHA"
    assert "max_failed_attempts" in lockout["question"]


def test_colab_list_has_no_pending_values():
    pinned = FixtureHost(FIXTURES / "sbx_colab_list").read_all("modifica SBX-COLAB-LIST")
    applicable = [r["code"] for r in pinned["effective_rules.json"]["rules"]]
    assert pd.detect(pinned, applicable, "SBX-COLAB-LIST") == []


def test_null_counts_only_in_mandatory_keys():
    pinned = {
        "effective_rules.json": {"rules": [
            {"code": "R-A", "title": "a", "source_ref": "s://a",
             "config": {"terms": None, "mode": "TBD", "mode_options": ["X", "Y"]}},
            {"code": "R-B", "title": "b", "source_ref": "s://b", "config": None},
            {"code": "R-OUT", "title": "c", "source_ref": "s://c", "config": {"v": "PENDIENTE"}},
        ]},
        "policies.json": {"policy_objects": [
            {"policy_code": "P-1", "source_ref": "s://p", "parameters": {"limit": None, "ok": 3}}]},
        "screen_contract.json": {"contract": {
            "context": {"test_data": {"rows": [["x", "Pendiente"]]}, "timeout": "por decidir"},
            "rules": [{"code": "R-A", "note": "PENDIENTE"}]}},
    }
    rows = {r["code"]: r for r in pd.detect(pinned, ["R-A", "R-B"], "S")}
    assert set(rows) == {
        "REQUIRES_DECISION:S:R-A#mode",          # marker
        "REQUIRES_DECISION:S:R-B#config",        # the whole configuration is null
        "REQUIRES_DECISION:S:P-1#limit",         # a policy parameter is mandatory
        "REQUIRES_DECISION:S:CONTRATO#context.timeout",
    }
    assert rows["REQUIRES_DECISION:S:R-A#mode"]["options"] == ["X", "Y"]


def test_gate_stops_saly_login_with_requires_decision(tmp_path):
    req1323_ficha.pin_into(tmp_path)
    _request(tmp_path, "modifica SBX-SALY-LOGIN")
    package = _package(tmp_path, "modifica SBX-SALY-LOGIN", decision_gate=True)
    codes = [d["code"] for d in package["decisions_pending"]]
    assert LOCKOUT in codes
    assert package["package_readiness_candidate"] == "REQUIRES_DECISION"
    assert all(s["readiness_candidate"] != "READY_CANDIDATE" for s in package["scope_proposals"])
    stop = package["research_stop"]
    assert stop["decision"] == "REQUIRES_DECISION"
    assert stop["blocking_code"] == "REQUIRES_DECISION:FICHA_CON_PENDIENTES"
    assert LOCKOUT in stop["unresolved_decision_changing_questions"]


def test_gate_keeps_colab_list_ready(tmp_path):
    _request(tmp_path, "modifica SBX-COLAB-LIST")
    package = _package(tmp_path, "modifica SBX-COLAB-LIST", decision_gate=True)
    assert package["decisions_pending"] == []
    assert package["package_readiness_candidate"] == "READY_CANDIDATE"
    assert package["research_stop"]["blocking_code"] is None


@pytest.mark.parametrize("text", [
    # SBX-B2B-LOGIN leaves this list with CHG-0950: its checklist has BLOQUEA gaps.
    "modifica SBX-REM-LIST", "modifica SBX-SALY-HOME", "modifica SBX-COLAB-LIST",
])
def test_gate_does_not_change_fichas_without_pending_values(tmp_path, text):
    """Without pending values the gate changes nothing (readiness may be
    NEED_MORE_EVIDENCE for reasons of its own, e.g. A4 attestation on CI)."""
    with_gate = run_f4(_request(tmp_path / "a", text).parents[2], slug="req-990001",
                       decision_gate=True)["package"]
    without = run_f4(_request(tmp_path / "b", text).parents[2], slug="req-990001")["package"]
    assert with_gate["decisions_pending"] == without["decisions_pending"] == []
    assert with_gate["package_readiness_candidate"] == without["package_readiness_candidate"]
    assert with_gate["research_stop"]["decision"] == without["research_stop"]["decision"]
    # Byte for byte: PG-06 reproduce_sources and the auto-integration content
    # check regenerate the package without the gate (CHG-0950 fix).
    assert with_gate == without


def test_without_gate_the_package_is_unchanged(tmp_path):
    """Historical receipts (T7 passes the gate only to new requests) keep the
    analysis they had: without the gate the pending values do not change it."""
    req1323_ficha.pin_into(tmp_path)
    _request(tmp_path, "modifica SBX-SALY-LOGIN")
    package = _package(tmp_path, "modifica SBX-SALY-LOGIN")
    assert package["package_readiness_candidate"] == "READY_CANDIDATE"
    assert package["decisions_pending"] == []
    assert package["research_stop"]["decision"] == "STOP"
