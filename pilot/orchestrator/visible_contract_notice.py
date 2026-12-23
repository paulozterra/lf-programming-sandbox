"""CHG-0889: publish T7's visible-test/contract report on the request issue.

T7 writes one report per request (visible_contract.write_report) to a folder
outside the repository; this step comments it once on the request's issue,
blocked or not (unbound cases are a published warning, never silent). The
issue number comes from the request's committed metadata and must match its
slug. Idempotent by a marker with the request and the base commit.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SLUG = re.compile(r"req-([1-9][0-9]*)\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
LIMIT = 60_000


def body(report: dict) -> str:
    slug, sha = report["request"], report["base_sha"]
    lines = [f"<!-- LF_VISIBLE_CONTRACT:{slug}:{sha} -->",
             f"**Pruebas visibles frente al contrato de `{report['screen']}`** (T7, CHG-0889)"]
    if report["contradictions"]:
        lines.append("Bloqueo: `VISIBLE_TEST_CONTRADICTS_CONTRACT`. No se abrió ningún lote ni se "
                     "consumió ningún intento.")
    elif report["underivable"]:
        lines.append("Bloqueo: `VISIBLE_TEST_CONTRACT_UNDERIVABLE`. Decide el owner; no se inventa "
                     "ningún valor.")
    else:
        lines.append("Sin bloqueo: solo hay casos sin vínculo (aviso).")
    if report["contradictions"]:
        lines.append(f"\nContradicciones ({len(report['contradictions'])}):")
        lines += [f"- `{d['code']}` en `{d['file']}` (viewport {d['viewport']}, tolerancia "
                  f"{d['tolerance_px']} px; contrato: {d['derived_from']})"
                  for d in report["contradictions"]]
    if report["underivable"]:
        lines.append(f"\nNo derivables ({len(report['underivable'])}):")
        lines += [f"- `{d['code']}` `{d['property']}`: {d['reason']}" for d in report["underivable"]]
    if report["unbound"]:
        lines.append(f"\nSin vínculo, aviso que no bloquea ({len(report['unbound'])}):")
        lines += [f"- `{d['case']}`" + (f" `{d['property']}`" if d["property"] else "")
                  + f": {d['reason']}" for d in report["unbound"]]
    if report["contradictions"] or report["underivable"]:
        lines.append("\nResolución gobernada: un PR de la ruta con su CHG actualiza solo los casos en "
                     "contradicción (`pilot/orchestrator/visible_contract.py resolve`), o el owner "
                     "decide los no derivables en `pilot/registry/visible_contract_bindings.json`. "
                     "Lo integra el owner o la recuperación gobernada; después el lote se abre "
                     "normal. Ver `pilot/orchestrator/README_VISIBLE_CONTRACT.md`.")
    text = "\n".join(lines)
    return text if len(text) <= LIMIT else text[:LIMIT] + "\n…(recortado)"


def _gh(args: list[str], payload: dict | None = None):
    done = subprocess.run(["gh", "api", *args] + (["--input", "-"] if payload is not None else []),
                          input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("VISIBLE_CONTRACT_NOTICE_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def notify(root: Path, report_file: Path, repo: str, gh=_gh) -> str:
    report = json.loads(report_file.read_text("utf-8"))
    slug = report.get("request")
    match = SLUG.fullmatch(slug) if isinstance(slug, str) else None
    if match is None or not SHA.fullmatch(str(report.get("base_sha"))) \
            or report_file.name != slug + ".json":
        return "VISIBLE_CONTRACT_NOTICE_REPORT_INVALID"
    number = int(match.group(1))
    from pilot.config.project_config import storage_path
    meta = json.loads((storage_path("requests_root", root=root) / slug
                       / "request_meta.json").read_text("utf-8"))
    if meta.get("issue") != number:
        return "VISIBLE_CONTRACT_NOTICE_ISSUE_INVALID"
    issue = gh([f"repos/{repo}/issues/{number}"])
    if (not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open"
            or "lf-request" not in {x.get("name") for x in issue.get("labels", [])}):
        return "VISIBLE_CONTRACT_NOTICE_ISSUE_NOT_OPEN"
    marker = f"<!-- LF_VISIBLE_CONTRACT:{slug}:{report['base_sha']} -->"
    comments = gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"])
    flat = [c for page in comments or [] for c in (page if isinstance(page, list) else [page])]
    if any(marker in str(c.get("body", "")) and (c.get("user") or {}).get("login")
           == route_identity.ACTIONS_BOT for c in flat if isinstance(c, dict)):
        return "VISIBLE_CONTRACT_NOTICE_ALREADY_POSTED"
    gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": body(report)})
    return "VISIBLE_CONTRACT_NOTICE_POSTED"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--reports", type=Path, required=True)
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("VISIBLE_CONTRACT_NOTICE_REPO_INVALID", file=sys.stderr)
        return 1
    if not args.reports.is_dir():
        print("VISIBLE_CONTRACT_NOTICE_NONE")
        return 0
    failed = False
    for report_file in sorted(args.reports.glob("*.json")):
        try:
            outcome = notify(args.root.resolve(), report_file, repo)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            outcome, failed = "VISIBLE_CONTRACT_NOTICE_FAILED:" + type(exc).__name__, True
        print(report_file.stem + ":" + outcome)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
