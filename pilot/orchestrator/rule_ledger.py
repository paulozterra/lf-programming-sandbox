#!/usr/bin/env python3
"""CHG-0944 (owner decision 16/12/2026): the rule compliance ledger.

One row per rule of the ficha (direct and effective rules of the screen),
with what covers it. The idea comes from the "harness step cursor" of
another LF project (a run may not advance while a mandatory step of its
contract is pending); nothing of its code is used here.

The ledger joins what the route already had, it adds no second mechanism:

* the plan (``lots.json``): an implementing lot (not CONTRATO/INFRA, not a
  characterization lot) carries the requirement, in the lot's own area;
* CHG-0971 (``write_scope.screen_rules``): a rule whose behaviour runs on the
  screen is in a FRONTEND lot, never only in a lot without screen files;
* CHG-0978 (reuse receipt with ``rule_content``): a requirement reused as is
  has the same content fingerprint it had when it was implemented;
* the owner's deferrals (``deferred_items[].leaves_out.rules``);
* CHG-0788 (``rule_coverage``) and the audit findings, for the closure report.

Cut 1 (T7, before any exam): a NEW request with a pending rule stops with the
PG-10 decision packet (BLOQUEA, no lot opens, no attempt is spent). The
pending states that another T7 control already turns into a decision
(CHG-0971: a screen rule outside the FRONTEND) are listed here but not
decided twice.

Cut 2 (exam publication) and cut 3 (closure) are not gates yet: the examiner
declares no per-rule coverage that the route could keep without exposing the
exam, so the closure has nothing to ask for beyond what CHAIN_COMPLETE
already checks. ``closure`` computes the closure view as a report; the CHG
holds the proposal.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path

import argparse
import hashlib
import json
import sys
from pathlib import Path

VERSION = "SBX_RULE_LEDGER_V1"
CLASSIFICATION = "REGLA_SIN_COBERTURA_EN_EL_PLAN"
NON_IMPLEMENTING_AREAS = frozenset({"INFRA", "CONTRATO"})
RULE_CONTENT_VERSION = "SBX_RULE_CONTENT_V1"

# Covered states.
LOTE = "CUBIERTA:LOTE"
REUSO = "CUBIERTA:REUSO_HUELLA_IGUAL"
LOTE_Y_REUSO = "CUBIERTA:LOTE_Y_REUSO_HUELLA_IGUAL"
DIFERIDA = "CUBIERTA:DIFERIDA_POR_EL_OWNER"
# Pending states (cut 1).
FUERA = "PENDIENTE:FUERA_DEL_ANALISIS_SIN_MOTIVO"
SIN_LOTE = "PENDIENTE:SIN_LOTE"
AREA = "PENDIENTE:LOTE_DE_OTRA_AREA"
PANTALLA = "PENDIENTE:REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND"
SIN_HUELLA = "PENDIENTE:REUSO_SIN_HUELLA"
# Pending at closure (report).
HALLAZGO = "PENDIENTE:HALLAZGO_ABIERTO"
LOTE_SIN_CERRAR = "PENDIENTE:LOTE_NO_INTEGRADO"

# Pending states another T7 control already decides (not decided twice).
DECIDED_ELSEWHERE = frozenset({PANTALLA})


class LedgerError(ValueError):
    pass


def ficha_rules(source: Path) -> dict[str, list[str]]:
    """Rule codes of the ficha the analysis read (its pinned fixture): direct
    rules (``linked_rules``) and effective rules, with where each was read."""
    found: dict[str, list[str]] = {}
    for name, key in (("direct_rules.json", "linked_rules"), ("effective_rules.json", "rules")):
        path = Path(source) / name
        if path.is_symlink():
            raise LedgerError("LIBRO_FICHA_ILEGIBLE:" + name)
        if not path.is_file():
            continue
        data = json.loads(path.read_text("utf-8"))
        rows = data.get(key) if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise LedgerError("LIBRO_FICHA_ILEGIBLE:" + name)
        for row in rows:
            code = row.get("code") if isinstance(row, dict) else None
            if not isinstance(code, str) or not code:
                raise LedgerError("LIBRO_FICHA_ILEGIBLE:" + name)
            found.setdefault(code, []).append(name.split("_")[0].upper())
    return found


def analysis_rules(package: dict) -> dict[str, list[str]]:
    """The ficha as the analysis kept it (applicable and deferred rules): the
    reconstruction of a stored request, whose fixture may have changed since."""
    found = {row["rule_code"]: ["ANALISIS"] for row in package.get("applicable_rules") or []
             if isinstance(row, dict) and isinstance(row.get("rule_code"), str)}
    for code in _deferred(package):
        found.setdefault(code, ["DIFERIDA"])
    return found


def _deferred(package: dict) -> dict[str, str]:
    """rule -> deferral code, only deferrals the owner decided (dated)."""
    out = {}
    for item in package.get("deferred_items") or []:
        if not isinstance(item, dict) or not item.get("owner_decision_date"):
            continue
        for rule in ((item.get("leaves_out") or {}).get("rules") or []):
            if isinstance(rule, str):
                out[rule] = str(item.get("code"))
    return out


def _requirement_area(requirement: dict) -> str | None:
    from pilot.orchestrator.declared_dependencies import _req_area
    return _req_area(requirement)


def plan(package: dict, lots: dict | None, reuse: dict, rules: dict[str, list[str]]) -> dict:
    """Cut 1: what covers each rule of the ficha in the plan of a request.

    ``lots`` is None when nothing is built (every requirement reused as is)."""
    from pilot.orchestrator import write_scope
    applicable = {row["rule_code"] for row in package.get("applicable_rules") or []
                  if isinstance(row, dict) and isinstance(row.get("rule_code"), str)}
    deferred = _deferred(package)
    requirements = {row["requirement_id"]: row for row in package.get("requirements") or []
                    if isinstance(row, dict) and isinstance(row.get("requirement_id"), str)}
    by_rule: dict[str, list[str]] = {}
    for rid, row in requirements.items():
        code = row.get("source_requirement_id")
        if isinstance(code, str):
            by_rule.setdefault(code, []).append(rid)
    decisions = {row["requirement_id"]: row for row in (reuse or {}).get("obligations") or []
                 if isinstance(row, dict) and isinstance(row.get("requirement_id"), str)}
    fingerprinted = (reuse or {}).get("rule_content") == {"version": RULE_CONTENT_VERSION}
    carriers: dict[str, list[tuple[str, str]]] = {}
    for lot in (lots or {}).get("lots") or []:
        if not isinstance(lot, dict) or lot.get("lot_kind") or lot.get("area") in NON_IMPLEMENTING_AREAS:
            continue
        for rid in lot.get("requirement_ids") or []:
            carriers.setdefault(rid, []).append((str(lot.get("id")), str(lot.get("area"))))
    screen = {row["rule"]: row for row in (write_scope.screen_rules(package, lots) if lots else [])}

    rows = []
    for code in sorted(set(rules) | applicable):
        row = {"rule_code": code, "read_from": sorted(set(rules.get(code, ["ANALISIS"]))),
               "requirements": [], "pending": [], "lots": []}
        if code in deferred and code not in applicable:
            row["state"] = DIFERIDA
            row["deferral"] = deferred[code]
            rows.append(row)
            continue
        if code not in applicable:
            row["state"] = FUERA
            row["pending"].append({"state": FUERA})
            rows.append(row)
            continue
        in_lot = reused = False
        for rid in sorted(by_rule.get(code, [])):
            decision = (decisions.get(rid) or {}).get("decision")
            evidence = ((decisions.get(rid) or {}).get("evidence") or {}).get("kind")
            area = _requirement_area(requirements[rid])
            held = carriers.get(rid, [])
            entry = {"requirement_id": rid, "area": area, "decision": decision,
                     "lots": sorted(lot for lot, _ in held)}
            if held:
                in_lot = True
                row["lots"] += entry["lots"]
                if area and not any(lot_area == area for _, lot_area in held):
                    row["pending"].append({"state": AREA, "requirement_id": rid,
                                           "detail": ",".join(entry["lots"])})
            elif decision == "REUSE_AS_IS" and fingerprinted and evidence == "registered_rule":
                reused = True
                entry["covered_by"] = "registered_rule"
            elif decision == "REUSE_AS_IS":
                row["pending"].append({"state": SIN_HUELLA, "requirement_id": rid})
            else:
                row["pending"].append({"state": SIN_LOTE, "requirement_id": rid})
            row["requirements"].append(entry)
        if not row["requirements"]:
            row["pending"].append({"state": SIN_LOTE})
        found = screen.get(code)
        if found is not None and not found["ok"]:
            row["pending"].append({"state": PANTALLA, "detail": ",".join(found["foreign_lots"])})
            row["screen_rule"] = {"basis": found["basis"], "frontend_lots": found["frontend_lots"],
                                  "foreign_lots": found["foreign_lots"]}
        row["lots"] = sorted(set(row["lots"]))
        if row["pending"]:
            row["state"] = row["pending"][0]["state"]
        else:
            row["state"] = LOTE_Y_REUSO if in_lot and reused else LOTE if in_lot else REUSO
        rows.append(row)
    summary: dict[str, int] = {}
    for row in rows:
        summary[row["state"]] = summary.get(row["state"], 0) + 1
    return {"schema_version": VERSION, "cut": "T7_PLAN", "rules": rows,
            "summary": dict(sorted(summary.items())),
            "pending": sorted(r["rule_code"] for r in rows if r["pending"])}


def decisions(screen: str, ledger: dict) -> list[dict]:
    """BLOQUEA decisions for the pending rules no other T7 control decides."""
    out = []
    texts = {FUERA: "la ficha la tiene pero el análisis no la tomó ni el owner la difirió",
             SIN_LOTE: "ningún lote que implementa la lleva y no se reutiliza",
             AREA: "solo la llevan lotes de otra área",
             SIN_HUELLA: "se reutiliza sin la huella de contenido igual (CHG-0978)"}
    for row in ledger["rules"]:
        own = [p for p in row["pending"] if p["state"] not in DECIDED_ELSEWHERE]
        if not own:
            continue
        reasons = [texts[p["state"]] + (f" (`{p['requirement_id']}`)" if p.get("requirement_id") else "")
                   + (f" ({p['detail']})" if p.get("detail") else "") for p in own]
        out.append({
            "code": f"REQUIRES_DECISION:{screen}:{row['rule_code']}#LIBRO_DE_REGLAS",
            "classification": CLASSIFICATION,
            "question": (f"`{row['rule_code']}` no queda cubierta en el plan: " + "; ".join(reasons)
                         + ". ¿Se corrige la ficha o el armado del plan, o el owner la difiere?"),
            "options": ["CORREGIR_LA_FICHA", "CORREGIR_EL_PLAN", "DIFERIR_POR_DECISION_DEL_OWNER"],
            "origin": {"ficha_path": "effective_rules.json#" + row["rule_code"], "source_refs": []},
            "file": "",
        })
    return sorted(out, key=lambda d: d["code"])


def log_lines(ledger: dict) -> list[str]:
    return ["T7_RULE_LEDGER:" + row["state"] + ":" + row["rule_code"]
            + (":" + ",".join(row["lots"]) if row["lots"] else "") for row in ledger["rules"]]


def module_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _json(path: Path):
    if path.is_symlink() or not path.is_file():
        return None
    return json.loads(path.read_text("utf-8"))


def _own_findings(folder: Path) -> dict[str, list[str]]:
    """Confirmed DEFECT findings of the request's own audit report, by rule."""
    from pilot.orchestrator.reuse_assessment import FINDING_RULE
    report = _json(folder / "audit" / "report.json")
    out: dict[str, list[str]] = {}
    for f in (report or {}).get("findings") or []:
        if not isinstance(f, dict) or f.get("status") != "CONFIRMED" or f.get("kind") != "DEFECT":
            continue
        match = FINDING_RULE.fullmatch(str(f.get("code", "")))
        if match:
            out.setdefault(match.group(1), []).append(str(f.get("id")))
    return out


