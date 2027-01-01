#!/usr/bin/env python3
"""CHG-0755: examiner canary, one real exam per area, end to end.

Runs publish_exam.rehearse(), the same sequence main() runs before publishing
(oracle lint/wrap/vendor loader, trace and signal, overlay scope, environment
doctor, visible preflight, exercise_v2 with reference, mutants and timeout
probe, time budget), on a versioned canary exam per area:

* BACKEND: the project's real backend (maven component: mvn package,
  java -jar, /api/time, disposable PostgreSQL);
* FRONTEND: the real frontend (npm ci, the Worker's browser gate with the
  real backend + next dev + Chromium); its visible commands include
  frontend-typed-client-diff (git, CHG-0750);
* DATA (CHG-0793): the project's real Flyway migration and its rollback
  (the DATA component's migrations_root and its sibling rollback folder),
  with psql only on the disposable PostgreSQL: migration, constraints,
  index, a query, rollback and re-apply. Its visible commands are the DATA
  ones (infra_validate --check-data, psql -f), so the preflight needs the
  Worker's PG* bridge (EKB DATA_VISIBLE_NO_DB_CONN).

The lot's visible commands are generated now by generate_chain.acceptance(),
so the canary follows the templates the route really produces. The
reference is main unchanged (empty overlay); one mutant per area breaks the
observable behavior. Nothing is encrypted, published or written to the
repository: the request data lives in a temporary root. Not an exam of any
request; it never touches pilot/holdouts/.

    python3 pilot/orchestrator/exam_canary.py --area BACKEND|FRONTEND|DATA|ALL \
        [--worktree <checkout>] [--python /usr/local/bin/lf-python]

Prints one JSON line per area; exit 0 only if every area ends in
EXAM_READY_TO_PUBLISH (canary). Requires the Worker environment
(pilot/orchestrator/examiner_env.sh and DB_* from /tmp/lf-examiner.env).
"""
from __future__ import annotations
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "pilot/orchestrator/fixtures/exam_canary"
# Synthetic, never a real request: the request data root is temporary. The
# lot file sits under the area component's source root (pilot/config).
CANARIES = {
    "BACKEND": {"request": "req-990001", "task": "req990001backend1", "area": "BACKEND",
                "lot": "L-CANARY-BACKEND", "kind": "maven",
                "file": "lf/sandbox/time/TimeController.java"},
    # CHG-0931: the FRONTEND lot names a contract (an existing sandbox one),
    # so the canary's declared API response is kept against it.
    "FRONTEND": {"request": "req-990002", "task": "req990002frontend1", "area": "FRONTEND",
                 "lot": "L-CANARY-FRONTEND", "kind": "npm", "file": "app/page.tsx",
                 "contract": "contracts/sbx-colab-list.openapi.yaml"},
    # CHG-0793: the lot is the existing migration and its rollback (main
    # unchanged is the reference), never a new file of the repository.
    "DATA": {"request": "req-990003", "task": "req990003data1", "area": "DATA",
             "lot": "L-CANARY-DATA", "kind": "maven",
             "files": ("V1__sbx_b2b_login.sql", "U1__sbx_b2b_login.sql")},
}


# CHG-0775: when the reference fails a visible command, the canary shows the
# command, how it ended and the sanitized tail of its output (stderr and the
# job summary). Diagnostic only: the verdict and its criteria are unchanged.
DIAGNOSTIC_LINES = 40
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def sanitize_lines(text: str, limit: int = DIAGNOSTIC_LINES) -> list[str]:
    """Last `limit` non-empty lines, ANSI-stripped, cut at 400 characters and
    redacted with the route's own patterns (pilot/ekb/route_ekb.SENSITIVE:
    URLs/DSNs, e-mails, JWTs, API keys, key=value secrets, opaque blobs)."""
    from pilot.ekb.route_ekb import sanitize
    lines = [ANSI.sub("", line).rstrip() for line in text.replace("\r", "\n").splitlines()]
    lines = [line for line in lines if line.strip()][-limit:]
    return [sanitize(line[:400])[0] for line in lines]


def report(name: str, outcome: dict, diagnostic: dict) -> None:
    command = sanitize_lines(" ".join(map(str, diagnostic["argv"])), 1)
    command = command[0] if command else "?"
    tail = sanitize_lines(diagnostic["tail"])
    print(f"::group::canary {name}: {outcome['status']} ({diagnostic['ended']}) {command}",
          file=sys.stderr)
    for line in tail:
        print(line, file=sys.stderr)
    print("::endgroup::", file=sys.stderr, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        fence = "~~~~"
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"\n**canary {name}**: `{outcome['status']}` ({diagnostic['ended']})\n\n"
                     f"{fence}text\n$ {command}\n")
            fh.write("\n".join(line.replace(fence, "~ ~ ~ ~") for line in tail))
            fh.write(f"\n{fence}\n")


# CHG-0737 (diagnostic): the canary also prints the exam timeline that
# publish_exam reports through CLEANUP_DIAGNOSTIC: every cleanup (outcome,
# passes, seconds, PIDs alive or reaped as zombies) with whether the app ports
# are still listening, each visible command and each oracle run, with the
# seconds since the area started. Diagnostic only: verdicts are unchanged.
APP_PORTS = (8080, 3000)    # playwright_gate BACKEND_PORT, FRONTEND_PORT (the sandbox's)


