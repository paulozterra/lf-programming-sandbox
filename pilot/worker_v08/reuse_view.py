"""CHG-1021: the lot's view of the request's T7 report, when the context does not fit.

The T7 report (pilot/runs/<request>/reuse_assessment.json) covers every lot of a
request: every obligation of every rule, with the existing files each one cites.
generate_chain lists it in the context of every lot of a request that has one,
so the Worker reads it whole in each lot. In a "modifica" request on a screen
that already has code, it grows with the request, not with the lot: req-1426
(56 441 B, 43 obligations, 17 KB of them citing existing files) against 17 KB in
req-1338, before the screen had code.

When a lot's context does not fit max_context_bytes, the registration
(native_lot_registration.lot_context_registration) can register the lot with
this view instead of the whole report:

  * the report's own fields (policies) as they are;
  * every obligation of the lot's own rules, whole and in the report's order;
  * for each other obligation that cites a file the lot still reads, its rule,
    its decision and those paths (no evidence, no endpoints), so the lot knows
    why that file is in its context and that it must not touch it;
  * the report's path and sha256, so every control finds the report itself.

What the controls read does not change: the T7 gate of the Worker
(native_run._reuse_gate), the examiner's T40 reference control (through the same
gate), the T37 replay (route_tool_defect) and the registration's reutilizar.md
still read the whole report from the tree. report_refs() returns its path, from
the context directly or through the view, after checking that the report in the
tree is exactly the one the view was cut from. Only the bytes the model reads
change. Never reads an exam.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath

SCHEMA = "LF_LOT_REUSE_VIEW_V1"
REPORT_SCHEMA = "T7_REUSE_ASSESSMENT_V1"
FILE = "reutilizacion_lote.json"
REASON = "CONTEXT_BUDGET"
REPORT = re.compile(r"pilot/runs/[a-z][a-z0-9_-]{0,63}/reuse_assessment[.]json\Z")
VIEW = re.compile(r"\.lf/worker-context/[A-Za-z0-9][A-Za-z0-9_-]{0,79}/reutilizacion_lote[.]json\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
CODE = "REUTILIZACION_INDETERMINADA"


class ReuseViewInvalid(ValueError):
    pass


def _fail(detail: str) -> None:
    raise ReuseViewInvalid(f"{CODE}:VISTA_LOTE_{detail}")


def view_path(task_name: str) -> str:
    return f".lf/worker-context/{task_name}/{FILE}"


def build(report_rel: str, report_bytes: bytes, requirement_ids, context_paths) -> bytes:
    """The view of the lot whose rules are requirement_ids and whose context
    (without the report) is context_paths. Deterministic: same inputs, same bytes."""
    if not isinstance(report_rel, str) or not REPORT.fullmatch(report_rel):
        _fail("INFORME_NO_RECONOCIDO")
    try:
        document = json.loads(report_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _fail("INFORME_ILEGIBLE")
    if (not isinstance(document, dict) or document.get("schema_version") != REPORT_SCHEMA
            or not isinstance(document.get("obligations"), list)):
        _fail("INFORME_ILEGIBLE")
    own = {r for r in requirement_ids or [] if isinstance(r, str)}
    reads = {p for p in context_paths or [] if isinstance(p, str)}
    obligations, grouped, omitted = [], {}, 0
    for row in document["obligations"]:
        if not isinstance(row, dict) or not isinstance(row.get("reuse_context", []), list):
            _fail("INFORME_ILEGIBLE")
        if row.get("requirement_id") in own:
            obligations.append(row)
            continue
        omitted += 1
        cited = tuple(sorted({ref.get("path") for ref in row.get("reuse_context", [])
                              if isinstance(ref, dict) and ref.get("path") in reads}))
        if cited:
            grouped.setdefault((str(row.get("decision")), cited), set()).add(
                str(row.get("requirement_id")))
    # Other lots' rules that cite a file this lot reads, grouped by decision
    # and files: why the file is in the context, not what those rules ask.
    references = [{"decision": decision, "paths": list(cited), "requirement_ids": sorted(ids)}
                  for (decision, cited), ids in sorted(grouped.items())]
    view = {
        "schema_version": SCHEMA,
        "reason": REASON,
        "source_report": report_rel,
        "source_report_sha256": hashlib.sha256(report_bytes).hexdigest(),
        "requirement_ids": sorted(own),
        "report_fields": {k: v for k, v in document.items() if k != "obligations"},
        "obligations": obligations,
        "other_lots_context_references": references,
        "other_lots_obligations_omitted": omitted,
        "note": ("Vista del informe T7 del pedido para este lote: sus reglas completas y, de las"
                 " demás, solo las que citan un archivo que este lote lee. Esos archivos son"
                 " contexto protegido. Los controles leen el informe completo."),
    }
    return (json.dumps(view, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n").encode("utf-8")


def _safe(rel: str) -> str:
    pure = PurePosixPath(rel)
    if pure.is_absolute() or ".." in pure.parts:
        _fail("RUTA_INVALIDA")
    return rel


def report_refs(context_patterns, source: Path) -> list[str]:
    """The request report(s) a lot's controls read: listed in its context, or
    cited by its view (only if the report in ``source`` is the one the view was
    cut from). Same list as before for every lot registered without a view."""
    patterns = [p for p in context_patterns or [] if isinstance(p, str)]
    direct = [p for p in patterns if REPORT.fullmatch(p)]
    views = [p for p in patterns if VIEW.fullmatch(p)]
    if not views:
        return direct
    if direct or len(views) != 1:
        _fail("AMBIGUA")
    file = Path(source) / _safe(views[0])
    if file.is_symlink() or not file.is_file():
        _fail("AUSENTE")
    try:
        view = json.loads(file.read_text("utf-8"))
    except (UnicodeDecodeError, ValueError, OSError):
        _fail("ILEGIBLE")
    if not isinstance(view, dict):
        _fail("ILEGIBLE")
    report, sha = view.get("source_report"), view.get("source_report_sha256")
    if (view.get("schema_version") != SCHEMA or not isinstance(report, str)
            or not REPORT.fullmatch(report) or not isinstance(sha, str) or not SHA64.fullmatch(sha)):
        _fail("ILEGIBLE")
    target = Path(source) / _safe(report)
    if target.is_symlink() or not target.is_file():
        _fail("INFORME_AUSENTE")
    if hashlib.sha256(target.read_bytes()).hexdigest() != sha:
        _fail("INFORME_DISTINTO")
    return [report]


def stored_requirements(raw: bytes) -> list[str] | None:
    """The lot rules a stored view was cut for (T4 replay); None if unreadable."""
    try:
        view = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(view, dict):
        return None
    ids = view.get("requirement_ids")
    if view.get("schema_version") != SCHEMA or not isinstance(ids, list) \
            or not all(isinstance(r, str) for r in ids):
        return None
    return ids
