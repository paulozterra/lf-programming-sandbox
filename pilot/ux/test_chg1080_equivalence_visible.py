"""CHG-1080: the synthetic login pages of CHG-1000 and main's real login page
(Next dev server) with the repository's visible suite: the gate before
CHG-1080 (main at PRE, without its time cap) and today's give the same
failures, case by case; the helpers, the page built from the suite and how a
race or a hang of the gate of before is handled are in
test_chg1080_gate_speed.py. Split by file so each fits one route-rehearsal
side job (suites-diff); runs only there or with LF_GATE_EQUIVALENCE=1.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.ux.test_chg1080_gate_speed import (  # noqa: E402,F401 (fixtures)
    ENABLED, compare, gates)

pytestmark = pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) "
                                                    "o con LF_GATE_EQUIVALENCE=1")


@pytest.fixture(scope="module")
def frontend(gates):
    """main's real login page: the Next dev server, as test_chg1076 serves it."""
    from pilot.config import project_config
    gate = gates["new"]
    web = project_config.area_component("FRONTEND", "npm")
    if not (ROOT / web["root"] / "node_modules").is_dir():
        subprocess.run(["npm", "--prefix", web["root"], "ci", "--no-audit", "--no-fund"], cwd=ROOT,
                       check=True, timeout=300, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    proc = gate._spawn(["npm", "--prefix", web["root"], "run", "dev", "--", "--hostname", "127.0.0.1",
                        "--port", str(gate.FRONTEND_PORT)], ROOT)
    try:
        gate.wait_local(gate.FRONTEND_PORT, proc, name="FRONTEND")
        yield proc
    finally:
        gate._stop(proc)


def test_login_visible_suite_same_verdicts(gates, frontend, tmp_path):
    cases = gates["new"].load_suite(ROOT, "frontend/visible-tests")
    compare("login_suite_visible", gates, cases, tmp_path)
