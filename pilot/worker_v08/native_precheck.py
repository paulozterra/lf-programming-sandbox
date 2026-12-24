#!/usr/bin/env python3
"""CHG-0963: uncharged precheck for the constructor (GPT) before a native attempt.

The constructor pushes the same envelope it would send to
``lf/native-proposal/<task>`` to ``lf/native-precheck/<task>``. The route then
runs, with the Worker's own trusted code and in the Worker's environment:

* the push guard and the envelope validation (scope, ``changed_paths``, sha
  and task pack), exactly as the Worker reads them;
* T7 (``native_run._reuse_gate``) and T8 (``native_run._rule_gate``);
* the visible acceptance commands, through the vendor's original
  ``run_worker`` (never ``run_verified_worker``: the hidden exam is never
  decrypted, loaded or run here).

Nothing is charged: no attempt proof, no NO_ATTEMPT marker, no entry in the
native attempt history (``native_run_history`` only reads worker-native.yml)
and nothing is integrated. The result is the route's own record of each
command's whole output, captured from the vendor's ``AcceptanceResult``
before the vendor keeps its 4,000-character excerpt (``vendor/`` is not
changed). It goes to an artifact and to one comment on the request issue.

Visible commands run in the Worker's order. The Worker stops at the first
failing command; the precheck runs the rest too and marks them, so one
precheck shows every visible failure. The receipt the vendor sees keeps the
Worker's semantics (the suite up to the first failure).
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parent))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2] / "vendor/programming-agent/src"))

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import native_format_fix

# CHG-1209 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
REPO = route_identity.ROUTE_REPO
SCHEMA = "LF_NATIVE_PRECHECK_V1"
LIMIT_SCHEMA = "LF_NATIVE_PRECHECK_LIMIT_V1"
LIMIT_FILE = Path(__file__).resolve().parent / "native_precheck_limit.json"
BRANCH_PREFIX = "lf/native-precheck/"
WORKFLOW = "worker-native-precheck.yml"
RUN_STEP = "Precheck: envelope, T7/T8 and visible commands (no exam, no attempt)"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
CODE = re.compile(r"[A-Z][A-Z0-9_]*(?::[A-Za-z0-9_./-]+)*\Z")
TITLE = re.compile(r"lf-native-precheck-lf/native-precheck/([a-z][a-z0-9_-]{0,31})-([0-9a-f]{40})\Z")
BODY_BUDGET = 60_000
# CHG-0964: room for the formatter's diff; the command outputs get the rest.
FORMAT_BUDGET = 30_000
STATUSES = ("PASS", "FAIL", "ERROR", "REFUSED", "LIMIT")


class PrecheckRefused(ValueError):
    """A fixed machine code; never untrusted text."""


def marker(task: str) -> str:
    if not isinstance(task, str) or TASK.fullmatch(task) is None:
        raise PrecheckRefused("NATIVE_PRECHECK_TASK_INVALID")
    return f"<!-- LF_NATIVE_PRECHECK:{task} -->"


def task_from_branch(branch: str) -> str:
    if not isinstance(branch, str) or not branch.startswith(BRANCH_PREFIX):
        raise PrecheckRefused("NATIVE_PRECHECK_BRANCH_INVALID")
    task = branch[len(BRANCH_PREFIX):]
    if TASK.fullmatch(task) is None:
        raise PrecheckRefused("NATIVE_PRECHECK_BRANCH_INVALID")
    return task


# --- the limit: a parameter, counted from this workflow's own history ---------

def limit_config(path: Path = LIMIT_FILE) -> dict:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise PrecheckRefused("NATIVE_PRECHECK_LIMIT_CONFIG_INVALID") from exc
    runs, minutes = (value.get("max_runs_per_task"), value.get("window_minutes")) \
        if isinstance(value, dict) else (None, None)
    if (not isinstance(value, dict) or value.get("schema_version") != LIMIT_SCHEMA
            or set(value) != {"schema_version", "max_runs_per_task", "window_minutes"}
            or type(runs) is not int or not 1 <= runs <= 60
            or type(minutes) is not int or not 1 <= minutes <= 1440):
        raise PrecheckRefused("NATIVE_PRECHECK_LIMIT_CONFIG_INVALID")
    return value


def _when(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def admit(api, task: str, run_id: int, now: dt.datetime, config: dict) -> dict:
    """Prechecks of ``task`` that ran their precheck step inside the window.

    Only this workflow's runs (its run-name names the task and the envelope
    commit) and only those whose precheck step concluded are counted: a run
    refused by the guard or by this limit is not a use."""
    window = dt.timedelta(minutes=config["window_minutes"])
    since = now - window
    used = []
    for page in range(1, 6):
        obj = api(f"actions/workflows/{WORKFLOW}/runs?per_page=100&page={page}"
                  f"&created=%3E%3D{_iso(since)}")
        rows = obj.get("workflow_runs") if isinstance(obj, dict) else None
        if not isinstance(rows, list):
            raise PrecheckRefused("NATIVE_PRECHECK_HISTORY_UNAVAILABLE")
        for item in rows:
            if not isinstance(item, dict) or item.get("id") == run_id:
                continue
            match = TITLE.fullmatch(item.get("display_title") or "")
            if (match is None or match.group(1) != task
                    or item.get("event") != "workflow_run"
                    or (item.get("path") or "").split("@")[0] != f".github/workflows/{WORKFLOW}"):
                continue
            try:
                created = _when(item.get("created_at") or "")
            except ValueError:
                continue
            if created < since:
                continue
            jobs = api(f"actions/runs/{int(item['id'])}/jobs?per_page=20")
            steps = [s for job in (jobs.get("jobs") or []) if isinstance(job, dict)
                     for s in (job.get("steps") or []) if isinstance(s, dict)]
            if any(s.get("name") == RUN_STEP and (s.get("conclusion") in ("success", "failure")
                                                  or s.get("status") == "in_progress")
                   for s in steps):
                used.append(created)
        if len(rows) < 100:
            break
    used.sort()
    admitted = len(used) < config["max_runs_per_task"]
    retry = None if admitted else _iso(used[len(used) - config["max_runs_per_task"]] + window)
    return {"admitted": admitted, "used": len(used), "limit": config["max_runs_per_task"],
            "window_minutes": config["window_minutes"], "retry_after": retry}


# --- the guard: the Worker's push guard, the precheck branch -----------------

def guard(control: Path, sha: str, branch: str) -> dict:
    """Same proposal-only guard as the Worker. A precheck may come from an
    older main commit (nothing is charged or integrated); its task is the
    branch's."""
    from native_proposal_push_guard import validate_proposal_only, ProposalPushBlocked
    task = task_from_branch(branch)
    if SHA40.fullmatch(sha or "") is None:
        raise PrecheckRefused("NATIVE_PUSH_SHA_INVALID")
    try:
        result = validate_proposal_only(control, sha, allow_historical_base=True)
    except ProposalPushBlocked as exc:
        raise PrecheckRefused(str(exc)) from None
    if result["task"] != task:
        raise PrecheckRefused("NATIVE_PUSH_BRANCH_TASK_MISMATCH")
    return result


