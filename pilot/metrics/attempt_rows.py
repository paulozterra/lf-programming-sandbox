#!/usr/bin/env python3
"""CHG-1270 (P6 del Harness): una fila por intento de un pedido, con las
columnas de la vara M1 del Harness, solo lectura sobre GitHub.

Proyecta lo que ya mide ``request_timeline.py`` (PRs de cada paso y reservas
del examinador) a filas con los nombres de columna de la tabla de intentos del
Harness (``attempt_no``, ``wall_ms_since_previous_attempt``,
``effect_repeat_of_attempt_id``, ``tokens_in``, ``tokens_out``,
``tokens_source``...), para comparar la ruta con el Harness con la misma vara.

Lo que la ruta no mide se deja en ``None`` con su fuente en ``NOT_REPORTED`` o
``NOT_MEASURED``: nunca se estima. En particular, los carriles nativos
declaran ``tokens: NOT_REPORTED`` en su recibo de costo
(``LF_NATIVE_INCREMENTAL_API_COST_V1``), así que ninguna fila trae tokens.

Qué es un intento aquí: cada PR de un paso de la ruta (los prefijos de rama de
``request_timeline.STAGES``) y cada reserva del examinador en un issue de examen. Un intento
con ``attempt_no`` > 1 repite el mismo paso de la misma tarea, y
``effect_repeat_of_attempt_id`` apunta al intento anterior.

Cada fila lleva el destino del pedido (``pilot/config/destinations.py``). Las
filas solo traen números, nombres de paso y tarea, fechas y códigos: nunca
texto de PRs ni comentarios, así que sirven también para un destino privado.

No escribe en el repo, ni en ninguna base, ni llama a otra cosa que la API de
GitHub en lectura (``gh api``). No está conectado a ningún workflow.

Uso: python3 pilot/metrics/attempt_rows.py req-1571 [--out filas.json] [--md resumen.md]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = "LF_ROUTE_M1_ATTEMPT_ROWS_V1"
TELEMETRY_SOURCE = "GITHUB_OBSERVED"
NOT_REPORTED = "NOT_REPORTED"
NOT_MEASURED = "NOT_MEASURED"
TOKENS_REASON = "NATIVE_COST_RECEIPT_TOKENS_NOT_REPORTED"
PR_OUTCOMES = {"integrado": "MERGED", "cerrado": "CLOSED_UNMERGED", "abierto": "OPEN"}
RESERVATION = "Examinador reserva"
# Columnas de la vara M1 que la ruta no mide hoy: quedan en None.
UNMEASURED = ("worker_ms", "judge_ms", "edge_ms", "harness_overhead_ms",
              "context_bytes_in", "context_reads")
UNREPORTED = ("tokens_in", "tokens_out", "model_calls",
              "judge_tokens_in", "judge_tokens_out", "judge_model_calls")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def destination_of(request: str, *, root: Path = ROOT) -> dict:
    """{id, repo, mode} del destino del pedido, con el validador del puente."""
    dst = _load("lf_route_destinations_m1", Path(root) / "pilot/config/destinations.py")
    name = dst.request_destination(request, root=root)
    item = dst.load(root=root)[name]
    return {"id": name, "repo": item["repo"], "mode": item["mode"]}


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _ms(seconds: float | None) -> int | None:
    return None if seconds is None else int(round(seconds * 1000))


def project(request: str, events: list[dict], destination: dict, now: datetime) -> list[dict]:
    """Filas M1 a partir de los eventos de ``request_timeline.collect``."""
    attempts = [e for e in events
                if e["outcome"] in PR_OUTCOMES or (e["outcome"] == "comentario" and e["stage"] == RESERVATION)]
    attempts.sort(key=lambda e: (e["start"], e["pr"]))
    rows, last = [], {}
    seen: dict[tuple[str, str], int] = {}
    for e in attempts:
        key = (e["task"], e["stage"])
        seen[key] = seen.get(key, 0) + 1
        is_pr = e["outcome"] in PR_OUTCOMES
        kind = "pull_request" if is_pr else "issue_comment"
        attempt_id = f"{request}:{e['task']}:{e['stage']}:{seen[key]}"
        previous = last.get(key)
        rows.append({
            "attempt_id": attempt_id,
            "execution_id": request,
            "destination": destination,
            "task": e["task"],
            "step_id": e["stage"],
            "attempt_no": seen[key],
            "source": {"kind": kind, "number": e["pr"]},
            "outcome": PR_OUTCOMES[e["outcome"]] if is_pr else "RESERVED",
            "step_observed_at": _iso(e["start"]),
            "ended_at": _iso(e["end"]) if is_pr else None,
            "wall_ms": _ms(((e["end"] or now) - e["start"]).total_seconds()) if is_pr else None,
            "wall_ms_since_previous_attempt":
                _ms((e["start"] - previous["start"]).total_seconds()) if previous else None,
            "effect_repeat_of_attempt_id": previous["attempt_id"] if previous else None,
            **{column: None for column in UNREPORTED},
            "tokens_source": NOT_REPORTED,
            "tokens_reason": TOKENS_REASON,
            **{column: None for column in UNMEASURED},
            "unmeasured_source": NOT_MEASURED,
            "telemetry_source": TELEMETRY_SOURCE,
        })
        last[key] = {"attempt_id": attempt_id, "start": e["start"]}
    return rows


def summarize(rows: list[dict]) -> dict:
    """Por paso: intentos, repeticiones, PRs cerrados sin integrar y tiempo."""
    steps: dict[str, dict] = {}
    for r in rows:
        s = steps.setdefault(r["step_id"], {"attempts": 0, "repeats": 0, "closed_unmerged": 0,
                                            "open": 0, "wall_ms": 0})
        s["attempts"] += 1
        s["repeats"] += r["effect_repeat_of_attempt_id"] is not None
        s["closed_unmerged"] += r["outcome"] == "CLOSED_UNMERGED"
        s["open"] += r["outcome"] == "OPEN"
        s["wall_ms"] += r["wall_ms"] or 0
    return {"attempts": len(rows),
            "repeats": sum(s["repeats"] for s in steps.values()),
            "rows_with_tokens": sum(r["tokens_in"] is not None for r in rows),
            "steps": dict(sorted(steps.items()))}


def build(request: str, *, now: datetime | None = None, root: Path = ROOT, collect=None) -> dict:
    if collect is None:
        collect = _load("lf_request_timeline_m1", Path(root) / "pilot/metrics/request_timeline.py").collect
    destination = destination_of(request, root=root)
    _, events = collect(request)
    now = now or datetime.now(timezone.utc)
    rows = project(request, events, destination, now)
    return {"schema_version": SCHEMA_VERSION, "request": request, "measured_at": _iso(now),
            "destination": destination, "telemetry_source": TELEMETRY_SOURCE,
            "summary": summarize(rows), "rows": rows}


def markdown(doc: dict) -> str:
    def minutes(ms: int) -> str:
        m = round(ms / 60000)
        return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m} min"
    s = doc["summary"]
    lines = [f"# Intentos de {doc['request']} (vara M1)", "",
             f"Medido: {doc['measured_at']} · destino: {doc['destination']['id']} · "
             f"intentos: {s['attempts']} · repeticiones: {s['repeats']} · "
             f"filas con tokens: {s['rows_with_tokens']} (tokens: {NOT_REPORTED})", "",
             "| Paso | Intentos | Repeticiones | Cerrados sin integrar | Abiertos | Tiempo con PR abierto |",
             "|---|---|---|---|---|---|"]
    for step, v in s["steps"].items():
        lines.append(f"| {step} | {v['attempts']} | {v['repeats']} | {v['closed_unmerged']} | "
                     f"{v['open']} | {minutes(v['wall_ms']) if v['wall_ms'] else '—'} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("request")
    parser.add_argument("--out")
    parser.add_argument("--md")
    args = parser.parse_args()
    doc = build(args.request)
    text = json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    if args.md:
        Path(args.md).write_text(markdown(doc), encoding="utf-8")
    if not args.out and not args.md:
        print(markdown(doc), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
