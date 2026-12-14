"""CHG-0949: a new request whose ficha has pending values stops in T7.

Owner decision 13/12/2026. Real cases (rule 8): SBX-SALY-LOGIN (the ficha
req-1323 pinned) stops with ANALISIS_REQUIERE_DECISION before any reuse
receipt or lot; SBX-COLAB-LIST is not stopped by the decision gate. A request
with a stored analysis is a historical receipt: the gate is not applied.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.host import req1323_ficha
from analysis.host.run_a1_a9_fixture import run_f4
from pilot.orchestrator import t7_entry

LOCKOUT = "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#max_failed_attempts"


def pin_req1323_fichas(root: Path) -> Path:
    """Rule 8 (CHG-0956): the real blocked case is the ficha req-1323 pinned;
    the live ficha moved on (v6). Returns that sbx_saly_login under root."""
    return req1323_ficha.pin_into(root) / "sbx_saly_login"


def _folder(tmp_path: Path, text: str, slug="req-990049") -> Path:
    folder = tmp_path / "pilot/runs" / slug
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(text + "\n", "utf-8")
    return folder


def test_saly_login_stops_and_leaves_the_request_unadmitted(tmp_path, capsys):
    pin_req1323_fichas(tmp_path)
    folder = _folder(tmp_path, "modifica SBX-SALY-LOGIN")
    package = run_f4(tmp_path, slug=folder.name, decision_gate=True)["package"]
    assert (folder / "analysis.json").is_file() and (folder / "state.json").is_file()
    with pytest.raises(t7_entry.EntryBlocked) as exc:
        t7_entry._decision_stop(folder, folder.name, package)
    assert str(exc.value) == t7_entry.DECISION_BLOCKED
    # Unadmitted: a later T7 analyses the corrected ficha again.
    assert not (folder / "analysis.json").exists() and not (folder / "state.json").exists()
    err = capsys.readouterr().err
    assert "T7_DECISION:" + LOCKOUT in err
    assert "T7_DECISION_BLOCKING:REQUIRES_DECISION:FICHA_CON_PENDIENTES" in err


def test_colab_list_is_not_stopped(tmp_path):
    folder = _folder(tmp_path, "modifica SBX-COLAB-LIST")
    package = run_f4(tmp_path, slug=folder.name, decision_gate=True)["package"]
    assert t7_entry._decision_stop(folder, folder.name, package) is None
    assert (folder / "analysis.json").is_file()


def test_ready_package_with_ficha_decisions_is_inconsistent(tmp_path):
    folder = _folder(tmp_path, "x")
    package = {"package_readiness_candidate": "READY_CANDIDATE", "research_stop": {},
               "decisions_pending": [{"code": "c", "classification": "FICHA_PENDING_VALUE"}]}
    with pytest.raises(t7_entry.EntryBlocked, match="ANALISIS_DECISION_INCONSISTENTE"):
        t7_entry._decision_stop(folder, folder.name, package)


def test_gate_applies_only_to_new_requests(monkeypatch, tmp_path):
    """process() passes decision_gate=True only when no analysis is stored."""
    seen = []

    class Stop(Exception):
        pass

    def fake_run_f4(root, slug, fixtures, decision_gate=False, **kw):
        seen.append(decision_gate)
        raise Stop

    monkeypatch.setattr(t7_entry, "run_f4", fake_run_f4)
    monkeypatch.setattr(t7_entry, "stored_finding_policy", lambda root, slug: (True, None))
    root = Path(__file__).resolve().parents[2]
    for stored in (False, True):
        folder = _folder(tmp_path / str(stored), "modifica SBX-COLAB-LIST")
        if stored:
            (folder / "analysis.json").write_text("{}", "utf-8")
        monkeypatch.setattr(t7_entry, "storage_path",
                            lambda name, root=None, _f=folder: _f.parent)
        monkeypatch.setattr(t7_entry, "resolve",
                            lambda r, raw: ("SBX-COLAB-LIST", root / "analysis/fixtures/sbx_colab_list"))
        with pytest.raises(Stop):
            t7_entry.process(tmp_path, folder.name, "0" * 40)
    assert seen == [True, False]
