"""CHG-0964: a failed format check comes back complete and actionable.

When a deterministic format check registered for the task fails (today only
Maven Spotless, ``mvn -B -q -f <pom> spotless:check``), the route applies the
matching formatter (``spotless:apply``) to a disposable copy of the base plus
the proposal's own patch, and returns the complete ``git diff`` the formatter
left. It is the formatting tool applied to the constructor's own code: no exam,
reference or oracle is read, and nothing here decides an attempt.

The copy is built with the vendor's own functions, exactly as the Worker builds
the workspace where it runs the visible commands (base copy, the proposal's
patch, then a command workspace whose baseline already holds the patch), and
the formatter runs with the vendor's command runner (same fixed environment,
same timeout and output bound as the registered check). ``vendor/`` is not
modified.

Callers: the uncharged precheck (CHG-0963) and the Worker's visible feedback of
every attempt (``native_run.execute``). A failure here is reported as a status,
never raised, and never changes the attempt's result.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parent))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2] / "vendor/programming-agent/src"))

import importlib.util
import re
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

# CHG-1209 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SCHEMA = "LF_NATIVE_FORMAT_FIX_V1"
# Deterministic format checks and the formatter goal that fixes what they report.
FIXERS = {"spotless:check": "spotless:apply"}
STATUSES = ("NOT_APPLICABLE", "APPLIED", "NO_CHANGES", "FORMATTER_FAILED", "ERROR")
# The diff is GPT's own code reformatted; bounded so a runaway formatter
# cannot fill the runner. A larger diff is reported as truncated, with its size.
MAX_DIFF_CHARS = 400_000
GIT_TIMEOUT = 60


def fixer_argv(argv) -> tuple[str, ...] | None:
    """The formatter argv for a registered format check, or None.

    Only the exact Maven shape the profiles register is accepted; the POM is a
    relative path inside the workspace."""
    argv = tuple(argv)
    if (len(argv) != 6 or argv[:4] != ("mvn", "-B", "-q", "-f")
            or argv[5] not in FIXERS):
        return None
    pom = PurePosixPath(argv[4])
    if (pom.is_absolute() or ".." in pom.parts or pom.name != "pom.xml"
            or argv[4].startswith("-")):
        return None
    return argv[:5] + (FIXERS[argv[5]],)


def violation_names(results) -> list[str]:
    """Commands that ran and exited non-zero (a format check reporting
    violations). A command that could not start, timed out or overflowed its
    output is a different failure: the formatter is not run for it."""
    return [r.get("name") for r in results
            if isinstance(r, dict) and r.get("status") == "FAIL"
            and r.get("reason") == "EXIT_NONZERO"]


def failed_format_commands(spec, failed_names) -> list:
    """Registered format checks (in registration order) that failed."""
    failed = set(failed_names)
    return [command for command in spec.acceptance_commands
            if command.name in failed and fixer_argv(command.argv) is not None]


def public_text(text: str, private: Path) -> str:
    """Same masking as the visible feedback and the precheck: probable secret,
    private workspace path neutral, exam patterns withheld."""
    from programming_agent_runner.worker_secrets import secret_text_reason
    try:
        from native_feedback_delivery import PRIVATE
    except ImportError:  # imported as pilot.worker_v08.native_format_fix
        from pilot.worker_v08.native_feedback_delivery import PRIVATE
    if not isinstance(text, str) or not text:
        return ""
    if secret_text_reason(text):
        return "[REDACTED_PROBABLE_SECRET]"
    for root in {str(private), str(private.resolve())}:
        text = re.sub(re.escape(root) + r"/(?:lf-format-fix-[^/\s\"']+/)?"
                      r"(?:programming-agent-worker-[^/\s\"']+/)?"
                      r"(?:(?:commands|workspace|candidate)-?[0-9]*/)?",
                      "<worker-workspace>/", text)
    if PRIVATE.search(text):
        return "[OMITIDO:PATRON_PRIVADO]"
    return text


def _git(workspace: Path, *args: str) -> bytes:
    from programming_agent_runner.worker_workspace import _git_environment
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
         "-c", "core.attributesFile=/dev/null", *args],
        cwd=workspace, env=_git_environment(), capture_output=True, check=True,
        timeout=GIT_TIMEOUT).stdout


def _names(raw: bytes) -> list[str]:
    return sorted(item.decode("utf-8") for item in raw.split(b"\0") if item)


def empty(reason: str | None = None) -> dict:
    return {"schema_version": SCHEMA, "status": "NOT_APPLICABLE", "reason": reason,
            "commands": [], "diff": "", "diff_chars": 0, "diff_truncated": False,
            "paths": [], "paths_outside_proposal": []}


def build(source: Path, spec, proposal, facts, failed_names, private: Path,
          *, run_command=None, timeout_cap: int | None = None) -> dict:
    """The format fix for the failed format checks of this proposal.

    Never raises: a route problem is ``status: ERROR`` with a fixed reason."""
    report = empty()
    commands = failed_format_commands(spec, failed_names)
    if not commands:
        return report
    try:
        _build(source, spec, proposal, facts, commands, private, report,
               run_command=run_command, timeout_cap=timeout_cap)
    except Exception as exc:  # noqa: BLE001 - never changes the attempt
        # Fixed codes only: exception text may carry untrusted output.
        report.update(status="ERROR", reason="FORMAT_FIX_ROUTE_ERROR:" + type(exc).__name__,
                      diff="", diff_chars=0, diff_truncated=False, paths=[],
                      paths_outside_proposal=[])
    return report


def _build(source, spec, proposal, facts, commands, private, report, *, run_command,
           timeout_cap):
    from programming_agent_runner.worker_commands import run_acceptance_command
    from programming_agent_runner.worker_patch import apply_patch_to_workspace
    from programming_agent_runner.worker_spec import AcceptanceCommand
    from programming_agent_runner.worker_workspace import (
        copy_candidate_for_commands, create_disposable_workspace, verify_source_repository)
    run_command = run_command or run_acceptance_command
    private.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lf-format-fix-", dir=private) as directory:
        root = Path(directory)
        # The Worker's own sequence: base copy, the proposal's patch, then a
        # command workspace whose Git baseline already holds the patch, so the
        # formatter's changes are the only difference left.
        identity = verify_source_repository(source, spec)
        candidate = root / "candidate"
        create_disposable_workspace(source, candidate, identity)
        apply_patch_to_workspace(candidate, proposal, facts)
        workspace = root / "commands"
        copy_candidate_for_commands(candidate, workspace)
        formatter_ok = True
        for check in commands:
            timeout = (check.timeout_seconds if timeout_cap is None
                       else min(check.timeout_seconds, timeout_cap))
            fixer = AcceptanceCommand(check.name + "-apply", fixer_argv(check.argv),
                                      timeout, check.max_output_bytes)
            result = run_command(workspace, fixer)
            report["commands"].append({
                "check": check.name, "name": fixer.name, "argv": list(fixer.argv),
                "status": result.status, "reason": result.reason,
                "returncode": result.returncode, "duration_ms": result.duration_ms,
                "stdout": public_text(result.stdout, private),
                "stderr": public_text(result.stderr, private)})
            formatter_ok = formatter_ok and result.status == "PASS"
        touched = _names(_git(workspace, "diff", "--name-only", "-z", "--no-renames", "--"))
        own = sorted(set(touched) & set(facts.changed_paths))
        report["paths"] = own
        # Files the formatter changed that the proposal did not touch: named
        # only (they are base files, not the constructor's code).
        report["paths_outside_proposal"] = sorted(set(touched) - set(own))
        diff = ""
        if own:
            diff = _git(workspace, "diff", "--no-ext-diff", "--no-renames", "--no-color",
                        "--", *own).decode("utf-8", errors="replace")
        report["diff_chars"] = len(diff)
        if len(diff) > MAX_DIFF_CHARS:
            diff = diff[:MAX_DIFF_CHARS]
            report["diff_truncated"] = True
        report["diff"] = public_text(diff, private)
    if not formatter_ok:
        report["status"], report["reason"] = "FORMATTER_FAILED", "FORMATTER_COMMAND_FAILED"
    elif own:
        report["status"], report["reason"] = "APPLIED", "FORMAT_DIFF_READY"
    else:
        report["status"], report["reason"] = "NO_CHANGES", (
            "FORMATTER_CHANGED_ONLY_BASE_FILES" if report["paths_outside_proposal"]
            else "FORMATTER_LEFT_NO_DIFF")


def write(public: Path, report: dict) -> None:
    """``format-fix.json`` plus ``format-fix.diff`` (the diff, ready for git apply)."""
    import json
    public.mkdir(parents=True, exist_ok=True)
    (public / "format-fix.json").write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n", "utf-8")
    if report.get("diff"):
        (public / "format-fix.diff").write_text(report["diff"], "utf-8")


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"~+", text)), default=0)
    return "~" * max(4, longest + 1)


def section(report: dict | None, budget: int, artifact_hint: str) -> str:
    """Markdown section for an issue comment (precheck and attempt feedback).

    The whole diff when it fits ``budget``; otherwise its head and the exact
    number of characters left in the artifact."""
    if not isinstance(report, dict) or report.get("status") in (None, "NOT_APPLICABLE"):
        return ""
    status = report["status"]
    lines = ["", "### Formato: `spotless:apply` sobre tu parche",
             f"**Resultado:** {status} (`{report.get('reason')}`)"]
    if status == "ERROR":
        lines.append("No se pudo preparar el diff de formato (defecto de la ruta, no de tu "
                     "propuesta). La salida del comando de formato está arriba.")
        return "\n".join(lines) + "\n"
    if report.get("paths_outside_proposal"):
        lines.append("El formateador también cambió archivos que tu parche no toca (de la base, "
                     "no los corrijas tú): " + ", ".join(f"`{p}`" for p in report["paths_outside_proposal"]))
    if status == "FORMATTER_FAILED":
        lines.append("El formateador no pudo terminar (por ejemplo, un error de sintaxis). "
                     "Su salida:")
        for command in report.get("commands", []):
            text = (command.get("stdout") or "") + (command.get("stderr") or "")
            if text:
                cut = text if len(text) <= max(budget - 600, 0) else text[: max(budget - 600, 0)]
                fence = _fence(cut)
                lines.append(f"{fence}text\n{cut}\n{fence}")
        return "\n".join(lines) + "\n"
    if status == "NO_CHANGES":
        lines.append("El formateador no cambió ningún archivo de tu parche.")
        return "\n".join(lines) + "\n"
    diff = report.get("diff") or ""
    lines.append("Es lo que `spotless:apply` cambia en tus archivos ("
                 + ", ".join(f"`{p}`" for p in report.get("paths", []))
                 + "). Incorpóralo a tu parche (se aplica con `git apply` sobre tu propuesta "
                   "ya aplicada) y vuelve a probar.")
    note = ""
    shown = diff
    room = max(budget - 900, 0)
    if len(diff) > room:
        shown = diff[:room] + "\n"
        note = (f"\n**Diff recortado para el comentario:** se muestran {room} de "
                f"{len(diff)} caracteres; completo en {artifact_hint} (`format-fix.diff`).")
    if report.get("diff_truncated"):
        note += (f"\n**El diff supera {MAX_DIFF_CHARS} caracteres** "
                 f"({report.get('diff_chars')} en total); se guardó solo el inicio.")
    fence = _fence(shown)
    lines.append(f"{fence}diff\n{shown.rstrip(chr(10))}\n{fence}{note}")
    return "\n".join(lines) + "\n"


# --- the attempt's notice: its own comment, right after the visible feedback ---
#
# native_feedback_delivery.py is a pinned consumer of the attempt ledger (S2
# R3-07) and is not edited: the format fix of an attempt is a separate comment
# with its own marker, published by the step after the T22 feedback.

REPO = route_identity.ROUTE_REPO
MAX_REPORT_BYTES = 1_500_000
COMMENT_BUDGET = 60_000
ARTIFACT = "native-format-fix"
# Leave room under native_feedback_delivery.MAX for the feedback comments the
# ledger needs; the format fix never takes the last ones.
COMMENT_HEADROOM = 10
_TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
_SHA40 = re.compile(r"[0-9a-f]{40}\Z")


def marker(task: str, sha: str, attempt: int) -> str:
    if (not _TASK.fullmatch(task) or not _SHA40.fullmatch(sha)
            or type(attempt) is not int or not 1 <= attempt <= 3):
        raise ValueError("FORMAT_FIX_MARKER_INVALID")
    return f"<!-- LF_NATIVE_FORMAT_FIX:{task}:{sha}:{attempt} -->"


def _delivery():
    try:
        import native_feedback_delivery as delivery
    except ImportError:  # imported as pilot.worker_v08.native_format_fix
        from pilot.worker_v08 import native_feedback_delivery as delivery
    return delivery


def read(path: Path | None) -> dict | None:
    """A format-fix.json safe to publish, or None (the notice is then omitted;
    the visible feedback is never affected)."""
    import json
    if path is None or path.is_symlink() or not path.is_file():
        return None
    if path.stat().st_size > MAX_REPORT_BYTES:
        return None
    try:
        data = json.loads(path.read_text("utf-8"))
    except (ValueError, UnicodeError, OSError):
        return None
    if (not isinstance(data, dict) or set(data) != set(empty())
            or data.get("schema_version") != SCHEMA
            or data.get("status") not in STATUSES
            or not isinstance(data.get("diff"), str)
            or not isinstance(data.get("commands"), list)
            or not all(isinstance(p, str) for p in data.get("paths") or [])
            or not all(isinstance(p, str) for p in data.get("paths_outside_proposal") or [])):
        return None
    if _delivery().PRIVATE.search(json.dumps(data, sort_keys=True, ensure_ascii=False)):
        return None
    return data


def notice_body(task: str, sha: str, attempt: int, report: dict, run_id: int,
                repo: str = REPO) -> str:
    url = f"https://github.com/{repo}/actions/runs/{int(run_id)}"
    head = (marker(task, sha, attempt) + "\n"
            + "Formato del intento (sin examen oculto): complemento del feedback visible "
              "de este intento.\n\n"
            + f"**Tarea:** `{task}`  \n**Intento:** {attempt}/3  \n"
            + f"**SHA de propuesta:** `{sha}`  \n**Corrida:** {url}\n")
    return head + section(report, COMMENT_BUDGET - len(head),
                          f"el artefacto `{ARTIFACT}` de la corrida {url}")


def publish(run_cmd, api, repo: str, control: Path, task: str, sha: str, attempt: int,
            report: dict | None, run_id: int) -> str:
    """One comment per task, proposal and attempt. Never raises past a code."""
    import json
    from pilot.orchestrator.request_lifecycle import (OPEN, RequestStateError, inactive_reason,
                                                      request_state)
    if report is None or report.get("status") in (None, "NOT_APPLICABLE"):
        return "FORMAT_FIX_NOT_APPLICABLE"
    delivery = _delivery()
    key = marker(task, sha, attempt)
    number = delivery.issue_for_task(control, task)
    try:
        state = request_state("req-" + str(number), api, root=control)
    except RequestStateError as exc:
        return "FORMAT_FIX_REQUEST_STATE_UNRESOLVED:" + exc.cause
    if state != OPEN:
        return "FORMAT_FIX_" + inactive_reason(state)
    comments = []
    for page in range(1, 11):
        rows = json.loads(run_cmd("gh", "api",
                                  f"repos/{repo}/issues/{number}/comments?per_page=100&page={page}"))
        if not isinstance(rows, list):
            return "FORMAT_FIX_COMMENTS_UNREADABLE"
        comments += rows
        if len(rows) < 100:
            break
    if any(key in str(c.get("body") or "") for c in comments if isinstance(c, dict)
           and (c.get("user") or {}).get("login") == route_identity.ACTIONS_BOT):
        return "FORMAT_FIX_ALREADY_PUBLISHED"
    if len(comments) >= delivery.MAX - COMMENT_HEADROOM:
        return "FORMAT_FIX_SKIPPED_ISSUE_NEAR_COMMENT_LIMIT"
    body = notice_body(task, sha, attempt, report, run_id, repo)
    run_cmd("gh", "issue", "comment", str(number), "--repo", repo, "--body", body)
    return "FORMAT_FIX_PUBLISHED"


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    import os
    import sys
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="phase", required=True)
    pub = sub.add_parser("publish")
    pub.add_argument("--control", type=Path, required=True)
    pub.add_argument("--task", required=True)
    pub.add_argument("--sha", required=True)
    pub.add_argument("--attempt", type=int, required=True)
    pub.add_argument("--run-id", type=int, required=True)
    pub.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    if (not os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_REPOSITORY") != REPO
            or int(os.environ.get("GITHUB_RUN_ID", "0")) != args.run_id):
        print("FORMAT_FIX_CONTEXT_INVALID", file=sys.stderr)
        return 1
    # Same rule as the visible feedback: only a claimed attempt of this run.
    proof = args.report.parent / "attempt-proof.json"
    if not proof.is_file() or proof.is_symlink():
        print("FORMAT_FIX_NO_SPENT_ATTEMPT")
        return 0
    data = json.loads(proof.read_text("utf-8"))
    if (data.get("task_id") != args.task or data.get("attempt") != args.attempt
            or data.get("run_id") != args.run_id):
        print("FORMAT_FIX_PROOF_MISMATCH", file=sys.stderr)
        return 1
    delivery = _delivery()
    from pilot.orchestrator.request_lifecycle import github_issue_api
    try:
        print(publish(delivery._subprocess, github_issue_api, REPO, args.control, args.task,
                      args.sha, args.attempt, read(args.report), args.run_id))
    except Exception as exc:  # noqa: BLE001 - fixed code, never the text
        print("FORMAT_FIX_NOT_PUBLISHED:" + type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
