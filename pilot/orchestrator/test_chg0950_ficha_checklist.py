"""CHG-0950 (owner decision 13/12/2026, point 3): T7's ficha_gaps.json of a
new request carries the checklist severity; the issue notice separates what
BLOQUEA (decision packet) from what AVISA (as before, "no definido")."""
from __future__ import annotations

import json
from pathlib import Path

from analysis.host.run_a1_a9_fixture import run_f4
from pilot.orchestrator import ficha_gaps_notice as notice
from pilot.orchestrator import t7_entry
from pilot.orchestrator.test_chg0949_ficha_decision import pin_req1323_fichas

SHA = "a" * 40
BLOCK = "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#max_failed_attempts:valor_pendiente"
WARN = "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-EL-THEME-SELECTOR:rol_no_clasificado"


def _package(tmp_path, screen, gate):
    folder = tmp_path / "pilot/runs/req-990051"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(f"modifica {screen}\n", "utf-8")
    if screen == "SBX-SALY-LOGIN":   # the ficha req-1323 pinned (rule 8, CHG-0956)
        pin_req1323_fichas(tmp_path)
    return folder, run_f4(tmp_path, slug=folder.name, decision_gate=gate)["package"]


def test_new_request_document_has_severity_and_blocking(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    monkeypatch.setenv(t7_entry.FICHA_REPORT_DIR_ENV, str(reports))
    folder, package = _package(tmp_path, "SBX-SALY-LOGIN", True)
    monkeypatch.setattr(t7_entry, "_DECISION_GATED", {folder.name})
    t7_entry._ficha_readiness(folder, folder.name, package, SHA)
    report = json.loads((reports / (folder.name + ".json")).read_text("utf-8"))
    assert BLOCK in report["blocking"] and WARN not in report["blocking"]
    assert report["severity"][WARN] == "AVISA" and report["severity"][BLOCK] == "BLOQUEA"
    from analysis.host import ficha_readiness as fr
    doc = fr.document(folder.name, package, with_checklist=True)
    assert report["blocking"] == doc["blocking"] and report["checklist_sha256"] == fr.checklist_sha256()
    # The committed list keeps the CHG-0915 projection (auto-integration
    # recomputes exactly that one; pilot/auto_integrate.py is unchanged).
    stored = (folder / "ficha_gaps.json").read_bytes()
    assert stored == fr.serialize(fr.document(folder.name, package))


def test_historical_package_document_is_unchanged(tmp_path):
    folder, package = _package(tmp_path, "SBX-SALY-LOGIN", False)
    t7_entry._ficha_readiness(folder, folder.name, package, SHA)
    doc = json.loads((folder / "ficha_gaps.json").read_text("utf-8"))
    stored = json.loads(Path(__file__).resolve().parents[2].joinpath(
        "pilot/runs/req-1323/ficha_gaps.json").read_text("utf-8"))
    assert "blocking" not in doc and all("severity" not in g for g in doc["gaps"])
    assert [g["code"] for g in doc["gaps"]] == [g["code"] for g in stored["gaps"]]


def test_notice_separates_blocking_from_warnings():
    text = notice.body({"request": "req-9", "base_sha": SHA, "status": "OK",
                        "gaps": [BLOCK, WARN], "blocking": [BLOCK]})
    head, tail = text.split("**No bloquea.**")
    assert "**BLOQUEAN**" in head and f"`{BLOCK}`" in head and f"`{WARN}`" not in head
    assert f"`{WARN}`" in tail


def test_notice_without_severity_is_as_before():
    text = notice.body({"request": "req-9", "base_sha": SHA, "status": "OK", "gaps": [WARN]})
    assert "BLOQUEAN" not in text and "**No bloquea.**" in text


def test_new_request_files_match_the_gate_less_replays(tmp_path, monkeypatch):
    """PG-06 reproduce_sources and the auto-integration content check rebuild
    A9 without the gate: a new request that was not stopped must give the same
    package bytes, and its ficha_gaps.json the same CHG-0915 projection of
    that replayed package (auto_integrate.py is pinned and unchanged)."""
    from analysis.host import ficha_readiness as fr
    folder, package = _package(tmp_path / "gate", "SBX-COLAB-LIST", True)
    _, replay = _package(tmp_path / "replay", "SBX-COLAB-LIST", False)
    assert package == replay
    assert ((tmp_path / "gate/pilot/runs/req-990051/analysis.json").read_bytes()
            == (tmp_path / "replay/pilot/runs/req-990051/analysis.json").read_bytes())
    monkeypatch.setattr(t7_entry, "_DECISION_GATED", {folder.name})
    t7_entry._ficha_readiness(folder, folder.name, package, SHA)
    sent = (folder / "ficha_gaps.json").read_bytes()
    assert sent == fr.serialize(fr.document(folder.name, replay))


def test_process_marks_only_new_requests_for_the_checklist(monkeypatch, tmp_path):
    class Stop(Exception):
        pass

    def fake_run_f4(*a, **k):
        raise Stop
    monkeypatch.setattr(t7_entry, "run_f4", fake_run_f4)
    monkeypatch.setattr(t7_entry, "stored_finding_policy", lambda root, slug: (True, None))
    monkeypatch.setattr(t7_entry, "_DECISION_GATED", set())
    root = Path(__file__).resolve().parents[2]
    for slug, stored in (("req-990052", False), ("req-990053", True)):
        folder = tmp_path / slug / "pilot/runs" / slug
        folder.mkdir(parents=True)
        (folder / "request.md").write_text("modifica SBX-COLAB-LIST\n", "utf-8")
        if stored:
            (folder / "analysis.json").write_text("{}", "utf-8")
        monkeypatch.setattr(t7_entry, "storage_path", lambda name, root=None, _f=folder: _f.parent)
        monkeypatch.setattr(t7_entry, "resolve", lambda r, raw: (
            "SBX-COLAB-LIST", root / "analysis/fixtures/sbx_colab_list"))
        try:
            t7_entry.process(tmp_path, slug, SHA)
        except Stop:
            pass
    assert t7_entry._DECISION_GATED == {"req-990052"}
