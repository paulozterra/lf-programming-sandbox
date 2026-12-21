"""CHG-1004: the visual requirements of a screen in the plan and the ledger.

Owner decision 16/12/2026: the measurable criteria of the visual spec become
FRONTEND requirements with a content fingerprint (CHG-0978) and enter the
compliance ledger (CHG-0944). The rule ledger is one row per RULE of the
ficha and its A9 requirements carry rule source refs; a visual requirement
has no rule behind it (it comes from the spec, never from a rule), so it gets
this sibling ledger with the same states and the same joins, instead of being
pushed into the pinned A1-A9 analysis:

* ``visual_spec.requirements``: one ``REQ-<screen>-VR-*`` requirement per
  visual requirement code, area FRONTEND, with ``content_sha256``
  (SBX_VISUAL_REQ_CONTENT_V1; criterion ids are not content);
* the implemented registry: ``visual_fingerprints`` of the integrated
  FRONTEND lots (written at integration, CHG-1007); the latest wins;
* the plan: a FRONTEND lot carries every visual requirement of its screen
  (its visible suite ``ux-<ficha>.json`` holds all the GATE criteria, CHG-1006).

Per requirement: ``REUSE_AS_IS`` when the fingerprint equals the registry's
(what did not change is reused), otherwise ``BUILD_NEW`` / ``EXTEND`` (what
changed is reprogrammed). Ledger state: ``CUBIERTA:LOTE`` with a FRONTEND
lot, ``CUBIERTA:REUSO_HUELLA_IGUAL`` without one but with the same
fingerprint, ``PENDIENTE:SIN_LOTE`` otherwise. Without a FRONTEND lot the UX
stage never stops the request (owner, 16/12/2026): a pending row is the
notice's detail, not a decision.
"""
from __future__ import annotations

import json
from pathlib import Path

from pilot.ux import visual_spec

VERSION = "SBX_VISUAL_LEDGER_V1"
LOTE = "CUBIERTA:LOTE"
REUSO = "CUBIERTA:REUSO_HUELLA_IGUAL"
LOTE_Y_REUSO = "CUBIERTA:LOTE_Y_REUSO_HUELLA_IGUAL"
SIN_LOTE = "PENDIENTE:SIN_LOTE"
REGISTRY_KEY = "visual_fingerprints"


def registry_fingerprints(registry: dict | None) -> dict[str, str]:
    """Latest recorded fingerprint of each visual requirement code (entries
    are in integration order; a superseded entry never wins over its
    successor because the successor comes later)."""
    out: dict[str, str] = {}
    for row in (registry or {}).get("entries") or []:
        values = row.get(REGISTRY_KEY) if isinstance(row, dict) else None
        if row.get("area") != "FRONTEND" or not isinstance(values, dict):
            continue
        for code, sha in values.items():
            if isinstance(code, str) and isinstance(sha, str) and visual_spec.SHA256.fullmatch(sha):
                out[code] = sha
    return out


def read_registry(root: Path) -> dict:
    path = Path(root) / "pilot/registry/implemented.json"
    try:
        return json.loads(path.read_text("utf-8")) if path.is_file() and not path.is_symlink() else {}
    except (OSError, ValueError):
        return {}


def plan(spec: dict, lots: dict | None, recorded: dict[str, str]) -> dict:
    front = any(isinstance(row, dict) and str(row.get("area")).upper() == "FRONTEND"
                for row in (lots or {}).get("lots") or [])
    rows = []
    for req in visual_spec.requirements(spec):
        prior = recorded.get(req["requirement_code"])
        same = prior == req["content_sha256"]
        decision = "REUSE_AS_IS" if same else ("EXTEND" if prior else "BUILD_NEW")
        state = (LOTE_Y_REUSO if front and same else LOTE if front
                 else REUSO if same else SIN_LOTE)
        rows.append({"requirement_id": req["id"], "requirement_code": req["requirement_code"],
                     "area": "FRONTEND", "content_sha256": req["content_sha256"],
                     "recorded_sha256": prior, "decision": decision, "state": state,
                     "criteria": len(req["criteria"])})
    return {"version": VERSION, "screen": spec.get("screen"), "front_lot": front,
            "spec_sha256": visual_spec.spec_sha256(spec), "requirements": rows,
            "changed": sorted(r["requirement_code"] for r in rows if r["decision"] != "REUSE_AS_IS"),
            "pending": sorted(r["requirement_code"] for r in rows if r["state"].startswith("PENDIENTE"))}


def log_lines(ledger: dict) -> list[str]:
    return [f"T7_VISUAL_LEDGER:{r['requirement_code']}:{r['state']}:{r['decision']}"
            for r in ledger["requirements"]]


# --- CHG-1007: what an integrated FRONTEND lot recorded --------------------------------

GATE_COMMAND = "frontend-visual-suite"


def gated_suite(task_spec: dict | None) -> str | None:
    """The ficha suite a registered task ran (``frontend-visual-suite``,
    CHG-1006), or None: a lot that never ran the visual gate records nothing,
    so a later request never reuses what was not measured. CHG-1047: a part
    of a split lot that ran only some components (``--elements``) did not
    run the suite either: None (the last part runs it whole)."""
    scope = gate_scope(task_spec)
    return scope["suite"] if scope is not None and scope["elements"] is None else None


def gate_scope(task_spec: dict | None) -> dict | None:
    """CHG-1047: {"suite", "elements", "part_elements"} of the visual gate a
    task runs (elements None: every case), or None without the gate."""
    from pilot.worker_v08.playwright_gate import VISUAL_SUITE_FILE, BrowserBlocked, element_list
    for cmd in (task_spec or {}).get("acceptance_commands") or []:
        argv = cmd.get("argv") if isinstance(cmd, dict) else None
        if cmd.get("name") != GATE_COMMAND or not isinstance(argv, list) or "--suite-file" not in argv:
            continue
        at = argv.index("--suite-file") + 1
        path = argv[at] if at < len(argv) else None
        if not (isinstance(path, str) and VISUAL_SUITE_FILE.fullmatch(path)):
            continue
        found = {}
        for flag in ("--elements", "--part-elements"):
            at = argv.index(flag) + 1 if flag in argv else None
            value = argv[at] if at is not None and at < len(argv) else None
            if at is not None and not isinstance(value, str):
                return None
            try:
                found[flag] = element_list(value)
            except BrowserBlocked:
                return None
        return {"suite": path, "elements": found["--elements"], "part_elements": found["--part-elements"]}
    return None


def recorded_fingerprints(spec: dict | None) -> dict[str, str] | None:
    """{requirement code: content sha256} of a valid spec (what the registry
    keeps as ``visual_fingerprints``), or None."""
    if not isinstance(spec, dict) or visual_spec.validate(spec):
        return None
    return {r["requirement_code"]: r["content_sha256"] for r in visual_spec.requirements(spec)}
