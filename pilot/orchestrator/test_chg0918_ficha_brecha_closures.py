"""CHG-0918 (owner decision): the FICHA_BRECHA closures of the closures
registry point at real published findings, with their own rule, and T7 treats
each one as the ficha says at HEAD: closed while its path is a gap, open again
once the ficha defines it (CHG-0917)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from pilot.orchestrator.reuse_assessment import (
    FICHA_BRECHA, _closures_at, _ficha_gap_open, collect_findings, finding_policy)
from pilot.config.project_config import storage_path

ROOT = Path(__file__).resolve().parents[2]
HEAD = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()


def _rows():
    return {k: v for k, v in _closures_at(ROOT, HEAD).items() if v.get("resolution") == FICHA_BRECHA}


def test_every_ficha_brecha_closure_names_a_published_finding_with_its_rule():
    for finding, row in _rows().items():
        request, fid = finding.split(":", 1)
        report = json.loads((storage_path("requests_root", request, root=ROOT) / "audit" / "report.json")
                            .read_text("utf-8"))
        match = [f for f in report["findings"] if f["id"] == fid]
        assert match and match[0]["code"] == "RULE:" + row["rule_code"], finding


def test_t7_applies_each_closure_as_the_ficha_says_at_head():
    rows = _rows()
    if not rows:
        return
    policy, notes = finding_policy(collect_findings(ROOT, HEAD, "req-999999"),
                                   {r["rule_code"] for r in rows.values()})
    for finding, row in rows.items():
        if _ficha_gap_open(ROOT, HEAD, row["fixture"], row["ficha_path"]):
            assert finding in policy["closed"], finding
            assert f"HALLAZGO_FICHA_BRECHA_NO_REABRE:{finding}:{row['ficha_path']}" in notes
        else:
            assert finding in {d["finding"] for d in policy["open_defects"]}, finding
            assert f"HALLAZGO_FICHA_DEFINIDA_REABRE:{finding}:{row['ficha_path']}" in notes