# --- the run: envelope, T7/T8, visible commands ------------------------------

def _public_text(text: str, private: Path) -> str:
    """The same masking the visible feedback gets: probable secrets as the
    vendor masks them, the private workspace path neutral, exam patterns out."""
    from programming_agent_runner.worker_secrets import secret_text_reason
    from native_feedback_delivery import PRIVATE
    if not isinstance(text, str) or not text:
        return ""
    if secret_text_reason(text):
        return "[REDACTED_PROBABLE_SECRET]"
    for root in {str(private), str(private.resolve())}:
        text = re.sub(re.escape(root) + r"/(?:programming-agent-worker-[^/\s\"']+/)?"
                      r"(?:(?:commands|workspace)-[0-9]+/)?", "<worker-workspace>/", text)
    if PRIVATE.search(text):
        return "[OMITIDO:PATRON_PRIVADO]"
    return text


def _check(status: str, reason=None, **extra) -> dict:
    return {"status": status, "reason": reason, **extra}


def run(control: Path, source: Path, proposal_checkout: Path, private: Path,
        task: str, run_id: int, proposal_sha: str) -> dict:
    """The precheck report (never raises past a fixed ERROR code)."""
    report = {
        "schema_version": SCHEMA, "task": task, "proposal_commit_sha": proposal_sha,
        "run_id": run_id, "charged": False, "attempt_registered": False,
        "hidden_exam": "NOT_RUN", "status": "ERROR", "error": None,
        "envelope": _check("NOT_RUN"), "reuse_gate": _check("NOT_RUN"),
        "rule_gate": _check("NOT_RUN", violations=[]),
        "worker_visible": _check("NOT_RUN"), "commands": [],
        "format_fix": native_format_fix.empty(),
    }
    try:
        _run(control, source, proposal_checkout, private, task, report)
    except PrecheckRefused as exc:
        report["status"], report["error"] = "ERROR", str(exc)
    except Exception:
        # No exception text: it may carry untrusted output.
        report["status"], report["error"] = "ERROR", "NATIVE_PRECHECK_ROUTE_ERROR"
    return report


