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

Cut 2 (CHG-0937, exam publication): publish_exam does not publish a new exam
while a rule of the lot has no case and no NOT EXAMINABLE declaration; the
exam's claude_meta publishes the fingerprint of the sealed declaration and
the rules declared not examinable with their reason (never a case).

Cut 3 (CHG-0911, closure; owner decision 16/12/2026): a NEW request (planned
with content fingerprints, CHG-0978) does not close while a rule of the
ledger lacks one of: its integrated lot and a case of the exam that lot
passed (the exam's public declaration, cut 2; an exam published before
cut 2 covers as it did, and is shown as such); reuse with the same
fingerprint; the owner's deferral; or "not examinable" with its reason, which
also goes to the audit as a focus. ``closing`` computes it from the attested
integration receipts (the task each lot integrated with); ``snapshot`` is
what CHAIN_COMPLETE stores in state.json and the H_REPORT shows rule by rule.
``closure`` is the report kept for every request (older ones included).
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
import re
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
# CHG-1019: the rule's content changed, and a verifier proved that main already
# meets the new content (content_equivalence). Only a receipt of the ENFORCED
# mode carries that evidence; no receipt carries it until the owner turns it on.
EQUIVALENTE = "CUBIERTA:REUSO_EQUIVALENCIA_DEMOSTRADA"
LOTE_Y_EQUIVALENTE = "CUBIERTA:LOTE_Y_REUSO_EQUIVALENCIA_DEMOSTRADA"
EQUIVALENT_EVIDENCE = "registered_rule_content_equivalent"
# CHG-1111: the rule declares a service another screen already implements; its
# BACKEND obligation reuses it read-only (contract, controller and registry
# agree, and the ficha declares it as that contract does). Only a receipt of a
# request planned with the policy carries that evidence.
OTRA_PANTALLA = "CUBIERTA:REUSO_SERVICIO_DE_OTRA_PANTALLA"
LOTE_Y_OTRA_PANTALLA = "CUBIERTA:LOTE_Y_REUSO_SERVICIO_DE_OTRA_PANTALLA"
FOREIGN_SERVICE_EVIDENCE = "implemented_service_other_screen"
FOREIGN_SERVICE_VERSION = "SBX_FOREIGN_SERVICE_V1"
# CHG-1112: a rule reused as is whose files a lot of its area rewrites is not
# covered by its fingerprint: that lot examines it again
# (lots.json reexamined_requirement_ids); cut 3 asks that lot's exam for it.
REEXAMINADA = "CUBIERTA:REUSO_REEXAMINADO_EN_EL_LOTE"
# Pending states (cut 1).
FUERA = "PENDIENTE:FUERA_DEL_ANALISIS_SIN_MOTIVO"
SIN_LOTE = "PENDIENTE:SIN_LOTE"
AREA = "PENDIENTE:LOTE_DE_OTRA_AREA"
PANTALLA = "PENDIENTE:REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND"
SIN_HUELLA = "PENDIENTE:REUSO_SIN_HUELLA"
# Pending at closure (report).
HALLAZGO = "PENDIENTE:HALLAZGO_ABIERTO"
LOTE_SIN_CERRAR = "PENDIENTE:LOTE_NO_INTEGRADO"

