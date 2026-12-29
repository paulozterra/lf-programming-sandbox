#!/usr/bin/env python3
"""A5: deterministic steps around the event-driven auditor (audit-auditor.yml).

The model audits in a step with no GitHub credential. Everything that reads
GitHub or changes it is here, as code, not as model decisions:

  prepare  --issue N   check the issue (bot-authored, labelled, marked, open, no
                       audit yet), write audit_input_v2.json, emit request/project
  finalize --request R only paths under pilot/runs/R/audit/ changed; assemble the
                       report from draft.json; skill validator + route checks pass
  publish  --request R --issue N   push branch audit-R, open the PR, comment the
                       issue, dispatch CI for the head
  land     --pr P      wait for every check on the head; all green -> label
                       ready-to-merge and dispatch the train; otherwise comment
"""
from __future__ import annotations
# Direct-script entrypoint: resolve the trusted repository root from this file,
# not from the caller's working directory or PYTHONPATH.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path, storage
from pilot.audit import audit_lifecycle as al
from pilot.orchestrator.request_lifecycle import RequestStateError

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
LABEL = "audit-request"
BOT = route_identity.ACTIONS_BOT
MARK = re.compile(r"<!-- audit-request:(req-[a-z0-9-]{1,60}) -->")
TITLE = re.compile(r"^\[AUDIT\]\[([a-z0-9_-]{1,40})\] ")
FENCE = re.compile(r"```json\n(.*?)\n```", re.S)


class JobError(RuntimeError):
    pass


