#!/usr/bin/env python3
"""T31: the only way the independent examiner prepares a hidden exam.

Runs, in the examiner's private workspace and before anything is published,
the same checks the trusted Worker applies, then writes ciphertext and
metadata that are consistent by construction:

1. build the oracle from a check script, split into Worker-sized argv chunks;
2. load it with the vendored Worker loader (load_hidden_oracle and
   assert_hidden_oracle_external);
3. run it, in a clean copy of git-tracked files (as the Worker does), against
   the reference overlay (must PASS) and each mutant overlay (each must FAIL);
4. encrypt to the repository recipient; only with the optional --identity,
   decrypt back locally and compare bytes. Without it (the examiner's normal
   procedure, CHG-1031) T40 verifies the decryption with the repository
   secret: the examiner needs no private key;
5. write metadata whose holdout_sha256 is the plaintext SHA the Worker checks.

S2 (CHG-0729): new exams use the LF exam convention v2
(exam_convention_v2.py): a fixed preamble defines fail(code) and the private
exit code of each traced failure code; the reference package becomes
LF_EXAM_REFERENCE_V2 with the private ``signal`` map; every mutant must fail
with a mapped, non-null obligation; the cleanup of processes is accredited
after a FAIL and after a timeout. ``--convention v1`` exists only to add a
reference to a legacy exam that is already published (bytes unchanged).

Any failure stops before writing to the repository. Plaintext never enters
the repository; only ciphertext and metadata do.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import project_ref, storage_path, storage
from pilot.orchestrator.lot_recovery import public_task
from pilot.orchestrator.examiner_brief import BriefBlocked, require_lot_rules, resolve_fiche_rule

import argparse
import ast
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))

TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
CHUNK_BYTES = 4000          # Worker limit is 4096 bytes per argument.
MAX_ARGS = 64               # Worker limit on argv length.
EXEC_PREFIX = ["lf-python", "-c", "import sys;exec(''.join(sys.argv[1:]))"]


class ExamBlocked(RuntimeError):
    pass


def chunks(script: str) -> list[str]:
    out, cur = [], ""
    for ch in script:
        if len((cur + ch).encode("utf-8")) > CHUNK_BYTES:
            out.append(cur)
            cur = ""
        cur += ch
    if cur:
        out.append(cur)
    if "".join(out) != script or len(out) + len(EXEC_PREFIX) > MAX_ARGS:
        raise ExamBlocked("EXAM_SCRIPT_TOO_LARGE")
    return out


def build_oracle(script: str, *, name: str, family: str, version: str,
                 timeout: int, max_output: int) -> bytes:
    oracle = {"commands": [{"argv": [*EXEC_PREFIX, *chunks(script)],
                            "max_output_bytes": max_output, "name": name,
                            "timeout_seconds": timeout}],
              "family": family, "schema_version": 1, "version": version}
    return (json.dumps(oracle, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def worker_load(raw: bytes, root: Path) -> None:
    from programming_agent_runner.worker_oracle import (
        assert_hidden_oracle_external, load_hidden_oracle)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "holdout.oracle.json"
        path.write_bytes(raw)
        try:
            oracle = load_hidden_oracle(path, hashlib.sha256(raw).hexdigest())
            assert_hidden_oracle_external(root, oracle)
        except Exception as exc:  # report the Worker's own code
            raise ExamBlocked("EXAM_WORKER_LOADER_REJECTED:" + str(exc).split(":")[0]) from None


def overlay(base: Path, files: Path, dest: Path) -> None:
    """dest = copy of base worktree with files/<repo path> laid over it."""
    for src in sorted(p for p in files.rglob("*") if p.is_file()):
        rel = src.relative_to(files)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)


def command_env() -> dict:
    """Like the Worker bridge: fictitious SBX_FIXTURE_* credentials by env."""
    from pilot.worker_v08.fixture_credentials import fixture_environment
    return {**os.environ, **fixture_environment()}


def run_oracle(raw: bytes, workdir: Path, python: str) -> bool:
    """Legacy (v1) runner: True only if every command exits 0."""
    for cmd in json.loads(raw)["commands"]:
        argv = list(cmd["argv"])
        if argv[0] == "lf-python":
            argv[0] = python
        try:
            result = subprocess.run(argv, cwd=workdir, capture_output=True, text=True,
                                    timeout=cmd["timeout_seconds"], env=command_env())
        except subprocess.TimeoutExpired:
            return False
        if result.returncode != 0:
            return False
    return True


def clean_copy(worktree: Path, dest: Path) -> Path:
    """T31.1: like the Worker, run the oracle on git-tracked files only
    (no node_modules, build caches or other local state)."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=worktree, check=True,
                            capture_output=True).stdout.split(b"\0")
    for raw in listed:
        if not raw:
            continue
        rel = raw.decode("utf-8")
        src = worktree / rel
        if src.is_symlink() or not src.is_file():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
    return dest


def worker_order_copy(candidate: Path, dest: Path) -> Path:
    """Copy every file of `candidate` in sorted relative-path order, like
    worker_workspace.copy_candidate_for_commands."""
    files = sorted(p.relative_to(candidate).as_posix() for p in candidate.rglob("*")
                   if p.is_file() and not p.is_symlink())
    for rel in files:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(candidate / rel, target)
    _commands_workspace_git(dest)
    return dest


def _commands_workspace_git(dest: Path) -> None:
    """CHG-0750: like the Worker (copy_candidate_for_commands), the commands
    workspace is a disposable git repository whose single commit "worker
    baseline" is base + change, so visible commands that compare against it
    (`contract_validate.py --check-client`: git diff / ls-files) behave as in
    the Worker. The vendor's own initializer is reused unchanged (same init
    branch, empty template, local identity, hooks/fsmonitor off and git
    environment). A git failure blocks publication; it is never an exam result."""
    from programming_agent_runner.worker_workspace import (WorkspaceError,
                                                           _initialize_disposable_git)
    try:
        _initialize_disposable_git(dest)
    except (WorkspaceError, OSError):
        raise ExamBlocked("EXAM_WORKSPACE_GIT_FAILED") from None


def exercise(raw: bytes, worktree: Path, reference: Path, mutants: list[Path],
             python: str) -> dict:
    results = {}
    for label, files in [("reference", reference)] + [(m.name, m) for m in mutants]:
        with tempfile.TemporaryDirectory(prefix="lf-exam-case-") as tmp:
            # T39: same order as the Worker: base + change in a candidate, then
            # the commands workspace copied path by path in sorted order (so
            # e.g. a tracked build output gets a newer mtime than the sources).
            candidate = clean_copy(worktree, Path(tmp) / "candidate")
            overlay(candidate, files, candidate)
            case = worker_order_copy(candidate, Path(tmp) / "commands")
            results[label] = run_oracle(raw, case, python)
    if not results.get("reference"):
        raise ExamBlocked("EXAM_REFERENCE_DOES_NOT_PASS")
    survivors = sorted(k for k, ok in results.items() if k != "reference" and ok)
    if survivors:
        raise ExamBlocked("EXAM_MUTANTS_SURVIVE:" + ",".join(survivors))
    if not mutants:
        raise ExamBlocked("EXAM_WITHOUT_MUTANTS")
    return results


# --- S2 convention v2: exit codes, cleanup and time budget -----------------
WORKER_STEP_BUDGET_SECONDS = 35 * 60   # worker-native.yml Worker step
BUDGET_MARGIN_SECONDS = 3 * 60          # setup, DB resets and evidence writes
CLEANUP_PROBE_SECONDS = 5
VENDOR_PATH = "/usr/local/bin:/usr/bin:/bin"   # vendor _command_environment PATH
_PR_SET_CHILD_SUBREAPER = 36


def _become_subreaper() -> bool:
    """M3: every orphan of an exam run is re-parented to this process, so a
    survivor is found by ancestry, whatever its session, group or environment."""
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def _proc_table() -> dict[int, tuple[int, str]]:
    """pid -> (ppid, state) for every visible process (Linux /proc)."""
    table = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            raw = (entry / "stat").read_text()
            fields = raw[raw.rindex(")") + 2:].split()
            table[int(entry.name)] = (int(fields[1]), fields[0])
        except (OSError, ValueError, IndexError):
            continue
    return table


def descendants(root_pid: int, table: dict[int, tuple[int, str]] | None = None) -> list[int]:
    table = _proc_table() if table is None else table
    children: dict[int, list[int]] = {}
    for pid, (ppid, _state) in table.items():
        children.setdefault(ppid, []).append(pid)
    found, stack = [], list(children.get(root_pid, []))
    while stack:
        pid = stack.pop()
        found.append(pid)
        stack.extend(children.get(pid, []))
    return sorted(found)


CLEANUP_DEADLINE_SECONDS = 10
CLEANUP_STABLE_PASSES = 3               # P1 (CHG-0737)
CLEANUP_PASS_INTERVAL_SECONDS = 0.1


def _survivors(baseline: set[int]) -> list[int]:
    """Live (non-zombie) descendants of this process that did not exist
    before the run. Zombies of the run are reaped.

    P1 (CHG-0737): /proc is not read atomically. One pass can list the
    directory before an orphan is born and read its parent's stat after that
    parent died, so it sees only a zombie while the re-parented grandchild is
    alive. Clean is therefore declared only after CLEANUP_STABLE_PASSES
    consecutive passes that saw NO process of the run, alive or zombie. A
    pass that reaped a zombie is never clean. Anything alive at the deadline
    is returned (it blocks, as before). If the deadline passes with nothing
    alive but the run still ending, at most CLEANUP_STABLE_PASSES more passes
    are taken; cleanup that never settles is EXAM_CLEANUP_UNVERIFIABLE."""
    import time
    started = time.monotonic()
    deadline = started + CLEANUP_DEADLINE_SECONDS
    clean = late = passes = 0
    reaped: list[int] = []
    while True:
        passes += 1
        table = _proc_table()
        alive, ended = [], []
        for pid in descendants(os.getpid(), table):
            if pid in baseline:
                continue
            if table.get(pid, (0, ""))[1] == "Z":
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
                ended.append(pid)
                continue
            alive.append(pid)
        reaped += ended
        clean = 0 if alive or ended else clean + 1
        if clean >= CLEANUP_STABLE_PASSES:
            _cleanup_report("clean", passes, started, [], reaped, table)
            return []
        if time.monotonic() >= deadline:
            if alive:
                _cleanup_report("survivors", passes, started, alive, reaped, table)
                return alive
            late += 1
            if late > CLEANUP_STABLE_PASSES:
                _cleanup_report("unverifiable", passes, started, [], reaped, table)
                raise ExamBlocked("EXAM_CLEANUP_UNVERIFIABLE")
        time.sleep(CLEANUP_PASS_INTERVAL_SECONDS)


