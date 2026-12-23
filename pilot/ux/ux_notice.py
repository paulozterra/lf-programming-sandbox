"""CHG-1002: publish T7's UX-stage report (t7_stage) on GitHub.

T7 writes one report per NEW request to ``LF_UX_REPORT_DIR`` (outside the
repository). This step, for each report:

* ``REQUIRED``: opens the ``UX_REQUEST: <ficha>`` issue for the UX routine
  (label ``ux-request``, body from ``ux_request.issue``: codes and hashes
  only), unless an open one for that ficha already exists; then it says so,
  once, on the request's issue. In SHADOW mode the request goes on; in
  ENFORCED mode it waits with its PG-10 packet.
* a ``notice`` (owner, 16/12/2026: the prototype changed and the plan has no
  FRONTEND lot): one comment on the request's issue, never a stop.
* anything else: nothing to publish.

It never changes T7's outcome; the workflow runs it with continue-on-error
while the stage is in SHADOW mode, and every outcome is printed.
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

from pilot.ux import t7_stage, ux_request

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SLUG = re.compile(r"req-([1-9][0-9]*)\Z")
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
BOT = route_identity.ACTIONS_BOT
LABEL_COLOR = "5319E7"
LABEL_DESCRIPTION = "La rutina UX deriva la especificación visual de la pantalla (CHG-1000)"


def notice_marker(slug: str, sha: str) -> str:
    return f"<!-- LF_UX_NOTICE:{slug}:{sha} -->"


def link_marker(slug: str, fixture: str) -> str:
    return f"<!-- LF_UX_LINK:{slug}:{fixture} -->"


def notice_body(report: dict) -> str:
    proto = report.get("prototype") or {}
    return "\n".join([
        notice_marker(report["request"], proto.get("content_sha256", "-")),
        "**Etapa UX (aviso, no frena):** el prototipo cambió y este pedido no lo implementa.",
        "",
        f"- Ficha: `{report['fixture']}`",
        f"- Huella del prototipo: `{proto.get('content_sha256')}`",
        f"- Áreas del plan: {', '.join('`' + a + '`' for a in report.get('plan_areas') or []) or 'ninguna'}",
        "",
        "El plan de este pedido no tiene lote FRONTEND, así que la etapa UX no entra (decisión del owner del "
        "16/12/2026). La especificación visual se pone al día con el próximo pedido que implemente la pantalla.",
    ])


def link_body(report: dict, number: int, created: bool) -> str:
    mode = report.get("mode")
    wait = ("El pedido queda en pausa con su paquete de decisión hasta que entre la especificación."
            if report.get("pauses") else
            "La etapa está en modo sombra: el pedido sigue y la especificación se usa cuando entre.")
    return "\n".join([
        link_marker(report["request"], report["fixture"]),
        f"**Etapa UX (`{mode}`):** la pantalla tiene prototipo y su especificación visual no está lista "
        f"(`{report.get('reason')}`).",
        "",
        f"- Solicitud para la rutina UX: #{number}" + (" (nueva)" if created else " (ya estaba abierta)"),
        *[f"- Hueco: `{g}`" for g in (report.get("gaps") or [])[:20]],
        "",
        wait,
    ])


def _gh(args: list[str], payload: dict | None = None):
    done = subprocess.run(["gh", "api", *args] + (["--input", "-"] if payload is not None else []),
                          input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("UX_NOTICE_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _flat(pages) -> list[dict]:
    return [x for page in pages or [] for x in (page if isinstance(page, list) else [page])
            if isinstance(x, dict)]


def _posted(repo: str, number: int, sign: str, gh) -> bool:
    comments = _flat(gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"]))
    return any(sign in str(c.get("body", "")) and (c.get("user") or {}).get("login") == BOT
               for c in comments)


def _request_issue(root: Path, slug: str, repo: str, gh) -> int | None:
    from pilot.config.project_config import storage_path
    number = int(SLUG.fullmatch(slug).group(1))
    meta = json.loads((storage_path("requests_root", root=root) / slug
                       / "request_meta.json").read_text("utf-8"))
    if meta.get("issue") != number:
        return None
    issue = gh([f"repos/{repo}/issues/{number}"])
    if (not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open"
            or "lf-request" not in {x.get("name") for x in issue.get("labels", [])}):
        return None
    return number


def _ux_issue(repo: str, report: dict, gh) -> tuple[int, bool]:
    """The open UX request of this ficha, or a new one (one per ficha)."""
    spec = report["issue"]
    label = spec["labels"][0]
    open_rows = _flat(gh(["--paginate", "--slurp",
                          f"repos/{repo}/issues?state=open&labels={label}&per_page=100"]))
    same = [x for x in open_rows if not x.get("pull_request") and x.get("title") == spec["title"]
            and (x.get("user") or {}).get("login") == BOT]
    if same:
        return min(int(x["number"]) for x in same), False
    try:
        created = gh(["-X", "POST", f"repos/{repo}/issues"], spec)
    except RuntimeError:
        try:  # first use in the repository: create the label, then retry once
            gh(["-X", "POST", f"repos/{repo}/labels"],
               {"name": label, "color": LABEL_COLOR, "description": LABEL_DESCRIPTION})
        except RuntimeError:
            pass
        created = gh(["-X", "POST", f"repos/{repo}/issues"], spec)
    return int(created["number"]), True


def notify(root: Path, report_file: Path, repo: str, gh=_gh) -> str:
    report = json.loads(report_file.read_text("utf-8"))
    slug = report.get("request")
    if (not isinstance(slug, str) or not SLUG.fullmatch(slug) or report_file.name != slug + ".json"
            or report.get("schema_version") != t7_stage.SCHEMA):
        return "UX_NOTICE_REPORT_INVALID"
    if report.get("status") != "OK":
        return "UX_NOTICE_STAGE_UNAVAILABLE"
    if not FIXTURE.fullmatch(str(report.get("fixture"))):
        return "UX_NOTICE_REPORT_INVALID"
    if report.get("outcome") == "REQUIRED":
        issue = report.get("issue") or {}
        if (not str(issue.get("title", "")).endswith(": " + report["fixture"])
                or issue.get("labels") != [ux_request.config()["issue"]["label"]]):
            return "UX_NOTICE_REPORT_INVALID"
        number = _request_issue(root, slug, repo, gh)
        if number is None:
            return "UX_NOTICE_ISSUE_NOT_OPEN"
        ux_number, created = _ux_issue(repo, report, gh)
        sign = link_marker(slug, report["fixture"])
        if not _posted(repo, number, sign, gh):
            gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"],
               {"body": link_body(report, ux_number, created)})
        return "UX_NOTICE_REQUEST_OPENED" if created else "UX_NOTICE_REQUEST_ALREADY_OPEN"
    if report.get("notice") == ux_request.NOTICE_PROTOTYPE_NOT_BUILT:
        number = _request_issue(root, slug, repo, gh)
        if number is None:
            return "UX_NOTICE_ISSUE_NOT_OPEN"
        sha = str((report.get("prototype") or {}).get("content_sha256"))
        if _posted(repo, number, notice_marker(slug, sha), gh):
            return "UX_NOTICE_ALREADY_POSTED"
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": notice_body(report)})
        return "UX_NOTICE_POSTED"
    return "UX_NOTICE_NOTHING_TO_PUBLISH"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--reports", type=Path, required=True)
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("UX_NOTICE_REPO_INVALID", file=sys.stderr)
        return 1
    if not args.reports.is_dir():
        print("UX_NOTICE_NONE")
        return 0
    failed = False
    calls = [0]

    def counted(args, payload=None):
        # CHG-1012: API_CALLS:UX_NOTICE (once per NEW request; the UX list is
        # read again per report on purpose: a report may have just created it).
        calls[0] += 1
        return _gh(args, payload)

    for report_file in sorted(args.reports.glob("req-*.json")):
        try:
            outcome = notify(args.root.resolve(), report_file, repo, gh=counted)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError,
                subprocess.SubprocessError) as exc:
            outcome, failed = "UX_NOTICE_FAILED:" + type(exc).__name__, True
        print(report_file.stem + ":" + outcome)
    print(f"API_CALLS:UX_NOTICE:{calls[0]}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
