"""CHG-1002: the UX stage inside T7 (owner decision 16/12/2026).

T7 calls ``evaluate`` for a NEW request (no stored analysis) once its lots
are planned and before any template, exam or attempt exists. The decision
is ``ux_request.decide`` with the areas of the request's plan: the stage
enters only when the plan has a FRONTEND lot (owner, 16/12/2026, answer 3).

* ``SHADOW`` (today): T7 logs ``T7_UX:`` lines, writes the report for the
  notice step (``ux_notice.py``, which opens the ``UX_REQUEST`` issue for the
  UX routine or leaves the "prototype changed" notice) and goes on exactly as
  before: nothing in the request's files changes.
* ``ENFORCED`` (owner decision 17/12/2026, CHG-1061; only for requests created
  after ``enforced_for_requests_created_after``, earlier ones stay SHADOW): a
  ``REQUIRED`` decision stops the request with the PG-10 packet (class
  ``ESPERANDO_ESPECIFICACION_VISUAL``). The UX routine's PR adds
  ``visual_spec.json`` (CHG-1053: never a ``SOURCE_PIN.json`` entry); the
  ficha's pin covers the spec (``decision_packet.pin_sha256``), so it changes
  and ``t7_pending_reconcile.decision_resume`` resumes the request.

A request with a stored analysis (admitted before) never reaches here: its
receipts replay byte for byte (rule 8, PG-06).

CHG-1004: with a valid spec, the report carries the visual ledger
(``visual_ledger.plan``: one REQ-<screen>-VR-* FRONTEND requirement per visual
requirement code, its content fingerprint against the implemented registry,
and its coverage in the plan). A ``modifica`` request changes something
visual when its plan has a FRONTEND lot and a visual requirement is not
reused as is (its fingerprint differs from the registry's, or the registry
has none yet), or when the spec is missing, invalid or stale.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from pilot.ux import ux_request, visual_ledger, visual_spec

REPORT_DIR_ENV = "LF_UX_REPORT_DIR"
SCHEMA = "SBX_UX_T7_REPORT_V1"
VISUAL_CLASS = "ESPERANDO_ESPECIFICACION_VISUAL"
UNAVAILABLE = "ETAPA_UX_NO_DISPONIBLE"
SPEC_FILE = "visual_spec.json"


def request_kind(raw: bytes | str) -> str:
    """The request's verb: the first word of request.md (implementa|modifica)."""
    text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    words = text.strip().split()
    return words[0].upper() if words else ""


def plan_areas(lots: dict | None) -> list[str]:
    """Areas of the lots the plan opens (none when everything is reused)."""
    rows = (lots or {}).get("lots") or []
    return sorted({str(row.get("area")).upper() for row in rows
                   if isinstance(row, dict) and row.get("area")})


def _read_json(path: Path):
    if path.is_symlink():
        raise ValueError("UX_FICHA_SYMLINK")
    return json.loads(path.read_text("utf-8"))


def ficha_inputs(source: Path) -> tuple[dict, dict | None]:
    """The ficha's contract and, if present, its visual spec (pinned fixture)."""
    contract = _read_json(source / "screen_contract.json")["contract"]
    spec_path = source / SPEC_FILE
    spec = _read_json(spec_path) if spec_path.exists() else None
    return contract, spec


def _has_screens() -> bool:
    """CHG-1325: the active project configures a web component. Without one
    (a product that so far only has its service) no file of a visual spec has
    a place in it, and the spec cannot be validated."""
    from pilot.config import project_config
    try:
        project_config.area_component("FRONTEND", "npm")
    except project_config.ProjectConfigError:
        return False
    return True


def evaluate(slug: str, source: Path, raw: bytes | str, lots: dict | None,
             cfg: dict | None = None, registry: dict | None = None,
             request_created_at: str | None = None) -> dict:
    cfg = cfg or ux_request.config()
    contract, spec = ficha_inputs(source)
    areas = plan_areas(lots)
    kind = request_kind(raw)
    proto = visual_spec.ficha_prototype(contract.get("visual"))
    ledger = None
    # CHG-1325: a plan without screens does not need them; one with a FRONTEND
    # lot in a project without web component still fails here and stops.
    if (proto is not None and isinstance(spec, dict) and ("FRONTEND" in areas or _has_screens())
            and not visual_spec.validate(spec)):
        ledger = visual_ledger.plan(spec, lots, visual_ledger.registry_fingerprints(registry))
    touches = "FRONTEND" in areas and (ledger is None or bool(ledger["changed"]))
    decision = ux_request.decide(request_kind=kind, areas=areas, contract=contract, spec=spec,
                                 touches_visual=touches, cfg=cfg,
                                 request_created_at=request_created_at)
    report = {
        "schema_version": SCHEMA, "status": "OK", "request": slug, "fixture": source.name,
        "screen": (contract.get("metadata") or {}).get("screen_code"),
        "request_kind": kind, "plan_areas": areas,
        "prototype": ({"ref": proto["ref"], "content_sha256": proto["content_sha256"]}
                      if proto else None),
        "visual_spec_sha256": visual_spec.spec_sha256(spec) if isinstance(spec, dict) else None,
        **decision,
    }
    if ledger is not None:
        report["visual_ledger"] = ledger
    if decision["outcome"] == "REQUIRED":
        report["issue"] = ux_request.issue(slug, source.name, contract, decision, cfg=cfg)
    return report


def unavailable(slug: str, exc: BaseException, cfg: dict | None = None,
                request_created_at: str | None = None) -> dict:
    try:
        mode = ux_request.effective_mode(cfg or ux_request.config(), request_created_at)
    except Exception:  # noqa: BLE001 - the report must still be written
        mode = "SHADOW"
    return {"schema_version": SCHEMA, "status": UNAVAILABLE, "request": slug,
            "reason": type(exc).__name__, "mode": mode, "pauses": False, "outcome": None}


def log_lines(report: dict) -> list[str]:
    if report.get("status") != "OK":
        return [f"T7_UX:{UNAVAILABLE}:{report.get('reason')}"]
    lines = [f"T7_UX:{report['outcome']}:{report['reason']}:{report['mode']}"]
    lines += [f"T7_UX_GAP:{gap}" for gap in report.get("gaps") or []]
    if report.get("notice"):
        lines.append(f"T7_UX_AVISO:{report['notice']}")
    if report.get("visual_ledger"):
        lines += visual_ledger.log_lines(report["visual_ledger"])
    if report.get("pauses"):
        lines.append(f"T7_UX_PAUSA:{VISUAL_CLASS}")
    return lines


def decision(screen: str, report: dict) -> dict:
    """The PG-10 decision of a request that waits for its visual spec."""
    gaps = report.get("gaps") or []
    return {
        "code": f"REQUIRES_DECISION:{screen}:VISUAL_SPEC#ETAPA_UX",
        "classification": VISUAL_CLASS,
        "question": ("La pantalla tiene prototipo y su especificación visual no está lista ("
                     + (", ".join(f"`{g}`" for g in gaps) or f"`{report.get('reason')}`")
                     + "). La rutina UX la deriva y abre su PR; ¿se espera esa especificación o el "
                     "owner decide otra cosa?"),
        "options": ["ESPERAR_LA_ESPECIFICACION_VISUAL", "DECISION_DEL_OWNER"],
        "origin": {"ficha_path": SPEC_FILE, "source_refs": []},
        "file": "",
    }


def write_report(report: dict) -> bool:
    out = os.environ.get(REPORT_DIR_ENV)
    if not out:
        return False
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (report["request"] + ".json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8")
    return True
