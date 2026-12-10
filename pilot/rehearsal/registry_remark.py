"""CHG-0922 rehearsal driver: re-mark the side's committed implementation
registry with the side's own implemented_registry.mark_superseded, offline.

The registry entries are what reconstruct() produced on main; the marks
depend only on those entries and on git (each later lot's reuse assessment
at its merge), so stripping every superseded_by and marking again with a
side's code gives the registry that side's governed sync would write, with
no GitHub API. The file is rewritten in the throwaway tree only (the side's
T7 then reads it); the repository is never written.

Usage: python -I registry_remark.py <tree> <out.json>
Facts:
  marks_added     request:lot:rule of each mark the side's code adds
  marks_removed   request:lot:rule of each committed mark the side's code drops
  other_changes   true when anything but superseded_by would change (expected: false)
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path


def _marks(entries: list) -> set[str]:
    out = set()
    for row in entries:
        for mark in row.get("superseded_by") or []:
            out.add(f"{row.get('request')}:{row.get('lot')}:{mark.get('rule_code')}")
    return out


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]).resolve(), Path(argv[1])
    sys.path.insert(0, str(tree))
    from pilot.orchestrator.implemented_registry import mark_superseded, save
    path = tree / "pilot/registry/implemented.json"
    value = json.loads(path.read_text("utf-8"))
    before = copy.deepcopy(value["entries"])
    stripped = [{k: v for k, v in row.items() if k != "superseded_by"} for row in before]
    after = mark_superseded(tree, copy.deepcopy(stripped))
    strip = lambda row: {k: v for k, v in row.items() if k != "superseded_by"}  # noqa: E731
    value["entries"] = after
    save(tree, value)
    facts = {"status": "REMARK_DONE",
             "marks_added": sorted(_marks(after) - _marks(before)),
             "marks_removed": sorted(_marks(before) - _marks(after)),
             "other_changes": (len(after) != len(before)
                               or any(strip(a) != strip(b) for a, b in zip(after, before)))}
    out.write_text(json.dumps(facts, sort_keys=True) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
