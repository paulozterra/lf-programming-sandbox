"""CHG-1245: the visible suite folder has its own cap; each file keeps 300. No network."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from pilot.worker_v08 import playwright_gate as gate  # noqa: E402

SUITE = "frontend/visible-tests"


def _suite(root: Path, **files: int) -> Path:
    folder = root / SUITE
    folder.mkdir(parents=True)
    for name, n in files.items():
        (folder / f"{name}.json").write_text(json.dumps({"cases": [
            {"id": f"{name}-{i}", "path": "/x", "selector": "h1", "text": "a"} for i in range(n)]}), "utf-8")
    return root


def test_the_folder_admits_450_and_the_time_limit_did_not_move(tmp_path):
    assert (gate.MAX_CASES, gate.MAX_SUITE_CASES, gate.SUITE_BUDGET_SECONDS) == (300, 450, 300)
    assert len(gate.load_suite(_suite(tmp_path, a=300, b=150), SUITE)) == 450


@pytest.mark.parametrize("files, why", [({"a": 300, "b": 151}, "451:450"), ({"a": 301}, "301:300"),
                                        ({"a": 10, "b": 301}, "301:300")])
def test_over_either_cap_is_refused_and_says_which(tmp_path, files, why):   # CHG-1246
    with pytest.raises(gate.BrowserBlocked, match=f"^BROWSER_SUITE_TOO_MANY_CASES:{why}$"):
        gate.load_suite(_suite(tmp_path, **files), SUITE)


def test_the_visual_suite_of_a_ficha_keeps_300(tmp_path):
    source = _suite(tmp_path, a=300, b=301) / SUITE
    ficha = tmp_path / "analysis/fixtures/sbx_x"
    ficha.mkdir(parents=True)
    target = ficha / "visual_tests.json"
    target.write_bytes((source / "a.json").read_bytes())
    assert len(gate.load_suite_file(tmp_path, "analysis/fixtures/sbx_x/visual_tests.json")) == 300
    target.write_bytes((source / "b.json").read_bytes())
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_SUITE_TOO_MANY_CASES:301:300$"):
        gate.load_suite_file(tmp_path, "analysis/fixtures/sbx_x/visual_tests.json")


def test_todays_suite_fits():
    assert 0 < len(gate.load_suite(ROOT, SUITE, gate.GROUP_CASES * gate.MAX_SUITE_GROUPS))
