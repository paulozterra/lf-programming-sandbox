"""CHG-1010: a hidden exam is published only once every lot its lot depends on
is integrated in the base the exam is built and rehearsed on.

Until now nothing checked this when publishing: the only guard was implicit,
CP3.6 opens the exam request of a lot with dependencies once they are
integrated (CHG-0454). An exam published earlier is retired by E2 later
(stale_exam.is_stale) after it was already written, rehearsed and merged.

Shared by publish_exam (before anything runs) and the T40 of an exam branch
(pilot/worker_v08/exam_rehearsal.py). Reads the chain plan, lots.json and the
first-parent git history only: never an exam, a reference or an oracle.
A dependency integrated by its registration variant or its recovery
successor counts (stale_exam.dependency_integration).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

CODE = "EXAM_DEPENDENCY_NOT_INTEGRATED"
UNVERIFIED = "EXAM_DEPENDENCY_UNVERIFIED"


class DependencyUnverified(ValueError):
    """The plan or the history cannot prove the dependencies (code only)."""


def _lot_and_bindings(plan_root: Path, request: str, task: str) -> tuple[dict, dict]:
    from pilot.config.project_config import storage_path
    from pilot.orchestrator.lot_recovery import public_task
    try:
        folder = storage_path("requests_root", root=Path(plan_root)) / request
        plan_file, lots_file = folder / "chain_plan.json", folder / "lots.json"
        for file in (plan_file, lots_file):
            if folder.is_symlink() or file.is_symlink() or not file.is_file():
                raise DependencyUnverified(f"{UNVERIFIED}:PLAN")
        lot_task = public_task(Path(plan_root), request, task)
        plan = json.loads(plan_file.read_text("utf-8"))
        bindings = {row["lot_id"]: row["task_name"] for row in plan["bindings"]}
        own = [lot for lot, name in bindings.items() if name == lot_task]
        lots = [row for row in json.loads(lots_file.read_text("utf-8"))["lots"]
                if isinstance(row, dict) and len(own) == 1 and row.get("id") == own[0]]
        if plan.get("request_id") != request or len(lots) != 1:
            raise DependencyUnverified(f"{UNVERIFIED}:PLAN")
    except DependencyUnverified:
        raise
    except Exception:
        raise DependencyUnverified(f"{UNVERIFIED}:PLAN") from None
    return lots[0], bindings


def pending_dependencies(plan_root: Path, request: str, task: str,
                         history_root: Path, rev: str = "HEAD", *,
                         integrated=None) -> list[str]:
    """Lot ids (sorted) the task's lot depends on with no CP3.5 integration
    reachable from ``rev`` in ``history_root``; [] for a lot without
    dependencies. The plan is read from ``plan_root`` (trusted main).
    CHG-1147: a remote lot's caller gives ``integrated(task)``, which asks its
    product (remote_chain.integrated_in). Raises DependencyUnverified when the plan or a full history is missing."""
    from pilot.orchestrator.stale_exam import dependency_integration
    lot, bindings = _lot_and_bindings(plan_root, request, task)
    depends = lot.get("depends_on") or []
    if not isinstance(depends, list) or any(d not in bindings for d in depends):
        raise DependencyUnverified(f"{UNVERIFIED}:PLAN")
    if not depends:
        return []
    shallow = subprocess.run(["git", "-C", str(history_root), "rev-parse", "--is-shallow-repository"],
                             capture_output=True, text=True, timeout=60)
    if shallow.returncode or shallow.stdout.strip() != "false":
        raise DependencyUnverified(f"{UNVERIFIED}:HISTORY")
    if integrated is not None:
        return sorted(d for d in depends if not integrated(bindings[d]))
    return sorted(d for d in depends if dependency_integration(Path(history_root), bindings[d], rev) is None)


def blocked(pending: list[str]) -> str:
    """EXAM_DEPENDENCY_NOT_INTEGRATED:<lot>,<lot> (public: lot ids only)."""
    return f"{CODE}:{','.join(pending)}"
