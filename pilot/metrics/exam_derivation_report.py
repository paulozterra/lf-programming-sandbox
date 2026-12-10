#!/usr/bin/env python3
"""CHG-0916 (part B, rule 8): the exams published before per-case derivation.

    python3 pilot/metrics/exam_derivation_report.py [--root .] [--format json|md]

Every exam published before CHG-0916 stays valid ("legado sin derivación"):
pilot/registry/exam_derivation_legacy.json freezes that list (task, request,
holdout_sha256), built from the public claude_meta files and holdout names;
nothing is decrypted (rule 4). An exam published later must carry its
derivation (publish_exam blocks otherwise), so it is never legacy.

For each legacy exam the report says whether its lot's area has ficha gaps
(proposal 2 of the design: such a lot is the one where a failure may come from
the ficha, for the owner to decide whether to use the withdrawal path, part D).
Proposal 3 (re-examining open legacy lots with gaps before their next attempt)
is the owner's decision and is not done here.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "LF_EXAM_DERIVATION_LEGACY_V1"
REPORT = "LF_EXAM_DERIVATION_REPORT_V1"
REGISTRY = "pilot/registry/exam_derivation_legacy.json"


def legacy(root: Path) -> list[dict]:
    data = json.loads((root / REGISTRY).read_text("utf-8"))
    rows = data.get("exams") if isinstance(data, dict) else None
    if data.get("schema_version") != SCHEMA or not isinstance(rows, list):
        raise ValueError("EXAM_DERIVATION_LEGACY_INVALID")
    tasks = [row.get("task") for row in rows]
    if len(tasks) != len(set(tasks)) or not all(isinstance(t, str) and t for t in tasks):
        raise ValueError("EXAM_DERIVATION_LEGACY_INVALID")
    return rows


def _area_gaps(root: Path, request: str | None, task: str) -> tuple[str | None, int | None]:
    """(lot area, gaps of the ficha in that area), or (None, None) when the
    request has no planned lot or no ficha."""
    sys.path[:0] = [p for p in (str(root), str(root / "pilot/worker_v08")) if p not in sys.path]
    import exam_derivation as ed
    from pilot.config.project_config import storage_path
    if not request:
        return None, None
    folder = storage_path("requests_root", root=root) / request
    template = folder / "templates" / (task + ".task.json")
    try:
        lot = ed.lot_for_task(root, request, json.loads(template.read_text("utf-8"))["task_spec"])
        context = ed.request_context(root, request, lot.get("area"))
    except Exception:
        return None, None
    return lot.get("area"), (len(context["gaps"]) if context["contract"] is not None else None)


def report(root: Path) -> dict:
    rows = []
    for exam in sorted(legacy(root), key=lambda r: r["task"]):
        area, gaps = _area_gaps(root, exam.get("request"), exam["task"])
        rows.append({"task": exam["task"], "request": exam.get("request"), "area": area,
                     "area_gaps": gaps, "status": "LEGADO_SIN_DERIVACION",
                     "review": bool(gaps)})
    return {"schema_version": REPORT, "legacy": len(rows),
            "legacy_with_area_gaps": sum(1 for r in rows if r["review"]), "exams": rows}


def markdown(value: dict) -> str:
    lines = ["# Exámenes legados sin derivación (CHG-0916)", "",
             f"Legados: {value['legacy']}. Con brechas de la ficha en el área del lote: "
             f"{value['legacy_with_area_gaps']}.", "",
             "| Tarea | Pedido | Área | Brechas del área | A revisar |", "|---|---|---|---|---|"]
    for r in value["exams"]:
        lines.append(f"| `{r['task']}` | {r['request'] or '—'} | {r['area'] or '—'} | "
                     f"{'—' if r['area_gaps'] is None else r['area_gaps']} | {'sí' if r['review'] else 'no'} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--format", choices=("json", "md"), default="md")
    args = parser.parse_args(argv)
    value = report(args.root.resolve())
    print(json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) if args.format == "json"
          else markdown(value), end="" if args.format == "md" else "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
