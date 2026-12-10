#!/usr/bin/env python3
"""CHG-0915: métrica del control "ficha lista para programar" (modo aviso).

Por pedido: cuántas brechas anotó T7 (``ficha_gaps.json``) y cuántas confirmó o
descartó el owner en ``pilot/registry/ficha_gap_reviews.json``. Con esta cifra
el owner decide si el control pasa a bloqueante (CHG aparte, con su
aprobación). Solo lectura del repo; no consulta GitHub.

Uso: python3 pilot/metrics/ficha_gaps_report.py [--root .] [--md salida.md]
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import re
from pathlib import Path

REVIEWS = Path("pilot/registry/ficha_gap_reviews.json")
REVIEWS_SCHEMA = "LF_FICHA_GAP_REVIEWS_V1"
VERDICTS = ("CONFIRMADA", "DESCARTADA")
SLUG = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


class ReportBlocked(ValueError):
    pass


def reviews(root: Path) -> dict:
    """{(request, gap code): verdict} from the owner's registry."""
    path = root / REVIEWS
    if not path.exists():
        return {}
    data = json.loads(path.read_text("utf-8"))
    if (not isinstance(data, dict) or set(data) != {"schema_version", "reviews"}
            or data["schema_version"] != REVIEWS_SCHEMA or not isinstance(data["reviews"], list)):
        raise ReportBlocked("FICHA_GAP_REVIEWS_INVALID")
    out = {}
    for row in data["reviews"]:
        if (not isinstance(row, dict) or set(row) != {"request", "gap", "verdict", "date", "note"}
                or not isinstance(row["request"], str) or not SLUG.fullmatch(row["request"])
                or not isinstance(row["gap"], str) or not row["gap"].startswith("FICHA_INCOMPLETA:")
                or row["verdict"] not in VERDICTS
                or not isinstance(row["date"], str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["date"])
                or not isinstance(row["note"], str)):
            raise ReportBlocked("FICHA_GAP_REVIEWS_INVALID")
        key = (row["request"], row["gap"])
        if key in out:
            raise ReportBlocked("FICHA_GAP_REVIEWS_DUPLICATE")
        out[key] = row["verdict"]
    return out


def report(root: Path) -> dict:
    from pilot.config.project_config import storage_path
    runs = storage_path("requests_root", root=root)
    verdicts = reviews(root)
    rows = []
    for path in sorted(runs.glob("*/ficha_gaps.json")):
        doc = json.loads(path.read_text("utf-8"))
        request = path.parent.name
        codes = [g.get("code") for g in doc.get("gaps") or [] if isinstance(g, dict)]
        confirmed = sum(1 for c in codes if verdicts.get((request, c)) == "CONFIRMADA")
        discarded = sum(1 for c in codes if verdicts.get((request, c)) == "DESCARTADA")
        rows.append({"request": request, "screen": doc.get("screen"), "mode": doc.get("mode"),
                     "gaps": len(codes), "confirmed": confirmed, "discarded": discarded,
                     "pending_review": len(codes) - confirmed - discarded})
    totals = {k: sum(r[k] for r in rows) for k in ("gaps", "confirmed", "discarded", "pending_review")}
    return {"schema_version": "LF_FICHA_GAPS_METRIC_V1", "requests": rows, "totals": totals}


def markdown(data: dict) -> str:
    lines = ["# Ficha lista para programar: brechas por pedido", "",
             "| Pedido | Pantalla | Modo | Brechas | Confirmadas | Descartadas | Sin revisar |",
             "|---|---|---|---|---|---|---|"]
    for r in data["requests"]:
        lines.append(f"| {r['request']} | {r['screen']} | {r['mode']} | {r['gaps']} | {r['confirmed']} "
                     f"| {r['discarded']} | {r['pending_review']} |")
    t = data["totals"]
    lines.append(f"| **Total** | | | {t['gaps']} | {t['confirmed']} | {t['discarded']} | "
                 f"{t['pending_review']} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--md", type=Path)
    args = parser.parse_args(argv)
    try:
        data = report(args.root.resolve())
    except (ReportBlocked, OSError, ValueError) as exc:
        print("FICHA_GAPS_METRIC_BLOCKED:" + str(exc).split(":", 1)[0])
        return 2
    if args.md:
        args.md.write_text(markdown(data), "utf-8")
    print(json.dumps(data, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