def gh(*args: str, data: dict | None = None) -> str:
    cmd = ["gh", "api", *args] + (["--input", "-"] if data is not None else [])
    out = subprocess.run(cmd, input=json.dumps(data) if data is not None else None,
                         capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise JobError("AUDITOR_GITHUB_FAILED")
    return out.stdout


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout


def parse_issue(issue: dict) -> tuple[str, str, dict]:
    """Pure: accept only route-bot issues carrying one audit request."""
    if issue.get("state") != "open":
        raise JobError("AUDITOR_ISSUE_NOT_OPEN")
    if (issue.get("user") or {}).get("login") != BOT:
        raise JobError("AUDITOR_ISSUE_NOT_FROM_ROUTE")
    if LABEL not in {l.get("name") for l in issue.get("labels", [])}:
        raise JobError("AUDITOR_ISSUE_NOT_LABELLED")
    body = issue.get("body") or ""
    marks, title, fence = MARK.findall(body), TITLE.match(issue.get("title") or ""), FENCE.findall(body)
    if len(marks) != 1 or not title or len(fence) != 1:
        raise JobError("AUDITOR_ISSUE_MALFORMED")
    data = al.strict_json(fence[0])
    if data.get("schema_version") != "LF_DEEP_AUDIT_INPUT_V2" or \
            data.get("evidence_destination") != f"pilot/runs/{marks[0]}/audit":
        raise JobError("AUDITOR_INPUT_MISMATCH")
    return marks[0], title.group(1), data


def changed_outside(request: str, paths: list[str]) -> list[str]:
    """Pure: every changed path must live under the request's audit folder."""
    prefix = f"pilot/runs/{request}/audit/"
    return sorted(p for p in paths if not p.startswith(prefix))


def live_reader(repo):
    return lambda path: json.loads(gh(f"repos/{repo}/" + path))


def prepare(issue_number: int, repo: str) -> dict:
    reader = live_reader(repo)
    request, project, data = al.require_audit_issue(issue_number, repo, reader, root=ROOT)
    if (ROOT / data["evidence_destination"]).exists():
        raise JobError("AUDITOR_AUDIT_ALREADY_PRESENT")
    if json.loads(gh(f"repos/{repo}/pulls?state=open&head={repo.split('/')[0]}:audit-{request}")):
        raise JobError("AUDITOR_PR_ALREADY_OPEN")
    out = ROOT / data["evidence_destination"]
    if al.require_audit_issue(issue_number, repo, reader, root=ROOT,
                              expected_request=request, expected_project=project)[2] != data:
        raise JobError("AUDITOR_INPUT_CHANGED")
    out.mkdir(parents=True)
    (out / "audit_input_v2.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    (out / "cohort_sample.json").write_text('{"rows": []}\n')
    return {"request": request, "project": project}


def finalize(request: str, project: str, skill_dir: Path) -> dict:
    status = [line[3:] for line in git("status", "--porcelain", "--untracked-files=all").splitlines()]
    outside = changed_outside(request, status)
    if outside:
        raise JobError("AUDITOR_WROTE_OUTSIDE_AUDIT_DIR:" + outside[0])
    audit = storage_path("requests_root", root=ROOT) / request / "audit"
    import report_scaffold as rs
    report = rs.assemble(json.loads((audit / "draft.json").read_text()),
                         json.loads((audit / "audit_input_v2.json").read_text()), skill_dir)
    (audit / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    import validate_report as vr
    errors = vr.validate(audit / "report.json", skill_dir, ROOT, None)
    if errors:
        raise JobError("AUDITOR_REPORT_INVALID:" + ";".join(errors[:5]))
    f = report["findings"]
    return {"findings": len(f), "confirmed": sum(x["status"] == "CONFIRMED" for x in f),
            "rules": len(report["audit_tasks"])}


def publish(request: str, project: str, issue: int, repo: str, summary: dict) -> int:
    branch = f"audit-{request}"
    reader = live_reader(repo)
    initial = al.require_audit_issue(issue, repo, reader, root=ROOT,
                                     expected_request=request, expected_project=project)[2]
    def guard():
        if al.require_audit_issue(issue, repo, reader, root=ROOT,
                                  expected_request=request, expected_project=project)[2] != initial:
            raise JobError("AUDITOR_INPUT_CHANGED")
    git("checkout", "-b", branch)
    git("add", f"pilot/runs/{request}/audit")
    git("-c", f"user.name={BOT}", "-c", f"user.email=41898282+{BOT}@users.noreply.github.com",
        "commit", "-qm", f"[AUDIT][{project}] {request}: informe de auditoría (SHADOW)")
    # Also inspect committed changes: a clean worktree is not proof of scope.
    parts = git("diff", "--name-status", "--no-renames", "-z", "origin/main...HEAD").split("\0")
    if not parts or parts.pop() != "" or len(parts) % 2 or any(
            status != "A" for status in parts[::2]):
        raise JobError("AUDITOR_COMMIT_SCOPE_INVALID")
    prefix = al.scope(request, parts[1::2])
    from pilot.audit.historical_evidence import tree_blob
    head = git("rev-parse", "HEAD").strip()
    if al.strict_json(tree_blob(ROOT, head, prefix + "audit_input_v2.json")) != initial:
        raise JobError("AUDITOR_INPUT_CHANGED")
    ctx = al.strict_json(tree_blob(ROOT, head, prefix + "report.json")).get("audit_context", {})
    if ctx.get("source_revision") != initial["base_commit"] or ctx.get("promotion_authorized") is not False:
        raise JobError("AUDITOR_REPORT_PROVENANCE_INVALID")
    # Reject symlinks/submodules even when they are under the audit directory.
    for name in parts[1::2]:
        tree_blob(ROOT, head, name)
    guard()
    token = os.environ["GH_TOKEN"]
    subprocess.run(["git", "-C", str(ROOT), "push", "-q",
                    f"https://x-access-token:{token}@github.com/{repo}.git", f"HEAD:refs/heads/{branch}"],
                   check=True, capture_output=True)
    guard()
    pr = json.loads(gh(f"repos/{repo}/pulls", data={
        "title": f"[AUDIT][{project}] {request}", "head": branch, "base": "main",
        "body": f"Auditoría automática del pedido `{request}` (issue #{issue}). Auditor: Claude, sin credencial de GitHub.\n\n"
                f"Reglas: {summary['rules']} · hallazgos: {summary['findings']} ({summary['confirmed']} confirmados).\n"
                "Validado antes de publicar (skill V2 + controles de la ruta); el CI añade el EKB en vivo. Modo SHADOW."}))
    al.require_audit_pr(pr, reader, root=ROOT)
    guard()
    gh(f"repos/{repo}/issues/{issue}/comments", data={"body":
       f"Informe en el PR #{pr['number']}: {summary['rules']} reglas, {summary['findings']} hallazgos "
       f"({summary['confirmed']} confirmados con reproductor). Se fusionará solo si el CI pasa."})
    for workflow in ("ci.yml", "audit-stage.yml"):
        al.require_audit_pr(pr, reader, root=ROOT)
        guard()
        gh("-X", "POST", f"repos/{repo}/actions/workflows/{workflow}/dispatches",
           data={"ref": branch, **({"inputs": {"project": project}} if workflow == "audit-stage.yml" else {})})
    return pr["number"]


def land(pr_number: int, repo: str, timeout_s: int = 3600) -> str:
    reader = live_reader(repo)
    pr = reader(f"pulls/{pr_number}")
    def guard():
        al.require_audit_pr(pr, reader, root=ROOT)
    guard()
    head = pr["head"]["sha"]
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        runs = json.loads(gh(f"repos/{repo}/commits/{head}/check-runs?per_page=100"))["check_runs"]
        pending = [r for r in runs if r["status"] != "completed"]
        if len(runs) >= 5 and not pending:
            bad = sorted(r["name"] for r in runs if r["conclusion"] not in ("success", "skipped", "neutral"))
            if bad:
                guard()
                gh(f"repos/{repo}/issues/{pr_number}/comments",
                   data={"body": "CI no pasó: " + ", ".join(bad) + ". El informe queda abierto para revisión."})
                return "CI_FAILED"
            try:
                al.require_audit_check(reader, head)
            except RequestStateError as exc:
                if str(exc) != "AUDIT_STAGE_NOT_GREEN":
                    raise
                time.sleep(30)
                continue
            guard()
            gh(f"repos/{repo}/issues/{pr_number}/labels", data={"labels": ["ready-to-merge"]})
            al.require_audit_check(reader, head)
            guard()
            gh("-X", "POST", f"repos/{repo}/actions/workflows/sandbox-train.yml/dispatches",
               data={"ref": "main", "inputs": {"pr_number": str(pr_number)}})
            return "HANDED_TO_TRAIN"
        time.sleep(30)
    return "CI_TIMEOUT"


def notify_blocked(issue, repo):
    al.require_audit_issue(issue, repo, live_reader(repo), root=ROOT)
    gh(f"repos/{repo}/issues/{issue}/comments",
       data={"body": "La auditoría automática se detuvo; consultar la corrida A5."})
    return {"outcome": "AUDIT_BLOCKED_NOTIFIED"}


# --- CHG-0785: publish a branch already pushed by the scheduled auditor --------
# The scheduled task (owner subscription) audits and pushes `audit-<req>`; this
# trusted path verifies it and opens the PR as the route bot, so the Train's
# require_audit_pr guard accepts it unchanged. Nothing from the branch is
# executed: it is read as data and validated with main's code and the pinned
# skill. The API path above (prepare/finalize/publish) is kept as it was.

SAFE_CODE = re.compile(r"[A-Z][A-Z0-9_:]{1,95}")
REHEARSAL_LINE = "ENSAYO CHG-0785: no integrar."


def safe_code(value: str) -> str:
    """The leading fixed code only; never paths or free text from the branch."""
    code = (value or "").split(":", 1)[0]
    return code if SAFE_CODE.fullmatch(code) else "UNCLASSIFIED"


def _basename(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def _git_ok(root: Path, *args: str) -> bool:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True).returncode == 0


def pr_body(request: str, issue: int, summary: dict, rehearsal: bool = False) -> str:
    """The guard's exact prefix first; the rehearsal mark only as the last line."""
    body = (f"Auditoría automática del pedido `{request}` (issue #{issue}). "
            "Auditor: tarea programada de Claude (suscripción del owner); el bot publica la rama "
            "tras verificarla (audit-publish.yml).\n\n"
            f"Reglas: {summary['rules']} · controles de seguridad: {summary['security']} · "
            f"hallazgos: {summary['findings']} ({summary['confirmed']} confirmados).\n"
            "Validado antes de publicar (skill V2 + controles de la ruta); el CI añade el EKB en vivo. Modo SHADOW.")
    if summary.get("verdict_table"):  # CHG-1127
        body += "\n\n" + summary["verdict_table"]
    return body + ("\n\n" + REHEARSAL_LINE if rehearsal else "")


def branch_changes(root: Path, base: str, sha: str, request: str) -> tuple[str, list[str]]:
    """Only new regular files under the request's audit folder, never empty."""
    if _git_ok(root, "merge-base", "--is-ancestor", sha, base):
        raise JobError("AUDITOR_BRANCH_ALREADY_IN_MAIN")
    parts = _git(root, "diff", "--name-status", "--no-renames", "-z", f"{base}...{sha}").split("\0")
    if parts and parts[-1] == "":
        parts.pop()
    if not parts:
        raise JobError("AUDITOR_EMPTY_BRANCH")
    if len(parts) % 2 or any(status != "A" for status in parts[::2]):
        raise JobError("AUDITOR_COMMIT_SCOPE_INVALID")
    paths = parts[1::2]
    if any(_basename(p).startswith(".git") for p in paths):
        raise JobError("AUDITOR_COMMIT_SCOPE_INVALID")
    prefix = al.scope(request, paths)
    from pilot.audit.historical_evidence import tree_blob
    for name in paths:  # regular blobs only: no symlink or submodule
        tree_blob(root, sha, name)
    return prefix, paths


def main_state(root: Path, base: str, sha: str, prefix: str, rehearsal: bool) -> None:
    """Normal: the audit is new to main. Rehearsal: identical to main's copy."""
    folder = prefix.rstrip("/")
    on_main = _git_ok(root, "cat-file", "-e", f"{base}:{folder}")
    if not rehearsal:
        if on_main:
            raise JobError("AUDITOR_AUDIT_ALREADY_PRESENT")
        return
    if not on_main or (_git(root, "rev-parse", f"{base}:{folder}").strip()
                       != _git(root, "rev-parse", f"{sha}:{folder}").strip()):
        raise JobError("AUDITOR_REHEARSAL_NOT_IDENTICAL")


def check_commits(root: Path, base: str, sha: str, request: str, rehearsal: bool) -> tuple[str, list[str]]:
    """Git-only part of verify_branch (no GitHub): scope plus state on main."""
    prefix, paths = branch_changes(root, base, sha, request)
    main_state(root, base, sha, prefix, rehearsal)
    return prefix, paths


def validate_tree(root: Path, sha: str, prefix: str, skill_dir: Path) -> dict:
    """AUDITOR.md §4: skill validator PASS and route AUDIT_REPORT_VALID, on the branch tree."""
    import tempfile
    import validate_report as vr
    with tempfile.TemporaryDirectory(prefix="lf-audit-branch-") as tmp:
        tree = Path(tmp) / "tree"
        # Byte-exact checkout (no EOL conversion): the checks hash the bytes.
        _git(root, "-c", "core.autocrlf=false", "-c", "core.eol=lf",
             "worktree", "add", "--detach", "-q", str(tree), sha)
        try:
            report_file = tree / prefix / "report.json"
            out = subprocess.run([sys.executable, str(skill_dir / "validators" / "validate_audit_v2.py"),
                                  str(report_file), "--repo-root", str(tree)],
                                 capture_output=True, text=True, timeout=600,
                                 env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
            try:
                skill = json.loads(out.stdout)
            except ValueError:
                skill = {}
            if out.returncode != 0 or skill.get("status") != "PASS":
                raise JobError("AUDITOR_SKILL_VALIDATION_FAILED")
            errors = vr.validate(report_file, skill_dir, tree, None)
            if errors:
                raise JobError("AUDITOR_REPORT_INVALID:" + ";".join(errors[:5]))
            report = json.loads(report_file.read_text("utf-8"))
            verdicts = rule_verdict_summary(report_file.parent.parent, tree)
        finally:
            _git(root, "worktree", "remove", "--force", str(tree))
    tasks = [t.get("id", "") for t in report["audit_tasks"]]
    findings = report["findings"]
    return {"rules": sum(t.startswith("RULE:") for t in tasks),
            "security": sum(t.startswith("SEC:") for t in tasks),
            "findings": len(findings), "confirmed": sum(f["status"] == "CONFIRMED" for f in findings),
            **verdicts}


def rule_verdict_summary(request_dir: Path, root: Path) -> dict:
    """CHG-1127: the rules met and not met, as a line and a table; nothing when
    they cannot be read (the publication never depends on them)."""
    from pilot.audit import rule_verdicts as rv
    try:
        result = rv.load(request_dir, root)
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return {}
    return {"verdict_line": rv.summary_line(result), "verdict_table": rv.table(result)}


def verify_branch(request: str, issue: int, repo: str, skill_dir: Path, rehearsal: bool = False,
                  local_ref: str | None = None, root: Path = ROOT) -> dict:
    """Read-only on GitHub. Every check before the bot publishes anything."""
    reader = live_reader(repo)
    _req, project, data = al.require_audit_issue(issue, repo, reader, root=root, expected_request=request)
    branch = f"audit-{request}"
    if json.loads(gh(f"repos/{repo}/pulls?state=open&head={repo.split('/')[0]}:{branch}")):
        raise JobError("AUDITOR_PR_ALREADY_OPEN")
    if local_ref:
        sha = _git(root, "rev-parse", "--verify", f"{local_ref}^{{commit}}").strip()
    else:
        _git(root, "fetch", "-q", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main",
             f"+refs/heads/{branch}:refs/audit-candidate/{request}")
        sha = _git(root, "rev-parse", "--verify", f"refs/audit-candidate/{request}^{{commit}}").strip()
    base = _git(root, "rev-parse", "--verify", "refs/remotes/origin/main^{commit}").strip()
    prefix, paths = check_commits(root, base, sha, request, rehearsal)
    from pilot.audit.historical_evidence import tree_blob
    if al.strict_json(tree_blob(root, sha, prefix + "audit_input_v2.json")) != data:
        raise JobError("AUDITOR_INPUT_CHANGED")
    ctx = al.strict_json(tree_blob(root, sha, prefix + "report.json")).get("audit_context", {})
    if ctx.get("source_revision") != data["base_commit"] or ctx.get("promotion_authorized") is not False:
        raise JobError("AUDITOR_REPORT_PROVENANCE_INVALID")
    summary = validate_tree(root, sha, prefix, skill_dir)
    return {"sha": sha, "project": project, "files": len(paths), "summary": summary}


def publish_branch(request: str, issue: int, repo: str, skill_dir: Path, rehearsal: bool = False) -> int:
    checked = verify_branch(request, issue, repo, skill_dir, rehearsal)
    project, sha, summary = checked["project"], checked["sha"], checked["summary"]
    branch = f"audit-{request}"
    reader = live_reader(repo)
    data = al.require_audit_issue(issue, repo, reader, root=ROOT,
                                  expected_request=request, expected_project=project)[2]
    def guard():
        if al.require_audit_issue(issue, repo, reader, root=ROOT,
                                  expected_request=request, expected_project=project)[2] != data:
            raise JobError("AUDITOR_INPUT_CHANGED")
    guard()
    pr = json.loads(gh(f"repos/{repo}/pulls", data={
        "title": f"[AUDIT][{project}] {request}", "head": branch, "base": "main",
        "body": pr_body(request, issue, summary, rehearsal)}))
    if (pr.get("head") or {}).get("sha") != sha:
        # Someone pushed between the checks and the PR: never leave it open.
        gh("-X", "PATCH", f"repos/{repo}/pulls/{pr['number']}", data={"state": "closed"})
        raise JobError("AUDITOR_BRANCH_MOVED")
    al.require_audit_pr(pr, reader, root=ROOT)
    guard()
    if not rehearsal:
        gh(f"repos/{repo}/issues/{issue}/comments", data={"body":
           f"Informe en el PR #{pr['number']} (publicado por el bot desde la rama de la tarea programada): "
           f"{summary['rules']} reglas, {summary['security']} controles de seguridad, {summary['findings']} hallazgos "
           f"({summary['confirmed']} confirmados con reproductor). Se fusionará solo si el CI pasa."
           + ("\n\n" + summary["verdict_line"] if summary.get("verdict_line") else "")})
    # Bot-token PRs fire no pull_request workflows: dispatch CI on the head, as publish does.
    for workflow in ("ci.yml", "audit-stage.yml"):
        al.require_audit_pr(pr, reader, root=ROOT)
        guard()
        gh("-X", "POST", f"repos/{repo}/actions/workflows/{workflow}/dispatches",
           data={"ref": branch, **({"inputs": {"project": project}} if workflow == "audit-stage.yml" else {})})
    return pr["number"]


def run_url() -> str:
    server, repo, run = (os.environ.get(k, "") for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    return f"{server}/{repo}/actions/runs/{run}" if server and repo and run.isdigit() else "(sin corrida de Actions)"


def notify_publish_blocked(issue: int, repo: str, request: str, reason: str) -> dict:
    al.require_audit_issue(issue, repo, live_reader(repo), root=ROOT, expected_request=request)
    gh(f"repos/{repo}/issues/{issue}/comments", data={"body":
       f"La publicación de la rama `audit-{request}` se detuvo: `{safe_code(reason)}`. "
       f"No se abrió PR. Corrida: {run_url()}"})
    return {"outcome": "PUBLISH_BLOCKED_NOTIFIED"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["prepare", "finalize", "publish", "land", "notify-blocked",
                                       "check-branch", "publish-branch", "notify-publish-blocked"])
    ap.add_argument("--rehearsal", action="store_true")
    ap.add_argument("--local-ref", help="check-branch only: verify a local ref instead of fetching")
    ap.add_argument("--reason", default="")
    ap.add_argument("--issue", type=int)
    ap.add_argument("--request")
    ap.add_argument("--project")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--skill-dir", type=Path)
    ap.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    a = ap.parse_args()
    try:
        if a.action == "prepare":
            result = prepare(a.issue, a.repository)
        elif a.action == "finalize":
            result = finalize(a.request, a.project, a.skill_dir)
        elif a.action == "publish":
            summary = finalize(a.request, a.project, a.skill_dir)
            result = {"pr": publish(a.request, a.project, a.issue, a.repository, summary)}
        elif a.action == "land":
            result = {"outcome": land(a.pr, a.repository)}
        elif a.action == "check-branch":
            checked = verify_branch(a.request, a.issue, a.repository, a.skill_dir, a.rehearsal, a.local_ref)
            result = {"sha": checked["sha"], "files": checked["files"], **checked["summary"]}
        elif a.action == "publish-branch":
            result = {"pr": publish_branch(a.request, a.issue, a.repository, a.skill_dir, a.rehearsal)}
        elif a.action == "notify-publish-blocked":
            result = notify_publish_blocked(a.issue, a.repository, a.request, a.reason)
        else:
            result = notify_blocked(a.issue, a.repository)
    except (JobError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)[:300]}))
        out = os.environ.get("GITHUB_OUTPUT")
        if out and a.action == "publish-branch":  # CHG-0785: only the new path exports it
            with open(out, "a") as fh:
                fh.write(f"reason={safe_code(str(exc))}\n")
        return 1
    print(json.dumps({"status": "OK", **result}))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as fh:
            for k, v in result.items():
                fh.write(f"{k}={v}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