def stored(root: Path, request: str) -> dict:
    """The cut-1 ledger of a stored request, rebuilt from its committed files
    (the ficha as its analysis kept it)."""
    folder = storage_path("requests_root", root=root) / request
    package = _json(folder / "analysis.json")
    if not isinstance(package, dict):
        raise LedgerError("LIBRO_ANALISIS_AUSENTE")
    reuse = _json(folder / "reuse_assessment.json") or {}
    lots = _json(folder / "lots.json")
    ledger = plan(package, lots, reuse, analysis_rules(package))
    ledger["request"] = request
    ledger["fingerprint_policy"] = reuse.get("rule_content") == {"version": RULE_CONTENT_VERSION}
    return ledger


def closure(root: Path, request: str) -> dict:
    """Cut 3 as a report: the cut-1 ledger plus, per rule, whether every lot
    that carries it is integrated (``completed_lot_ids`` of the state) and the
    confirmed defects of the request's own audit. No case-level evidence
    exists yet (cut 2 is a proposal), so ``case`` stays NO_DECLARADO."""
    folder = storage_path("requests_root", root=root) / request
    ledger = stored(root, request)
    state = _json(folder / "state.json") or {}
    completed = set(state.get("completed_lot_ids") or [])
    findings = _own_findings(folder)
    for row in ledger["rules"]:
        closing = list(row["pending"])
        open_lots = sorted(lot for lot in row["lots"] if lot not in completed)
        if open_lots:
            closing.append({"state": LOTE_SIN_CERRAR, "detail": ",".join(open_lots)})
        if findings.get(row["rule_code"]):
            closing.append({"state": HALLAZGO, "detail": ",".join(sorted(findings[row["rule_code"]]))})
        row["closure_pending"] = closing
        row["case"] = "NO_DECLARADO"
    ledger["cut"] = "CIERRE_INFORME"
    ledger["stage"] = state.get("stage")
    ledger["closure_pending"] = sorted(r["rule_code"] for r in ledger["rules"] if r["closure_pending"])
    return ledger


def render(ledger: dict) -> str:
    lines = [f"### Libro de reglas — {ledger.get('request', '-')} ({ledger['cut']})", "",
             "| Regla | Estado | Lotes | Pendiente |", "|---|---|---|---|"]
    for row in ledger["rules"]:
        pending = row.get("closure_pending", row["pending"])
        text = "; ".join(p["state"] + "".join(":" + p[k] for k in ("requirement_id", "detail") if p.get(k))
                         for p in pending)
        lines.append(f"| {row['rule_code']} | {row['state']} | {', '.join(row['lots']) or '-'} | "
                     f"{text or '-'} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--cut", choices=("plan", "closure"), default="plan")
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    ledger = closure(root, args.request_id) if args.cut == "closure" else stored(root, args.request_id)
    print(render(ledger) if args.markdown else json.dumps(ledger, ensure_ascii=False, indent=1,
                                                           sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
