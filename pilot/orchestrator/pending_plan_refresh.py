#!/usr/bin/env python3
"""T26: refresh the plan of a request's PENDING lots with the current planner/generator.

Before CP3.6 registers a lot it calls ``refresh(root, request, completed)``.
Lots already integrated (``completed``) are never touched. For pending lots:

* project tests affected by the lot's own EXTEND obligations are added to the
  lot's planned write scope (lots.json; state.json ``lots_sha256`` follows);
* every pending task template and the chain plan are regenerated with the
  current generator (e.g. ``lf-python`` acceptance), keeping task identity.

The refreshed files are written into the registration worktree, so they enter
main in the same governed registration PR as the task itself.
"""
from __future__ import annotations
# Resolve the trusted repository package when executed as a script.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import ProjectConfigError, storage_path, storage

import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from affected_tests import with_affected_tests  # noqa: E402
from intake import canonical  # noqa: E402


class PlanRefreshBlocked(ValueError):
    pass


def _read(path: Path) -> dict:
    if not path.is_file() or path.is_symlink():
        raise PlanRefreshBlocked("PLAN_REFRESH_INPUT_MISSING")
    return json.loads(path.read_text("utf-8"))


def registered_pages(root: Path, request: str, lot_id: str) -> tuple[list[str], list[str]] | None:
    """CHG-0979: the write paths of the FRONTEND lot ``lot_id`` re-derived from
    the routes its ficha declares (CHG-0977, ``frontend_routes.lot_pages``)
    on the checkout ``root``: ``(current, derived)``, or None when the lot is
    not a FRONTEND lot of one functional module. Read-only."""
    root = Path(root)
    folder = storage_path("requests_root", root=root) / request
    # A plan without its A9 package (legacy plans) keeps its pages.
    if not all((folder / name).is_file() and not (folder / name).is_symlink()
               for name in ("lots.json", "analysis.json")):
        return None
    lots = _read(folder / "lots.json")
    lot = next((row for row in lots.get("lots", []) if isinstance(row, dict)
                and row.get("id") == lot_id), None)
    if lot is None:
        raise PlanRefreshBlocked("PLAN_REFRESH_LOT_UNKNOWN")
    current = lot.get("write_paths")
    if (lot.get("area") != "FRONTEND" or not isinstance(current, list)
            or any(not isinstance(path, str) for path in current)):
        return None
    from pilot.orchestrator import frontend_routes
    rules = json.loads(frontend_routes.RULES.read_text("utf-8"))["routes"]
    # The functional module T1 planned the lot for: contract_module when the
    # lot reuses a contract, else the one module whose area files (T1's
    # FRONTEND templates, e.g. the lib file) the lot writes.
    module = lot.get("contract_module")
    if not isinstance(module, str) or not module:
        found = set()
        for template in rules["FRONTEND"][1:]:
            head, _, tail = template.partition("{module}")
            pattern = re.compile(re.escape(head) + r"([a-z0-9][a-z0-9-]{0,62})" + re.escape(tail))
            found |= {m.group(1) for path in current if (m := pattern.fullmatch(path))}
        if len(found) != 1:
            return None
        module = found.pop()
    try:
        derived = frontend_routes.lot_pages(
            _read(folder / "analysis.json"), lot.get("requirement_ids") or [],
            rules["FRONTEND"][0].format(module=module), current, root=root)
    except frontend_routes.RouteBlocked as exc:
        raise PlanRefreshBlocked("PLAN_REFRESH_ROUTE_BLOCKED:"
                                 + str(exc).split(":", 1)[0]) from exc
    return sorted(current), derived


def refresh_registered_pages(root: Path, request: str, completed: dict,
                             lot_id: str) -> list[str]:
    """CHG-0979: T26 for a lot that is already registered. Only its FRONTEND
    pages are re-derived from the ficha routes; when they change, the whole
    T26 refresh follows (same task identity, every pending template
    regenerated). Empty when the pages are already the ones the ficha
    declares. The caller proves the lot never ran (CP3.6)."""
    if lot_id in completed:
        raise PlanRefreshBlocked("PLAN_REFRESH_COMPLETED_LOT_CHANGED")
    pages = registered_pages(root, request, lot_id)
    if pages is None or pages[0] == pages[1]:
        return []
    return refresh(root, request, completed, pages={lot_id: pages[1]})


