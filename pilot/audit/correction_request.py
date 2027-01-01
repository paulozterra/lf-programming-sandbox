#!/usr/bin/env python3
"""CHG-1125: prepare the correction request of an audit with open defects.

Until now an audit DEFECT went back to Programming only if some later request
touched the same rule (T7, CHG-0788); nothing asked for that request. This
step, run by T48 (its workflow) on every push to main, reads the open
findings exactly as T7 does (`collect_findings` at HEAD: owner closures,
accepted risks, ficha gaps and, CHG-1125, later audits that verified the
correction) and, per audited request with open CONFIRMED DEFECTs, opens one
issue labelled `correccion-auditoria`:

* the open defects (id, rule, file, defect) and, when a later request already
  inherited them, which one;
* the link to open the request `modifica <ficha>` with the route's own form
  (issue_intake still attests author and text: this issue never starts a
  request by itself, the owner does);
* the GOVERNANCE_GAP and FICHA_BRECHA findings of that audit, for the owner
  and Analysis (they never reopen a rule).

When every defect of that audit is closed (verified or by the owner), the open
issue is closed with a comment. A closed issue is never reopened here.

Idempotent by the marker `<!-- correccion-auditoria:<request> -->`. `--dry-run`
prints the plan and writes nothing; the workflow runs it in dry-run until the
owner sets the repository variable AUDIT_CORRECTION_LIVE=true (rule 8).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from request_trigger import gh, _paged  # noqa: E402
from pilot.config.project_config import storage  # noqa: E402
from pilot.orchestrator.reuse_assessment import ReuseBlocked, collect_findings  # noqa: E402
from pilot.orchestrator.visual_defects import PREFIX as VISUAL, is_visual  # noqa: E402

LABEL = "correccion-auditoria"
MARK = "<!-- correccion-auditoria:{request} -->"
MARK_RE = re.compile(r"<!-- correccion-auditoria:(req-[1-9][0-9]*) -->")
ORIGIN = re.compile(r"(req-[1-9][0-9]*):(F-[A-Z0-9][A-Z0-9_-]*)\Z")
FICHA = re.compile(r"\A\s*(?:implementa|modifica)\s+(SBX-[A-Z0-9-]+)\b", re.IGNORECASE)
FORM = "nuevo-pedido.yml"
TEXT_MAX = 180


def _cell(text) -> str:
    text = " ".join(str(text or "").split()).replace("|", "\\|")
    return text if len(text) <= TEXT_MAX else text[:TEXT_MAX - 1] + "…"


def _report_rows(root: Path, sha: str, path: str) -> dict:
    shown = subprocess.run(["git", "show", f"{sha}:{path}"], cwd=root, capture_output=True,
                           text=True).stdout
    try:
        rows = json.loads(shown).get("findings", [])
    except (ValueError, AttributeError):
        return {}
    return {f["id"]: f for f in rows if isinstance(f, dict) and isinstance(f.get("id"), str)}


def _ficha(root: Path, request: str) -> str | None:
    file = root / storage()["requests_root"] / request / "request.md"
    try:
        match = FICHA.match(file.read_text("utf-8"))
    except OSError:
        return None
    return match.group(1).upper() if match else None


def _inherited_by(root: Path) -> dict:
    """{finding: [requests whose T7 already handed it to a lot]}."""
    out = {}
    for receipt in sorted((root / storage()["requests_root"]).glob("req-*/reuse_assessment.json")):
        try:
            policy = json.loads(receipt.read_text("utf-8")).get("finding_policy") or {}
        except (OSError, ValueError, AttributeError):
            continue
        for d in policy.get("open_defects", []):
            if isinstance(d, dict) and isinstance(d.get("finding"), str):
                out.setdefault(d["finding"], []).append(receipt.parent.name)
    return out


def plan(root: Path = ROOT, commit: str = "HEAD") -> dict:
    """{request: {"defects": [...], "governance": [...], "ficha": ...}} of open audits."""
    collected = collect_findings(root, commit, "")
    sha = collected["cutoff_commit"]
    inherited = _inherited_by(root)
    rows_cache, out = {}, {}

    def detail(d):
        if d["report"] not in rows_cache:
            rows_cache[d["report"]] = _report_rows(root, sha, d["report"])
        return rows_cache[d["report"]].get(ORIGIN.fullmatch(d["finding"]).group(2), {})
    for d in collected["defects"]:
        match = ORIGIN.fullmatch(d["finding"])
        if match is None:   # rollback debts: the CI cycle owns them
            continue
        request = match.group(1)
        f = detail(d)
        later = [r for r in inherited.get(d["finding"], []) if r != request]
        out.setdefault(request, {"defects": [], "governance": []})["defects"].append({
            "finding": d["finding"], "rule_code": d["rule_code"], "file": d.get("file"),
            "severity": f.get("severity"), "defect": _cell(f.get("defect") or f.get("title")),
            "inherited_by": sorted(later)})
    for d in collected["informed"]:
        match = ORIGIN.fullmatch(d["finding"])
        if match and match.group(1) in out:
            out[match.group(1)]["governance"].append({
                "finding": d["finding"], "rule_code": d["rule_code"], "kind": d["kind"],
                "defect": _cell(detail(d).get("defect"))})
    for request, row in out.items():
        row["ficha"] = _ficha(root, request)
    moved = {}   # CHG-1243: closed because another finding records what is left
    for d in collected.get("recorded_in", []):
        match = ORIGIN.fullmatch(d["finding"])
        if match and d["status"] == "VIGENTE":
            moved.setdefault(match.group(1), []).append((d["finding"], d["recorded_in"]))
    return {"commit": sha, "requests": dict(sorted(out.items())),
            "recorded_in": {k: sorted(v) for k, v in sorted(moved.items())}}


def issue_body(request: str, row: dict, repo: str) -> str:
    lines = [MARK.format(request=request), "",
             f"La auditoría de `{request}` tiene **{len(row['defects'])} defectos confirmados abiertos**. "
             "Nadie los ha corregido ni cerrado todavía.", "",
             "| Hallazgo | Regla | Archivo | Defecto | Ya heredado por |", "|---|---|---|---|---|"]
    for d in row["defects"]:
        lines.append(f"| `{d['finding']}` | `{d['rule_code']}` | `{d['file']}` | {d['defect']} | "
                     f"{', '.join(d['inherited_by']) or '—'} |")
    if any(is_visual(d["finding"]) for d in row["defects"]):   # CHG-1247
        lines += ["", f"Los `{VISUAL}…` los midió la revisión UX, no la auditoría: los cierra la revisión UX del "
                  "pedido que los corrija."]
    lines.append("")
    if row["ficha"]:
        text = f"modifica {row['ficha']}"
        url = f"https://github.com/{repo}/issues/new?template={FORM}&pedido={quote(text)}"
        lines += ["**Para corregir:** abre el pedido con el formulario de la ruta: "
                  f"[`{text}`]({url}). T7 reabre cada regla con su defecto abierto y el plan de lotes "
                  "exige un lote que lo corrija. La auditoría de ese pedido declara en "
                  "`finding_verifications.json` qué hallazgos quedaron corregidos, y así se cierran.", ""]
    else:
        lines += ["No se pudo leer la ficha del pedido: ábrelo a mano con `modifica <ficha>`.", ""]
    if row["governance"]:
        lines += ["**Para el owner o Análisis** (no reabren reglas):", ""]
        lines += [f"- `{g['finding']}` ({g['kind']}, `{g['rule_code']}`): {g['defect']}"
                  for g in row["governance"]]
        lines.append("")
    lines.append("Este issue no arranca ningún pedido. Se cierra solo cuando todos los defectos de la "
                 "lista quedan cerrados.")
    return "\n".join(lines)


def existing(repo: str) -> dict:
    """{request: issue} of every correccion-auditoria issue (open or closed)."""
    out = {}
    for item in _paged(f"repos/{repo}/issues?labels={LABEL}&state=all"):
        match = MARK_RE.search(item.get("body") or "")
        if match and not item.get("pull_request"):
            out.setdefault(match.group(1), item)
    return out


def run(repo: str, dry_run: bool, root: Path = ROOT) -> dict:
    current = plan(root)
    issues = {} if dry_run else existing(repo)
    opened, closed, kept = [], [], []
    for request, row in current["requests"].items():
        if request in issues:
            kept.append({"request": request, "issue": issues[request]["number"]})
            continue
        if dry_run:
            opened.append({"request": request, "defects": len(row["defects"]), "ficha": row["ficha"]})
            continue
        issue = json.loads(gh(f"repos/{repo}/issues", data={
            "title": f"[CORRECCION] {request}: {len(row['defects'])} defectos de auditoría abiertos",
            "labels": [LABEL], "body": issue_body(request, row, repo)}))
        opened.append({"request": request, "issue": issue["number"]})
    for request, issue in issues.items():
        if request in current["requests"] or issue.get("state") != "open":
            continue
        gh(f"repos/{repo}/issues/{issue['number']}/comments", data={"body": (
            f"Todos los defectos de la auditoría de `{request}` constan cerrados en main "
            f"(commit `{current['commit']}`). Se cierra."
            + "".join(f"\n- `{old}`: lo que falta queda en `{new}`, no está corregido."
                      for old, new in current["recorded_in"].get(request, [])))})
        gh(f"repos/{repo}/issues/{issue['number']}", "-X", "PATCH", data={"state": "closed"})
        closed.append({"request": request, "issue": issue["number"]})
    return {"status": "AUDIT_CORRECTION_DONE", "dry_run": dry_run, "commit": current["commit"],
            "opened": opened, "closed": closed, "kept": kept}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repository", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    try:
        print(json.dumps(run(a.repository, a.dry_run), ensure_ascii=False, sort_keys=True))
        return 0
    except (ReuseBlocked, RuntimeError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"status": "AUDIT_CORRECTION_BLOCKED", "reason": str(exc)[:200]}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