def _run(control: Path, source: Path, proposal_checkout: Path, private: Path,
         task: str, report: dict) -> None:
    from programming_agent_runner.hashutil import source_snapshot_sha256
    from programming_agent_runner.model_client import ModelError
    from programming_agent_runner.worker_patch import (PatchValidationError, inspect_patch,
                                                       parse_patch_proposal)
    from programming_agent_runner.worker_spec import parse_worker_task
    import programming_agent_runner.worker as worker_module
    from programming_agent_runner.worker_commands import run_acceptance_command
    from native_proposal_client import NativeProposalClient, read_proposal_envelope
    from native_run import (load_registration, proposal_path, _git_head, _reuse_gate,
                            _rule_gate, _rule_receipts)
    from worker_db_env import worker_database_environment, reset_disposable_database

    raw_task, _ = load_registration(control, task)
    spec = replace(parse_worker_task(raw_task), max_attempts=1)
    if (source.resolve() == control.resolve()
            or private.resolve().is_relative_to(source.resolve())):
        raise PrecheckRefused("NATIVE_WORKSPACE_BOUNDARY_INVALID")
    if (spec.base_head_sha != _git_head(source)
            or spec.source_snapshot_sha256 != source_snapshot_sha256(source)):
        raise PrecheckRefused("NATIVE_BASE_OR_SOURCE_SNAPSHOT_DRIFT")
    proposal_file = proposal_checkout / proposal_path(task)

    # Envelope: the Worker's reader, then the vendor's schema and scope.
    try:
        from pilot.orchestrator.programmer_assignment import assigned_author
        submitted = read_proposal_envelope(proposal_file)
        if submitted.get("author", "GPT_NATIVE") != assigned_author(task, root=control):
            raise ModelError("NATIVE_AUTHOR_MISMATCH")
    except ModelError as exc:
        report["envelope"] = _check("FAIL", str(exc))
        report["status"] = "FAIL"
        return
    try:
        # CHG-1203: the patch against the lot's budget, with both numbers.
        from native_run import proposal_patch_size
        proposal_patch_size(submitted["proposal"], spec)
        proposal = parse_patch_proposal(submitted["proposal"], spec)
        facts = inspect_patch(proposal, spec)
        # CHG-1202: the Worker's two orders of main with this proposal on it.
        from native_run import proposal_path_order
        proposal_path_order(source, facts)
    except (ValueError, PatchValidationError) as exc:
        report["envelope"] = _check("FAIL", _public_text(f"PROPOSAL_INVALID: {exc}", private))
        report["status"] = "FAIL"
        return
    report["envelope"] = _check("PASS", "ENVELOPE_AND_SCOPE_VALID",
                                changed_paths=list(facts.changed_paths),
                                proposal_sha256=submitted["proposal_sha256"],
                                task_pack_sha256=submitted["task_pack_sha256"])

    # T7 and T8: the Worker's own gates on the same patch.
    applies, failure = _reuse_gate(source, raw_task, proposal.patch)
    report["reuse_gate"] = (_check("NOT_APPLICABLE") if not applies
                            else _check("PASS") if failure is None
                            else _check("FAIL", _public_text(failure, private)))
    if _rule_receipts(raw_task, task):
        gate, _ = _rule_gate(source, control, raw_task, task, proposal.patch)
        report["rule_gate"] = _check(
            "PASS" if gate.get("status") == "PASS" else "FAIL",
            None if gate.get("status") == "PASS" else "LF_RULE_GATE_FAILED",
            violations=[{"rule_id": v.get("rule_id"), "code": v.get("code"),
                         "path": v.get("path")} for v in gate.get("violations", [])])
    else:
        report["rule_gate"] = _check("NOT_APPLICABLE", violations=[])

    # Visible commands: the vendor's run_worker (visible phase only). The
    # whole AcceptanceResult of every command is kept here; the vendor keeps
    # receiving the Worker's suite (up to the first failure).
    captured: list = []

    def full_suite(workspace, commands):
        results = [run_acceptance_command(workspace, command) for command in commands]
        captured.append(results)
        worker_view = []
        for result in results:
            worker_view.append(result)
            if result.status != "PASS":
                break
        return tuple(worker_view)

    private.mkdir(mode=0o700, parents=True, exist_ok=True)
    reset_disposable_database()
    client = NativeProposalClient(proposal_file, author=submitted.get("author", "GPT_NATIVE"))
    with worker_database_environment(task), patch.object(
            worker_module, "run_acceptance_suite", side_effect=full_suite):
        outcome = worker_module.run_worker(source, spec, client, work_parent=private)
    receipt = outcome.receipt
    attempts = receipt.get("attempts") or []
    proposal_reason = attempts[0].get("proposal_reason") if attempts else None
    report["worker_visible"] = _check(receipt.get("status"),
                                      _public_text(str(receipt.get("reason") or ""), private),
                                      proposal_reason=_public_text(str(proposal_reason or ""), private))
    if not captured:
        # The vendor refused before any command (pack sha, patch, workspace):
        # that is the envelope's verdict as the Worker would give it.
        report["envelope"] = _check("FAIL", report["worker_visible"]["reason"]
                                    if receipt.get("status") == "BLOCKED"
                                    else report["worker_visible"]["proposal_reason"])
    failed = False
    for result in captured[-1] if captured else []:
        stdout = _public_text(result.stdout, private)
        stderr = _public_text(result.stderr, private)
        report["commands"].append({
            "name": result.name, "argv": list(result.argv), "status": result.status,
            "reason": result.reason, "returncode": result.returncode,
            "duration_ms": result.duration_ms, "worker_runs_it": not failed,
            # Raw sizes: what the vendor would have cut to its last 4,000.
            "stdout_chars": len(result.stdout), "stderr_chars": len(result.stderr),
            "stdout": stdout, "stderr": stderr})
        failed = failed or result.status != "PASS"
    # CHG-0964: a failed format check comes back with the formatter's whole
    # diff on the constructor's own patch (never decides the precheck).
    report["format_fix"] = native_format_fix.build(
        source, spec, proposal, facts,
        native_format_fix.violation_names(report["commands"]), private)
    passed = (report["envelope"]["status"] == "PASS"
              and report["reuse_gate"]["status"] in ("PASS", "NOT_APPLICABLE")
              and report["rule_gate"]["status"] in ("PASS", "NOT_APPLICABLE")
              and receipt.get("status") == "PASS"
              and bool(report["commands"])
              and all(c["status"] == "PASS" for c in report["commands"]))
    report["status"] = "PASS" if passed else "FAIL"


