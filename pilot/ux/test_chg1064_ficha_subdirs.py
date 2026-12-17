"""CHG-1064: a ficha folder may hold a ``mockups/`` subfolder (CHG-1062).

The readers that walk a ficha folder read only the files they name; a
subfolder of prototype captures must change nothing they read. The copies are
built in tmp_path from the live ficha; the repository is never changed.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from analysis.host.fixture_readback_host import FixtureHost
from pilot.metrics import ficha_gaps_inventory as inv

ROOT = Path(__file__).resolve().parents[2]
FICHA = "sbx_saly_login"
REQUEST = "modifica SBX-SALY-LOGIN"
PNG = bytes.fromhex("89504e470d0a1a0a")  # header only: no reader may open it


def copy_ficha(root: Path, mockups: bool) -> Path:
    folder = root / "analysis/fixtures" / FICHA
    shutil.copytree(ROOT / "analysis/fixtures" / FICHA, folder,
                    ignore=shutil.ignore_patterns("mockups"))
    if mockups:
        sub = folder / "mockups"
        (sub / "nested").mkdir(parents=True)
        (sub / "desktop-light.png").write_bytes(PNG)
        (sub / "nested" / "mobile-dark.png").write_bytes(PNG)
        (sub / "index.json").write_text(json.dumps({"format": "SBX_PROTOTYPE_MOCKUPS_V1"}), "utf-8")
    return folder


def test_fixture_host_reads_the_same_with_a_mockups_subfolder(tmp_path):
    plain = FixtureHost(copy_ficha(tmp_path / "a", False)).read_all(REQUEST)
    with_sub = FixtureHost(copy_ficha(tmp_path / "b", True)).read_all(REQUEST)
    assert json.dumps(with_sub, sort_keys=True, default=str) == json.dumps(plain, sort_keys=True, default=str)


def test_gaps_inventory_is_the_same_with_a_mockups_subfolder(tmp_path):
    copy_ficha(tmp_path / "a", False)
    copy_ficha(tmp_path / "b", True)
    assert inv.inventory(tmp_path / "b") == inv.inventory(tmp_path / "a")