# CHG-0737 (diagnostic): opt-in timeline of the exam for the examiner canary
# (exam_canary.py) only, like VISIBLE_DIAGNOSTIC. None by default: publish_exam
# itself never reports it and no verdict depends on it. The hook gets one dict
# per event: "cleanup" (every _survivors call: outcome, passes, seconds, the
# PIDs still alive with state and comm, the zombies reaped), "visible" (each
# visible preflight command: argv, how it ended, seconds, raw output tail; the
# caller must sanitize it) and "oracle" (each
# vendor run: reason, seconds, forced timeout). Hook errors are ignored.
CLEANUP_DIAGNOSTIC = None


def _report(event: dict) -> None:
    hook = CLEANUP_DIAGNOSTIC
    if hook is None:
        return
    try:
        hook(event)
    except Exception:
        pass


def _comm(pid: int) -> str:
    try:
        return (Path("/proc") / str(pid) / "comm").read_text().strip()[:32]
    except OSError:
        return "?"


def _cleanup_report(outcome: str, passes: int, started: float, alive: list[int],
                    reaped: list[int], table: dict) -> None:
    import time
    if CLEANUP_DIAGNOSTIC is None:
        return
    _report({"event": "cleanup", "outcome": outcome, "passes": passes,
             "seconds": round(time.monotonic() - started, 3),
             "alive": [{"pid": pid, "state": table.get(pid, (0, "?"))[1], "comm": _comm(pid)}
                       for pid in alive],
             "zombies": sorted(reaped)})


def _vendor_command(raw: bytes, python: str, *, timeout=None):
    """The oracle's single command as the vendor AcceptanceCommand. argv[0]
    'lf-python' is kept when the Worker's wrapper exists on the vendor PATH;
    otherwise the same interpreter is given by absolute path."""
    from programming_agent_runner.worker_spec import AcceptanceCommand
    commands = json.loads(raw)["commands"]
    if len(commands) != 1:
        raise ExamBlocked("EXAM_V2_SINGLE_COMMAND")
    cmd = commands[0]
    argv = list(cmd["argv"])
    if argv[0] == "lf-python" and shutil.which("lf-python", path=VENDOR_PATH) is None:
        argv[0] = python
    return AcceptanceCommand(name=cmd["name"], argv=tuple(argv),
                             timeout_seconds=cmd["timeout_seconds"] if timeout is None else timeout,
                             max_output_bytes=cmd["max_output_bytes"])


def run_oracle_v2(raw: bytes, workdir: Path, python: str, *, timeout=None):
    """B5: run with the ORIGINAL vendor acceptance executor
    (run_acceptance_command: minimal env, own session, timeout and
    max_output_bytes on stdout+stderr, group kill) inside the same database
    and fixture environment as the Worker. Returns (AcceptanceResult,
    seconds). M3: any descendant that survives blocks (EXAM_CLEANUP_LEAK)."""
    import signal
    import time
    from programming_agent_runner.worker_commands import run_acceptance_command
    from pilot.worker_v08.worker_db_env import worker_database_environment
    if not _become_subreaper():
        raise ExamBlocked("EXAM_CLEANUP_UNVERIFIABLE")
    command = _vendor_command(raw, python, timeout=timeout)
    baseline = set(descendants(os.getpid()))
    started = time.monotonic()
    with worker_database_environment():
        result = run_acceptance_command(workdir, command)
    elapsed = time.monotonic() - started
    _report({"event": "oracle", "reason": str(getattr(result, "reason", "")),
             "seconds": round(elapsed, 3), "timeout": timeout})
    survivors = _survivors(baseline)
    if survivors:
        for pid in survivors:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        _survivors(baseline)
        raise ExamBlocked("EXAM_CLEANUP_LEAK")
    return result, elapsed


def _clean_case_database() -> None:
    """CHG-0742: the disposable database recreated empty, as native_run and
    run_reference do before the proposal. A failed reset is not an exam
    result: it blocks publication with its own code. Without DB_* (offline
    tasks) it is a no-op."""
    from pilot.worker_v08 import worker_db_env
    try:
        worker_db_env.reset_disposable_database()
    except Exception:
        raise ExamBlocked("EXAM_DB_RESET_FAILED") from None


# CHG-0897: the database state the hidden exam starts from. In the Worker
# (vendor verified_worker, unchanged) the hidden oracle runs right after the
# visible commands, on the database they leave: native_run and the T40
# control (run_reference) reset it only BEFORE the proposal. The visible
# preflight runs those commands on the reference; its final database is kept
# as a template and every exam case (reference, mutants, timeout probe)
# starts from a copy of it. None: no DB_* (offline) or no preflight yet.
VISIBLE_STATE = {"database": None}
VISIBLE_STATE_SUFFIX = "_lf_exam_visible_state"


def _admin_environment():
    """(job database, env of a maintenance connection) or None without DB_*.
    Same guard as worker_db_env.reset_disposable_database: only the
    allowlisted job database of role pilot, never a remote or system one."""
    from pilot.worker_v08 import worker_db_env
    try:
        approved = worker_db_env._approved_environment()
    except ValueError:
        raise ExamBlocked("EXAM_DB_STATE_FAILED") from None
    if approved is None:
        return None
    _, pg = approved
    target = pg["PGDATABASE"]
    if target not in ("pilot", "lf_ci") or pg["PGUSER"] != "pilot":
        raise ExamBlocked("EXAM_DB_STATE_FAILED")
    return target, {"PATH": "/usr/bin:/bin", "LANG": "C", **pg,
                    "PGDATABASE": "postgres", "PGCONNECT_TIMEOUT": "10"}


def _admin_sql(env: dict, statements: list[str]) -> None:
    for sql in statements:
        subprocess.run(["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-c", sql], env=env,
                       check=True, timeout=60, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _keep_visible_state() -> None:
    """CHG-0897: after the visible preflight (its processes already gone),
    keep the database the visible commands left as a template."""
    VISIBLE_STATE["database"] = None
    admin = _admin_environment()
    if admin is None:
        return
    target, env = admin
    state = target + VISIBLE_STATE_SUFFIX
    try:
        _admin_sql(env, [
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{target}' AND pid <> pg_backend_pid()",
            f'DROP DATABASE IF EXISTS "{state}" WITH (FORCE)',
            f'CREATE DATABASE "{state}" TEMPLATE "{target}"'])
    except (OSError, subprocess.SubprocessError):
        raise ExamBlocked("EXAM_DB_STATE_FAILED") from None
    VISIBLE_STATE["database"] = state


def _drop_visible_state() -> None:
    """Best effort: the kept template is removed when the rehearsal ends."""
    state, VISIBLE_STATE["database"] = VISIBLE_STATE["database"], None
    if state is None:
        return
    try:
        admin = _admin_environment()
        if admin is not None:
            _admin_sql(admin[1], [f'DROP DATABASE IF EXISTS "{state}" WITH (FORCE)'])
    except (ExamBlocked, OSError, subprocess.SubprocessError):
        pass


def _reset_case_database() -> None:
    """CHG-0742 + CHG-0897: every exam case starts on its own copy of the
    database the Worker's hidden oracle would see: the state the visible
    commands left in the preflight, or an empty database when nothing was
    kept (offline tasks, or no preflight). A mutant therefore never inherits
    the rows left by the reference. A failed reset blocks publication with
    its own code, never as an exam result."""
    state = VISIBLE_STATE["database"]
    if state is None:
        _clean_case_database()
        return
    admin = _admin_environment()
    if admin is None:
        raise ExamBlocked("EXAM_DB_RESET_FAILED")
    target, env = admin
    try:
        _admin_sql(env, [f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)',
                         f'CREATE DATABASE "{target}" TEMPLATE "{state}"'])
    except (OSError, subprocess.SubprocessError):
        raise ExamBlocked("EXAM_DB_RESET_FAILED") from None


def _outcome(result) -> str:
    """CHG-0755 (A3): the executor's own verdict of one exam run, safe for the
    public exam-request: only the vendor ``reason`` (a fixed enum such as
    EXIT_NONZERO, TIMEOUT, OUTPUT_LIMIT_EXCEEDED, START_FAILED) and the exit
    code. Never stdout, stderr, cases or the private ``signal`` map."""
    reason = str(getattr(result, "reason", "") or "UNKNOWN")
    if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", reason) is None:
        reason = "UNKNOWN"
    code = getattr(result, "returncode", None)
    return reason + ":" + (str(code) if type(code) is int else "none")


def _exam_outcome(result, signal: dict, causes: dict | None) -> str:
    """CHG-1232: like _outcome, but an environment failure says its closed
    cause instead of a number: ``ENV:<cause>`` when the exam ended with an
    ``env:`` code (the common start's own cause, the one its trace declares,
    or CAUSA_NO_DECLARADA) or could not even be launched. Any other failure
    stays what it was, and adds PANTALLA_CAIDA when the screen had started and
    died during the exam: the reason is visible, the vuelta is spent all the same."""
    from pilot.orchestrator.exam_convention_v2 import ENV_UNDECLARED, SCREEN_DIED, env_cause
    if getattr(result, "status", None) == "BLOCKED":
        return "ENV:NO_SE_PUDO_LANZAR"
    code = getattr(result, "returncode", None)
    if (getattr(result, "reason", None) != "EXIT_NONZERO" or type(code) is not int
            or str(code) not in signal or signal[str(code)] is not None):
        died = env_cause(getattr(result, "stderr", None)) == SCREEN_DIED
        return _outcome(result) + (":" + SCREEN_DIED if died else "")
    return "ENV:" + (env_cause(getattr(result, "stderr", None))
                     or (causes or {}).get(str(code)) or ENV_UNDECLARED)


