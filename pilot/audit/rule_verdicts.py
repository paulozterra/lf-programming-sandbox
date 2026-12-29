#!/usr/bin/env python3
"""CHG-1127: reglas cumplidas y no cumplidas, por regla, después de programar.

La auditoría ya escribe una tarea ``RULE:<código>`` por regla con un motivo que
empieza con ``CUMPLE`` / ``CUMPLE parcial`` / ``INCUMPLE: ver <hallazgo>``
(AUDITOR.md §3). Este módulo solo lee lo que ya existe y lo junta en una tabla:

* el veredicto, sacado del inicio del motivo (no se agrega ningún campo al
  formato de la skill);
* las reglas del libro de reglas del pedido (``state.json`` → ``rule_ledger``)
  que la auditoría no evaluó, p. ej. las diferidas por el owner;
* el código leído y las pruebas medidas en la auditoría (``evidence_catalog``),
  los casos del examen oculto de cada lote y los hallazgos de la regla;
* a quién vuelve cada hallazgo: un ``DEFECT`` a Programación, un
  ``GOVERNANCE_GAP`` (brecha o contradicción de la ficha) a Análisis y al
  equipo funcional;
* el código y la versión de la regla oficial, si la ficha los declara en
  ``analysis/official_rule_refs/<ficha>.json`` (solo código y número de versión,
  nunca su texto).

Los controles (``checks``) son avisos: ``validate_report.py`` los muestra y solo
los vuelve errores con ``--strict-rule-verdicts`` (regla 8: lo nuevo va al lado
hasta ensayarlo). Stdlib, solo lectura.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
REFS_DIR = "analysis/official_rule_refs"
REFS_SCHEMA = "SBX_OFFICIAL_RULE_REFS_V1"
NO_OFFICIAL = "SIN_REGLA_OFICIAL"

CUMPLE, PARCIAL, INCUMPLE = "CUMPLE", "CUMPLE_PARCIAL", "INCUMPLE"
DIFERIDA, NO_EVALUADA, SIN_FORMATO = "DIFERIDA", "NO_EVALUADA", "SIN_FORMATO"
LABELS = {CUMPLE: "Cumple", PARCIAL: "Cumple parcial", INCUMPLE: "Incumple",
          DIFERIDA: "Diferida", NO_EVALUADA: "No evaluada", SIN_FORMATO: "Sin veredicto"}
ORDER = (INCUMPLE, PARCIAL, SIN_FORMATO, NO_EVALUADA, DIFERIDA, CUMPLE)

# Motivo con el formato de AUDITOR.md §3: el veredicto y luego dos puntos.
_FORMATTED = re.compile(r"(INCUMPLE|CUMPLE parcial|CUMPLE|DIFERIDA|NO_EVALUADA):")
_LENIENT = (("INCUMPLE", INCUMPLE), ("CUMPLE parcial", PARCIAL), ("CUMPLE", CUMPLE),
            ("DIFERIDA", DIFERIDA), ("NO_EVALUADA", NO_EVALUADA))
_BY_TOKEN = {"INCUMPLE": INCUMPLE, "CUMPLE parcial": PARCIAL, "CUMPLE": CUMPLE,
             "DIFERIDA": DIFERIDA, "NO_EVALUADA": NO_EVALUADA}
OFFICIAL_CODE = re.compile(r"[A-Z][A-Z0-9]{1,15}(-[A-Z0-9]{1,32}){1,4}\Z")
RULE_CODE = re.compile(r"SBX-[A-Z0-9][A-Z0-9_-]{0,127}\Z")
FIXTURE = re.compile(r"sbx_[a-z0-9_]{1,64}\Z")
FINDING_MENTION = re.compile(r"\bF-[A-Z0-9][A-Z0-9_-]{0,127}")

RETURN_TO = {"DEFECT": "Programación", "GOVERNANCE_GAP": "Análisis / equipo funcional",
             "OPTIMIZATION": "Programación (mejora)"}


def parse_verdict(task: dict) -> tuple[str, bool]:
    """(veredicto, con_formato). El motivo manda; una tarea no ejecutada sin
    veredicto en el motivo es NO_EVALUADA."""
    reason = str(task.get("reason") or "").strip()
    match = _FORMATTED.match(reason)
    if match:
        return _BY_TOKEN[match.group(1)], True
    for token, verdict in _LENIENT:
        if reason.startswith(token):
            return verdict, False
    if task.get("status") in ("NOT_APPLICABLE", "NOT_EXECUTED", "BLOCKED"):
        return NO_EVALUADA, bool(reason)
    return SIN_FORMATO, False


def _read(path: Path):
    try:
        return json.loads(path.read_text("utf-8")) if path.is_file() and not path.is_symlink() else None
    except (OSError, ValueError):
        return None


def validate_refs(doc) -> list[str]:
    """Forma de analysis/official_rule_refs/<ficha>.json."""
    if not isinstance(doc, dict) or doc.get("schema_version") != REFS_SCHEMA:
        return ["OFFICIAL_RULE_REFS_INVALID:SCHEMA"]
    errors = []
    if not isinstance(doc.get("fixture"), str) or not FIXTURE.match(doc["fixture"]):
        errors.append("OFFICIAL_RULE_REFS_INVALID:FIXTURE")
    rules = doc.get("rules")
    if not isinstance(rules, list) or not rules:
        return errors + ["OFFICIAL_RULE_REFS_INVALID:RULES"]
    seen = set()
    for row in rules:
        code = row.get("rule_code") if isinstance(row, dict) else None
        if not isinstance(code, str) or not RULE_CODE.match(code) or code in seen:
            errors.append("OFFICIAL_RULE_REFS_INVALID:RULE_CODE")
            continue
        seen.add(code)
        if set(row) - {"rule_code", "official", "status"}:
            errors.append("OFFICIAL_RULE_REFS_INVALID:KEYS:" + code)
        official = row.get("official")
        if official is None:
            if row.get("status") != NO_OFFICIAL:
                errors.append("OFFICIAL_RULE_REFS_INVALID:STATUS:" + code)
        elif (not isinstance(official, dict) or set(official) != {"rule", "version"}
              or not isinstance(official["rule"], str) or not OFFICIAL_CODE.match(official["rule"])
              or not isinstance(official["version"], int) or isinstance(official["version"], bool)
              or official["version"] < 1 or "status" in row):
            errors.append("OFFICIAL_RULE_REFS_INVALID:OFFICIAL:" + code)
    return errors


def official_refs(root: Path = ROOT) -> dict:
    """rule_code -> "<regla> v<n>" o SIN_REGLA_OFICIAL, de los archivos válidos."""
    refs = {}
    for file in sorted((root / REFS_DIR).glob("sbx_*.json")):
        doc = _read(file)
        if validate_refs(doc):
            continue
        for row in doc["rules"]:
            off = row.get("official")
            refs[row["rule_code"]] = f"{off['rule']} v{off['version']}" if off else NO_OFFICIAL
    return refs


def _accepted_rules(request_dir: Path) -> set:
    reuse = _read(request_dir / "reuse_assessment.json") or {}
    policy = reuse.get("finding_policy") if isinstance(reuse, dict) else None
    rows = (policy or {}).get("accepted_risks") or [] if isinstance(policy, dict) else []
    return {r.get("rule_code") for r in rows if isinstance(r, dict)}


def build(report: dict, ledger: dict | None, refs: dict | None = None,
          accepted: set | None = None) -> dict:
    """Filas por regla (todas las del libro, más las del informe) y avisos."""
    refs, accepted = refs or {}, accepted or set()
    tasks = {t["id"][5:]: t for t in report.get("audit_tasks", [])
             if isinstance(t, dict) and str(t.get("id", "")).startswith("RULE:")}
    ledger_rules = {r["rule_code"]: r for r in (ledger or {}).get("rules", [])
                    if isinstance(r, dict) and isinstance(r.get("rule_code"), str)}
    evidence = {e.get("id"): e for e in report.get("evidence_catalog", []) if isinstance(e, dict)}
    by_id = {f.get("id"): f for f in report.get("findings", []) if isinstance(f, dict)}
    findings = {}
    for f in by_id.values():
        if str(f.get("code", "")).startswith("RULE:"):
            findings.setdefault(f["code"][5:], []).append(f)
    revision = str((report.get("audit_context") or {}).get("source_revision") or "")[:7]
    rows, warnings = [], []
    for code in sorted(set(tasks) | set(ledger_rules)):
        task, entry = tasks.get(code), ledger_rules.get(code) or {}
        if task is None:
            deferred = str(entry.get("state", "")).startswith("CUBIERTA:DIFERIDA")
            verdict, formatted = (DIFERIDA if deferred else NO_EVALUADA), True
            if not deferred:
                warnings.append("RULE_VERDICT_NO_TASK:" + code)
        else:
            verdict, formatted = parse_verdict(task)
            if not formatted:
                warnings.append("RULE_VERDICT_UNFORMATTED:" + code)
        own = list(findings.get(code, []))
        # Un hallazgo de otra regla que el motivo cita ("ver F-…") también es de esta.
        for fid in FINDING_MENTION.findall(str((task or {}).get("reason") or "")):
            if fid in by_id and by_id[fid] not in own:
                own.append(by_id[fid])
        defects = [f for f in findings.get(code, []) if f.get("kind") == "DEFECT"]
        if verdict in (INCUMPLE, PARCIAL) and not own and code not in accepted:
            warnings.append("RULE_VERDICT_WITHOUT_FINDING:" + code)
        if verdict == CUMPLE and defects:
            warnings.append("RULE_VERDICT_CONTRADICTS_FINDING:" + code)
        refs_of = [evidence[i] for i in (task or {}).get("evidence_refs", []) if i in evidence]
        code_read = sorted({Path(str(e.get("capture_ref"))).name for e in refs_of
                            if e.get("kind") == "CODE_READ_ONLY" and e.get("capture_ref")})
        measured = sorted({Path(str(e.get("capture_ref"))).stem for e in refs_of
                           if e.get("kind") != "CODE_READ_ONLY" and e.get("capture_ref")})
        exams = sorted(str(v) for v in (entry.get("exams") or {}).values())
        back = sorted({RETURN_TO.get(f.get("kind"), "owner") for f in own})
        if verdict == DIFERIDA:
            back = ["owner"]
        rows.append({"rule_code": code, "official": refs.get(code), "verdict": verdict,
                     "formatted": formatted, "revision": revision if task else "",
                     "code_read": code_read, "measured": measured, "exams": exams,
                     "findings": [f.get("id") for f in own], "returns_to": back})
    rows.sort(key=lambda r: (ORDER.index(r["verdict"]), r["rule_code"]))
    counts = {v: sum(r["verdict"] == v for r in rows) for v in ORDER}
    return {"rows": rows, "counts": counts, "warnings": warnings}


def load(request_dir: Path, root: Path = ROOT) -> dict:
    report = _read(request_dir / "audit" / "report.json")
    if not isinstance(report, dict):
        raise ValueError("RULE_VERDICTS_REPORT_UNREADABLE")
    state = _read(request_dir / "state.json")
    ledger = state.get("rule_ledger") if isinstance(state, dict) else None
    return build(report, ledger if isinstance(ledger, dict) else None,
                 official_refs(root), _accepted_rules(request_dir))


def summary_line(result: dict) -> str:
    c = result["counts"]
    parts = [f"{c[CUMPLE]} cumplen", f"{c[PARCIAL]} cumplen en parte", f"{c[INCUMPLE]} no cumplen"]
    plural = {SIN_FORMATO: "sin veredicto", NO_EVALUADA: "no evaluadas", DIFERIDA: "diferidas"}
    parts += [f"{c[v]} {plural[v]}" for v in (SIN_FORMATO, NO_EVALUADA, DIFERIDA) if c[v]]
    return f"Reglas cumplidas ({len(result['rows'])}): " + ", ".join(parts) + "."


def _cell(items: list, limit: int = 3) -> str:
    items = [str(i).replace("|", "/") for i in items]
    if not items:
        return "-"
    return ", ".join(f"`{i}`" for i in items[:limit]) + (f" y {len(items) - limit} más" if len(items) > limit else "")


def table(result: dict) -> str:
    lines = [summary_line(result), "",
             "| Regla | Regla oficial | Veredicto | Código leído | Pruebas de la auditoría | Examen del lote | Hallazgos | Vuelve a |",
             "|---|---|---|---|---|---|---|---|"]
    for r in result["rows"]:
        official = {None: "sin vincular", NO_OFFICIAL: "sin regla oficial"}.get(r["official"], r["official"])
        verdict = LABELS[r["verdict"]] + ("" if r["formatted"] else " (fuera de formato)")
        read = (f"{r['revision']}: " if r["revision"] and r["code_read"] else "") + _cell(r["code_read"], 2)
        lines.append(f"| {r['rule_code']} | {official} | {verdict} | {read} | {_cell(r['measured'])} | "
                     f"{_cell(r['exams'])} | {_cell(r['findings'], 4)} | {', '.join(r['returns_to']) or '-'} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--request", required=True, help="carpeta del pedido, p. ej. req-1571")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"req-[1-9][0-9]{0,6}", a.request):
        print(json.dumps({"status": "BLOCKED", "reason": "RULE_VERDICTS_REQUEST_INVALID"}))
        return 2
    try:
        result = load(ROOT / "pilot" / "runs" / a.request)
    except ValueError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1) if a.json else table(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
