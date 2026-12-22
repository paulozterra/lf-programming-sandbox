"""CHG-1080: the time band of the Home's visual suite with mutation (294 cases,
on the page built from the suite, pilot/ux/suite_page.py) with 11 ms more per browser call (the examiner's session), in the real
CI. Each budget is a separate test so the rehearsal's failed count gives the
band (CHG-1075): with N budgets failing, the suite took at least the N-th
smallest budget. Only in route-rehearsal (suites-diff) or with
LF_GATE_EQUIVALENCE=1.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.ux.test_chg1080_gate_speed import (  # noqa: E402,F401 (fixtures)
    ENABLED, EXAMINER_MS_PER_CALL, gates, home_time)

pytestmark = pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) "
                                                    "o con LF_GATE_EQUIVALENCE=1")
BUDGETS = (60, 75, 90, 105, 120, 135, 150)


@pytest.mark.parametrize("budget", BUDGETS)
def test_home_suite_time_band_at_the_examiners_latency(gates, tmp_path_factory, budget):
    result = home_time(gates, tmp_path_factory, EXAMINER_MS_PER_CALL)
    assert result["failures"] == [] and result["pending"] == 0 and result["hung"] == []
    assert result["seconds"] < budget, f"GATE_TIME_1080 {result['seconds']:.1f} s >= {budget} s"