def write_report(public: Path, report: dict) -> None:
    public.mkdir(parents=True, exist_ok=True)
    logs = public / "logs"
    logs.mkdir(exist_ok=True)
    for index, command in enumerate(report.get("commands", []), 1):
        stem = f"{index:02d}-" + re.sub(r"[^A-Za-z0-9._-]", "_", command["name"])[:60]
        for stream in ("stdout", "stderr"):
            (logs / f"{stem}.{stream}.txt").write_text(command[stream], "utf-8")
    native_format_fix.write(public, report.get("format_fix") or native_format_fix.empty())
    (public / "precheck-report.json").write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n", "utf-8")


# --- the comment: one per task, replaced on every precheck --------------------

def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"~+", text)), default=0)
    return "~" * max(4, longest + 1)


def _block(title: str, text: str, budget: int, artifact_hint: str) -> tuple[str, int]:
    """A collapsible block with the whole text if it fits; otherwise its head
    and tail and exactly how many characters are in the artifact only."""
    if not text:
        return "", budget
    shown = text
    note = ""
    if len(text) + 200 > budget:
        keep = max(budget - 400, 0)
        head, tail = keep * 2 // 5, keep - keep * 2 // 5
        omitted = len(text) - head - tail
        shown = text[:head] + f"\n[... {omitted} caracteres solo en el artefacto ...]\n" + (text[-tail:] if tail else "")
        note = f" (recortada para el comentario; completa en {artifact_hint})"
    fence = _fence(shown)
    block = (f"<details><summary>{title}: {len(text)} caracteres{note}</summary>\n\n"
             f"{fence}text\n{shown}\n{fence}\n</details>\n")
    return block, budget - len(block)


