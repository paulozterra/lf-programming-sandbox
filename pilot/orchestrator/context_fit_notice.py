"""CHG-1236: say on the request issue, at planning time, which lots the route
could not register in a dry run.

T7 already registers every lot of a new request in a disposable clone
(context_fit.t7_rows, the registration's own assembler). When that dry run
stops for anything but the size of the context, the lot is ``UNMEASURED``:
until now only a line in the run's log, so the cause came back hours later,
at the lot's exam. T7 hands this step a report (``write``) only when there is
something to say; the step comments it once on the request's issue.

Warning only: it never stops a request nor a lot, and it closes nothing; when
T7 stops the request for another lot (one that does not fit), it says so. The
text is a lot, its area and the registration's own code with its first detail,
both checked against a closed shape; never content, and never a holdout path.
A normal request costs no GitHub call.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pilot.orchestrator import visible_contract_notice as notices

route_identity = notices.route_identity   # CHG-1207: never written by hand

REPORT_DIR_ENV = "LF_CONTEXT_FIT_REPORT_DIR"
UNKNOWN = "CAUSA_NO_DECLARADA"
CODE = re.compile(r"[A-Z][A-Z0-9_]{2,79}\Z")
DETAIL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,119}\Z")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


def cause(reason) -> str:
    """``CODE`` or ``CODE:detail``; anything else is not repeated."""
    code, _, detail = str(reason or "").partition(":")
    if not CODE.fullmatch(code):
        return UNKNOWN
    if DETAIL.fullmatch(detail) and "holdout" not in detail.lower():
        return code + ":" + detail
    return code


def write(slug: str, base_sha, rows=(), *, error: str | None = None,
          plan: dict | None = None, stopped: bool = False) -> None:
    """T7's side: the report of the lots that could not be registered (or of a
    dry run that failed whole, ``error``: the exception's type). ``plan``: the
    chain after a split, whose task names replace the measured ones (found by
    lot id). ``stopped``: T7 stops the request. Nothing is written when every lot was measured, nor outside the T7 workflow. Never
    raises: the notice must not change the admission."""
    out = os.environ.get(REPORT_DIR_ENV)
    try:
        names = {b["lot_id"]: b["task_name"]
                 for b in ((plan or {}).get("plan") or plan or {}).get("bindings", [])}
        lots = [{"task": names.get(r.get("lot_id"), r.get("task")), "area": r.get("area"), "cause": cause(r.get("reason")),
                 "pending": r.get("exactness") == "LOWER_BOUND"}
                for r in rows if r.get("verdict") == "UNMEASURED"]
        if not out or not (lots or error):
            return
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / (slug + ".json")).write_text(json.dumps(
            {"request": slug, "base_sha": base_sha, "lots": lots, "error": error,
             "stopped": bool(stopped)},
            ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8")
    except Exception as exc:  # noqa: BLE001 - reported, the admission goes on
        print("T7_CONTEXT_FIT_NOTICE:REPORT_NOT_WRITTEN:" + type(exc).__name__, file=sys.stderr)


def marker(report: dict) -> str:
    return f"<!-- LF_CONTEXT_FIT:{report['request']}:{report['base_sha']} -->"


def body(report: dict) -> str:
    lines = [marker(report), "**Aviso temprano: lotes que la ruta no puede registrar hoy** (T7, CHG-1236)"]
    if report.get("error"):
        kind = str(report["error"])
        kind = kind if NAME.fullmatch(kind) else UNKNOWN
        lines.append(f"El registro en seco de los lotes falló completo (`{kind}`), así que no se sabe "
                     "si se pueden registrar. Revisar la corrida de T7."
                     + (" **El pedido se detuvo.**" if report.get("stopped") else ""))
        return "\n".join(lines)
    lines.append("Al planificar, la ruta comprueba cada lote en seco. Estos no pasaron y, si nada cambia, "
                 "pueden bloquearse al llegar a su examen:")
    lines.append("")
    pending = False
    for lot in report["lots"]:
        task, area = (v if NAME.fullmatch(str(v)) else "?" for v in (lot.get("task"), lot.get("area")))
        pending = pending or bool(lot.get("pending"))
        lines.append(f"- `{task}` ({area}): `{cause(lot.get('cause'))}`"
                     + (" (depende de otros lotes)" if lot.get("pending") else ""))
    lines.append("")
    if report.get("stopped"):
        lines.append("**El pedido se detuvo por otra causa:** un lote no cabe en su contexto. Conviene "
                     "revisar también estas antes de reanudarlo.")
    else:
        lines.append("**No detiene el pedido ni los demás lotes.** Conviene revisar la causa mientras "
                     "avanzan.")
    if pending:
        lines.append("Un lote que depende de otros se registró sin lo que ellos escribirán: su causa puede "
                     "desaparecer cuando se integren.")
    return "\n".join(lines)


def post_once(root: Path, report_file: Path, repo: str, gh, *, prefix: str, valid, sign, text) -> str:
    """Comment a T7 report once on its open request issue; ``prefix`` names the
    outcome (shared with inherited_scope_notice, CHG-1241)."""
    report = json.loads(report_file.read_text("utf-8"))
    slug = report.get("request")
    match = notices.SLUG.fullmatch(slug) if isinstance(slug, str) else None
    if (match is None or not notices.SHA.fullmatch(str(report.get("base_sha")))
            or report_file.name != slug + ".json" or not valid(report)):
        return prefix + "_REPORT_INVALID"
    number = int(match.group(1))
    from pilot.config.project_config import storage_path
    meta = json.loads((storage_path("requests_root", root=root) / slug
                       / "request_meta.json").read_text("utf-8"))
    if meta.get("issue") != number:
        return prefix + "_ISSUE_INVALID"
    issue = gh([f"repos/{repo}/issues/{number}"])
    if (not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open"
            or route_identity.LABEL_REQUEST not in {x.get("name") for x in issue.get("labels", [])}):
        return prefix + "_ISSUE_NOT_OPEN"
    comments = gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"])
    flat = [c for page in comments or [] for c in (page if isinstance(page, list) else [page])]
    if any(sign(report) in str(c.get("body", "")) and (c.get("user") or {}).get("login")
           == route_identity.ACTIONS_BOT for c in flat if isinstance(c, dict)):
        return prefix + "_ALREADY_POSTED"
    gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": text(report)})
    return prefix + "_POSTED"


def notify(root: Path, report_file: Path, repo: str, gh=notices._gh) -> str:
    return post_once(root, report_file, repo, gh, prefix="CONTEXT_FIT_NOTICE", sign=marker, text=body,
                     valid=lambda report: report.get("lots") or report.get("error"))


def run(argv, prefix: str, post) -> int:
    """The step: ``post`` for each report T7 left; none, no GitHub call."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--reports", type=Path, required=True)
    args = parser.parse_args(argv)
    files = sorted(args.reports.glob("req-*.json")) if args.reports.is_dir() else []
    if not files:
        print(prefix + "_NONE")
        return 0
    failed = False
    for report_file in files:
        try:
            outcome = post(args.root.resolve(), report_file, route_identity.ROUTE_REPO)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError,
                subprocess.SubprocessError) as exc:
            outcome, failed = prefix + "_FAILED:" + type(exc).__name__, True
        print(report_file.stem + ":" + outcome)
    return 1 if failed else 0


def main(argv=None) -> int:
    return run(argv, "CONTEXT_FIT_NOTICE", notify)


if __name__ == "__main__":
    raise SystemExit(main())