def exercise_v2(raw: bytes, worktree: Path, reference: Path, mutants: list[Path],
                python: str, signal: dict, causes: dict | None = None) -> dict:
    """Reference: PASS. Each mutant: FAIL + EXIT_NONZERO + a reserved code
    mapped to an obligation (timeout, output limit, start failure, exception
    or an env: code do not count). Cleanup is checked after every run and
    after a forced timeout of the reference, which must really time out."""
    from pilot.orchestrator.exam_convention_v2 import functional_failure
    if not mutants:
        raise ExamBlocked("EXAM_WITHOUT_MUTANTS")
    results, seconds = {}, {}
    for label, files in [("reference", reference)] + [(m.name, m) for m in mutants]:
        with tempfile.TemporaryDirectory(prefix="lf-exam-case-") as tmp:
            candidate = clean_copy(worktree, Path(tmp) / "candidate")
            overlay(candidate, files, candidate)
            case = worker_order_copy(candidate, Path(tmp) / "commands")
            _reset_case_database()
            results[label], seconds[label] = run_oracle_v2(raw, case, python)
    if results["reference"].status != "PASS":
        raise ExamBlocked("EXAM_REFERENCE_DOES_NOT_PASS:"
                          + _exam_outcome(results["reference"], signal, causes))
    weak = sorted(k for k, result in results.items()
                  if k != "reference" and not functional_failure(result, signal))
    if weak:
        raise ExamBlocked("EXAM_MUTANTS_NOT_FUNCTIONAL:" + ",".join(
            k + "=" + _outcome(results[k]) for k in weak))
    check_cases_signal(raw, results)
    # M3: the forced timeout must really happen (TIMEOUT reported by the
    # vendor executor), then nothing may survive. Shorter deadlines are tried
    # for a fast exam; never triggering it blocks publication.
    probe = min(CLEANUP_PROBE_SECONDS, seconds["reference"] / 2)
    timed = None
    for _ in range(4):
        with tempfile.TemporaryDirectory(prefix="lf-exam-timeout-") as tmp:
            candidate = clean_copy(worktree, Path(tmp) / "candidate")
            overlay(candidate, reference, candidate)
            case = worker_order_copy(candidate, Path(tmp) / "commands")
            _reset_case_database()
            timed, _ = run_oracle_v2(raw, case, python, timeout=max(0.01, probe))
        if timed.reason == "TIMEOUT":
            break
        probe /= 2
    if timed is None or timed.reason != "TIMEOUT":
        raise ExamBlocked("EXAM_TIMEOUT_PROBE_NOT_TRIGGERED")
    return {"results": {k: (r.status, r.reason, r.returncode) for k, r in results.items()},
            "reference_seconds": seconds["reference"]}


def check_cases_signal(raw: bytes, results: dict) -> None:
    """CHG-1034: an lf_case oracle must report its failures the way S2 reads
    them: the reference gives no list, and each mutant's list is valid and
    starts with its own exit code. Only the mutant names leave this check."""
    from pilot.orchestrator.exam_convention_v2 import oracle_uses_cases, parse_fails
    if not oracle_uses_cases(raw):
        return
    bad = []
    for label, result in sorted(results.items()):
        fails = parse_fails(getattr(result, "stderr", None))
        if label == "reference":
            ok = fails is None
        else:
            ok = isinstance(fails, tuple) and fails[0] == result.returncode
        if not ok:
            bad.append(label)
    if bad:
        raise ExamBlocked("EXAM_CASES_SIGNAL_INVALID:" + ",".join(bad))


def cases_note(script: str, signal: dict | None, new_exam: bool) -> str | None:
    """CHG-1034, first step (like CHG-0931's notes): a NEW exam whose map has
    two or more obligations and no lf_case can only ever name the first
    failed one. A note, not a block; the examiner's manual makes cases
    mandatory for every new exam."""
    from pilot.orchestrator.exam_convention_v2 import uses_cases
    if not new_exam or not isinstance(signal, dict) or uses_cases(script):
        return None
    if len({o for o in signal.values() if o is not None}) < 2:
        return None
    return "EXAM_NOTE:SIN_CASOS"


def screen_note(root: Path, a, script: str, v2: bool) -> str | None:
    """CHG-1232, first step (a note, not a block): a NEW FRONTEND exam that
    starts processes by itself, in any way, does not get the common start's
    install, retry, full close nor its public cause."""
    from pilot.orchestrator.exam_convention_v2 import own_start
    if not _new_exam(a, v2) or not own_start(script):
        return None
    folder = storage_path("requests_root", root=root) / a.request
    return "EXAM_NOTE:SIN_ARRANQUE_COMUN" if lot_area(folder, a.task) == "FRONTEND" else None


def time_budget(visible_seconds: float, hidden_seconds: float) -> None:
    """Worker step: visible + hidden of the proposal, then the reference
    control (visible + hidden again). Must fit in 35 min with a margin."""
    needed = 2 * (visible_seconds + hidden_seconds)
    if needed > WORKER_STEP_BUDGET_SECONDS - BUDGET_MARGIN_SECONDS:
        raise ExamBlocked("EXAM_TIME_BUDGET_EXCEEDED")


def narrow_split_rows(root: Path, request: str, task: str, rows: list) -> list:
    from pilot.orchestrator.lot_split import narrow
    return narrow(root, request, task, rows)


def lot_row(root: Path, request: str, task: str) -> dict:
    folder = storage_path("requests_root", root=root) / request
    try:
        bound_task = public_task(root, request, task)
        spec = json.loads((folder / "templates" / f"{bound_task}.task.json").read_text("utf-8"))["task_spec"]
        lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ExamBlocked("EXAM_TRACE_LOT_UNRESOLVED") from None
    scope = sorted(spec.get("write_path_patterns") or [])
    rows = [lot for lot in lots if isinstance(lot, dict) and sorted(lot.get("write_paths") or []) == scope]
    # CHG-1047: the parts of a split lot share its write paths.
    rows = narrow_split_rows(root, request, task, rows)
    if len(rows) != 1:
        raise ExamBlocked("EXAM_TRACE_LOT_UNRESOLVED")
    return rows[0]


def exam_signal(root: Path, request: str, task: str, script: str, trace: dict,
                worktree: Path) -> dict:
    """Private signal map, validated against the lot and the context that the
    constructor is given (lot rules, delivered STD-*, public paths)."""
    from pilot.orchestrator.exam_convention_v2 import build_signal, ConventionBlocked
    lot = lot_row(root, request, task)
    bound = _rule_coverage().lot_rules(lot)

    def delivered_standards() -> set[str]:
        receipt = worktree / ".lf/worker-context" / task / "lf_rules.receipt.json"
        try:
            if receipt.is_file() and not receipt.is_symlink():
                return set(json.loads(receipt.read_text("utf-8"))["rule_ids"])
            worker_dir = str(Path(__file__).resolve().parents[1] / "worker_v08")
            if worker_dir not in sys.path:
                sys.path.insert(0, worker_dir)
            from lf_rule_context import material
            return set(material(lot["area"])[1]["rule_ids"])
        except Exception:
            raise ExamBlocked("EXAM_SIGNAL_STD_CONTEXT_UNRESOLVED") from None

    def public_path(value: str) -> bool:
        return bool(value) and ".." not in Path(value).parts and not Path(value).is_absolute() and (
            (worktree / value).is_file() or value in (lot.get("write_paths") or []))

    try:
        return build_signal(script, trace, lot_rules=set(bound or []),
                            delivered_standards=delivered_standards, public_path=public_path)
    except ConventionBlocked as exc:
        raise ExamBlocked(str(exc)) from None


def lot_area(folder: Path, task: str) -> str | None:
    """Area of the task's lot (chain_plan binding -> lots.json)."""
    try:
        plan = json.loads((folder / "chain_plan.json").read_text("utf-8"))
        lot_id = next(b["lot_id"] for b in plan["bindings"] if b["task_name"] == task)
        lots = json.loads((folder / "lots.json").read_text("utf-8"))
        lots = lots["lots"] if isinstance(lots, dict) else lots
        return next(l["area"] for l in lots if l["id"] == lot_id)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None


def standards_commands(folder: Path, task: str, commands: list) -> list:
    """Visible commands the registration ADDS to the template (STD-BE-05
    Spotless for BACKEND lots), so the preflight runs what T40 will run."""
    if lot_area(folder, task) != "BACKEND":
        return []
    worker_dir = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if worker_dir not in sys.path:
        sys.path.insert(0, worker_dir)  # register_task_context imports its siblings flat
    from pilot.worker_v08.register_task_context import format_command
    extra = format_command()
    return [extra] if extra is not None and extra not in commands else []


# CHG-0755 (A2): what the Worker's own job prepares on the vendor's fixed PATH
# (worker-native.yml: T13 lf-python, EX6 java/mvn, Node/npm/psql) and what
# pilot/orchestrator/examiner_env.sh reproduces in the examiner's session.
WORKER_RUNTIME_MODULES = ("yaml", "jsonschema", "openapi_spec_validator", "playwright.sync_api")
# CHG-0793: DATA lots run psql (data-migration-visible). CHG-0871: "V3" DATA
# lots also start the real service with Flyway (data-flyway-restart-visible:
# mvn package, java -jar), so the doctor checks java and mvn for DATA too.
AREA_TOOLS = {"BACKEND": ("java", "mvn"), "FRONTEND": ("node", "npm"), "DATA": ("psql", "java", "mvn")}