def comment_body(report: dict, repo: str = REPO) -> str:
    task = report["task"]
    url = f"https://github.com/{repo}/actions/runs/{int(report['run_id'])}"
    status = report["status"]
    lines = [marker(task),
             "**Prueba previa sin cobro** (no cuenta intento, no corre el examen oculto, no integra nada).",
             "", f"**Tarea:** `{task}`  ", f"**Sobre (commit):** `{report.get('proposal_commit_sha')}`  ",
             f"**Corrida:** {url}  ", f"**Resultado:** {status}", ""]
    if status == "LIMIT":
        lines.append(f"Límite alcanzado: {report['used']} de {report['limit']} pruebas previas "
                     f"en {report['window_minutes']} minutos para esta tarea. "
                     f"Puedes volver a probar desde {report['retry_after']} (UTC).")
        return "\n".join(lines) + "\n"
    if status in ("REFUSED", "ERROR") and report.get("error"):
        lines.append(f"Código: `{report['error']}`"
                     + (" (defecto de la ruta, no de tu propuesta; no reenvíes por esto)."
                        if status == "ERROR" else "."))
        if status == "REFUSED" or not report.get("commands"):
            return "\n".join(lines) + "\n"
        lines.append("")
    lines += ["Antes de enviar el intento a `lf/native-proposal/" + task + "`, todo debe estar en PASS.",
              "", "| Control | Resultado | Motivo |", "|---|---|---|"]

    def row(name, check):
        reason = check.get("reason") or ""
        if check.get("violations"):
            reason = ", ".join(f"{v['rule_id']}:{v['code']}" for v in check["violations"])
        reason = reason.replace("|", "\\|").replace("\n", " ")[:600]
        lines.append(f"| {name} | {check.get('status')} | {reason} |")

    row("Sobre (alcance, `changed_paths`, sha del paquete)", report["envelope"])
    row("T7 reutilización (`reuse-component-guard`)", report["reuse_gate"])
    row("T8 reglas del lote", report["rule_gate"])
    row("Comandos visibles (Worker original)", report["worker_visible"])
    lines.append("")
    hint = f"el artefacto `native-precheck-report` de la corrida {url}"
    # CHG-0964: the formatter's diff goes first: it is the actionable part.
    fix = native_format_fix.section(report.get("format_fix"), FORMAT_BUDGET, hint)
    head = "\n".join(lines) + fix + "\n### Comandos visibles\n"
    budget = BODY_BUDGET - len(head) - 400
    entries = []
    for command in report.get("commands", []):
        seconds = (command.get("duration_ms") or 0) / 1000
        title = (f"- `{command['name']}`: **{command['status']}** ({command['reason']}, "
                 f"código {command['returncode']}, {seconds:.1f} s)"
                 + ("" if command.get("worker_runs_it") else
                    " · el Worker no lo corre: sigue a un comando fallido") + "\n")
        entries.append([command, title, ""])
        budget -= len(title)
    # Failing commands get their whole output first.
    for entry in sorted(entries, key=lambda e: e[0]["status"] == "PASS"):
        command = entry[0]
        for stream in ("stdout", "stderr"):
            block, budget = _block(f"{stream} de {command['name']}", command[stream],
                                   max(budget, 0), hint)
            entry[2] += block
    body = head + "".join(title + blocks for _, title, blocks in entries)
    if not entries:
        body += "Ningún comando visible corrió.\n"
    return body + f"\nSalida completa de cada comando: {hint}.\n"


