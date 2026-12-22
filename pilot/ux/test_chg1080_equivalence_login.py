"""CHG-1080: the login's visual suite (178 cases, with filled fields and mocked
answers) on a correct and on a defective page: the gate before CHG-1080 (main
at PRE, without its time cap) and today's give the same failures, case by
case; the helpers, the page built from the suite and how a race or a hang of
the gate of before is handled are in test_chg1080_gate_speed.py. Split by file
so each fits one route-rehearsal side job (suites-diff); runs only there or
with LF_GATE_EQUIVALENCE=1.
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


def correct(gates, rel, name, tmp_path):
    new = gates["new"]
    cases = suite_cases(new, rel)
    extra = weak_and_edge(new, cases)
    with suite_page.serve(new.FRONTEND_PORT, _built(rel)):
        result = compare(f"{name}_correcta", gates, cases + extra, tmp_path)
    codes = {f[0]: f[4].split(":")[0] for f in result["new"]["failures"]}
    # every case of the suite passes and discriminates; every weak one is rejected
    assert codes == {c["id"]: ("BROWSER_CASE_NOT_MUTABLE" if c["id"].startswith("weak-not-mutable")
                               else "BROWSER_CASE_NOT_DISCRIMINATING")
                     for c in extra if c["id"].startswith("weak-")}
    stats = result["new"]["stats"]
    assert stats["mutations_one_call"] > stats["mutations_before"]
    assert stats["base_before"] >= sum(1 for c in extra if c["id"].startswith("edge-"))


def defective(gates, rel, name, tmp_path):
    new = gates["new"]
    cases = suite_cases(new, rel)
    with suite_page.serve(new.FRONTEND_PORT, _built(rel, broken=True)):
        result = compare(f"{name}_defectuosa", gates, cases, tmp_path, timeout_ms=5000)
    assert len({f[0] for f in result["new"]["failures"]}) >= 10
    assert any(f[1] == "visible" for f in result["new"]["failures"])


def test_login_correct_page_same_verdicts(gates, tmp_path):
    correct(gates, LOGIN, "login", tmp_path)


def test_login_defective_page_same_verdicts(gates, tmp_path):
    defective(gates, LOGIN, "login", tmp_path)
