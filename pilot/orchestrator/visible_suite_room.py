"""CHG-1246: does the visible suite have room for the cases a plan must add?

The browser gate caps the cases of one file (MAX_CASES) and of all the groups
of the suite folder (MAX_SUITE_GROUPS * GROUP_CASES), and a FRONTEND
characterization lot must write at least one case per rule it pins
(characterization_covers). When both cannot hold, no solution of the lot
exists: req1729frontend1 spent its whole exam budget finding that out. T7 says
it at planning time instead, in the log and in the notice of the lots that
will not go through (context_fit_notice). Warning only: nothing stops here.

It also warns before the time runs out: the Worker runs the suite twice (the
proposal and the reference) and the exam must fit in 32 of its 35 minutes
(publish_exam.time_budget), so visible plus hidden in 16. With the slowest pace
seen in CI (0.8 s per case of the Home, 176 s for the 291 cases of 31/12/2026)
and 5 minutes for everything else, about 880 cases fit.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

from pathlib import Path

FULL = "SUITE_VISIBLE_SIN_LUGAR"
SLOW = "SUITE_VISIBLE_SIN_TIEMPO"
TIME_CASES = 800


def rows(root: Path, lots: dict) -> list[dict]:
    """One row per FRONTEND characterization lot, in plan order: the cases the
    suite would have with the fewest this lot can add, over the ones before it."""
    pinned = [(lot, len(lot.get("characterized_requirement_ids") or []))
              for lot in lots.get("lots", [])
              if lot.get("lot_kind") == "CHARACTERIZATION" and lot.get("area") == "FRONTEND"]
    if not pinned:
        return []
    from pilot.orchestrator import generate_chain
    from pilot.worker_v08 import playwright_gate as gate
    suite = generate_chain._visible_suite_root()
    if suite is None:
        return []
    cap = gate.MAX_SUITE_GROUPS * gate.GROUP_CASES
    total, out = len(gate.load_suite(Path(root), suite, cap)), []
    for lot, least in pinned:
        total += least
        # The cap that is broken: the lot's own file, or the whole folder.
        cases, limit, why = ((least, gate.MAX_CASES, FULL) if least > gate.MAX_CASES
                             else (total, cap, FULL) if total > cap
                             else (total, TIME_CASES, SLOW if total > TIME_CASES else None))
        out.append({"lot_id": lot["id"], "area": "FRONTEND", "cases": cases, "cap": limit,
                    "why": why, "fits": why is None})
    return out


def line(row: dict) -> str:
    return (f"T7_VISIBLE_SUITE:{row['lot_id']}:{row['cases']}/{row['cap']}:"
            + (row["why"] or "CABE"))


def notice_rows(found: list[dict]) -> list[dict]:
    """The lots without room, in the shape context_fit_notice.write reports."""
    return [{"lot_id": r["lot_id"], "task": r["lot_id"], "area": r["area"], "verdict": "UNMEASURED",
             "exactness": "EXACT", "reason": f"{r['why']}:{r['cases']}_de_{r['cap']}"}
            for r in found if not r["fits"]]