def publish(run_cmd, api, repo: str, control: Path, task: str, body: str) -> str:
    """Create the new precheck comment on the request issue, then delete the
    previous ones of the same task (one per task: the issue keeps room for
    the Worker's feedback ledger)."""
    from native_feedback_delivery import issue_for_task, FeedbackBlocked
    from pilot.orchestrator.request_lifecycle import (request_state, OPEN, inactive_reason,
                                                      RequestStateError)
    key = marker(task)
    if not body.startswith(key) or len(body) > 65_000:
        raise PrecheckRefused("NATIVE_PRECHECK_BODY_INVALID")
    try:
        number = issue_for_task(control, task)
    except FeedbackBlocked as exc:
        raise PrecheckRefused("NATIVE_PRECHECK_NO_SOURCE_ISSUE") from exc
    try:
        state = request_state("req-" + str(number), api, root=control)
    except RequestStateError as exc:
        raise PrecheckRefused("REQUEST_STATE_UNRESOLVED:" + exc.cause) from exc
    if state != OPEN:
        return inactive_reason(state)
    previous = []
    for page in range(1, 21):
        rows = json.loads(run_cmd("gh", "api",
                                  f"repos/{repo}/issues/{number}/comments?per_page=100&page={page}"))
        if not isinstance(rows, list):
            raise PrecheckRefused("NATIVE_PRECHECK_COMMENTS_UNAVAILABLE")
        previous += [int(c["id"]) for c in rows if isinstance(c, dict)
                     and (c.get("user") or {}).get("login") == route_identity.ACTIONS_BOT
                     and str(c.get("body") or "").startswith(key)
                     and type(c.get("id")) is int]
        if len(rows) < 100:
            break
    with tempfile.TemporaryDirectory(prefix="lf-precheck-") as tmp:
        payload = Path(tmp) / "body.json"
        payload.write_text(json.dumps({"body": body}, ensure_ascii=False), "utf-8")
        created = json.loads(run_cmd("gh", "api", "-X", "POST",
                                     f"repos/{repo}/issues/{number}/comments",
                                     "--input", str(payload)))
    if not isinstance(created, dict) or type(created.get("id")) is not int:
        raise PrecheckRefused("NATIVE_PRECHECK_COMMENT_NOT_CREATED")
    for comment_id in previous:
        if comment_id != created["id"]:
            run_cmd("gh", "api", "-X", "DELETE", f"repos/{repo}/issues/comments/{comment_id}")
    return "PRECHECK_PUBLISHED"


