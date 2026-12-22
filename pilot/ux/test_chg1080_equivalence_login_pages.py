"""CHG-1080: the synthetic login pages of CHG-1000 and main's real login page
(Next dev server) with the repository's visible suite: the gate before
CHG-1080 (main at PRE, without its time cap) and today's give the same
failures, case by case; the helpers, the page built from the suite and how a
race or a hang of the gate of before is handled are in
test_chg1080_gate_speed.py. Split by file so each fits one route-rehearsal
side job (suites-diff); runs only there or with LF_GATE_EQUIVALENCE=1.
"""
from __future__ import annotations

import copy  # noqa: F401
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.ux import suite_page  # noqa: E402
from pilot.ux.test_chg1080_gate_speed import (  # noqa: E402,F401 (fixtures)
    ENABLED, HOME, LOGIN, _built, compare, gates, suite_cases, weak_and_edge)

pytestmark = pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) "
                                                    "o con LF_GATE_EQUIVALENCE=1")




def test_synthetic_login_pages_same_verdicts(gates, tmp_path):
    from pilot.ux.synthetic_rehearsal import FIX, serve
    from pilot.ux.test_chg1076_gate_equivalence import synthetic_suite, weak_cases
    new = gates["new"]
    spec, cases = synthetic_suite()
    cases = [new.check_case(copy.deepcopy(c)) for c in cases + weak_cases(cases)]
    with serve(FIX / "impl_good", new.FRONTEND_PORT, spec["route"]):
        compare("sintetica_fiel", gates, cases, tmp_path)
    with serve(FIX / "impl_old", new.FRONTEND_PORT, spec["route"]):
        result = compare("sintetica_ficha_de_hoy", gates, cases, tmp_path)
    assert result["new"]["failures"]


def test_login_visible_suite_same_verdicts(gates, frontend, tmp_path):  # noqa: F811
    cases = gates["new"].load_suite(ROOT, "frontend/visible-tests")
    compare("login_suite_visible", gates, cases, tmp_path)