def environment_doctor(root: Path, request: str, task: str, python: str) -> None:
    """CHG-0755 (A2): before any case, check with the vendor's fixed PATH that
    the environment can run what the Worker will run: argv[0] of every visible
    command, after substituting lf-python by the interpreter the publisher
    really uses for it (``python``, which must have the Worker's pinned
    runtime; the oracle keeps its existing fallback to that interpreter when
    no lf-python wrapper is on the fixed PATH), the area's toolchain, git
    (CHG-0750) and the disposable database. Anything missing blocks with
    EXAM_ENV_NOT_READY:<what>, an environment fault, never a verdict on the
    reference or the mutants."""
    folder = storage_path("requests_root", root=root) / request
    try:
        bound_task = public_task(root, request, task)
        spec = json.loads((folder / "templates" / f"{bound_task}.task.json").read_text("utf-8"))["task_spec"]
        commands = spec["acceptance_commands"]
        commands = commands + standards_commands(folder, bound_task, commands)
        names = [str(cmd["argv"][0]) for cmd in commands]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        raise ExamBlocked("EXAM_VISIBLE_COMMANDS_UNRESOLVED") from None
    wanted = [name for name in names if name != EXEC_PREFIX[0]]   # lf-python -> python, below
    wanted += [*AREA_TOOLS.get(lot_area(folder, bound_task), ()), "git"]
    missing = [name for name in dict.fromkeys(wanted)
               if "/" not in name and shutil.which(name, path=VENDOR_PATH) is None]
    probe = "import " + ", ".join(WORKER_RUNTIME_MODULES)
    try:
        runtime_ok = subprocess.run([python, "-c", probe], env={"PATH": VENDOR_PATH, "LANG": "C.UTF-8"},
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        runtime_ok = False
    if not runtime_ok:
        missing.append("python-runtime")
    if not _database_ready():
        missing.append("database")
    if uses_browser(commands, lot_area(folder, bound_task)) and not _pinned_chromium():
        missing.append("chromium-pinned-build")
    if missing:
        raise ExamBlocked("EXAM_ENV_NOT_READY:" + ",".join(missing))


# CHG-0912: a lot that runs the browser gate (FRONTEND) is measured only with
# the Chromium build the Worker downloads (chromium_pin.json: archive and
# extracted files by sha256), never with another build linked at its path.
BROWSER_GATE = "pilot/worker_v08/playwright_gate.py"


def uses_browser(commands: list, area: str | None) -> bool:
    return area == "FRONTEND" or any(BROWSER_GATE in [str(a) for a in (cmd.get("argv") or [])]
                                     for cmd in commands if isinstance(cmd, dict))


def _pinned_chromium() -> bool:
    from pilot.orchestrator import chromium_pin
    from pilot.worker_v08.playwright_gate import BROWSERS_DIR
    try:
        return chromium_pin.verify(chromium_pin.load(), Path(BROWSERS_DIR))["status"] == "CHROMIUM_PIN_OK"
    except (chromium_pin.PinError, OSError):
        return False


def _database_ready() -> bool:
    """The Worker job always has its disposable PostgreSQL (DB_* + libpq)."""
    from pilot.worker_v08 import worker_db_env
    try:
        approved = worker_db_env._approved_environment()
    except ValueError:
        return False
    psql = shutil.which("psql", path=VENDOR_PATH)
    if approved is None or psql is None:
        return False
    env = {"PATH": VENDOR_PATH, "LANG": "C", **approved[1], "PGCONNECT_TIMEOUT": "10"}
    try:
        result = subprocess.run([psql, "-X", "-w", "-Atqc", "SELECT 1"], env=env,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == b"1"


def visible_preflight(root: Path, request: str, task: str, worktree: Path,
                      reference: Path, python: str) -> float:
    """Run the lot template's visible acceptance commands on base + reference
    (Worker order) before publishing; fail with the first failing command.
    Returns the measured seconds (S2 time budget)."""
    import time
    started = time.monotonic()
    folder = storage_path("requests_root", root=root) / request
    try:
        bound_task = public_task(root, request, task)
        spec = json.loads((folder / "templates" / f"{bound_task}.task.json").read_text("utf-8"))["task_spec"]
        commands = spec["acceptance_commands"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ExamBlocked("EXAM_VISIBLE_COMMANDS_UNRESOLVED") from None
    if not isinstance(commands, list):
        raise ExamBlocked("EXAM_VISIBLE_COMMANDS_UNRESOLVED")
    commands = commands + standards_commands(folder, bound_task, commands)
    VISIBLE_STATE["database"] = None
    _clean_case_database()   # CHG-0742: the Worker runs the visible commands on a clean DB
    # CHG-0741: as in run_oracle_v2, the publisher is the subreaper of what the
    # visible commands start, so nothing outlives the preflight (a command that
    # fails before backend-stop-openapi must not leave the JVM alive).
    subreaper = _become_subreaper()
    baseline = set(descendants(os.getpid()))
    with tempfile.TemporaryDirectory(prefix="lf-exam-visible-") as tmp:
        try:
            candidate = clean_copy(worktree, Path(tmp) / "candidate")
            overlay(candidate, reference, candidate)
            case = worker_order_copy(candidate, Path(tmp) / "commands")
            for cmd in commands:
                argv = list(cmd.get("argv") or [])
                name = str(cmd.get("name", "?"))
                if not argv:
                    raise ExamBlocked("EXAM_VISIBLE_COMMANDS_UNRESOLVED")
                if argv[0] == "lf-python":
                    argv[0] = python
                # CHG-1027: the limit the registration gives the command
                # (a Maven test suite gets MAVEN_SUITE_LIMIT), as the Worker runs it.
                from pilot.worker_v08.visible_output_limit import limit_for
                limit = limit_for(cmd)
                code = _visible_command(argv, case, int(cmd.get("timeout_seconds", 600)), task=task,
                                        max_output=limit if type(limit) is int else None)
                if code == OUTPUT_LIMIT_EXCEEDED:
                    # CHG-1026: the Worker kills it at the same size (req1426backend2).
                    raise ExamBlocked("EXAM_REFERENCE_FAILS_VISIBLE:" + name + ":" + OUTPUT_LIMIT_EXCEEDED)
                if code != 0:
                    # CHG-1232: the browser gate says when the app or the
                    # browser did not start; that is not the reference's content.
                    start = VISIBLE_START["cause"] if BROWSER_GATE in argv else None
                    raise ExamBlocked("EXAM_REFERENCE_FAILS_VISIBLE:" + name
                                      + (":" + start if start else ""))
            elapsed = time.monotonic() - started
        finally:
            if subreaper:
                _kill_survivors(baseline)
    _keep_visible_state()   # CHG-0897: what the hidden oracle starts from in the Worker
    return elapsed


OUTPUT_LIMIT_EXCEEDED = "OUTPUT_LIMIT_EXCEEDED"
# CHG-1232: the browser gate's own last word when the last visible command
# ended because the app or the browser did not start; None otherwise.
VISIBLE_START = {"cause": None}


def _start_cause(output) -> str | None:
    from pilot.orchestrator.exam_rounds import APP_START, SUITE_FULL
    lines = _tail(output).split()
    if lines and SUITE_FULL.fullmatch(lines[-1]):
        return lines[-1]   # CHG-1246: the route's own cap, said as it is
    return lines[-1] if lines and lines[-1] in APP_START else None


def visible_env(runtime_root: Path | None = None) -> dict:
    """CHG-0793: the environment of a visible command in the preflight, as the
    Worker gives it (worker_db_env.worker_database_environment): the fictitious
    fixture credentials plus the approved DB_* values and the libpq PG*
    variables derived from them, so `psql` (DATA's data-migration-visible)
    reaches the disposable database exactly as in the Worker (EKB
    DATA_VISIBLE_NO_DB_CONN). Without DB_* nothing is added (offline tasks);
    incomplete or untrusted DB_* add nothing either: the environment doctor has
    already blocked on them.

    CHG-1026: the base is the vendor executor's own command environment
    (worker_commands._command_environment: fixed PATH, an empty HOME and TMPDIR
    under ``runtime_root``, CI, C.UTF-8), never the session's: before, the
    preflight inherited the whole session (its HOME and ~/.m2, PATH, JAVA_HOME,
    JAVA_TOOL_OPTIONS, locale), so a reference could pass here and fail in the
    T40 with the same command (req1426backend2, #1460)."""
    from pilot.worker_v08 import worker_db_env
    from pilot.worker_v08.fixture_credentials import fixture_environment
    from programming_agent_runner import worker_commands
    if runtime_root is None:
        runtime_root = Path(tempfile.mkdtemp(prefix="lf-exam-visible-env-"))
    env = {**worker_commands._command_environment(Path(runtime_root)), **fixture_environment()}
    try:
        approved = worker_db_env._approved_environment()
    except ValueError:
        approved = None
    if approved is not None:
        values, pg = approved
        env.update(values)
        env.update(pg)
    return env


def _visible_command(argv: list, case: Path, timeout: int, task: str | None = None,
                     max_output: int | None = None):
    """CHG-0741: one visible command with the Worker executor's semantics
    (vendor run_acceptance_command): stdin closed, stdout/stderr to a file
    (never a pipe: a background child that inherits them, like the JVM forked
    by `mvn spring-boot:start`, would hold it open until the timeout), own
    session, and the whole group killed on timeout. Same environment as
    before (command_env; CHG-0793: plus DB_*/PG* as in the Worker, see
    visible_env). Returns the exit code, or None if it could not
    start or timed out. CHG-0761: LF_WORKER_TASK is the task being published
    (as the Worker's bridge sets it), never one inherited from the session.
    CHG-1026: each command gets its own empty HOME and TMPDIR, as the vendor's
    run_acceptance_command does (a fresh runtime directory per command), and
    with ``max_output`` (the command's max_output_bytes) it is killed once
    stdout + stderr pass that size, as the Worker does: then it returns
    OUTPUT_LIMIT_EXCEEDED."""
    import signal
    import time
    from pilot.worker_v08.worker_db_env import TASK_NAME
    started = time.monotonic()
    VISIBLE_START["cause"] = None

    def timed(ended: str, output=None) -> None:
        if CLEANUP_DIAGNOSTIC is not None:
            _report({"event": "visible", "argv": list(argv), "ended": ended,
                     "seconds": round(time.monotonic() - started, 3), "tail": _tail(output)})
    with tempfile.TemporaryDirectory(prefix="lf-exam-command-") as runtime, \
            tempfile.TemporaryFile() as output:
        env = visible_env(Path(runtime))
        env.pop("LF_WORKER_TASK", None)
        if isinstance(task, str) and TASK_NAME.fullmatch(task):
            env["LF_WORKER_TASK"] = task
        return _run_visible(argv, case, env, output, timeout, max_output, timed, signal, time)


def _run_visible(argv, case, env, output, timeout, max_output, timed, signal, time):
    """The body of _visible_command. CHG-1026: like the vendor executor, it
    checks the size of stdout + stderr while the command runs and kills the
    group once it passes ``max_output`` (OUTPUT_LIMIT_EXCEEDED)."""
    def kill() -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        process.wait()

    def oversize() -> bool:
        return max_output is not None and os.fstat(output.fileno()).st_size > max_output

    try:
        process = subprocess.Popen(argv, cwd=case, env=env,
                                   stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=output, start_new_session=True)
    except OSError:
        timed("START_FAILED")
        _diagnose(argv, "START_FAILED", None)
        return None
    deadline = time.monotonic() + timeout
    while True:
        try:
            code = process.wait(timeout=max(0.0, min(0.05, deadline - time.monotonic())))
            break
        except subprocess.TimeoutExpired:
            if oversize():
                kill()
                timed(OUTPUT_LIMIT_EXCEEDED, output)
                _diagnose(argv, OUTPUT_LIMIT_EXCEEDED, output)
                return OUTPUT_LIMIT_EXCEEDED
            if time.monotonic() >= deadline:
                kill()
                timed("TIMEOUT", output)
                _diagnose(argv, "TIMEOUT", output)
                return None
    if oversize():
        # Finished, but past the limit: the Worker fails it all the same.
        timed(OUTPUT_LIMIT_EXCEEDED, output)
        _diagnose(argv, OUTPUT_LIMIT_EXCEEDED, output)
        return OUTPUT_LIMIT_EXCEEDED
    timed("EXIT:" + str(code), output)
    if code != 0:
        VISIBLE_START["cause"] = _start_cause(output)
        _diagnose(argv, "EXIT:" + str(code), output)
    return code


# CHG-0775: opt-in diagnostic of a failing visible command, for the examiner
# canary (exam_canary.py) only. None by default: publish_exam itself never
# prints a command's output, and the verdict does not depend on it. The hook
# gets the argv, how it ended and the raw tail; the caller must sanitize it.
VISIBLE_DIAGNOSTIC = None
DIAGNOSTIC_TAIL_BYTES = 64 * 1024


# CHG-1075 (owner decision 20/12/2026): in a lot that runs the screen's visual
# suite the reference implements the visual spec even when main already meets
# the lot's rules (req-1520, #1540). The verdict code stays as it is (stdout);
# the hint goes to the examiner's private session only (stderr) and carries no
# exam content: what to do, never which case failed or what the exam checks.
VISUAL_HINT_CODES = ("EXAM_REFERENCE_EMPTY", "EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite",
                     "EXAM_REFERENCE_FAILS_VISIBLE:frontend-visible-suite")
VISUAL_HINT = ("EXAM_HINT_LOTE_VISUAL: este lote corre frontend-visual-suite. La referencia implementa la "
               "especificación visual (especificacion_visual.json del brief) dentro de las rutas de escritura, "
               "con un gancho data-sbx-el por elemento, aunque las reglas del lote ya se cumplan en main; los "
               "casos visibles con pending_lot de esta tarea también son obligatorios. --show-visible-failure "
               "muestra en tu sesión qué caso falla, con lo esperado y lo observado. El examen oculto no examina "
               "lo visual. Ver EXAMINADOR_AUTOMATICO.md §3.")


def visual_hint(root: Path, request: str, task: str, code: str) -> bool:
    """Print VISUAL_HINT (stderr) for a visual lot's empty or visibly failing
    reference. Anything unreadable prints nothing: the verdict never changes."""
    # CHG-1246: every group of the visible suite (frontend-visible-suite-2...) is that suite.
    code = re.sub(r"(:frontend-visible-suite)-[2-9](?=:|\Z)", r"\1", code)
    if not any(code == c or code.startswith(c + ":") for c in VISUAL_HINT_CODES):
        return False
    from pilot.orchestrator.exam_rounds import APP_START
    if code.rsplit(":", 1)[-1] in APP_START:   # CHG-1232: the start, not the content
        return False
    try:
        from pilot.ux import visual_ledger
        folder = storage_path("requests_root", root=root) / request
        spec = json.loads((folder / "templates" / f"{public_task(root, request, task)}.task.json")
                          .read_text("utf-8"))["task_spec"]
        if visual_ledger.gated_suite(spec) is None:
            return False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
    print(VISUAL_HINT, file=sys.stderr)
    return True


def show_visible_failure(argv: list, ended: str, tail: str) -> None:
    """CHG-1026 (--show-visible-failure): the examiner's own reference output,
    for its private session only; publish_exam's verdict never depends on it."""
    print(f"VISIBLE_FAILURE ended={ended} argv={' '.join(map(str, argv))[:300]}", file=sys.stderr)
    print(tail[-DIAGNOSTIC_TAIL_BYTES:], file=sys.stderr)


def _tail(output) -> str:
    """Raw last DIAGNOSTIC_TAIL_BYTES of a command's output file ("" if none)."""
    tail = b""
    if output is not None:
        try:
            size = output.seek(0, os.SEEK_END)
            output.seek(max(0, size - DIAGNOSTIC_TAIL_BYTES))
            tail = output.read()
        except OSError:
            tail = b""
    return tail.decode("utf-8", "replace")


def _diagnose(argv: list, ended: str, output) -> None:
    hook = VISIBLE_DIAGNOSTIC
    if hook is None:
        return
    tail = _tail(output)
    try:
        hook(list(argv), ended, tail)
    except Exception:
        pass


def _kill_survivors(baseline: set[int]) -> None:
    """Kill and reap any descendant started after `baseline` (as run_oracle_v2)."""
    import signal
    for pid in _survivors(baseline):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    _survivors(baseline)


FAIL_CODE = re.compile(r"""fail\(\s*f?["']([A-Z][A-Z0-9_]*)""")
TRACE_KINDS = ("rule:", "contract:", "request:", "env:")


def check_trace(script: str, trace: dict, worktree: Path, reference: Path,
                request: str) -> None:
    """T40 capa 3: every failure code of the exam is traced to what the
    constructor was given: a fiche rule, a contract file, the request's own
    decisions, or an environment probe (build/start). Untraced code -> blocked."""
    codes = set(FAIL_CODE.findall(script))
    if not codes:
        raise ExamBlocked("EXAM_TRACE_NO_FAIL_CODES")
    if not isinstance(trace, dict) or set(trace) != codes:
        missing = sorted(codes - set(trace or {}))
        extra = sorted(set(trace or {}) - codes)
        raise ExamBlocked("EXAM_TRACE_MISMATCH:" + ",".join(
            ["missing=" + c for c in missing] + ["unused=" + c for c in extra]))
    for code, target in sorted(trace.items()):
        if not isinstance(target, str) or not target.startswith(TRACE_KINDS):
            raise ExamBlocked("EXAM_TRACE_KIND_INVALID:" + code)
        kind, value = target.split(":", 1)
        value = value.strip()
        if not value:
            raise ExamBlocked("EXAM_TRACE_EMPTY:" + code)
        if kind == "rule":
            state = resolve_fiche_rule(ROOT, request, value)["status"]
            if state != "VALID":
                reason = "UNKNOWN" if state == "MISSING" else state
                raise ExamBlocked("EXAM_TRACE_RULE_" + reason + ":" + code + "=" + value)
        if kind == "contract" and not ((worktree / value).is_file() or (reference / value).is_file()):
            raise ExamBlocked("EXAM_TRACE_CONTRACT_UNKNOWN:" + code + "=" + value)
        if kind == "request" and value.split()[0] != request:
            raise ExamBlocked("EXAM_TRACE_REQUEST_MISMATCH:" + code)


def check_trace_lot(root: Path, request: str, task: str, trace: dict) -> None:
    """T58: a ``rule:`` trace must name a rule the lot itself carries (one of its
    REQ-<code>) or a catalogue standard (STD-*). Citing a fiche rule of another
    lot or screen means the exam demands something this constructor was not
    asked for (req-391: DATA v1 demanded seeds no DATA rule allows)."""
    folder = storage_path("requests_root", root=root) / request
    try:
        bound_task = public_task(root, request, task)
        spec = json.loads((folder / "templates" / f"{bound_task}.task.json").read_text("utf-8"))["task_spec"]
        lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ExamBlocked("EXAM_TRACE_LOT_UNRESOLVED") from None
    scope = sorted(spec.get("write_path_patterns") or [])
    rows = [lot for lot in lots if isinstance(lot, dict) and sorted(lot.get("write_paths") or []) == scope]
    # CHG-1047: the parts of a split lot share its write paths.
    rows = narrow_split_rows(root, request, task, rows)
    if len(rows) != 1:
        raise ExamBlocked("EXAM_TRACE_LOT_UNRESOLVED")
    lot = rows[0]
    public_task(root, request, task, lot=lot.get("id"))
    bound = _rule_coverage().lot_rules(lot)
    # Check every lot obligation before any reference build or publication,
    # even when all failure codes use contract/request/env/STD traces.
    try:
        require_lot_rules(root, request, bound)
    except BriefBlocked as exc:
        raise ExamBlocked(str(exc)) from None
    allowed = {r[len("REQ-"):] for r in bound}
    for code, target in sorted(trace.items()):
        kind, _, value = str(target).partition(":")
        value = value.strip()
        if kind == "rule" and not value.startswith("STD-") and value not in allowed:
            raise ExamBlocked("EXAM_TRACE_RULE_NOT_IN_LOT:" + code + "=" + value)


def _derivation():
    worker_dir = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if worker_dir not in sys.path:
        sys.path.insert(0, worker_dir)
    import exam_derivation
    return exam_derivation


def _api_contract():
    """CHG-0931: the single exam-vs-contract control (also run by the T40)."""
    _derivation()
    import exam_api_contract
    return exam_api_contract


def _new_exam(a, v2: bool) -> bool:
    """CHG-0931: the v3 rules apply to an exam published from now on; an exam
    already published (--add-reference) stays as it was."""
    return v2 and not getattr(a, "add_reference", False)


def lint_api_simulation(a, script: str, v2: bool) -> None:
    """CHG-0931 (v3), new exams only: a simulated response exists only as an
    entry of LF_API_RESPONSES served by lf_api_route; no other way to
    simulate, in code or written as text. An exam already published
    (--add-reference) keeps the rules it was published with."""
    if not _new_exam(a, v2):
        return
    api = _api_contract()
    try:
        api.lint_api(script)
    except api.ApiContractError as exc:
        raise ExamBlocked(str(exc)) from None


def check_api_contract(root: Path, a, script: str, v2: bool) -> None:
    """CHG-0931 (convention v3): every simulated API response of a new exam
    (LF_API_RESPONSES) keeps the OpenAPI contract of the lot
    (lots.json contract_context_ref) for its operation and HTTP status.
    CHG-1081: or, for an operation the lot's contract does not serve and a
    rule of the request's ficha names, the one versioned contract that
    serves it (none or several: the operation stays blocked).
    CHG-1249: a lot the plan links to no contract follows that rule for all
    its operations.
    The examiner sees the detail: EXAM_CASE_CONTRADICTS_CONTRACT:<METHOD>:
    <path>:<status>:<motive>. The T40 repeats the check and prints only the
    motive. Runs with the pinned interpreter (a.python), as the T40 does."""
    if not _new_exam(a, v2):
        return
    module = _api_contract()
    try:
        declared = module.declared_responses(script)
    except module.ApiContractError as exc:
        raise ExamBlocked(str(exc)) from None
    if declared is None:
        return
    lot = lot_row(root, a.request, a.task)
    contract = module.lot_contract(lot, [a.worktree])
    with tempfile.TemporaryDirectory(prefix="lf-exam-api-") as tmp:
        body = Path(tmp) / "exam.py"
        body.write_text(script, "utf-8")
        # CHG-1081: an operation of another screen that the ficha names
        foreign = module.foreign_args(storage_path("requests_root", root=root) / a.request,
                                      [a.worktree], Path(tmp))
        result = module.run_tool(getattr(a, "python", sys.executable),
                                 ["responses", "--script", str(body), "--mode", "new",
                                  *module.lot_args(lot, contract, foreign)])
    if result is None:
        raise ExamBlocked(module.UNAVAILABLE)
    findings = result.get("findings") or []
    if findings:
        first = findings[0]
        raise ExamBlocked(f"{module.CONTRADICTS}:{first['method']}:{first['path']}:"
                          f"{first['status']}:{first['motive']}")
    if result.get("outcome") != module.CONFORME:
        raise ExamBlocked(str(result.get("outcome") or module.UNAVAILABLE))


def check_derivation(root: Path, a, script: str, trace: dict, cases: dict, v2: bool) -> dict | None:
    """Part B (CHG-0916): every case of a new exam declares where it comes
    from, and only from what the ficha defines. Returns the derivation keyed
    by exit code (it travels only inside the encrypted reference), or None
    for a legacy exam already published (--add-reference without it).

    Assumed limit: the derivation is the examiner's declaration; nothing here
    reads what the exam asserts. The brief therefore says that a case without
    an exact citation of the ficha is not written."""
    module = _derivation()
    if not v2 or getattr(a, "add_reference", False) and not cases:
        return None   # legacy exam already published: stays valid, listed as such
    lot = lot_row(root, a.request, a.task)
    bound = _rule_coverage().lot_rules(lot)
    try:
        context = module.request_context(root, a.request, lot.get("area"))
    except Exception:
        raise ExamBlocked("EXAM_DERIVATION_CONTEXT_UNRESOLVED") from None
    # CHG-0931: contract parts (contract:<file>#<pointer>) and, for a new
    # FRONTEND exam, SOLO_REGLA. An exam already published keeps the rules
    # it was published with.
    context["defects"] = lot_defects(root, a, lot)[0]   # CHG-1239
    context["check_solo_regla"] = _new_exam(a, v2) and lot.get("area") == "FRONTEND"
    api = _api_contract()
    with tempfile.TemporaryDirectory(prefix="lf-exam-cite-") as tmp:
        try:
            context.update(api.contract_resolvers(getattr(a, "python", sys.executable),
                                                  [a.worktree, a.reference], cases, Path(tmp)))
        except api.ApiContractError as exc:
            raise ExamBlocked(str(exc)) from None

    def public_path(value: str) -> bool:
        return bool(value) and ".." not in Path(value).parts and not Path(value).is_absolute() and (
            (a.worktree / value).is_file() or (a.reference / value).is_file())

    kinds = {code: target.partition(":")[0] for code, target in trace.items()}
    failures = module.validate(cases, kinds, lot_rules=set(bound or []), request=a.request,
                               public_path=public_path, **context)
    if failures:
        raise ExamBlocked(failures[0])
    from pilot.orchestrator.exam_convention_v2 import exit_map, ConventionBlocked
    try:
        exits = exit_map(script)
    except ConventionBlocked as exc:
        raise ExamBlocked(str(exc)) from None
    return module.by_exit(cases, trace, exits)


def _rule_coverage():
    """Rule ledger cut 2: the shared declaration code (pilot/worker_v08)."""
    _derivation()   # pilot/worker_v08 on sys.path
    import exam_rule_coverage
    return exam_rule_coverage


def check_rule_coverage(root: Path, a, signal: dict | None, derivation: dict | None,
                        v2: bool) -> dict | None:
    """Rule ledger cut 2 (owner decision 16/12/2026): every rule of the lot is
    named by a case of the exam (its signal obligation or a ``rule:``
    citation of its derivation) or declared NOT EXAMINABLE by the examiner
    with a catalogue reason (``--not-examinable``). Otherwise the exam is not
    published (EXAM_RULE_WITHOUT_CASE:<REQ,...>) and goes back to the
    examiner. Returns the sealed declaration for a new exam; None for an exam
    already published (--add-reference keeps the controls it had)."""
    path = getattr(a, "not_examinable", None)
    if not _new_exam(a, v2):
        if path is not None:
            raise ExamBlocked("EXAM_RULE_COVERAGE_ONLY_FOR_NEW_EXAM")
        return None
    erc = _rule_coverage()
    try:
        raw = None if path is None else json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError):
        raise ExamBlocked(erc.INVALID) from None
    lot = lot_row(root, a.request, a.task)
    bound = _rule_coverage().lot_rules(lot) or []
    try:
        return erc.build(bound, erc.covered(signal, derivation, bound), erc.declaration(raw))
    except erc.CoverageError as exc:
        raise ExamBlocked(str(exc)) from None


def _defect_coverage():
    """CHG-1239: the shared inherited-defect code (pilot/worker_v08)."""
    _derivation()
    import exam_defect_coverage
    return exam_defect_coverage


def lot_defects(root: Path, a, lot: dict) -> tuple[list[str], str | None]:
    edc = _defect_coverage()
    try:
        return edc.lot_defects(root, a.request, lot)
    except edc.DefectCoverageError as exc:
        raise ExamBlocked(str(exc)) from None


def check_defect_coverage(root: Path, a, derivation: dict | None, v2: bool) -> list[dict] | None:
    """CHG-1239: every audit defect the lot inherited is named by a case
    (``defect:<finding>`` in its derived_from) or declared not examinable
    (``--defects-not-examinable``). Otherwise: a note while the request is in
    SHADOW, EXAM_DEFECT_WITHOUT_CASE in ENFORCED. Returns what claude_meta
    publishes; None for a lot without inherited defects."""
    path = getattr(a, "defects_not_examinable", None)
    edc = _defect_coverage()
    if not _new_exam(a, v2):
        if path is not None:
            raise ExamBlocked("EXAM_DEFECT_COVERAGE_ONLY_FOR_NEW_EXAM")
        return None
    if path is None and lot_defects(root, a, {})[1] is None:
        return None   # a request without the policy: nothing else is read
    defects, mode = lot_defects(root, a, lot_row(root, a.request, a.task))
    if not defects and path is None:
        return None
    try:
        raw = None if path is None else json.loads(Path(path).read_text("utf-8"))
        rows = edc.build(defects, edc.cited(derivation), edc.declaration(raw))
    except edc.DefectCoverageError as exc:
        raise ExamBlocked(str(exc)) from None
    except (OSError, ValueError):
        raise ExamBlocked(edc.INVALID) from None
    missing = edc.without_case(rows)
    if missing:
        from pilot.orchestrator.inherited_defects import ENFORCED
        if mode == ENFORCED:
            raise ExamBlocked(edc.WITHOUT_CASE + ":" + ",".join(missing))
        print("EXAM_NOTE:DEFECTO_SIN_CASO:" + ",".join(missing), file=sys.stderr)
    return rows


def _reference_gate():
    """CHG-0961: the shared control of the reference before publishing."""
    _derivation()   # pilot/worker_v08 on sys.path (exam_rehearsal, native_run)
    from pilot.orchestrator import exam_reference_gate
    return exam_reference_gate


@contextlib.contextmanager
def gate_source(root: Path, a):
    """CHG-0961: (task_spec, source, scratch) for the reference controls.

    task_spec is the registration the route will write for this task: its
    lot template (templates/<task>.task.json, with context_path_patterns,
    write_path_patterns and the request's reuse_assessment.json) registered by
    the route's own code (exam_reference_gate.simulated_registration) on the
    worktree's commit, without committing anything. source is a disposable
    copy of the worktree's git-tracked files (what the Worker's checkout of
    the base holds) with the generated context laid over it."""
    gate = _reference_gate()
    remote = getattr(a, "remote", None)
    try:
        base = subprocess.run(["git", "-C", str(a.worktree), "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise ExamBlocked(gate.blocked(gate.SPEC_UNRESOLVED, "BASE")) from None
    # CHG-1010: a new exam is built only on a base where every lot its lot
    # depends on is integrated (by its task, its variant or its successor).
    # After the static checks, before the doctor and any build: a wait, not a
    # round of the examiner. Never reads an exam.
    from pilot.orchestrator.exam_dependencies import (
        DependencyUnverified, blocked as dependency_blocked, pending_dependencies)
    # An unreadable plan keeps the registration's own, more precise code
    # (SPEC_UNRESOLVED:<code>); if the registration resolves it, it still blocks.
    plan_unverified = None
    try:
        # CHG-1146: a remote lot's predecessors are integrated in its product.
        pending = (pending_dependencies(root, a.request, a.task, a.worktree) if remote is None else
                   pending_dependencies(root, a.request, a.task, remote["product"], integrated=_in_product(root, remote)))
    except DependencyUnverified as exc:
        if not str(exc).endswith(":PLAN"):
            raise ExamBlocked(str(exc)) from None
        plan_unverified, pending = str(exc), []
    if pending:
        raise ExamBlocked(dependency_blocked(pending))
    try:
        spec, artifacts = gate.simulated_registration(
            ROOT, root, a.request, a.task, a.worktree, base,
            **({} if remote is None else {"request_root": root}),
            project=getattr(a, "project_ref", None) or route_identity.PROJECT_REF)
    except gate.GateSpecUnresolved as exc:
        raise ExamBlocked(gate.blocked(gate.SPEC_UNRESOLVED, str(exc))) from None
    if plan_unverified:
        raise ExamBlocked(plan_unverified)
    with tempfile.TemporaryDirectory(prefix="lf-exam-gate-") as tmp:
        source = clean_copy(a.worktree, Path(tmp) / "source")
        try:
            gate.write_artifacts(source, artifacts)
        except gate.GateSpecUnresolved as exc:
            raise ExamBlocked(gate.blocked(gate.SPEC_UNRESOLVED, str(exc))) from None
        yield spec, source, Path(tmp)


def _in_product(root: Path, remote: dict):
    from pilot.orchestrator.remote_chain import integrated_in
    return integrated_in(root, remote["product"], remote["record"]["product_sha"])


@contextlib.contextmanager
def lot_workspace(root: Path, a, *, fetch=None):
    """CHG-1146: nothing for a lot of the sandbox. For a remote one, the
    ``--worktree`` must be what ``composite_lot.py exam`` left; from here on
    the exam runs on that composition made again, with the product's
    configuration active, and it is published for the product's project."""
    from pilot.orchestrator import composite_lot, composite_source
    a.remote = None
    with tempfile.TemporaryDirectory(prefix="lf-exam-remote-") as tmp:
        try:
            a.remote = composite_lot.exam_workspace(root, a.request, a.task, a.worktree, Path(tmp), fetch=fetch)
        except (composite_lot.CompositeLotBlocked, composite_source.CompositeError) as exc:
            raise ExamBlocked("EXAM_" + str(exc)) from None
        if a.remote is not None:
            a.worktree, a.project_ref = a.remote["source"], a.remote["project"]
        with composite_lot.active(None if a.remote is None else a.remote["project"]):
            yield a.remote


def check_reference_gates(a, spec: dict, source: Path, patch: str) -> None:
    """CHG-0961: the reference must pass the pre-acceptance gates a proposal
    faces in the Worker (T7 reuse, T8 LF rules), with the same trusted code
    (exam_rehearsal.reference_gate_detail, also the T40's). Blocks with
    EXAM_REFERENCE_GATE:REFERENCE_T7|REFERENCE_T8:<the motive a proposal gets>
    (CHG-1203: REFERENCE_PATCH_SIZE:PARCHE_EXCEDE_TOPE:<bytes>:<limit>, before
    anything else: the Worker refuses a bigger patch)."""
    gate = _reference_gate()
    found = gate.gate_detail(ROOT, source, spec, a.task, patch)
    if found is not None:
        raise ExamBlocked(gate.blocked(*found))


def check_reference_package(root: Path, a, spec: dict, source: Path, scratch: Path,
                            package: bytes, holdout_sha: str) -> None:
    """CHG-0961: the T40's own per-case derivation check
    (exam_rehearsal.derivation_failure, with its contract value check) on the
    exact reference package about to be encrypted. A legacy package (V1/V2)
    passes, as in the T40. Blocks with EXAM_REFERENCE_GATE:<the T40 code>."""
    gate = _reference_gate()
    import exam_rehearsal
    private = scratch / "private"
    private.mkdir(mode=0o700)
    (private / "reference.json").write_bytes(package)
    try:
        failure, _legacy = exam_rehearsal.derivation_failure(
            ROOT, root, a.task, private, holdout_sha, spec, source,
            json.loads(package)["patch"], request=a.request)
    finally:
        shutil.rmtree(private, ignore_errors=True)
    if failure is not None:
        raise ExamBlocked(gate.blocked(failure))


def lint_script(script: str) -> None:
    """Reject untraceable exam failures without running any build."""
    if not FAIL_CODE.findall(script):
        raise ExamBlocked("EXAM_TRACE_NO_FAIL_CODES")
    try:
        syntax = ast.parse(script)
    except SyntaxError:
        raise ExamBlocked("EXAM_LINT_SYNTAX") from None
    if any(isinstance(node, ast.Assert) for node in ast.walk(syntax)):
        raise ExamBlocked("EXAM_LINT_ASSERT")


def lint_timeout(seconds: int) -> None:
    """Read accepted timeout bounds from the pinned Worker validator itself."""
    from programming_agent_runner.worker_spec import TaskSpecError, _acceptance_commands
    try:
        _acceptance_commands([{
            "name": "lint", "argv": ["lf-python", "-c", "pass"],
            "timeout_seconds": seconds, "max_output_bytes": 1024,
        }])
    except TaskSpecError:
        raise ExamBlocked("EXAM_LINT_TIMEOUT") from None


def lint_overlay_scope(root: Path, request: str, task: str,
                       reference: Path, mutants: list[Path]) -> None:
    """An examiner control overlay may only modify its task's declared lot."""
    def reject():
        raise ExamBlocked("EXAM_REFERENCE_OUT_OF_SCOPE")

    try:
        folder = storage_path("requests_root", root=root) / request
        if not folder.is_dir() or folder.is_symlink():
            reject()
        lots_path, plan_path = folder / "lots.json", folder / "chain_plan.json"
        if any(p.is_symlink() or not p.is_file() for p in (lots_path, plan_path)):
            reject()
        lots = json.loads(lots_path.read_text("utf-8"))
        plan = json.loads(plan_path.read_text("utf-8"))
        bound_task = public_task(root, request, task)
        bindings = [row for row in plan["bindings"]
                    if row.get("task_name") == bound_task]
        if len(bindings) != 1:
            reject()
        lot_rows = [row for row in lots["lots"]
                    if row.get("id") == bindings[0]["lot_id"]]
        if len(lot_rows) != 1:
            reject()
        paths = lot_rows[0]["write_paths"]
        if (not isinstance(paths, list) or not paths
                or any(not isinstance(p, str) or not p
                       or Path(p).is_absolute() or "\\" in p
                       or ".." in Path(p).parts for p in paths)):
            reject()
        allowed = set(paths)
        for folder in [reference, *mutants]:
            if not folder.is_dir() or folder.is_symlink():
                reject()
            for item in folder.rglob("*"):
                if item.is_symlink():
                    reject()
                if item.is_file() and item.relative_to(folder).as_posix() not in allowed:
                    reject()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        reject()


def reference_patch(worktree: Path, reference: Path) -> str:
    """The reference as a unified diff against the base (git apply-able)."""
    with tempfile.TemporaryDirectory(prefix="lf-exam-ref-") as tmp:
        repo = clean_copy(worktree, Path(tmp) / "repo")
        git = ["git", "-c", "user.name=lf", "-c", "user.email=lf@sandbox.test",
               "-c", "core.autocrlf=false", "-C", str(repo)]
        subprocess.run(git + ["init", "-q"], check=True, capture_output=True)
        subprocess.run(git + ["add", "-A"], check=True, capture_output=True)
        subprocess.run(git + ["commit", "-qm", "base"], check=True, capture_output=True)
        overlay(repo, reference, repo)
        subprocess.run(git + ["add", "-A"], check=True, capture_output=True)
        patch = subprocess.run(git + ["diff", "--cached", "--no-color", "--no-renames"],
                               check=True, capture_output=True, text=True).stdout
    if not patch.strip():
        raise ExamBlocked("EXAM_REFERENCE_EMPTY")
    return patch


def reference_package(task: str, raw: bytes, patch: str, signal: dict | None = None,
                      derivation: dict | None = None, rule_coverage: dict | None = None) -> bytes:
    value = {"schema_version": "LF_EXAM_REFERENCE_V1", "task": task,
             "holdout_sha256": hashlib.sha256(raw).hexdigest(), "patch": patch}
    if signal is not None:  # S2 convention v2
        value.update(schema_version="LF_EXAM_REFERENCE_V2", signal=signal)
        if derivation is not None:  # CHG-0916: per-case derivation, private
            value.update(schema_version="LF_EXAM_REFERENCE_V3", derivation=derivation)
            if rule_coverage is not None:  # rule ledger cut 2: sealed declaration
                value.update(schema_version="LF_EXAM_REFERENCE_V4", rule_coverage=rule_coverage)
    return (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def encrypt_roundtrip(raw: bytes, recipient: Path, identity: Path | None, out: Path) -> None:
    subprocess.run(["age", "-R", str(recipient), "-o", str(out)], input=raw, check=True)
    if identity is None:
        # The private key stays in GitHub (PILOT_HOLDOUT_AGE_KEY): the T40
        # rehearsal in the real Worker decrypts and compares the SHA instead.
        return
    back = subprocess.run(["age", "-d", "-i", str(identity), str(out)],
                          capture_output=True, check=True).stdout
    if back != raw:
        out.unlink(missing_ok=True)
        raise ExamBlocked("EXAM_ENCRYPTION_ROUNDTRIP_MISMATCH")


def rehearse(root: Path, a, v2: bool):
    """Everything publish_exam checks and runs before publishing, in this
    order: oracle (lint, wrap, vendor loader), trace and signal, the
    derivation, the API contract and the per-rule coverage (rule ledger cut 2),
    overlay scope, the reference gates when main() gives them (CHG-0961), environment
    doctor, visible preflight, then the exam with reference, mutants and the
    timeout probe, and the time budget. After it, main() checks the T40's
    derivation on the reference package (CHG-0961) and encrypts.
    CHG-0755: one function shared by main() and the examiner canary
    (exam_canary.py), so the canary exercises exactly this sequence.
    ``root`` is the data root of the request (ROOT in main()).
    Returns (raw oracle, results, signal). CHG-1232: ``a.phase`` says how far
    it went (PREFLIGHT, ENVIRONMENT, EXECUTION): what a rejection costs."""
    a.phase = "PREFLIGHT"
    script = a.script.read_text("utf-8")
    lint_script(script)
    lint_timeout(a.timeout)
    oracle_script = script
    if v2:
        from pilot.orchestrator.exam_convention_v2 import lint as lint_v2, wrap, ConventionBlocked
        try:
            lint_v2(script)
            lint_api_simulation(a, script, v2)
            oracle_script = wrap(script)
        except ConventionBlocked as exc:
            raise ExamBlocked(str(exc)) from None
    raw = build_oracle(oracle_script, name=a.name, family=a.family,
                       version=a.version, timeout=a.timeout, max_output=a.max_output)
    # Load all chunks with the actual vendor oracle validator BEFORE
    # reference/mutant builds or any worktree copy.
    worker_load(raw, ROOT)
    try:
        trace = json.loads(a.trace.read_text("utf-8"))
    except (OSError, ValueError):
        raise ExamBlocked("EXAM_TRACE_UNREADABLE") from None
    derivation_module = _derivation()
    try:
        # Part B (CHG-0916): a case is a string (legacy) or an object with
        # its derivation; the rest of the checks see the flat trace.
        trace, cases = derivation_module.split_trace(trace)
    except derivation_module.DerivationError as exc:
        raise ExamBlocked(str(exc)) from None
    check_trace(script, trace, a.worktree, a.reference, a.request)
    check_trace_lot(root, a.request, a.task, trace)
    signal = exam_signal(root, a.request, a.task, script, trace, a.worktree) if v2 else None
    a.derivation = check_derivation(root, a, script, trace, cases, v2)
    check_api_contract(root, a, script, v2)   # CHG-0931: right after the derivation
    # Rule ledger cut 2: before any build, every lot rule has a case or a
    # declaration; the declaration is sealed with the reference.
    a.rule_coverage = check_rule_coverage(root, a, signal, a.derivation, v2)
    a.defect_coverage = check_defect_coverage(root, a, a.derivation, v2)   # CHG-1239
    note = cases_note(script, signal, _new_exam(a, v2))
    for note in (note, screen_note(root, a, script, v2)):
        if note:
            print(note, file=sys.stderr)
    if v2:
        # R1 B4: the oracle commits to the diagnostic map. holdout_sha256
        # (immutable once registered) therefore pins it: another trace is
        # another oracle, i.e. a new exam version, never a silent reassign.
        from pilot.orchestrator.exam_convention_v2 import (
            wrap, signal_digest, oracle_signal_digest)
        raw = build_oracle(wrap(script, signal_digest(signal)), name=a.name,
                           family=a.family, version=a.version, timeout=a.timeout,
                           max_output=a.max_output)
        worker_load(raw, ROOT)
        if oracle_signal_digest(raw) != signal_digest(signal):
            raise ExamBlocked("EXAM_SIGNAL_DIGEST_MISMATCH")
    mutants = sorted(d for d in a.mutants.iterdir() if d.is_dir())
    lint_overlay_scope(root, a.request, a.task, a.reference, mutants)
    # CHG-0961: main() passes the reference gates (T7/T8 with the registration
    # the route will write); the canary, whose reference is main itself in a
    # synthetic request, has none.
    reference_gate = getattr(a, "reference_gate", None)
    if reference_gate is not None:
        reference_gate()
    a.phase = "ENVIRONMENT"
    environment_doctor(root, a.request, a.task, a.python)   # CHG-0755: before any case
    prepare_lot_cache(root, a.request, a.task, a.worktree)   # CHG-1120: only when declared
    a.phase = "EXECUTION"
    # The reference must also pass the lot's VISIBLE commands, exactly as
    # the T40 rehearsal will run them (req-652: a BACKEND reference without
    # contract operations passed its own exam but failed T40).
    try:
        visible_seconds = visible_preflight(root, a.request, a.task, a.worktree, a.reference, a.python)
        if v2:
            from pilot.orchestrator.exam_convention_v2 import declared_env_causes
            exercised = exercise_v2(raw, a.worktree, a.reference, mutants, a.python, signal,
                                    declared_env_causes(script, trace))
            results = exercised["results"]
            time_budget(visible_seconds, exercised["reference_seconds"])
        else:
            results = exercise(raw, a.worktree, a.reference, mutants, a.python)
    finally:
        _drop_visible_state()
    return raw, results, signal


# CHG-1120 (E3 A3): reported by the examiner canary (diagnostic only).
CACHE_DIAGNOSTIC = None


def prepare_lot_cache(root: Path, request: str, task: str, worktree: Path) -> list:
    """Before the visible preflight: the goals the lot's component declares in
    commands.prepare_cache, on a separate copy of the worktree, with the
    visible commands' environment (maven_cache_prepare). The sandbox declares
    none: nothing runs. Not counted in the visible time budget."""
    from pilot.orchestrator import maven_cache_prepare
    area = lot_area(storage_path("requests_root", root=root) / request, task)
    if area is None:
        return []
    commands = maven_cache_prepare.lot_prepare_commands(area)
    if not commands:
        return []
    with tempfile.TemporaryDirectory(prefix="lf-exam-cache-env-") as runtime:
        env = visible_env(Path(runtime))
        # A goal of the Flyway Maven plugin reads FLYWAY_*: the same disposable
        # database the exam gets (DB_URL is JDBC); the preflight cleans it next.
        if env.get("DB_URL"):
            env.update(FLYWAY_URL=env["DB_URL"], FLYWAY_USER=env.get("DB_USERNAME", ""),
                       FLYWAY_PASSWORD=env.get("DB_PASSWORD", ""))
        try:
            rows = maven_cache_prepare.prepare(worktree, commands, env)
        except maven_cache_prepare.CachePrepareError as exc:
            if CACHE_DIAGNOSTIC is not None:
                CACHE_DIAGNOSTIC(exc.args[1])
            raise ExamBlocked("EXAM_" + exc.args[0]) from None
    if CACHE_DIAGNOSTIC is not None:
        CACHE_DIAGNOSTIC(rows)
    print("EXAM_CACHE_PREPARED:" + ",".join(f"{r['index']}={r['seconds']}s" for r in rows), file=sys.stderr)
    return rows


def lifecycle_api(path):
    """Read live authorization via the examiner's authenticated gh session."""
    return json.loads(subprocess.run(["gh", "api", f"repos/{route_identity.ROUTE_REPO}/" + path],
                                     check=True, capture_output=True, text=True, timeout=30).stdout)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--task", required=True)
    p.add_argument("--request", required=True)
    p.add_argument("--script", type=Path, required=True)
    p.add_argument("--family", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--name", default="holdout")
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--max-output", type=int, default=8000)
    p.add_argument("--worktree", type=Path, required=True,
                   help="scratch checkout of current main used to run the exam (CHG-1146: for a lot whose "
                        "product is another repository, what composite_lot.py exam leaves)")
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--mutants", type=Path, required=True,
                   help="directory with one overlay directory per mutant")
    p.add_argument("--identity", type=Path, default=None,
                   help="optional local round-trip; without it T40 verifies decryption")
    p.add_argument("--derived-from", required=True)
    p.add_argument("--python", default=sys.executable)
    p.add_argument("--project-ref", default=project_ref())
    p.add_argument("--trace", type=Path, required=True,
                   help="T40: JSON {FAIL_CODE: rule:<id>|contract:<path>|request:<slug> ...|env:<why>}; "
                        "CHG-0916: or {trace, derived_from, expects} per case (required for a new exam)")
    p.add_argument("--add-reference", action="store_true",
                   help="T40: exam already published unchanged; only add its reference")
    p.add_argument("--not-examinable", type=Path, default=None,
                   help="rule ledger cut 2: JSON {schema_version: LF_EXAM_NOT_EXAMINABLE_V1, rules: "
                        "{REQ-<code>: {reason: <catalogue>, note: <optional, private>}}}; every other "
                        "lot rule needs a case of the exam")
    p.add_argument("--defects-not-examinable", type=Path, default=None,
                   help="CHG-1239: JSON {schema_version: LF_EXAM_DEFECTS_NOT_EXAMINABLE_V1, defects: "
                        "{<req>:F-...: {reason: <catalogue>, note: <optional, private>}}}; every other "
                        "inherited defect of the lot needs a case that cites defect:<req>:F-...")
    p.add_argument("--convention", choices=("v2", "v1"), default="v2",
                   help="S2: v2 (default) for every new exam; v1 only with --add-reference "
                        "for a legacy exam already published")
    p.add_argument("--show-visible-failure", action="store_true",
                   help="CHG-1026: print to stderr, in this private session only, how a failing "
                        "visible command ended and the tail of its output (never to an issue)")
    a = p.parse_args()
    if a.show_visible_failure:
        global VISIBLE_DIAGNOSTIC
        VISIBLE_DIAGNOSTIC = show_visible_failure
    try:
        from pilot.orchestrator.request_lifecycle import require_open, request_for_task, RequestStateError
        def lifecycle_guard():
            if request_for_task(a.task, root=ROOT, registered=False) != a.request:
                raise ExamBlocked("EXAM_REQUEST_UNVERIFIED")
            require_open(a.request, lifecycle_api, root=ROOT)
        if not TASK.fullmatch(a.task):
            raise ExamBlocked("EXAM_TASK_INVALID")
        if a.worktree.resolve() == ROOT.resolve():
            raise ExamBlocked("EXAM_WORKTREE_MUST_BE_SCRATCH")
        lifecycle_guard()
        v2 = a.convention == "v2"
        if not v2 and not a.add_reference:
            raise ExamBlocked("EXAM_CONVENTION_V1_ONLY_FOR_LEGACY_REFERENCE")
        with contextlib.ExitStack() as stack:
            stack.enter_context(lot_workspace(ROOT, a))
            gated = []
            if not a.add_reference:
                # CHG-0961: the reference faces the gates a proposal faces in
                # the Worker, with the task specification the route will
                # register; rehearse() calls this right after the overlay
                # scope, before the environment doctor and any build. An exam
                # already published (--add-reference) keeps the controls it was
                # published with.
                def reference_gate():
                    patch = reference_patch(a.worktree, a.reference)
                    gated.extend(stack.enter_context(gate_source(ROOT, a)))
                    check_reference_gates(a, gated[0], gated[1], patch)
                a.reference_gate = reference_gate
            raw, results, signal = rehearse(ROOT, a, v2)
            package = reference_package(a.task, raw, reference_patch(a.worktree, a.reference), signal,
                                        getattr(a, "derivation", None), getattr(a, "rule_coverage", None))
            if gated:
                check_reference_package(ROOT, a, gated[0], gated[1], gated[2], package,
                                        hashlib.sha256(raw).hexdigest())
        cipher = ROOT / "pilot/holdouts" / f"{a.task}.oracle.json.age"
        ref_cipher = ROOT / "pilot/holdouts" / f"{a.task}.reference.json.age"
        recipient = ROOT / "pilot/holdouts/recipient.txt"
        lifecycle_guard()
        if a.add_reference:
            meta_file = storage_path("requests_root", root=ROOT) / a.request / "claude_meta" / f"{a.task}.json"
            try:
                published = json.loads(meta_file.read_text("utf-8"))["holdout_sha256"]
            except (OSError, ValueError, KeyError):
                raise ExamBlocked("EXAM_NOT_PUBLISHED") from None
            if not cipher.exists() or published != hashlib.sha256(raw).hexdigest():
                raise ExamBlocked("EXAM_CHANGED_USE_NEW_VERSION_PR")
            # The reference is the examiner's control, not the exam: replacing it
            # (e.g. re-based to the registered base) does not change what is graded.
            ref_cipher.unlink(missing_ok=True)
            encrypt_roundtrip(package, recipient, a.identity, ref_cipher)
            print(json.dumps({"status": "EXAM_REFERENCE_READY", "task": a.task,
                              "holdout_sha256": published}))
            return 0
        if cipher.exists() or ref_cipher.exists():
            raise ExamBlocked("EXAM_ALREADY_PUBLISHED_USE_NEW_VERSION_PR")
        encrypt_roundtrip(raw, recipient, a.identity, cipher)
        encrypt_roundtrip(package, recipient, a.identity, ref_cipher)
        meta = storage_path("requests_root", root=ROOT) / a.request / "claude_meta" / f"{a.task}.json"
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({
            "holdout_ref": f"pilot/holdouts/{a.task}.oracle.json.age",
            "holdout_sha256": hashlib.sha256(raw).hexdigest(),
            "project_ref": a.project_ref, "written_by": "claude",
            "derived_from": a.derived_from,
            # CHG-1146: the commits a remote lot's exam was written on; the
            # T40 composes the same workspace from them.
            **({"composite": a.remote["record"]} if a.remote is not None else {}),
            # S2: public marker of the convention (never the signal map).
            "exam_convention": "LF_S2_V2",
            # Rule ledger cut 2: the fingerprint of the sealed declaration and
            # the rules declared not examinable with their reason (no case).
            **(_rule_coverage().public(a.rule_coverage) if getattr(a, "rule_coverage", None) is not None
               else {}),
            # CHG-1239: per inherited defect: case, reason or neither (never which case).
            **({_defect_coverage().PUBLIC_KEY: a.defect_coverage}
               if getattr(a, "defect_coverage", None) else {})}, indent=2, ensure_ascii=False) + "\n", "utf-8")
    except (ExamBlocked, RequestStateError) as exc:
        # CHG-1232: what this rejection costs, and the only form of the code
        # that may leave the session (exam_rounds.py).
        from pilot.orchestrator.exam_rounds import result_line
        print(result_line(str(exc), getattr(a, "phase", "PREFLIGHT")), file=sys.stderr)
        print(str(exc))
        visual_hint(ROOT, a.request, a.task, str(exc))
        return 1
    print(json.dumps({"status": "EXAM_READY_TO_PUBLISH", "task": a.task,
                      "mutants_killed": len(results) - 1,
                      "holdout_sha256": hashlib.sha256(raw).hexdigest()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