# Cut 3 (closure of a new request): evidence per rule.
CASO = "CUBIERTA:LOTE_Y_CASO_DEL_EXAMEN"
NO_EXAMINABLE = "CUBIERTA:NO_EXAMINABLE"        # + ":" + reason
# An exam published before cut 2 carries no declaration and stays valid as it
# was (rule 8): its lot covers the rule as today, and the ledger says so.
EXAMEN_PREVIO = "CUBIERTA:LOTE_EXAMEN_PREVIO_AL_CORTE_2"
SIN_DECLARACION = "PENDIENTE:EXAMEN_NO_RESUELTO"   # no claude_meta, or a malformed declaration
CLOSURE_VERSION = "SBX_RULE_LEDGER_CLOSURE_V1"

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
    foreign_policy = (reuse or {}).get("foreign_service") == {"version": FOREIGN_SERVICE_VERSION}
    carriers: dict[str, list[tuple[str, str]]] = {}
    again: dict[str, list[tuple[str, str]]] = {}
    for lot in (lots or {}).get("lots") or []:
        if not isinstance(lot, dict) or lot.get("lot_kind") or lot.get("area") in NON_IMPLEMENTING_AREAS:
            continue
        for rid in lot.get("requirement_ids") or []:
            carriers.setdefault(rid, []).append((str(lot.get("id")), str(lot.get("area"))))
        for rid in lot.get("reexamined_requirement_ids") or []:
            again.setdefault(rid, []).append((str(lot.get("id")), str(lot.get("area"))))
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
        in_lot = reused = equivalent = foreign = reexamined = False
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
            elif decision == "REUSE_AS_IS" and again.get(rid):
                # CHG-1112: its files are rewritten; the lot's exam decides.
                reexamined = True
                entry["lots"] = sorted(lot for lot, _ in again[rid])
                entry["reexamined_in"] = entry["lots"]
                entry["covered_by"] = evidence
                row["lots"] += entry["lots"]
                if area and not any(lot_area == area for _, lot_area in again[rid]):
                    row["pending"].append({"state": AREA, "requirement_id": rid,
                                           "detail": ",".join(entry["lots"])})
            elif decision == "REUSE_AS_IS" and fingerprinted and evidence == "registered_rule":
                reused = True
                entry["covered_by"] = "registered_rule"
            elif decision == "REUSE_AS_IS" and fingerprinted and evidence == EQUIVALENT_EVIDENCE:
                equivalent = True
                proof = (decisions.get(rid) or {}).get("evidence") or {}
                entry["covered_by"] = EQUIVALENT_EVIDENCE
                entry["equivalence"] = {k: proof.get(k) for k in ("verifier", "merge_sha", "current")}
            elif decision == "REUSE_AS_IS" and foreign_policy and evidence == FOREIGN_SERVICE_EVIDENCE:
                foreign = True
                proof = (decisions.get(rid) or {}).get("evidence") or {}
                entry["covered_by"] = FOREIGN_SERVICE_EVIDENCE
                entry["service"] = {k: proof.get(k) for k in ("operations", "provider_screens")}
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
        elif reexamined and not in_lot:
            row["state"] = REEXAMINADA
        else:
            row["state"] = ((LOTE_Y_EQUIVALENTE if equivalent else LOTE_Y_REUSO if reused
                             else LOTE_Y_OTRA_PANTALLA if foreign else LOTE)
                            if in_lot else EQUIVALENTE if equivalent else REUSO if reused or not foreign
                            else OTRA_PANTALLA)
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
    confirmed defects of the request's own audit. It reads no exam
    declaration, so ``case`` stays NO_DECLARADO; the cut-3 gate of a new
    request is ``closing`` (CHG-0911)."""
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


def new_request(reuse: dict | None) -> bool:
    """A request planned with content fingerprints (CHG-0978): the requests the
    cut-3 gate applies to. Requests closed before, and #1390, are not."""
    return isinstance(reuse, dict) and reuse.get("rule_content") == {"version": RULE_CONTENT_VERSION}


