#!/usr/bin/env python3
"""CHG-0961: the examiner's reference faces, before its exam is published, the
same deterministic controls the Worker applies to a proposal.

Decision of the owner (14/12/2026, first part of option A of 10/12): an exam
whose reference cannot pass the gates a proposal must pass (T7 reuse, T8 LF
rules; then the per-case derivation and its contract value checks) is only
discovered by the T40 of the registration PR, an hour later, and is retired
and rewritten blind (req1338backend2: REHEARSAL_FAIL:REFERENCE_T7).

Two pieces, both reused as they are, no logic duplicated here:

* the task specification is the route's own registration of the lot template
  (native_lot_registration.lot_context_registration, persist=False: no
  commit, no EKB, no request memory; the EKB and the memory never feed a gate)
  of ``templates/<task>.task.json`` (the template publish_exam already reads)
  on the base the reference is measured against, with the request's
  reuse_assessment.json and the generated lf_rules receipt;
* the gates are exam_rehearsal.reference_gate_detail, the function the T40
  and the Worker's own control (native_run._reuse_gate / _rule_gate) run.

Used by publish_exam.py (before publishing a new exam) and by the T40 of an
exam branch whose task is not registered yet. Nothing here prints exam,
reference or mutant content; the public motive is the text a proposal gets.
"""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import sys
from pathlib import Path

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

PREFIX = "EXAM_REFERENCE_GATE"
SPEC_UNRESOLVED = "SPEC_UNRESOLVED"


class GateSpecUnresolved(RuntimeError):
    """The registration the route would write cannot be simulated (code only)."""


def code_paths(code_root: Path) -> None:
    """The trusted code's flat-import folders (as the Worker and T40 use them)."""
    for sub in ("vendor/programming-agent/src", "pilot/orchestrator", "pilot/worker_v08"):
        path = str(Path(code_root) / sub)
        if path not in sys.path:
            sys.path.insert(0, path)
    root = str(Path(code_root))
    if root not in sys.path:
        sys.path.insert(0, root)


def template_binding(data: Path, request: str, task: str) -> tuple[Path, dict, dict]:
    """(request folder, lot, template) the route registers for ``task``: the
    chain plan binding of its public task, its lots.json row and
    templates/<public task>.task.json, read from the data tree."""
    from pilot.config.project_config import storage_path
    from pilot.orchestrator.lot_recovery import public_task
    try:
        folder = storage_path("requests_root", root=Path(data)) / request
        bound = public_task(Path(data), request, task)
        plan = json.loads((folder / "chain_plan.json").read_text("utf-8"))
        rows = [b for b in plan["bindings"] if isinstance(b, dict) and b.get("task_name") == bound]
        if plan.get("request_id") != request or len(rows) != 1:
            raise GateSpecUnresolved("TEMPLATE_BINDING")
        template_file = folder / "templates" / f"{bound}.task.json"
        if template_file.is_symlink() or not template_file.is_file():
            raise GateSpecUnresolved("TEMPLATE_MISSING")
        template = json.loads(template_file.read_text("utf-8"))
        lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
        found = [lot for lot in lots if isinstance(lot, dict) and lot.get("id") == rows[0].get("lot_id")]
        if len(found) != 1 or not isinstance(template.get("task_spec"), dict):
            raise GateSpecUnresolved("TEMPLATE_BINDING")
    except GateSpecUnresolved:
        raise
    except Exception:
        raise GateSpecUnresolved("TEMPLATE_BINDING") from None
    return folder, found[0], template


def simulated_registration(code_root: Path, data: Path, request: str, task: str,
                           source: Path, base: str, *,
                           project: str | None = None,
                           request_root: Path | None = None) -> tuple[dict, dict[str, bytes]]:
    """(task_spec, generated context) of the registration the route would
    write for ``task`` on ``source`` at commit ``base`` (an ancestor of main,
    as lot_preflight requires). Writes nothing. Raises GateSpecUnresolved
    with the registration's own code. CHG-1146: ``request_root`` is given for
    a remote lot, whose ``source`` is its composed workspace: the route's tree
    with the request's own files."""
    code_paths(code_root)
    import native_lot_registration as nlr
    from pilot.config.project_config import project_ref
    from native_lot_binding import NativeLotBlocked, real_write_paths
    from register_task_context import ContextBlocked
    folder, lot, template = template_binding(data, request, task)
    template = copy.deepcopy(template)
    template["task_spec"]["base_head_sha"] = base
    # CHG-1203: the registration regenerates the pending lot's template with
    # the current generator before registering it (T26, chain_lots.
    # regenerate_template); its patch budget is the generator's rule for the
    # lot (generate_chain.spec_patch_limit), not the value a template stored
    # by an older generator carries.
    import generate_chain
    template["task_spec"]["max_patch_bytes"] = generate_chain.spec_patch_limit(template["task_spec"])
    try:
        paths = real_write_paths(Path(source), lot["area"], lot["write_paths"], lot=lot)
        if sorted(template["task_spec"].get("write_path_patterns") or []) != paths:
            raise GateSpecUnresolved("CP34_SCOPE_MISMATCH")
        # The registration logs its EKB/memory/budget lines on stderr; they
        # are the route's, not this control's (and carry no exam content).
        with contextlib.redirect_stderr(io.StringIO()):
            output, artifacts, _ = nlr.lot_context_registration(
                Path(source), folder, lot, paths, task, template, project or project_ref(),
                ekb_lookup=lambda *_args: None,
                **({} if request_root is None else {"request_root": Path(request_root)}))
    except GateSpecUnresolved:
        raise
    except (NativeLotBlocked, ContextBlocked) as exc:
        raise GateSpecUnresolved(str(exc).split(":", 1)[0] or "REGISTRATION") from None
    except (KeyError, TypeError, ValueError, OSError):
        raise GateSpecUnresolved("REGISTRATION") from None
    spec = output.get("task_spec") if isinstance(output, dict) else None
    if not isinstance(spec, dict):
        raise GateSpecUnresolved("REGISTRATION")
    return spec, artifacts


def write_artifacts(dest: Path, artifacts: dict[str, bytes]) -> None:
    """Lay the generated context over a disposable source copy."""
    for rel, raw in sorted(artifacts.items()):
        if not rel.startswith(".lf/worker-context/") or ".." in Path(rel).parts:
            raise GateSpecUnresolved("CONTEXT_PATH")
        target = Path(dest) / rel
        if target.is_symlink():
            raise GateSpecUnresolved("CONTEXT_PATH")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)


def gate_detail(code_root: Path, source: Path, task_spec: dict, task: str,
                patch: str) -> tuple[str, str] | None:
    """exam_rehearsal.reference_gate_detail with the trusted code of
    ``code_root``: None, or (REFERENCE_T7|REFERENCE_T8, public motive)."""
    code_paths(code_root)
    from exam_rehearsal import reference_gate_detail
    return reference_gate_detail(Path(code_root), Path(source), task_spec, task, patch)


def blocked(code: str, motive: str | None = None) -> str:
    """EXAM_REFERENCE_GATE:<code>[:<motive>] (the examiner's message)."""
    return f"{PREFIX}:{code}" + (f":{motive}" if motive else "")
