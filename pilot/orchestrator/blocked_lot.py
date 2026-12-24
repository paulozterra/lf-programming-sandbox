#!/usr/bin/env python3
"""CHG-0966: a blocked lot of a ``stage: BLOCKED`` request is closed.

Facts (req-1338, 14/12): a request blocked by the owner's decision
(``reason_code: OWNER_DECISION_BLOCKED``, as req-1323) still let the Worker
accept attempts: ``require_task_open`` only looks at the issue and the D22
control, never at the request's own ``state.json``.

``blocked_lot(task)`` answers, from trusted main files only (never proposal
data), whether the lot the task belongs to is one of the ``blocked_lot_ids``
of a request whose ``state.json`` has ``stage: BLOCKED``. A successor task
(lot recovery) is the lot of its original task. A BLOCKED state without a
valid ``blocked_lot_ids`` list closes every lot of the request (fail closed).
Any other stage, or no state yet, is not blocked: nothing changes for them.

``main`` is the Worker's gate (``worker-native.yml``, before attempt
accounting, and the uncharged precheck): it prints the explicit code
``REQUEST_LOT_BLOCKED:<reason_code>`` and exits 1, so the proposal is refused
before any attempt is counted, any exam is decrypted or any command runs.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[1]))

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

# CHG-1211 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
CODE = "REQUEST_LOT_BLOCKED"
NO_LIST = "BLOCKED_LOT_IDS_MISSING"
REQUEST = re.compile(r"req-[1-9][0-9]*\Z")
REASON = re.compile(r"[A-Z0-9_:-]{1,80}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
REPO = route_identity.ROUTE_REPO
KINDS = ("worker", "precheck")
BOT = route_identity.ACTIONS_BOT


class BlockedLotError(ValueError):
    """A fixed machine code; never untrusted text."""


def _json(path: Path):
    if path.is_symlink():
        raise BlockedLotError("BLOCKED_LOT_STATE_UNTRUSTED")
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def lot_of_task(task: str, *, root: Path = ROOT) -> tuple[str, str]:
    """(request, lot_id) of a task, from the trusted chain plan bindings."""
    from pilot.config.project_config import storage_path
    from pilot.orchestrator.lot_recovery import for_successor, variant_binding
    from pilot.orchestrator.request_lifecycle import request_for_task
    request = request_for_task(task, root=root)
    continuation = for_successor(root, task)
    if continuation is not None:
        if continuation.get("request_id") != request or not isinstance(continuation.get("lot_id"), str):
            raise BlockedLotError("BLOCKED_LOT_TASK_UNRESOLVED")
        return request, continuation["lot_id"]
    # CHG-0984: a registration variant belongs to its lot, so a BLOCKED lot
    # closes its variants too.
    variant = variant_binding(root, request, task)
    if variant is not None:
        if not isinstance(variant.get("lot_id"), str):
            raise BlockedLotError("BLOCKED_LOT_TASK_UNRESOLVED")
        return request, variant["lot_id"]
    for path in (storage_path("requests_root", request, "chain_plan.json", root=root),
                 storage_path("chain_plans_root", request + ".json", root=root)):
        plan = _json(path)
        if not isinstance(plan, dict):
            continue
        hits = [b for b in plan.get("bindings") or [] if isinstance(b, dict) and b.get("task_name") == task]
        if len(hits) == 1 and isinstance(hits[0].get("lot_id"), str):
            return request, hits[0]["lot_id"]
    raise BlockedLotError("BLOCKED_LOT_TASK_UNRESOLVED")


def request_blocked(request: str, *, root: Path = ROOT) -> dict | None:
    """The BLOCKED state of a request (reason and blocked lots), or None."""
    from pilot.config.project_config import storage_path
    if not isinstance(request, str) or not REQUEST.fullmatch(request):
        raise BlockedLotError("BLOCKED_LOT_REQUEST_INVALID")
    state = _json(storage_path("requests_root", request, "state.json", root=root))
    if not isinstance(state, dict) or state.get("stage") != "BLOCKED":
        return None
    reason = state.get("reason_code")
    reason = reason if isinstance(reason, str) and REASON.fullmatch(reason) else "UNKNOWN"
    lots = state.get("blocked_lot_ids")
    valid = isinstance(lots, list) and lots and all(isinstance(x, str) for x in lots)
    return {"request": request, "reason_code": reason,
            "blocked_lot_ids": sorted(lots) if valid else None}


def lot_closed(request: str, lot_id: str, *, root: Path = ROOT) -> dict | None:
    """The refusal for one lot of a request, or None when the lot is not blocked."""
    blocked = request_blocked(request, root=root)
    if blocked is None:
        return None
    if blocked["blocked_lot_ids"] is not None and lot_id not in blocked["blocked_lot_ids"]:
        return None
    reason = blocked["reason_code"] if blocked["blocked_lot_ids"] is not None else NO_LIST
    return {"request": request, "lot_id": lot_id, "reason_code": blocked["reason_code"],
            "code": f"{CODE}:{reason}"}


def blocked_lot(task: str, *, root: Path = ROOT) -> dict | None:
    """The refusal for a task whose lot is closed by a BLOCKED request, or None."""
    request, lot_id = lot_of_task(task, root=root)
    found = lot_closed(request, lot_id, root=root)
    return dict(found, task=task) if found else None


def marker(kind: str, task: str, sha: str) -> str:
    return f"<!-- LF_NATIVE_LOT_BLOCKED:{kind}:{task}:{sha} -->"


def notice_body(kind: str, found: dict, sha: str) -> str:
    what = "La prueba previa" if kind == "precheck" else "El intento"
    return (f"{marker(kind, found['task'], sha)}\n"
            f"**Propuesta rechazada sin cobro:** `{found['code']}`.\n\n"
            f"El lote `{found['lot_id']}` (`{found['task']}`) de `{found['request']}` está bloqueado: "
            f"el pedido tiene `stage: BLOCKED` (`{found['reason_code']}`) y "
            + ("su estado no lista los lotes bloqueados, así que todos quedan cerrados. "
               if found["code"].endswith(NO_LIST) else "este lote está entre sus lotes bloqueados. ")
            + f"{what} no se corrió: no se contó ningún intento, no se descifró el examen y no se "
            f"ejecutó ningún comando de la propuesta (`{sha[:12]}`).\n\n"
            "No envíes más propuestas para este lote mientras el pedido siga bloqueado: solo el owner lo reabre.")


def notify(api, kind: str, found: dict, sha: str) -> str:
    """One comment per (kind, task, proposal sha) on the request issue."""
    number = int(found["request"][4:])
    issue = api.api("GET", f"/issues/{number}")
    if not isinstance(issue, dict) or issue.get("state") != "open" or issue.get("pull_request"):
        return "LOT_BLOCKED_NOTICE_ISSUE_NOT_OPEN"
    mark = marker(kind, found["task"], sha)
    if any(mark in str(c.get("body") or "") for c in api.pages(f"/issues/{number}/comments")
           if isinstance(c, dict) and (c.get("user") or {}).get("login") == BOT):
        return "LOT_BLOCKED_NOTICE_ALREADY_PUBLISHED"
    api.api("POST", f"/issues/{number}/comments", {"body": notice_body(kind, found, sha)})
    return "LOT_BLOCKED_NOTICE_PUBLISHED"


def main(argv: list[str] | None = None, *, api=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--sha", default="")
    parser.add_argument("--notify", choices=KINDS)
    args = parser.parse_args(argv)
    if args.notify and not SHA.fullmatch(args.sha):
        print("REQUEST_LOT_BLOCKED_SHA_INVALID", file=sys.stderr)
        return 1
    try:
        found = blocked_lot(args.task, root=args.control.resolve())
    except Exception:
        # Fail closed with a fixed code; the request gate before this step
        # already resolved the task, so this is a route defect, not a lot.
        print("REQUEST_LOT_BLOCKED_UNRESOLVED", file=sys.stderr)
        return 1
    if found is not None:
        notice = None
        if args.notify:
            # The refusal stands whatever happens to the notice (never charged).
            try:
                import os
                from request_failure_notify import Github
                if api is None and os.environ.get("GITHUB_REPOSITORY") != REPO:
                    raise BlockedLotError("LOT_BLOCKED_NOTICE_REPOSITORY_INVALID")
                notice = notify(api or Github(os.environ.get("GH_TOKEN", "")), args.notify, found, args.sha)
            except Exception as exc:
                notice = f"LOT_BLOCKED_NOTICE_FAILED:{type(exc).__name__}"
        print(found["code"], file=sys.stderr)
        print(json.dumps({"status": found["code"], "task": args.task, "request": found["request"],
                          "lot_id": found["lot_id"], "charged": False, "notice": notice}, sort_keys=True))
        return 1
    print("REQUEST_LOT_OPEN_VERIFIED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
