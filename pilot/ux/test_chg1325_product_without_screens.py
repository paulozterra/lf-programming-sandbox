"""CHG-1325: the UX stage of T7 with a product that has no web component."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pilot.config import project_config as pc  # noqa: E402
from pilot.ux import t7_stage  # noqa: E402

FICHA = ROOT / "analysis/fixtures/sbx_saly_login"
DATE = "2027-01-02T00:00:00Z"   # full, as issue_intake writes it: ENFORCED


def stage(*areas):
    lots = {"lots": [{"id": "L-" + a, "area": a, "requirement_ids": []} for a in areas]}
    return t7_stage.evaluate("req-990032", FICHA, b"implementa x", lots, request_created_at=DATE)


@pytest.fixture
def product(monkeypatch):
    """`saly`, off in the repository, only in memory and with its real profile."""
    monkeypatch.setattr(pc, "_override_project", lambda value, root: pc.load(value, root=root) and value)
    monkeypatch.setenv(pc.ACTIVE_PROJECT_ENV, "saly")


def test_a_plan_without_screens_goes_on(product):
    out = stage("DATA", "BACKEND")
    assert (out["status"], out["outcome"], out["mode"], out["pauses"]) == ("OK", "NOT_APPLICABLE", "ENFORCED", False)


def test_a_plan_with_a_screen_still_stops(product):
    with pytest.raises(pc.ProjectConfigError) as caught:
        stage("BACKEND", "FRONTEND")
    assert t7_stage.unavailable("req-990032", caught.value, request_created_at=DATE)["mode"] == "ENFORCED"


def test_the_sandbox_report_keeps_its_ledger(monkeypatch):
    monkeypatch.delenv(pc.ACTIVE_PROJECT_ENV, raising=False)
    assert "visual_ledger" in stage("BACKEND") and "visual_ledger" in stage("BACKEND", "FRONTEND")
