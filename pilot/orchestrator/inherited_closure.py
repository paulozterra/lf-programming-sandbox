"""CHG-1240: the closure looks at every audit defect the request inherited.

The closure ledger (rule_ledger, cut 3) asks for evidence per RULE, so a
request could close with an inherited defect uncorrected and nobody was told:
the audit that would see it runs after the closure. ``rows`` gives, for a
request whose receipt carries the CHG-1238 policy, one row per defect:

* PROBADO: a lot that inherited it is integrated and the exam that lot passed
  names the defect in one of its cases (public list of CHG-1239);
* ACEPTADO_POR_EL_OWNER: a row of the owner's registry (finding_closures.json)
  for that finding and rule, with the meaning T7 gives it: an accepted risk is
  in force at the request's cutoff, a ficha gap is still a gap;
* NO_EXAMINABLE:<reason>: the exam declared that it cannot be tested. Nobody
  proved it, so ENFORCED needs the owner's acceptance;
* ABIERTO:<why>: anything else.

SHADOW: the rows are only shown (state.json, H_REPORT, the audit's focus).
ENFORCED: what is neither proved nor accepted leaves its rule pending in the
closure ledger, which CP3.6 and the closure policy already refuse to close.
Only inherited DEFECTs are here: findings of the request's own later audit and
minor ones (observations) keep warning only. Requests without the policy get
None and close byte for byte as before.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys

from pilot.orchestrator import inherited_defects as ind

KEY = ind.KEY
VERSION = "SBX_INHERITED_DEFECTS_CLOSURE_V1"
PROVED, ACCEPTED = "PROBADO", "ACEPTADO_POR_EL_OWNER"
NOT_EXAMINABLE, OPEN = "NO_EXAMINABLE", "ABIERTO"
STATES = (PROVED, ACCEPTED, NOT_EXAMINABLE, OPEN)
PENDING = "PENDIENTE:DEFECTO_HEREDADO"
WITHOUT_LOT, NOT_INTEGRATED = "SIN_LOTE", "LOTE_NO_INTEGRADO"
WITHOUT_LIST, WITHOUT_CASE = "EXAMEN_SIN_LISTA_DE_DEFECTOS", "SIN_CASO"
UNREADABLE_REGISTRY = "REGISTRO_DE_CIERRES_ILEGIBLE"
FOCUS_REASON = "DEFECTO_HEREDADO_SIN_PROBAR"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


def _exam_rows(folder: Path, task) -> dict[str, dict] | None:
    """{finding: public row} of the exam a lot integrated with, or None."""
    here = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if here not in sys.path:
        sys.path.insert(0, here)
    import exam_defect_coverage as edc
    if not isinstance(task, str) or not TASK.fullmatch(task):
        return None
    path = folder / "claude_meta" / (task + ".json")
    if path.is_symlink() or not path.is_file():
        return None
    try:
        rows = edc.public_rows(json.loads(path.read_text("utf-8")))
    except ValueError:
        return None
    return None if rows is None else {r["finding"]: r for r in rows}


def _accepted(root: Path, reuse: dict, defects: list[dict]) -> dict[tuple[str, str], str]:
    """{(finding, rule): resolution} of the owner's rows in force."""
    from pilot.orchestrator import reuse_assessment as ra
    registry = ra._closures_at(Path(root), "HEAD")
    out = {}
    for defect in defects:
        row = registry.get(defect["finding"])
        if row is None or row["rule_code"] != defect["rule_code"]:
            continue
        resolution = row.get("resolution")
        if resolution == ra.ACCEPTED_RISK:
            cutoff = (reuse.get("finding_policy") or {}).get("cutoff_commit")
            if ra._cutoff_date(Path(root), str(cutoff)) > row["review_by"]:
                continue
        elif resolution == ra.FICHA_BRECHA:
            if not ra._ficha_gap_open(Path(root), "HEAD", row["fixture"], row["ficha_path"]):
                continue
        out[(defect["finding"], defect["rule_code"])] = resolution or "CORRECCION_VERIFICADA"
    return out


def _by_exam(defect: dict, lots: list[str], integrated: dict, exams: dict) -> tuple[str, str | None]:
    if not lots:
        return OPEN, WITHOUT_LOT
    found = []
    for lot in lots:
        if lot not in integrated:
            found.append((OPEN, NOT_INTEGRATED))
        elif exams.get(lot) is None:
            found.append((OPEN, WITHOUT_LIST))
        else:
            row = exams[lot].get(defect["finding"]) or {}
            found.append((PROVED, None) if row.get("state") == "CASO" else
                         (NOT_EXAMINABLE, row["reason"]) if row.get("state") == "NO_EXAMINABLE" else
                         (OPEN, WITHOUT_CASE))
    return min(found, key=lambda f: STATES.index(f[0]))