def refresh(root: Path, request: str, completed: dict, *,
            pages: dict[str, list[str]] | None = None) -> list[str]:
    """Return the repository paths rewritten (empty when already current).

    ``pages`` (CHG-0979) replaces the write paths of those pending lots
    before the affected-test step."""
    root = Path(root)
    folder = storage_path("requests_root", root=root) / request
    lots = _read(folder / "lots.json")
    state = _read(folder / "state.json")
    if state.get("lots_sha256") != hashlib.sha256(canonical(lots)).hexdigest():
        raise PlanRefreshBlocked("PLAN_REFRESH_LOTS_SHA_DRIFT")
    done = set(completed)
    pending = {lot["id"] for lot in lots["lots"]} - done
    if set(pages or {}) - pending:
        raise PlanRefreshBlocked("PLAN_REFRESH_COMPLETED_LOT_CHANGED")
    planned = [dict(lot, write_paths=list(pages[lot["id"]]))
               if lot["id"] in (pages or {}) else lot for lot in lots["lots"]]
    refreshed = dict(lots, lots=with_affected_tests(root, request, planned,
                                                    only_ids=pending))
    for before, after in zip(lots["lots"], refreshed["lots"]):
        if before["id"] in done and before != after:
            raise PlanRefreshBlocked("PLAN_REFRESH_COMPLETED_LOT_CHANGED")
    import generate_chain
    drift = {path for proof in completed.values()
             for path in proof.get("expected_files", []) if isinstance(path, str)}
    try:
        result = generate_chain.generate(str(root), request, refreshed,
                                         persist=False, allow_source_drift=drift,
                                         completed=completed)
    except ProjectConfigError:
        raise
    except ValueError as exc:
        raise PlanRefreshBlocked("PLAN_REFRESH_GENERATION_FAILED:"
                                 + str(exc).split(":", 1)[0]) from exc
    bindings = {b["lot_id"]: b for b in result["plan"]["bindings"]}
    writes: dict[str, bytes] = {}
    for lot in refreshed["lots"]:
        if lot["id"] in done:
            continue
        path = bindings[lot["id"]]["template_path"]
        current = root / path
        old = _read(current) if current.exists() else None
        new = result["templates"][path]
        if old is not None and old["task_spec"].get("task_id") != new["task_spec"].get("task_id"):
            raise PlanRefreshBlocked("PLAN_REFRESH_IDENTITY_CHANGED")
        if old != new:
            writes[path] = generate_chain.canonical(new)
    if refreshed != lots:
        writes[f"pilot/runs/{request}/lots.json"] = canonical(refreshed)
        writes[f"pilot/runs/{request}/state.json"] = canonical(
            dict(state, lots_sha256=hashlib.sha256(canonical(refreshed)).hexdigest()))
        # Every committed copy of the chain plan pins lots_sha256 and must follow.
        for plan_rel in (f"pilot/runs/{request}/chain_plan.json",
                         f"pilot/orchestrator/chain_plans/{request}.json"):
            if (root / plan_rel).exists():
                writes[plan_rel] = generate_chain.canonical(result["plan"])
    for path, content in sorted(writes.items()):
        target = root / path
        if target.is_symlink():
            raise PlanRefreshBlocked("PLAN_REFRESH_OUTPUT_SYMLINK")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return sorted(writes)


