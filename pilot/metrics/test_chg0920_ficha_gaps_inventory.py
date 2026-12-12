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


def test_an_unclassified_role_is_described_for_the_owner(tmp_path):
    """CHG-0939: any element whose role is not in the vocabulary yet gets the
    owner-facing wording, in whatever ficha it appears (not tied to a screen)."""
    import shutil
    target = tmp_path / "analysis/fixtures/sbx_any"
    shutil.copytree(ROOT / "analysis/fixtures/sbx_b2b_login", target)
    screen = json.loads((target / "screen_contract.json").read_text("utf-8"))
    stack, changed = [screen], None
    while stack and changed is None:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("elements"), list) and node["elements"] and isinstance(node["elements"][0], dict):
                node["elements"][0]["role"] = "ROL_QUE_EL_VOCABULARIO_NO_TIENE"
                changed = node["elements"][0]["code"]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    assert changed
    (target / "screen_contract.json").write_text(json.dumps(screen), "utf-8")
    rows = [r for f in inv.inventory(tmp_path)["fichas"] for r in f["rows"] if r["missing"] == "rol_no_clasificado"]
    assert [r["element"] for r in rows] == [changed]
    assert rows[0]["what"] == inv.WHAT["rol_no_clasificado"] != ""