def _exam_public(folder: Path, task: str) -> dict | None:
    """The public part of the exam a lot integrated with (claude_meta, cut 2):
    {"not_examinable": {REQ: reason}}; {"previous": True} for an exam
    published before cut 2 (no declaration); None when unresolved (no meta,
    a name that is not a task, or a malformed declaration)."""
    here = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if here not in sys.path:
        sys.path.insert(0, here)
    import exam_rule_coverage as erc
    if not isinstance(task, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", task):
        return None
    meta = _json(folder / "claude_meta" / f"{task}.json")
    if not isinstance(meta, dict):
        return None
    if not erc.declared_in_meta(meta):
        return {"previous": True}
    if not erc.valid_public(meta):
        return None
    return {"not_examinable": {row["requirement_id"]: row["reason"] for row in meta[erc.PUBLIC_LIST]}}


def closing(root: Path, request: str, integrated: dict[str, str]) -> dict:
    """Cut 3: the closure ledger of a request whose lots are all integrated.

    ``integrated`` is {lot_id: task_name} from the attested integration
    receipts (chain_contract.attest_merge: the task, variant or successor
    included, whose run passed the lot's exam)."""
    folder = storage_path("requests_root", root=root) / request
    ledger = stored(root, request)
    focus = []
    for row in ledger["rules"]:
        closing_rows = list(row["pending"])
        reasons = []
        exams = {}
        previous = False
        for entry in row["requirements"]:
            for lot in entry["lots"]:
                task = integrated.get(lot)
                if task is None:
                    closing_rows.append({"state": LOTE_SIN_CERRAR, "detail": lot})
                    continue
                exams[lot] = task
                public = _exam_public(folder, task)
                if public is None:
                    closing_rows.append({"state": SIN_DECLARACION, "requirement_id": entry["requirement_id"],
                                         "detail": task})
                    continue
                if public.get("previous"):
                    previous = True
                    continue
                reason = public["not_examinable"].get(entry["requirement_id"])
                if reason is not None:
                    reasons.append(reason)
                    focus.append({"rule_code": row["rule_code"], "requirement_id": entry["requirement_id"],
                                  "reason": reason, "lot": lot, "task": task})
        row["closure_pending"] = closing_rows
        row["exams"] = dict(sorted(exams.items()))
        if closing_rows:
            row["closure_state"] = closing_rows[0]["state"]
        elif reasons:
            row["closure_state"] = NO_EXAMINABLE + ":" + sorted(set(reasons))[0]
        elif previous:
            row["closure_state"] = EXAMEN_PREVIO
        elif exams:
            row["closure_state"] = CASO
        else:
            row["closure_state"] = row["state"]
    ledger["cut"] = "CIERRE"
    ledger["closure_pending"] = sorted(r["rule_code"] for r in ledger["rules"] if r["closure_pending"])
    ledger["audit_focus"] = sorted(focus, key=lambda f: (f["rule_code"], f["requirement_id"], f["lot"]))
    # CHG-1240: the audit defects the request inherited, one by one (only a
    # receipt with the policy; SHADOW shows them, ENFORCED leaves them pending).
    from pilot.orchestrator import inherited_closure
    return inherited_closure.apply(ledger, inherited_closure.rows(
        root, folder, _json(folder / "reuse_assessment.json"), _json(folder / "lots.json"), integrated))


def snapshot(ledger: dict) -> dict:
    """What CHAIN_COMPLETE keeps in state.json (and the H_REPORT shows)."""
    return {"schema_version": CLOSURE_VERSION,
            "rules": [{"rule_code": r["rule_code"], "state": r["closure_state"], "lots": r["lots"],
                       "exams": r["exams"],
                       "pending": [p["state"] + "".join(":" + p[k] for k in ("requirement_id", "detail")
                                                        if p.get(k)) for p in r["closure_pending"]]}
                      for r in ledger["rules"]],
            "closure_pending": ledger["closure_pending"],
            "audit_focus": ledger["audit_focus"],
            **({"inherited_defects": ledger["inherited_defects"]} if "inherited_defects" in ledger else {})}


def valid_snapshot(value) -> bool:
    from pilot.orchestrator import inherited_closure
    return (isinstance(value, dict) and value.get("schema_version") == CLOSURE_VERSION
            and isinstance(value.get("rules"), list) and isinstance(value.get("closure_pending"), list)
            and isinstance(value.get("audit_focus"), list)
            and ("inherited_defects" not in value or inherited_closure.valid(value["inherited_defects"])))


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
