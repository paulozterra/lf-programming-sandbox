"""CHG-0950 (owner decision 13/12/2026, point 3): T7's ficha_gaps.json of a
new request carries the checklist severity; the issue notice separates what
BLOQUEA (decision packet) from what AVISA (as before, "no definido")."""
from __future__ import annotations

import json
from pathlib import Path

from analysis.host.run_a1_a9_fixture import run_f4
from pilot.orchestrator import ficha_gaps_notice as notice
from pilot.orchestrator import t7_entry

SHA = "a" * 40
BLOCK = "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#max_failed_attempts:valor_pendiente"
WARN = "FICHA_INCOMPLETA:SBX-SALY-LOGIN:SBX-SALY-LOGIN-EL-THEME-SELECTOR:rol_no_clasificado"


def _package(tmp_path, screen, gate):
    folder = tmp_path / "pilot/runs/req-990051"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(f"modifica {screen}\n", "utf-8")
    return folder, run_f4(tmp_path, slug=folder.name, decision_gate=gate)["package"]


def test_new_request_document_has_severity_and_blocking(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    monkeypatch.setenv(t7_entry.FICHA_REPORT_DIR_ENV, str(reports))
    folder, package = _package(tmp_path, "SBX-SALY-LOGIN", True)
    t7_entry._ficha_readiness(folder, folder.name, package, SHA)
    doc = json.loads((folder / "ficha_gaps.json").read_text("utf-8"))
    assert BLOCK in doc["blocking"] and WARN not in doc["blocking"]
    assert {g["code"]: g["severity"] for g in doc["gaps"]}[WARN] == "AVISA"
    report = json.loads((reports / (folder.name + ".json")).read_text("utf-8"))
    assert report["blocking"] == doc["blocking"]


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
