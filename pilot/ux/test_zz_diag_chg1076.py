"""Temporary diagnostic (never merged): failed count = sum of 2**k of failing checks."""
import os, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _a():
    from pilot.worker_v08 import playwright_gate as g
    assert hasattr(g, "SNAPSHOT_JS"), g.__file__


def _b():
    from pilot import pinned_repo
    pinned_repo.show("pilot/worker_v08/playwright_gate.py", "ca73f859c34f091f5a183a5067fead59f0596280")


def _c():
    from playwright.sync_api import sync_playwright
    from pilot.ux import test_chg1075_visual_suite_time as timing
    with sync_playwright() as p:
        timing._browser(p).close()


def _d():
    from pilot.ux import test_chg1076_gate_equivalence as eq
    eq.synthetic_suite()


def _e():
    import importlib.util, tempfile
    from pilot import pinned_repo
    folder = Path(tempfile.mkdtemp()) / "a" / "b"
    folder.mkdir(parents=True)
    (folder / "playwright_gate.py").write_bytes(
        pinned_repo.show("pilot/worker_v08/playwright_gate.py", "ca73f859c34f091f5a183a5067fead59f0596280"))
    spec = importlib.util.spec_from_file_location("pg_pre", folder / "playwright_gate.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)


CHECKS = [_a, _b, _c, _d, _e]
RESULT = {}


@pytest.mark.parametrize("k,i", [(k, i) for k in range(5) for i in range(2 ** k)])
def test_bit(k, i):
    if k not in RESULT:
        try:
            CHECKS[k]()
            RESULT[k] = True
        except BaseException:
            RESULT[k] = False
    assert RESULT[k]
