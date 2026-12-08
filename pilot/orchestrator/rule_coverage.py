#!/usr/bin/env python3
"""CHG-0788 (A, shadow): per-rule coverage verdict of a planned T7 request.

Read-only. It reads the request's committed artifacts (analysis.json,
reuse_assessment.json, lots.json), the audit findings visible in git at the
request's cutoff commit and the two owner registries. It writes nothing under
the request folder: the report goes to stderr and, in CI, to the step summary.
It never gates: phase 3 (A blocking) comes after V3.

Verdicts, strict mode (characterization never counts as verification):
  A_LOTE                                   in an implementing lot
  B_REUSO_VERIFICADO:CIERRE                reused, finding closed and approved
  C_EXCEPCION_APROBADA                     owner-approved exception
  SIN_COBERTURA:REUSO_CON_HALLAZGO_ABIERTO reused with an open DEFECT
  SIN_COBERTURA:REUSO_SIN_VERIFICACION     reused without verification
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path

import argparse
import json
import os
import re
import sys
from pathlib import Path

NON_IMPLEMENTING_AREAS = frozenset({"INFRA", "CONTRATO"})
SUFFIX = re.compile(r"-(BACKEND|FRONTEND|DATA|CONTRATO|INFRA)\Z")
MIGRATION = re.compile(r"(?:^|/)(V[0-9]+)__[^/]*\Z")
EXCEPTIONS = "pilot/registry/rule_coverage_exceptions.json"
EXCEPTIONS_VERSION = "T7_RULE_COVERAGE_EXCEPTIONS_V1"
EXCEPTION_KEYS = {"rule_code", "reason", "approved_by", "approved_on", "decision_ref"}


def _json(path: Path):
    if path.is_symlink() or not path.is_file():
        return None
    return json.loads(path.read_text("utf-8"))


def _base_rule(rid, rules):
    code = rid[4:] if isinstance(rid, str) and rid.startswith("REQ-") else rid
    if code in rules:
        return code
    stripped = SUFFIX.sub("", code) if isinstance(code, str) else None
    return stripped if stripped in rules else None


def exceptions(root: Path) -> dict:
    data = _json(Path(root) / EXCEPTIONS)
    if data is None:
        return {}
    rows = data.get("exceptions") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("schema_version") != EXCEPTIONS_VERSION
            or not isinstance(rows, list)
            or any(not isinstance(r, dict) or set(r) != EXCEPTION_KEYS for r in rows)):
        raise ValueError("RULE_COVERAGE_EXCEPTIONS_INVALID")
    return {r["rule_code"]: r for r in rows}


def _cutoff(reuse, atoms) -> str:
    policy = (reuse or {}).get("finding_policy")
    if isinstance(policy, dict) and isinstance(policy.get("cutoff_commit"), str):
        return policy["cutoff_commit"]
    base = ((atoms or {}).get("target_binding") or {}).get("base_head_sha")
    return base if isinstance(base, str) and base else "HEAD"


def check(root: Path, request: str) -> dict:
    from pilot.orchestrator.reuse_assessment import collect_findings
    root = Path(root)
    folder = storage_path("requests_root", request, root=root)
    analysis = _json(folder / "analysis.json")
    if not isinstance(analysis, dict):
        raise ValueError("RULE_COVERAGE_ANALYSIS_MISSING")
    reuse = _json(folder / "reuse_assessment.json") or {}
    plan = _json(folder / "lots.json") or {}
    atoms = _json(folder / "atomized_inputs.json") or {}
    rules = {r["rule_code"] for r in analysis.get("applicable_rules", [])}
    rows_by_rid = {r["requirement_id"]: r for r in reuse.get("obligations", [])}
    approved = exceptions(root)

    lotted, characterized = {}, {}
    for lot in plan.get("lots", []):
        # Same rule as implemented_registry: CONTRATO/INFRA lots list rules but
        # implement none; a characterization lot implements none either.
        implementing = lot.get("area") not in NON_IMPLEMENTING_AREAS and not lot.get("lot_kind")
        for rid in (lot.get("requirement_ids", []) if implementing else []):
            rule = _base_rule(rid, rules)
            if rule:
                lotted.setdefault(rule, []).append(lot["id"] + ":" + rid)
        ref = lot.get("characterization_ref") or {}
        for rid in list(ref.get("characterized_requirement_ids", [])) + list(
                lot.get("characterized_requirement_ids", [])):
            rule = _base_rule(rid, rules)
            if rule:
                characterized.setdefault(rule, set()).add(ref.get("suite_path") or lot["id"])

    cutoff = _cutoff(reuse, atoms)
    collected = collect_findings(root, cutoff, request)
    open_by_rule, informed_by_rule, closed_by_rule = {}, {}, {}
    for d in collected["defects"]:
        if d["rule_code"] in rules:
            open_by_rule.setdefault(d["rule_code"], []).append(d["finding"])
    for d in collected["informed"]:
        if d["rule_code"] in rules:
            informed_by_rule.setdefault(d["rule_code"], []).append(d["finding"] + ":" + d["kind"])
    for d in collected["closed"]:
        if d["rule_code"] in rules:
            closed_by_rule.setdefault(d["rule_code"], []).append(d["finding"])
    # CHG-0888: an accepted risk is not a verified closure; it is only noted.
    accepted_by_rule = {}
    for d in collected.get("accepted_risks", []):
        if d["rule_code"] in rules:
            accepted_by_rule.setdefault(d["rule_code"], []).append(
                "RIESGO_ACEPTADO_" + d["status"] + ":" + d["finding"] + ":" + d["review_by"])

    rows = []
    for rule in sorted(rules):
        rids = sorted(rid for rid in rows_by_rid if _base_rule(rid, rules) == rule)
        row = {"rule_code": rule, "requirement_ids": rids,
               "reuse_decisions": sorted({rows_by_rid[r]["decision"] for r in rids}),
               "lots": sorted(lotted.get(rule, [])),
               "characterization_not_counted": sorted(characterized.get(rule, [])),
               "open_findings": sorted(open_by_rule.get(rule, [])),
               "informed_findings_do_not_reopen": sorted(informed_by_rule.get(rule, [])),
               "closed_findings": sorted(closed_by_rule.get(rule, [])),
               "notes": sorted(accepted_by_rule.get(rule, []))}
        by_finding = sorted({f for r in rids for f in
                             rows_by_rid[r].get("evidence", {}).get("findings", [])
                             if rows_by_rid[r].get("evidence", {}).get("kind") == "open_audit_finding"})
        if rule in lotted:
            status = "A_LOTE"
            if by_finding:
                row["notes"].append("EN_LOTE_POR_HALLAZGO:" + ",".join(by_finding))
            in_lot = {x.split(":", 1)[1] for x in lotted[rule]}
            for rid in rids:
                sibling = rows_by_rid[rid]
                if rid in in_lot or sibling["decision"] != "REUSE_AS_IS":
                    continue
                findings = (sibling.get("evidence", {}).get("open_findings")
                            or row["open_findings"])
                migration = MIGRATION.search(sibling.get("path") or "")
                if findings and (migration or sibling.get("reason")
                                 == "HALLAZGO_ABIERTO_DATA_SOLO_LECTURA"):
                    names = ",".join(f.split(":", 1)[1] for f in sorted(findings))
                    row["notes"].append(
                        rid + ": hermano reutilizado con hallazgo abierto (" + names + "); "
                        + (migration.group(1) + " de solo lectura" if migration
                           else "componente existente de solo lectura")
                        + "; un cambio de esquema, si hiciera falta, queda para un pedido posterior")
                else:
                    row["notes"].append("REQUISITO_HERMANO_REUTILIZADO:" + rid)
        elif rule in closed_by_rule and not row["open_findings"]:
            status = "B_REUSO_VERIFICADO:CIERRE"
        elif rule in approved:
            status = "C_EXCEPCION_APROBADA"
            row["notes"].append("EXCEPCION:" + approved[rule]["reason"])
        elif row["open_findings"]:
            status = "SIN_COBERTURA:REUSO_CON_HALLAZGO_ABIERTO"
        else:
            status = "SIN_COBERTURA:REUSO_SIN_VERIFICACION"
        row["status"] = status
        rows.append(row)
    summary = {}
    for row in rows:
        summary[row["status"]] = summary.get(row["status"], 0) + 1
    return {"schema_version": "T7_RULE_COVERAGE_SHADOW_V1", "request": request,
            "mode": "SHADOW", "characterization_counts": False,
            "cutoff_commit": collected["cutoff_commit"],
            "applicable_rules": len(rules), "lots": [lot["id"] for lot in plan.get("lots", [])],
            "summary": dict(sorted(summary.items())),
            "without_lot": sorted(r["rule_code"] for r in rows if r["status"] != "A_LOTE"),
            "rules": rows}


def render(report: dict) -> str:
    lines = [f"### Cobertura de reglas (sombra) — {report['request']}", "",
             f"Corte: `{report['cutoff_commit']}` · reglas: {report['applicable_rules']}"
             f" · sin lote: {len(report['without_lot'])} · la caracterización no cuenta", ""]
    lines += [f"- {k}: {v}" for k, v in report["summary"].items()]
    lines += ["", "| Regla | Veredicto | Lotes | Hallazgos abiertos | Informados | Notas |",
              "|---|---|---|---|---|---|"]
    for r in report["rules"]:
        lines.append("| " + " | ".join([
            r["rule_code"], r["status"], ", ".join(r["lots"]) or "-",
            ", ".join(r["open_findings"]) or "-",
            ", ".join(r["informed_findings_do_not_reopen"]) or "-",
            "; ".join(r["notes"] + [("caracterización (no cuenta): "
                                     + ", ".join(r["characterization_not_counted"]))]
                      if r["characterization_not_counted"] else r["notes"]) or "-"]) + " |")
    return "\n".join(lines) + "\n"


def shadow_report(root: Path, request: str) -> dict:
    report = check(root, request)
    for r in report["rules"]:
        print("RULE_COVERAGE_SHADOW:" + request + ":" + r["rule_code"] + ":" + r["status"],
              file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(render(report))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--summary", action="store_true",
                        help="also append the Markdown table to GITHUB_STEP_SUMMARY")
    args = parser.parse_args()
    report = shadow_report(args.root.resolve(), args.request_id) if args.summary \
        else check(args.root.resolve(), args.request_id)
    print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