def rows(root: Path, folder: Path, reuse, lots, integrated: dict[str, str]) -> dict | None:
    """The closure list of a request, or None without the policy."""
    policy = ind.of_receipt(reuse)
    if policy is None:
        return None
    defects = ind.examinable(ind.audit_defects(reuse.get("finding_policy")))
    if not defects:   # CHG-1247: only the UX review's, measured after the closure
        return None
    problem = None
    try:
        accepted = _accepted(root, reuse, defects)
    except ValueError:
        if policy["mode"] == ind.ENFORCED:
            raise
        accepted, problem = {}, UNREADABLE_REGISTRY   # SHADOW never stops a closure
    carriers: dict[tuple[str, str], list[str]] = {}
    for lot in (lots or {}).get("lots") or []:
        for d in ind.for_lot(reuse, area=lot.get("area"), requirement_ids=lot.get("requirement_ids"),
                             write_paths=lot.get("write_paths")):
            carriers.setdefault((d["finding"], d["rule_code"]), []).append(lot["id"])
    exams = {lot: _exam_rows(folder, task) for lot, task in integrated.items()}
    out = []
    for d in sorted(defects, key=lambda d: (d["finding"], d["rule_code"])):
        key = (d["finding"], d["rule_code"])
        own = sorted(set(carriers.get(key, [])))
        state, why = _by_exam(d, own, integrated, exams)
        if state != PROVED and key in accepted:
            state, why = ACCEPTED, accepted[key]
        out.append({"finding": d["finding"], "rule_code": d["rule_code"], "lots": own,
                    "state": state + (":" + why if why else "")})
    value = {"schema_version": VERSION, "mode": policy["mode"], "defects": out}
    return {**value, "problem": problem} if problem else value


def unresolved(value) -> list[dict]:
    """The defects neither proved nor accepted."""
    return [r for r in (value or {}).get("defects", []) if r["state"].split(":")[0] not in (PROVED, ACCEPTED)]


def apply(ledger: dict, value: dict | None) -> dict:
    """Add the list to the closure ledger; ENFORCED leaves the rule pending."""
    if value is None:
        return ledger
    ledger[KEY] = value
    if value["mode"] != ind.ENFORCED:
        return ledger
    by_rule = {r["rule_code"]: r for r in ledger["rules"]}
    pending = set(ledger["closure_pending"])
    for defect in unresolved(value):
        pending.add(defect["rule_code"])
        row = by_rule.get(defect["rule_code"])
        if row is not None:
            if not row["closure_pending"]:
                row["closure_state"] = PENDING
            row["closure_pending"].append({"state": PENDING, "detail": defect["finding"]})
    ledger["closure_pending"] = sorted(pending)
    return ledger


def valid(value) -> bool:
    return (isinstance(value, dict)
            and {"schema_version", "mode", "defects"} <= set(value)
            <= {"schema_version", "mode", "defects", "problem"}
            and value["schema_version"] == VERSION and value["mode"] in ind.MODES
            and value.get("problem") in (None, UNREADABLE_REGISTRY)
            and isinstance(value["defects"], list)
            and all(isinstance(r, dict) and set(r) == {"finding", "rule_code", "lots", "state"}
                    and all(isinstance(r[k], str) for k in ("finding", "rule_code", "state"))
                    and r["state"].split(":")[0] in STATES and isinstance(r["lots"], list)
                    and all(isinstance(x, str) for x in r["lots"]) for r in value["defects"]))


def focus(value) -> list[dict]:
    """What the audit has to look at: every inherited defect nobody proved."""
    if not valid(value):
        return []
    return [{"rule_code": r["rule_code"], "reason": FOCUS_REASON + ":" + r["finding"]}
            for r in unresolved(value)]


def report_lines(value: dict) -> list[str]:
    """The section of the H_REPORT."""
    left = len(unresolved(value))
    lines = ["## Defectos heredados de auditorías anteriores", "",
             f"Sin probar ni aceptar: {left} de {len(value['defects'])}. "
             + ("Modo obligatorio: el pedido no cierra con ninguno."
                if value["mode"] == ind.ENFORCED else "Modo aviso: no impide cerrar el pedido."), "",
             "| Defecto | Regla | Lotes | Estado |", "|---|---|---|---|"]
    lines += [f"| {r['finding']} | {r['rule_code']} | {', '.join(r['lots']) or '-'} | {r['state']} |"
              for r in value["defects"]]
    if value.get("problem"):
        lines += ["", f"Aviso: `{value['problem']}`; no se leyeron las aceptaciones del owner."]
    return lines + [""]
