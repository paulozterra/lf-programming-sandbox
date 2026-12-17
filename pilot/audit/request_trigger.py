#!/usr/bin/env python3
"""T48: open an audit request when a route request closes (REQUEST_CLOSED).

Generic per project: reads pilot/audit/projects/<project>.json. For every
request whose chain plan has all lots attested as integrated (the same proof
CP3.6 uses), and whose closing merge is not older than audit.since_commit,
opens one GitHub issue labelled `audit-request` carrying the derived
LF_DEEP_AUDIT_INPUT_V2. The auditor (a Claude routine, never the builder)
answers it with a PR under pilot/runs/<request>/audit/ that audit-stage.yml
validates. SHADOW mode: nothing here blocks a request.

Idempotent: a request with an existing audit directory or an existing
`audit-request` issue (open or closed) is skipped.

CHG-0783: one request whose state cannot be resolved is skipped (never
audited) instead of aborting the sweep; the run ends AUDIT_TRIGGER_DONE_WITH_SKIPS
(exit 3) with a ::warning:: and an owner alert. Enrolled synthetic requests
without an issue are skipped before the check, as before CHG-0625.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import build_input as bi  # noqa: E402
from audit_config import AuditConfigError, load  # noqa: E402
from pilot.orchestrator.request_lifecycle import require_finalized_audit, RequestStateError
from pilot.orchestrator import request_lifecycle as rl
from pilot.github_tokens import gh_read_env
from pilot.audit import audit_lifecycle as al
from pilot.config.project_config import storage, storage_path

LABEL = "audit-request"
MARK = "<!-- audit-request:{request} -->"
NON_ISSUE_SKIP = "AUDIT_SKIPPED:NON_ISSUE_REQUEST"
UNRESOLVED_SKIP = "AUDIT_SKIPPED:REQUEST_STATE_UNRESOLVED"
EXIT_SKIPPED = 3
ALERT_TITLE = "[LF ROUTE ALERT] T48 audit trigger"
ALERT_BODY = ("Alerta única de la ruta LF para el disparador de auditoría T48 "
              "(`audit-request.yml`): pedidos omitidos porque su estado no se pudo resolver "
              "y fallas del barrido completo. Como máximo un comentario por asunto, código y "
              "día. No contiene datos sensibles ni crea etiquetas.")
SAFE_CODE = re.compile(r"[A-Z][A-Z0-9_:]{1,95}")
SAFE_SUBJECT = re.compile(r"[a-z][a-z0-9_-]{0,63}|BARRIDO")


def gh(*args: str, data: dict | None = None) -> str:
    cmd = ["gh", "api", *args]
    if data is not None:
        cmd += ["--input", "-"]
    # CHG-1015: a read uses LF_GH_READ_TOKEN when the workflow exposes it; writes keep GH_TOKEN.
    out = subprocess.run(cmd, input=json.dumps(data) if data is not None else None,
                         capture_output=True, text=True, timeout=60, env=gh_read_env(cmd))
    if out.returncode != 0:
        raise RuntimeError("AUDIT_TRIGGER_GITHUB_FAILED")
    return out.stdout


def existing_requests(repo: str) -> set[str]:
    seen = set()
    for page in range(1, 11):
        items = json.loads(gh(f"repos/{repo}/issues?labels={LABEL}&state=all&per_page=100&page={page}"))
        for item in items:
            body = item.get("body") or ""
            if "<!-- audit-request:" in body:
                seen.add(body.split("<!-- audit-request:", 1)[1].split(" -->", 1)[0])
        if len(items) < 100:
            return seen
    raise RuntimeError("AUDIT_TRIGGER_PAGINATION")


def close_done(repo: str, root: Path = ROOT) -> list[dict]:
    """A4: close each open audit-request whose report is already on main."""
    closed = []
    items = json.loads(gh(f"repos/{repo}/issues?labels={LABEL}&state=open&per_page=100"))
    if len(items) >= 100:
        raise RuntimeError("AUDIT_TRIGGER_PAGINATION")
    for item in items:
        body = item.get("body") or ""
        if "<!-- audit-request:" not in body:
            continue
        req = body.split("<!-- audit-request:", 1)[1].split(" -->", 1)[0]
        report = storage_path("requests_root", req, root=root) / "audit/report.json"
        if not report.is_file():
            continue
        reader = lambda path: json.loads(gh(f"repos/{repo}/" + path))
        try:
            data = al.require_audit_issue(item["number"], repo, reader, root=root,
                                          expected_request=req)[2]
            from pilot.audit.historical_evidence import tree_blob
            main = subprocess.check_output(["git", "-C", str(root), "rev-parse",
                                            "refs/remotes/origin/main^{commit}"], text=True).strip()
            prefix = f"pilot/runs/{req}/audit/"
            if al.strict_json(tree_blob(root, main, prefix + "audit_input_v2.json")) != data:
                continue
            ctx = al.strict_json(tree_blob(root, main, prefix + "report.json")).get("audit_context", {})
            if ctx.get("source_revision") != data["base_commit"] or ctx.get("promotion_authorized") is not False:
                continue
        except (RequestStateError, OSError, ValueError, KeyError, subprocess.SubprocessError):
            continue
        head = subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%H", "--", str(report)],
                              capture_output=True, text=True).stdout.strip()
        if al.require_audit_issue(item["number"], repo, reader, root=root, expected_request=req)[2] != data:
            raise RequestStateError("AUDIT_PROVENANCE_UNVERIFIED")
        gh(f"repos/{repo}/issues/{item['number']}/comments",
           data={"body": f"Informe de auditoría fusionado: `{storage()['requests_root']}/{req}/audit/report.json` (commit `{head}`). Se cierra."})
        if al.require_audit_issue(item["number"], repo, reader, root=root, expected_request=req)[2] != data:
            raise RequestStateError("AUDIT_PROVENANCE_UNVERIFIED")
        gh("-X", "PATCH", f"repos/{repo}/issues/{item['number']}", data={"state": "closed", "state_reason": "completed"})
        closed.append({"request": req, "issue": item["number"], "commit": head})
    return closed


def is_ancestor(older: str, newer: str, root: Path = ROOT) -> bool:
    return subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", older, newer],
                          capture_output=True).returncode == 0


def _finalized_request(request: str, repo: str, root: Path, api=None) -> bool:
    if not isinstance(repo, str) or "/" not in repo:
        raise RequestStateError("REQUEST_STATE_UNRESOLVED")
    transport = api or (lambda endpoint: json.loads(gh(f"repos/{repo}/" + endpoint)))
    try:
        require_finalized_audit(request, transport, root=root)
    except RequestStateError as exc:
        if str(exc) in ("AUDIT_REQUEST_NOT_FINALIZED", "REQUEST_SUSPENDED"):
            return False
        raise
    return True


def _non_issue_request(request: str) -> bool:
    """An enrolled or retired (CHG-0877) synthetic request has no issue, so
    nothing to audit.

    Same allowlist and check that request_state() used before CHG-0625. An
    invalid allowlist raises REQUEST_STATE_UNRESOLVED (fail-closed)."""
    return not rl.REQUEST.fullmatch(request) and (
        rl._synthetic_allowed(request, rl.ALLOWLIST)
        or rl._synthetic_retired(request, rl.ALLOWLIST))


def safe_code(value: str) -> str:
    """Fixed codes only in annotations and alerts; never free text."""
    return value if SAFE_CODE.fullmatch(value or "") else "UNCLASSIFIED"


def sweep(config: dict, plans, root: Path = ROOT, *, repository: str = "",
          api=None) -> tuple[list[str], list[dict]]:
    """Candidates plus the requests skipped before the finalization filter.

    A request whose state cannot be resolved is never audited, but it no
    longer aborts the others (CHG-0783). It still aborts when the repository
    is invalid or when every issue request is unresolved (a global failure)."""
    import chain_lots as cl
    since = config["audit"].get("since_commit")
    out, skipped = [], []
    considered = non_issue = unresolved = 0
    for req, lots, _state, bindings in plans:
        considered += 1
        try:
            if _non_issue_request(req):
                non_issue += 1
                skipped.append({"request": req, "reason": NON_ISSUE_SKIP})
                continue
            # Integrated lots alone do not prove the issue was closed by T9.
            finalized = _finalized_request(req, repository, root, api)
        except RequestStateError as exc:
            if not isinstance(repository, str) or "/" not in repository:
                raise
            unresolved += 1
            code = safe_code(rl.describe(exc))
            print(json.dumps({"event": "audit_trigger_skip", "request": req, "reason": code}),
                  file=sys.stderr)
            skipped.append({"request": req, "reason": UNRESOLVED_SKIP, "code": code})
            continue
        if not finalized:
            continue
        ids = {lot["id"] for lot in lots.get("lots", [])}
        try:
            done = cl.completed_lots(lots, bindings, cl.first_parent_merges(req, root=root))
        except (SystemExit, ValueError, RuntimeError) as exc:  # one bad request never blocks the rest
            print(json.dumps({"event": "audit_trigger_skip", "request": req, "reason": str(exc)[:120]}),
                  file=sys.stderr)
            continue
        if not ids or set(done) != ids:
            continue
        close = bi.closing_merge([r["merge_sha"] for r in done.values()], root)
        if since and not is_ancestor(since, close, root):
            continue
        if (storage_path("requests_root", req, root=root) / "audit").exists():
            continue
        out.append(req)
    if unresolved and unresolved == considered - non_issue:
        raise RequestStateError(rl.CODE)
    return sorted(out), skipped


def candidates(config: dict, plans, root: Path = ROOT, *, repository: str = "", api=None) -> list[str]:
    """Closed requests whose close is at or after since_commit."""
    return sweep(config, plans, root, repository=repository, api=api)[0]


def _paged(path: str) -> list:
    rows = []
    for page in range(1, 11):
        items = json.loads(gh(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}"))
        if not isinstance(items, list):
            raise RuntimeError("AUDIT_TRIGGER_GITHUB_FAILED")
        rows += items
        if len(items) < 100:
            return rows
    raise RuntimeError("AUDIT_TRIGGER_PAGINATION")


def run_url() -> str:
    server, repo, run = (os.environ.get(k, "") for k in
                         ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    if server and repo and run.isdigit():
        return f"{server}/{repo}/actions/runs/{run}"
    return "(sin corrida de Actions)"


def alert_owner(repo: str, entries: list[tuple[str, str]], *, today: str | None = None) -> list[str]:
    """One route-alert issue; at most one comment per subject, code and UTC day."""
    if not entries:
        return []
    day = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    issues = [i for i in _paged(f"repos/{repo}/issues?state=open")
              if isinstance(i, dict) and i.get("title") == ALERT_TITLE and not i.get("pull_request")]
    if issues:
        number = min(i["number"] for i in issues)
    else:
        number = json.loads(gh(f"repos/{repo}/issues",
                               data={"title": ALERT_TITLE, "body": ALERT_BODY}))["number"]
    if type(number) is not int:
        raise RuntimeError("AUDIT_TRIGGER_GITHUB_FAILED")
    posted = "\n".join(str(c.get("body") or "") for c in _paged(f"repos/{repo}/issues/{number}/comments")
                       if isinstance(c, dict))
    sent = []
    for subject, code in entries:
        subject = subject if SAFE_SUBJECT.fullmatch(subject or "") else "UNCLASSIFIED"
        code = safe_code(code)
        marker = f"<!-- LF_T48_ALERT:{subject}:{code}:{day} -->"
        if marker in posted or marker in sent:
            continue
        if subject == "BARRIDO":
            text = (f"T48: el barrido de auditoría se bloqueó (`{code}`). Ningún pedido recibió "
                    f"issue `audit-request` en esta corrida. Corrida: {run_url()}")
        else:
            text = (f"T48: el pedido `{subject}` se omitió de la auditoría (`{code}`): su estado no "
                    f"se pudo resolver y no se audita hasta que se resuelva. Corrida: {run_url()}")
        gh(f"repos/{repo}/issues/{number}/comments", data={"body": marker + "\n" + text})
        sent.append(marker)
    return sent


def _alert(repo: str, entries: list[tuple[str, str]]) -> bool:
    try:
        alert_owner(repo, entries)
        return True
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"::error title=T48 audit trigger::alerta al owner no publicada: {safe_code(str(exc))}")
        return False


def issue_body(request: str, data: dict, config: dict) -> str:
    skill = config["audit"]["skill"]
    return "\n".join([
        MARK.format(request=request),
        f"Pedido cerrado: `{request}` · commit de cierre `{data['base_commit']}` · modo `{config['audit']['mode']}`.",
        "",
        f"Auditor: `{config['audit']['auditor']}` (nunca el constructor). Skill fijada: "
        f"`{skill['repository']}@{skill['commit']}` `{skill['path']}`.",
        "",
        f"Entregar en un PR: `{data['evidence_destination']}/audit_input_v2.json` (este JSON, sin cambios), "
        f"`report.json` (audit_report_v2) y la evidencia. `audit-stage.yml` lo valida.",
        "",
        "```json",
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True),
        "```",
    ])


WAKE_TITLE = "T48 audit request sweep {head}"


def pending(config: dict, plans, repository: str, root: Path = ROOT, *, api=None) -> list[str]:
    """Closed requests T48 would audit that still have no audit-request issue.

    Cheap filters first (an existing issue, open or closed, or an audit
    directory), so only the remaining requests cost a lifecycle read."""
    seen = existing_requests(repository)
    todo = [plan for plan in plans if plan[0] not in seen
            and not (storage_path("requests_root", plan[0], root=root) / "audit").exists()]
    return sweep(config, todo, root, repository=repository, api=api)[0]


def wake(project: str, repository: str, root: Path = ROOT) -> dict:
    """CHG-0860 fallback: the CP3.6 sweep wakes T48 when a closed request has no
    audit-request issue yet (the push-triggered T48 ran before T9 closed it, and
    a close made by the bot triggers no workflow). One dispatch per main: the
    run is named after the main commit, which is also the name of the dispatch
    T9 makes right after closing a request, so neither duplicates the other."""
    config = load(project)
    audit = config["audit"]
    if not audit["enabled"] or audit["trigger"] != "REQUEST_CLOSED":
        return {"status": "T48_WAKE_DISABLED"}
    import chain_lots as cl
    head = cl.check_main()
    found = pending(config, cl.plans(), repository, root)
    if not found:
        return {"status": "T48_WAKE_NOTHING_PENDING"}
    title = WAKE_TITLE.format(head=head)
    runs = json.loads(gh(f"repos/{repository}/actions/workflows/audit-request.yml/runs"
                         "?event=workflow_dispatch&per_page=50"))
    if not isinstance(runs, dict) or not isinstance(runs.get("workflow_runs"), list):
        raise RuntimeError("T48_WAKE_RUNS_INVALID")
    if any(isinstance(r, dict) and r.get("display_title") == title for r in runs["workflow_runs"]):
        return {"status": "T48_WAKE_ALREADY_DISPATCHED", "requests": found}
    gh(f"repos/{repository}/actions/workflows/audit-request.yml/dispatches",
       data={"ref": "main", "inputs": {"project": project}})
    return {"status": "T48_WAKE_DISPATCHED", "requests": found}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--request", help="force one request (ignores since_commit)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--wake", action="store_true",
                    help="CP3.6 fallback: one T48 sweep per main if a closed request lacks its issue")
    a = ap.parse_args()
    if a.wake:
        if a.request or a.dry_run or not isinstance(a.repository, str) or "/" not in a.repository:
            print(json.dumps({"status": "T48_WAKE_BLOCKED", "reason": "T48_WAKE_ARGUMENTS_INVALID"}))
            return 1
        try:
            print(json.dumps(wake(a.project, a.repository), sort_keys=True))
            return 0
        except (Exception, SystemExit) as exc:  # the CP3.6 sweep never fails on its fallback
            print(json.dumps({"status": "T48_WAKE_BLOCKED", "reason": safe_code(str(exc))}))
            return 1
    try:
        config = load(a.project)
        audit = config["audit"]
        if not audit["enabled"] or audit["trigger"] != "REQUEST_CLOSED":
            print(json.dumps({"status": "AUDIT_TRIGGER_DISABLED"}))
            return 0
        import chain_lots as cl
        plans = cl.plans()
        swept = []
        if a.request:
            reqs = [a.request]
        else:
            reqs, swept = sweep(config, plans, repository=a.repository)
        closed = [] if a.dry_run else close_done(a.repository)
        seen = set() if a.dry_run else existing_requests(a.repository)
        opened, skipped = [], list(swept)
        # A4: a forced or candidate request that is not opened always says why.
        skipped += [{"request": r, "reason": "AUDIT_SKIPPED:ALREADY_REQUESTED"} for r in reqs if r in seen]
        for req in [r for r in reqs if r not in seen][: max(1, int(audit.get("sample_n") or 1))]:
            if not _finalized_request(req, a.repository, ROOT):
                skipped.append({"request": req, "reason": "AUDIT_SKIPPED:REQUEST_NOT_FINALIZED"})
                continue
            lots, done = bi.completed_from_history(req)
            analysis = json.loads((storage_path("requests_root", req) / "analysis.json").read_text("utf-8"))
            data = bi.build(req, a.project, a.repository, done, lots, analysis)
            if a.dry_run:
                opened.append({"request": req, "base_commit": data["base_commit"]})
                continue
            # The issue can change while evidence is derived: recheck at publication.
            if not _finalized_request(req, a.repository, ROOT):
                skipped.append({"request": req, "reason": "AUDIT_SKIPPED:REQUEST_NOT_FINALIZED"})
                continue
            issue = json.loads(gh(f"repos/{a.repository}/issues", data={
                "title": f"[AUDIT][{a.project}] {req}", "labels": [LABEL],
                "body": issue_body(req, data, config)}))
            opened.append({"request": req, "issue": issue["number"]})
    except (AuditConfigError, bi.AuditInputError, RequestStateError, OSError, ValueError, RuntimeError) as exc:
        reason = safe_code(str(exc))
        print(f"::error title=T48 audit trigger::barrido bloqueado: {reason}")
        # A forced --request fails to its own operator; only the sweep alerts.
        if not a.dry_run and not a.request and isinstance(a.repository, str) and "/" in a.repository:
            _alert(a.repository, [("BARRIDO", reason)])
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1
    unresolved = [row for row in skipped if row["reason"] == UNRESOLVED_SKIP]
    for row in unresolved:
        print(f"::warning title=T48 audit trigger::{row['request']} omitido: {row['code']}")
    code = EXIT_SKIPPED if unresolved else 0
    if unresolved and not a.dry_run:
        if not _alert(a.repository, [(row["request"], row["code"]) for row in unresolved]):
            code = 1
    status = "AUDIT_TRIGGER_DONE_WITH_SKIPS" if unresolved else "AUDIT_TRIGGER_DONE"
    print(json.dumps({"status": status, "opened": opened, "skipped": skipped, "closed": closed}))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
