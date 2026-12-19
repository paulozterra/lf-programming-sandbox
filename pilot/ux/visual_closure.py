"""CHG-1007: the visual ledger at the close of a request, and its H_REPORT section.

When a request whose screen has a prototype reaches CHAIN_COMPLETE, the
closure keeps in state.json (``visual_ledger``, beside the rule ledger of
CHG-0911) one row per visual requirement of the screen's spec:

* ``CUBIERTA:LOTE_CON_PRUEBAS_VISUALES``: an integrated FRONTEND lot ran the
  screen's visual suite (``frontend-visual-suite``, CHG-1006: ENFORCED stage);
* ``SIN_COMPUERTA:SOMBRA``: the FRONTEND lot was integrated without that
  suite (SHADOW stage): only the post-integration review measures it;
* ``PENDIENTE:SIN_LOTE``: no FRONTEND lot of the request built the screen.

and the post-integration UX review: ``PENDIENTE`` with the title of its
``UX_REVIEW`` issue. The UX routine publishes there only the report of
differences (``ux_review.markdown``); what is missing is the input of the
next version of the ficha. The review never stops the close in SHADOW.

Only requests created after ``closure_applies_to_requests_created_after``
(ux_stage_v1.json) whose ficha declares a prototype get one: every other
request, closed or in flight, keeps its state.json and its H_REPORT byte for
byte (PG-06). Division with the auditor: the auditor checks rules, behaviour
and security (RULE:<code>); the UX review only the REQ-<screen>-VR-* rows.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pilot.ux import ux_request, visual_ledger, visual_spec

VERSION = "SBX_VISUAL_CLOSURE_V1"
WITH_GATE = "CUBIERTA:LOTE_CON_PRUEBAS_VISUALES"
SHADOW = "SIN_COMPUERTA:SOMBRA"
NO_LOT = "PENDIENTE:SIN_LOTE"
NO_SPEC = "PENDIENTE:SIN_ESPECIFICACION"
STATES = frozenset({WITH_GATE, SHADOW, NO_LOT})
SHA = re.compile(r"[0-9a-f]{64}\Z")
REQ = re.compile(r"[A-Z][A-Z0-9-]{1,120}-VR-[A-Z0-9-]{1,80}\Z")
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
KEYS = {"schema_version", "request", "fixture", "screen", "spec_sha256", "prototype_content_sha256",
        "state", "requirements", "review"}


def review_title(fixture: str, request: str) -> str:
    # CHG-1072: the review issue's title comes from the single format in ux_stage_v1.json.
    return ux_request.title(ux_request.config(), ux_request.REVIEW_KIND, fixture=fixture, request=request)


def _json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text("utf-8")) if path.is_file() and not path.is_symlink() else None
    except (OSError, ValueError):
        return None


def closing(root: Path, request: str, lots: dict, completed: dict, cfg: dict | None = None) -> dict | None:
    """The closure visual ledger of ``request`` or None (see the module doc)."""
    cfg = cfg or ux_request.config()
    since = cfg.get("closure_applies_to_requests_created_after")
    if not since:
        return None
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=Path(root)) / request
    created = (_json(folder / "request_meta.json") or {}).get("date")
    if not isinstance(created, str) or created <= str(since):
        return None
    from analysis.host.request_catalog import resolve
    _, source = resolve(Path(root), (folder / "request.md").read_bytes())
    contract = (_json(source / "screen_contract.json") or {}).get("contract") or {}
    proto = visual_spec.ficha_prototype(contract.get("visual"))
    if proto is None:
        return None
    spec = _json(source / visual_spec.SPEC_FILE)
    valid = isinstance(spec, dict) and not visual_spec.validate(spec)
    front = [lot for lot in lots.get("lots") or []
             if lot.get("area") == "FRONTEND" and lot.get("lot_kind") != "CHARACTERIZATION"]
    built = [lot for lot in front if lot["id"] in completed]
    gated = False
    for lot in built:
        task = (completed[lot["id"]] or {}).get("task_name")
        template = _json(folder / "templates" / f"{task}.task.json") if isinstance(task, str) else None
        gated = gated or visual_ledger.gated_suite((template or {}).get("task_spec")) is not None
    state = WITH_GATE if gated else SHADOW if built else NO_LOT
    rows = ([{"requirement_code": r["requirement_code"], "content_sha256": r["content_sha256"],
              "criteria": len(r["criteria"]), "state": state}
             for r in visual_spec.requirements(spec)] if valid else [])
    return {"schema_version": VERSION, "request": request, "fixture": source.name,
            "screen": (contract.get("metadata") or {}).get("screen_code"),
            "spec_sha256": visual_spec.spec_sha256(spec) if valid else None,
            "prototype_content_sha256": proto.get("content_sha256"),
            "state": state if valid else NO_SPEC, "requirements": rows,
            "review": {"state": "PENDIENTE", "issue_title": review_title(source.name, request)}}


def valid_snapshot(value) -> bool:
    """A stored closure visual ledger is rendered only when it is well formed."""
    try:
        if not isinstance(value, dict) or set(value) != KEYS or value["schema_version"] != VERSION:
            return False
        if not FIXTURE.fullmatch(value["fixture"]) or not isinstance(value["request"], str):
            return False
        if value["spec_sha256"] is not None and not SHA.fullmatch(value["spec_sha256"]):
            return False
        if not SHA.fullmatch(str(value["prototype_content_sha256"])):
            return False
        if value["state"] not in STATES | {NO_SPEC} or (value["state"] == NO_SPEC) != (value["spec_sha256"] is None):
            return False
        for row in value["requirements"]:
            if (set(row) != {"requirement_code", "content_sha256", "criteria", "state"}
                    or not REQ.fullmatch(row["requirement_code"]) or not SHA.fullmatch(row["content_sha256"])
                    or not isinstance(row["criteria"], int) or row["state"] != value["state"]):
                return False
        review = value["review"]
        return (set(review) == {"state", "issue_title"} and review["state"] == "PENDIENTE"
                and review["issue_title"] == review_title(value["fixture"], value["request"]))
    except (KeyError, TypeError, AttributeError):
        return False


def render_lines(ledger: dict) -> list[str]:
    """The H_REPORT section (after the rule ledger, before the limits)."""
    lines = ["## Revisión UX", "",
             f"Versión: `{ledger['schema_version']}`. Ficha `{ledger['fixture']}`, pantalla "
             f"`{ledger['screen']}`. Estado al cierre: `{ledger['state']}`.",
             f"Especificación visual: `{ledger['spec_sha256'] or 'ausente'}`; prototipo (huella): "
             f"`{ledger['prototype_content_sha256']}`.", ""]
    if ledger["requirements"]:
        lines += ["| Requisito visual | Criterios | Estado |", "|---|---|---|"]
        lines += [f"| {r['requirement_code']} | {r['criteria']} | {r['state']} |" for r in ledger["requirements"]]
        lines.append("")
    lines += [f"Revisión después de integrar: {ledger['review']['state']}. La rutina UX publica solo el informe "
              f"de diferencias en el issue `{ledger['review']['issue_title']}`; lo que falte entra a la siguiente "
              "versión de la ficha. La auditoría mira reglas y comportamiento; esta revisión, solo los requisitos "
              "visuales.", ""]
    return lines


def from_state(state: dict | None) -> dict | None:
    """The stored ledger of a state.json, None when absent; ValueError when malformed."""
    ledger = (state or {}).get("visual_ledger")
    if ledger is not None and not valid_snapshot(ledger):
        raise ValueError("VISUAL_LEDGER_INVALID")
    return ledger
