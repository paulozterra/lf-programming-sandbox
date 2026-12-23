"""CHG-0915: publish T7's "ficha lista para programar" result on the request issue.

T7 writes one report per request (t7_entry._ficha_readiness) to a folder
outside the repository. This step comments it once on the request's issue and,
when the ficha has gaps, adds the label ``ficha-incompleta``. Warning only: the
owner may stop the request with the existing request control; otherwise the
route goes on. A check that could not run is published as
``FICHA_REVISION_NO_DISPONIBLE`` (never a silent failure); when this step
itself fails, the workflow's fallback step publishes that same code for every
report this step did not mark as posted.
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
GAP = re.compile(r"FICHA_INCOMPLETA:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+(?:#[A-Za-z0-9_.-]+)?:[A-Za-z0-9_.-]+\Z")
LABEL = "ficha-incompleta"
LABEL_COLOR = "FBCA04"
LABEL_DESCRIPTION = "La ficha no define interacción o petición de servicio (aviso, CHG-0915)"
UNAVAILABLE = "FICHA_REVISION_NO_DISPONIBLE"
LIMIT = 60_000


def marker(slug: str, sha: str) -> str:
    return f"<!-- LF_FICHA_GAPS:{slug}:{sha} -->"


def deferred_lines(report: dict) -> list[str]:
    """Owner decision 14/12/2026: what the ficha defers (DIFERIDO, no bloquea)."""
    from analysis.host import deferred_items
    return deferred_items.markdown(
        report.get("deferred"),
        "**DIFERIDO** (no bloquea): la ficha deja esto para después. No se construye en este pedido, "
        "GPT no lo programa y el examinador no lo examina; vuelve en un pedido `modifica` con la ficha "
        "actualizada.")


def body(report: dict) -> str:
    slug, sha = report["request"], report["base_sha"]
    lines = [marker(slug, sha), "**Ficha lista para programar** (T7, CHG-0915, modo aviso)"]
    if report.get("status") != "OK":
        reason = str(report.get("reason") or "")
        reason = reason if re.fullmatch(r"[A-Za-z0-9_]{1,64}", reason) else "DESCONOCIDO"
        lines.append(f"`{UNAVAILABLE}` ({reason}): el control no pudo revisar la ficha. La admisión "
                     "sigue sin brechas anotadas; revisar el run de T7.")
        return "\n".join(lines)
    gaps = [g for g in report.get("gaps") or [] if isinstance(g, str) and GAP.fullmatch(g)]
    lines += deferred_lines(report)
    if not gaps:
        lines.append("La ficha define todo lo que el control pide para lo que el usuario ve o toca y las peticiones de servicios.")
        return "\n".join(lines)
    blocking = [g for g in report.get("blocking") or [] if isinstance(g, str) and g in gaps]
    if blocking:
        # Owner decision 13/12/2026 (point 3): checklist severity.
        lines.append(f"La ficha tiene {len(blocking)} brechas que **BLOQUEAN**: el pedido se detiene en "
                     "el análisis con un paquete de decisión y no llega a programación.")
        lines.append("")
        lines += [f"- `{g}`" for g in blocking]
        lines.append("")
        gaps = [g for g in gaps if g not in blocking]
        if not gaps:
            text = "\n".join(lines)
            return text if len(text) <= LIMIT else text[:LIMIT] + "\n…(recortado)"
    lines.append(f"La ficha no define {len(gaps)} aspectos de interacción o peticiones de servicios. **No bloquea.**")
    lines.append("")
    lines += [f"- `{g}`" for g in gaps]
    lines.append("")
    lines.append("Cada brecha viaja como **no definido**: al constructor (\"lo decides tú; no se "
                 "examina\") y al examinador (\"no lo examines\"). El owner puede parar el pedido con "
                 "el control del pedido (SUSPENDING/SUSPENDED) o cerrando el issue; si no lo hace, la "
                 "ruta sigue. Para confirmar o descartar brechas: `pilot/registry/ficha_gap_reviews.json`.")
    text = "\n".join(lines)
    return text if len(text) <= LIMIT else text[:LIMIT] + "\n…(recortado)"


def _gh(args: list[str], payload: dict | None = None):
    done = subprocess.run(["gh", "api", *args] + (["--input", "-"] if payload is not None else []),
                          input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("FICHA_GAPS_NOTICE_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _label(repo: str, number: int, gh) -> None:
    try:
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/labels"], {"labels": [LABEL]})
    except RuntimeError:
        try:  # first use in the repository: create the label, then retry once
            gh(["-X", "POST", f"repos/{repo}/labels"],
               {"name": LABEL, "color": LABEL_COLOR, "description": LABEL_DESCRIPTION})
        except RuntimeError:
            pass
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/labels"], {"labels": [LABEL]})


def notify(root: Path, report_file: Path, repo: str, gh=_gh) -> str:
    report = json.loads(report_file.read_text("utf-8"))
    slug = report.get("request")
    match = SLUG.fullmatch(slug) if isinstance(slug, str) else None
    if match is None or not SHA.fullmatch(str(report.get("base_sha"))) \
            or report_file.name != slug + ".json":
        return "FICHA_GAPS_NOTICE_REPORT_INVALID"
    number = int(match.group(1))
    from pilot.config.project_config import storage_path
    meta = json.loads((storage_path("requests_root", root=root) / slug
                       / "request_meta.json").read_text("utf-8"))
    if meta.get("issue") != number:
        return "FICHA_GAPS_NOTICE_ISSUE_INVALID"
    issue = gh([f"repos/{repo}/issues/{number}"])
    if (not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open"
            or "lf-request" not in {x.get("name") for x in issue.get("labels", [])}):
        return "FICHA_GAPS_NOTICE_ISSUE_NOT_OPEN"
    sign = marker(slug, report["base_sha"])
    comments = gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"])
    flat = [c for page in comments or [] for c in (page if isinstance(page, list) else [page])]
    if any(sign in str(c.get("body", "")) and (c.get("user") or {}).get("login")
           == route_identity.ACTIONS_BOT for c in flat if isinstance(c, dict)):
        return "FICHA_GAPS_NOTICE_ALREADY_POSTED"
    gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": body(report)})
    if report.get("status") == "OK" and report.get("gaps"):
        _label(repo, number, gh)
    return "FICHA_GAPS_NOTICE_POSTED"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--reports", type=Path, required=True)
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("FICHA_GAPS_NOTICE_REPO_INVALID", file=sys.stderr)
        return 1
    if not args.reports.is_dir():
        print("FICHA_GAPS_NOTICE_NONE")
        return 0
    failed = False
    for report_file in sorted(args.reports.glob("req-*.json")):
        try:
            outcome = notify(args.root.resolve(), report_file, repo)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError,
                subprocess.SubprocessError) as exc:
            outcome, failed = "FICHA_GAPS_NOTICE_FAILED:" + type(exc).__name__, True
        if outcome in ("FICHA_GAPS_NOTICE_POSTED", "FICHA_GAPS_NOTICE_ALREADY_POSTED"):
            # The fallback step skips what was published here.
            report_file.with_suffix(".posted").write_text(outcome + "\n", "utf-8")
        print(report_file.stem + ":" + outcome)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