def split(root: Path, request: str, completed: dict, entry: dict) -> list[str]:
    """CHG-1048: the published plan with one pending lot split again
    (lot_split.add_split, parts after the first at the end of the plan), its
    pending templates and chain plans regenerated with the current generator,
    as ``refresh`` does. Return the repository paths rewritten.

    Never a completed lot or a part (a split is never chained), and every task
    already planned keeps its name: the split lot's task becomes part 1, the
    other parts get new tasks after the last one (PLAN_SPLIT_IDENTITY_CHANGED
    otherwise). The caller (CP3.6) publishes the result as the T26 auxiliary
    plan PR, so it enters main through Policy C and the Train."""
    from pilot.orchestrator import lot_split
    root = Path(root)
    folder = storage_path("requests_root", root=root) / request
    lots = _read(folder / "lots.json")
    state = _read(folder / "state.json")
    if state.get("lots_sha256") != hashlib.sha256(canonical(lots)).hexdigest():
        raise PlanRefreshBlocked("PLAN_REFRESH_LOTS_SHA_DRIFT")
    by_id = {lot["id"]: lot for lot in lots["lots"]}
    target = by_id.get(entry.get("lot_id"))
    # CHG-1049: an entry with "material" marks a lot (a part too) that reads
    # the screen-wide material by exact reference; no lot is added or moved.
    reference = "material" in entry
    if (target is None or entry["lot_id"] in completed
            or (target.get("split_of") and not reference)):
        raise PlanRefreshBlocked("PLAN_SPLIT_LOT_INVALID")
    try:
        split_doc = (lot_split.add_reference(lots, entry) if reference
                     else lot_split.add_split(lots, entry))
    except lot_split.SplitBlocked as exc:
        raise PlanRefreshBlocked("PLAN_SPLIT_INVALID:" + str(exc)) from None
    done = set(completed)
    pending = {lot["id"] for lot in split_doc["lots"]} - done
    refreshed = dict(split_doc, lots=with_affected_tests(root, request, split_doc["lots"],
                                                        only_ids=pending))
    for before in lots["lots"]:
        if before["id"] in done and before not in refreshed["lots"]:
            raise PlanRefreshBlocked("PLAN_REFRESH_COMPLETED_LOT_CHANGED")
    import generate_chain
    drift = {path for proof in completed.values()
             for path in proof.get("expected_files", []) if isinstance(path, str)}
    try:
        result = generate_chain.generate(str(root), request, refreshed,
                                         persist=False, allow_source_drift=drift,
                                         completed=completed)
    except ProjectConfigError:
        raise
    except ValueError as exc:
        raise PlanRefreshBlocked("PLAN_REFRESH_GENERATION_FAILED:"
                                 + str(exc).split(":", 1)[0]) from None
    stored = storage_path("chain_plans_root", root=root) / (request + ".json")
    published = folder / "chain_plan.json"
    old_plan = _read(published if published.is_file() else stored)
    before = {b["lot_id"]: b["task_name"] for b in old_plan["bindings"]}
    after = {b["lot_id"]: b["task_name"] for b in result["plan"]["bindings"]}
    renamed = dict(before)
    if not reference:
        first = lot_split.part_id(entry["lot_id"], 1)
        renamed = {**before, first: before.get(entry["lot_id"])}
        renamed.pop(entry["lot_id"], None)
    if any(after.get(lot_id) != task for lot_id, task in renamed.items()):
        raise PlanRefreshBlocked("PLAN_SPLIT_IDENTITY_CHANGED")
    if lot_split.task_name_collision(list(after.values())) is not None:
        raise PlanRefreshBlocked("PLAN_SPLIT_TASK_NAME_AMBIGUOUS")
    writes: dict[str, bytes] = {}
    for lot in refreshed["lots"]:
        if lot["id"] in done:
            continue
        binding = next(b for b in result["plan"]["bindings"] if b["lot_id"] == lot["id"])
        path = binding["template_path"]
        current = root / path
        old = _read(current) if current.exists() else None
        new = result["templates"][path]
        if old is not None and old["task_spec"].get("task_id") != new["task_spec"].get("task_id"):
            raise PlanRefreshBlocked("PLAN_REFRESH_IDENTITY_CHANGED")
        if old != new:
            writes[path] = generate_chain.canonical(new)
    writes[f"pilot/runs/{request}/lots.json"] = canonical(refreshed)
    writes[f"pilot/runs/{request}/state.json"] = canonical(
        dict(state, lots_sha256=hashlib.sha256(canonical(refreshed)).hexdigest(),
             **({"lot_count": len(refreshed["lots"])} if "lot_count" in state else {})))
    for plan_rel in (f"pilot/runs/{request}/chain_plan.json",
                     f"pilot/orchestrator/chain_plans/{request}.json"):
        if (root / plan_rel).exists():
            writes[plan_rel] = generate_chain.canonical(result["plan"])
    for path, content in sorted(writes.items()):
        target_path = root / path
        if target_path.is_symlink():
            raise PlanRefreshBlocked("PLAN_REFRESH_OUTPUT_SYMLINK")
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(content)
    return sorted(writes)