# --- command line -------------------------------------------------------------

def _subprocess(*args: str) -> str:
    import subprocess
    result = subprocess.run(args, text=True, capture_output=True, timeout=90)
    if result.returncode:
        raise PrecheckRefused("NATIVE_PRECHECK_GITHUB_UNAVAILABLE")
    return result.stdout.strip()


def _api(route: str):
    try:
        value = json.loads(_subprocess("gh", "api", f"repos/{REPO}/{route}"))
    except ValueError as exc:
        raise PrecheckRefused("NATIVE_PRECHECK_GITHUB_UNAVAILABLE") from exc
    return value


def _outcome(public: Path, value: dict) -> None:
    public.mkdir(parents=True, exist_ok=True)
    (public / "precheck-outcome.json").write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n", "utf-8")


def _github_output(path: Path | None, **values: str) -> None:
    if path is None:
        return
    with path.open("a", encoding="utf-8") as stream:
        for key, value in values.items():
            stream.write(f"{key}={value}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("guard", "admit", "run", "refuse", "publish"))
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--task")
    parser.add_argument("--branch")
    parser.add_argument("--sha")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--proposal", type=Path)
    parser.add_argument("--private", type=Path)
    parser.add_argument("--public", type=Path)
    parser.add_argument("--code")
    parser.add_argument("--github-output", type=Path)
    a = parser.parse_args(argv)
    try:
        if a.phase == "guard":
            result = guard(a.control, a.sha, a.branch)
            _github_output(a.github_output, task=result["task"], proposal_sha=a.sha)
            print(json.dumps(result, sort_keys=True))
            return 0
        if a.phase == "admit":
            if os.environ.get("GITHUB_REPOSITORY") != REPO:
                raise PrecheckRefused("NATIVE_PRECHECK_REPOSITORY_INVALID")
            marker(a.task)
            verdict = admit(_api, a.task, a.run_id, dt.datetime.now(dt.timezone.utc),
                            limit_config())
            print(json.dumps(verdict, sort_keys=True))
            if not verdict["admitted"]:
                _outcome(a.public, {"status": "LIMIT", **verdict})
                print("NATIVE_PRECHECK_RATE_LIMITED", file=sys.stderr)
                return 1
            return 0
        if a.phase == "refuse":
            code = a.code if isinstance(a.code, str) and CODE.fullmatch(a.code or "") \
                else "NATIVE_PRECHECK_REFUSED"
            _outcome(a.public, {"status": "REFUSED", "error": code})
            return 0
        if a.phase == "run":
            marker(a.task)
            report = run(a.control, a.source, a.proposal, a.private, a.task, a.run_id, a.sha)
            write_report(a.public, report)
            print(json.dumps({"status": report["status"], "error": report["error"]}))
            return 0 if report["status"] == "PASS" else 1
        # publish
        task = a.task or task_from_branch(a.branch)
        report_file = a.public / "precheck-report.json"
        outcome_file = a.public / "precheck-outcome.json"
        if report_file.is_file() and not report_file.is_symlink():
            report = json.loads(report_file.read_text("utf-8"))
        elif outcome_file.is_file() and not outcome_file.is_symlink():
            report = {"task": task, "run_id": a.run_id, "proposal_commit_sha": a.sha,
                      **json.loads(outcome_file.read_text("utf-8"))}
        else:
            report = {"task": task, "run_id": a.run_id, "proposal_commit_sha": a.sha,
                      "status": "ERROR", "error": "NATIVE_PRECHECK_ROUTE_ERROR"}
        if report.get("task") != task or report.get("status") not in STATUSES:
            raise PrecheckRefused("NATIVE_PRECHECK_REPORT_INVALID")
        report["run_id"] = a.run_id
        from native_feedback_delivery import _lifecycle_api
        print(publish(_subprocess, _lifecycle_api, REPO, a.control, task, comment_body(report)))
        return 0
    except PrecheckRefused as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
