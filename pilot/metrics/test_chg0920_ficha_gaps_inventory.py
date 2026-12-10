"""CHG-0920 (part E of "ficha lista para programar"): the committed inventory
of the gaps of every sandbox ficha is current and deterministic. A report for
the owner; it corrects nothing."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pilot/metrics"))
import ficha_gaps_inventory as inv  # noqa: E402


def test_the_committed_inventory_is_current():
    done = subprocess.run([sys.executable, str(ROOT / "pilot/metrics/ficha_gaps_inventory.py"), "--check"],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout
    assert done.stdout.strip() == "FICHA_GAPS_INVENTORY_CURRENT"


def test_it_covers_every_ficha_and_is_deterministic():
    data = inv.inventory()
    fichas = sorted(p.name for p in (ROOT / "analysis/fixtures").glob("sbx_*") if p.is_dir())
    assert [Path(f["fixture"]).name for f in data["fichas"]] == fichas
    assert data["total_gaps"] == sum(f["gaps"] for f in data["fichas"]) == sum(len(f["rows"]) for f in data["fichas"])
    assert inv.render() == inv.render()
    for f in data["fichas"]:
        for row in f["rows"]:
            assert row["path"].startswith("ficha:") and row["what"], row


def test_the_report_lists_each_gap_once_in_the_markdown():
    data = inv.inventory()
    text = inv.markdown(data)
    for f in data["fichas"]:
        assert text.count(f"## `{f['fixture']}`") == 1
        for row in f["rows"]:
            assert f"`{row['path']}`" in text
    assert json.loads(inv.render()["evidence/ficha_gaps/inventory.json"]) == data