def app_ports(project: str | None = None) -> tuple:
    """CHG-1120 (E3 A3): the service ports of the project's components, maven
    first, as the profile gives them (the sandbox: APP_PORTS, (8080, 3000))."""
    from pilot.config import project_config as pc
    items = sorted(pc.components(project).items(), key=lambda kv: (kv[1]["kind"] != "maven", kv[0]))
    return tuple(dict.fromkeys(pc.component_commands(item, project)["service"]["port"] for _, item in items))
# A visible command slower than this prints its sanitized output tail. The
# canary also asks Maven (MAVEN_ARGS, logging only) for timestamped transfer
# and resolver lines, which -q would hide, so a slow mvn shows what it waited on.
SLOW_VISIBLE_SECONDS = 60
MAVEN_TRACE_ARGS = (
    "-Dorg.slf4j.simpleLogger.showDateTime=true",
    "-Dorg.slf4j.simpleLogger.dateTimeFormat=HH:mm:ss.SSS",
    "-Dorg.slf4j.simpleLogger.log.org.apache.maven.cli.transfer=info",
    "-Dorg.slf4j.simpleLogger.log.org.eclipse.aether=info",
)


def listening(port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def timeline_line(name: str, offset: float, event: dict) -> str:
    kind = event.get("event")
    head = f"[canary {name} +{offset:.1f}s] {kind}"
    if kind == "cleanup":
        alive = ",".join(f"{a['pid']}:{a['state']}:{a['comm']}" for a in event["alive"]) or "-"
        ports = " ".join(f"{port}={'busy' if listening(port) else 'free'}" for port in app_ports())
        return (f"{head} {event['outcome']} passes={event['passes']} {event['seconds']}s "
                f"alive={alive} zombies={len(event['zombies'])} {ports}")
    if kind == "visible":
        command = sanitize_lines(" ".join(map(str, event["argv"])), 1)
        line = f"{head} {event['ended']} {event['seconds']}s {command[0] if command else '?'}"
        if event["seconds"] > SLOW_VISIBLE_SECONDS and event.get("tail"):
            line += "\n" + "\n".join(f"    {text}" for text in sanitize_lines(event["tail"]))
        return line
    if kind == "oracle":
        return f"{head} {event['reason']} {event['seconds']}s timeout={event['timeout']}"
    return head


def lot_paths(canary: dict) -> list[str]:
    from pilot.config.project_config import area_component
    component = area_component(canary["area"], canary["kind"])
    if canary["area"] == "DATA":
        # CHG-0793: migrations_root and its sibling rollback folder, the same
        # layout atomize plans and infra_validate.check_data accepts.
        migration = component["migrations_root"].rstrip("/")
        rollback = migration.rsplit("/", 1)[0] + "/rollback"
        versioned, undo = canary["files"]
        return [migration + "/" + versioned, rollback + "/" + undo]
    source = component["source_roots"][0]
    return [source.rstrip("/") + "/" + canary["file"]]


def write_request(data_root: Path, canary: dict) -> None:
    """lots.json, chain_plan.json and the lot template, with visible commands
    from the route's own generator (has_contract, like the req-1005 lots)."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)  # generate_chain imports its siblings flat
    from pilot.orchestrator.generate_chain import acceptance, suite_group_count
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=data_root) / canary["request"]
    template = folder / "templates" / f"{canary['task']}.task.json"
    template.parent.mkdir(parents=True)
    paths = lot_paths(canary)
    lot = {"id": canary["lot"], "area": canary["area"], "write_paths": paths,
           "requirement_ids": []}
    if canary.get("contract"):
        lot["contract_context_ref"] = canary["contract"]
    (folder / "lots.json").write_text(json.dumps({"lots": [lot]}), "utf-8")
    (folder / "chain_plan.json").write_text(json.dumps({
        "request_id": canary["request"],
        "bindings": [{"lot_id": canary["lot"], "task_name": canary["task"],
                      "template_path": template.relative_to(data_root).as_posix()}]}), "utf-8")
    # CHG-0871: the DATA canary gets the commands of a lot planned today
    # (data_visible "V3": no prior migration for V1, the Flyway history lint
    # and data-flyway-restart-visible).
    extra = {"data_chain": [], "data_flyway": True} if canary["area"] == "DATA" else {}
    if canary["area"] == "FRONTEND":
        # CHG-1246: the visible suite in the groups of a lot planned today.
        extra = {"visible_groups": suite_group_count(Path(__file__).resolve().parents[2])}
    template.write_text(json.dumps({"task_spec": {
        "write_path_patterns": paths,
        "acceptance_commands": acceptance(canary["area"], paths, has_contract=True, **extra)}}), "utf-8")


def run(name: str, worktree: Path, python: str) -> dict:
    from pilot.orchestrator import publish_exam as pe
    canary = CANARIES[name]
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="lf-exam-canary-") as tmp:
        data_root = Path(tmp) / "data"
        write_request(data_root, canary)
        reference = Path(tmp) / "ref"          # main unchanged
        reference.mkdir()
        # CHG-0871: an area may overlay its reference (fixtures/<area>/ref).
        # DATA's reference is a frozen copy of the U1 integrated before the
        # Flyway history step of STD-DB-08, plus that step; the mutant is the
        # frozen copy alone (CHG-0901: both replace main's U1, fixed or not).
        fixed = FIXTURES / name.lower() / "ref"
        if fixed.is_dir():
            import shutil
            shutil.copytree(fixed, reference, dirs_exist_ok=True)
        args = SimpleNamespace(
            task=canary["task"], request=canary["request"],
            script=FIXTURES / name.lower() / "exam.py", trace=FIXTURES / name.lower() / "trace.json",
            family=name.lower(), version="canary", name="holdout", timeout=600, max_output=8000,
            worktree=worktree, reference=reference, mutants=FIXTURES / name.lower() / "mut",
            python=python)
        seen: list[dict] = []
        previous = pe.VISIBLE_DIAGNOSTIC
        pe.VISIBLE_DIAGNOSTIC = lambda argv, ended, tail: seen.append(
            {"argv": argv, "ended": ended, "tail": tail})
        previous_cleanup = pe.CLEANUP_DIAGNOSTIC
        previous_maven = os.environ.get("MAVEN_ARGS")
        os.environ["MAVEN_ARGS"] = " ".join(filter(None, (previous_maven, *MAVEN_TRACE_ARGS)))
        pe.CLEANUP_DIAGNOSTIC = lambda event: print(
            timeline_line(name, time.monotonic() - started, event), file=sys.stderr, flush=True)
        try:
            _, results, _ = pe.rehearse(data_root, args, True)
        except pe.ExamBlocked as exc:
            outcome = {"canary": name, "status": str(exc),
                       "seconds": round(time.monotonic() - started)}
            if seen and outcome["status"].startswith("EXAM_REFERENCE_FAILS_VISIBLE:"):
                outcome["ended"] = seen[-1]["ended"]
                report(name, outcome, seen[-1])
            return outcome
        finally:
            pe.VISIBLE_DIAGNOSTIC = previous
            pe.CLEANUP_DIAGNOSTIC = previous_cleanup
            if previous_maven is None:
                os.environ.pop("MAVEN_ARGS", None)
            else:
                os.environ["MAVEN_ARGS"] = previous_maven
    return {"canary": name, "status": "EXAM_READY_TO_PUBLISH",
            "mutants_killed": len(results) - 1, "seconds": round(time.monotonic() - started)}


# CHG-0756: PRs that can change what the examiner or the Worker runs. The CI
# job examiner-canary runs the canaries only for these (and on dispatch).
SCOPE = (
    "pilot/orchestrator/publish_exam.py", "pilot/orchestrator/exam_convention_v2.py",
    "pilot/orchestrator/examiner_env.sh", "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md",
    "pilot/orchestrator/exam_canary.py", "pilot/orchestrator/fixtures/exam_canary/*",
    "pilot/orchestrator/generate_chain.py", "pilot/orchestrator/contract_validate.py",
    # CHG-0793: DATA's visible commands and the paths they resolve.
    "pilot/orchestrator/infra_validate.py", "pilot/orchestrator/dependency_allowlist_v1.json",
    # CHG-0871: DATA's real Flyway restart visible.
    "pilot/orchestrator/data_flyway_restart.py",
    # CHG-0912: the pinned Chromium (manifest and its fetch/verify tool).
    "pilot/orchestrator/chromium_pin.py", "pilot/orchestrator/chromium_pin.json",
    "pilot/config/projects/*",
    "pilot/worker_v08/*", "vendor/*",
    ".github/workflows/worker-native.yml", ".github/workflows/ci.yml",
)


def in_scope(paths: list[str]) -> bool:
    import fnmatch
    return any(fnmatch.fnmatchcase(path, pattern) for path in paths for pattern in SCOPE)


def scope(base: str) -> int:
    """Print run=true|false (GITHUB_OUTPUT line) for the diff base...HEAD."""
    import subprocess
    changed = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], cwd=ROOT,
                             check=True, capture_output=True, text=True).stdout.split()
    print("run=" + ("true" if in_scope(changed) else "false"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", metavar="BASE_REF",
                        help="only print run=true|false for the PR diff BASE_REF...HEAD")
    parser.add_argument("--area", type=str.upper, choices=(*CANARIES, "ALL"), default="ALL")
    parser.add_argument("--worktree", type=Path, default=ROOT,
                        help="checkout whose git-tracked files are the base (read only)")
    parser.add_argument("--python", default="/usr/local/bin/lf-python")
    args = parser.parse_args()
    if args.scope:
        return scope(args.scope)
    names = list(CANARIES) if args.area == "ALL" else [args.area]
    ok = True
    for name in names:
        outcome = run(name, args.worktree, args.python)
        print(json.dumps(outcome, sort_keys=True), flush=True)
        ok = ok and outcome["status"] == "EXAM_READY_TO_PUBLISH"
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
