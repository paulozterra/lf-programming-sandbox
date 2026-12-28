#!/usr/bin/env python3
"""CHG-1119 (E3 A2): start a component's service in one visible command, keep
it alive for the next ones and always stop it.

`spring-boot:start` returns once the application is up and leaves it running;
`spring-boot:stop` ends it. A service declared by the project profile with
`start`/`stop` null (Quarkus: `java -jar core/target/quarkus-app/quarkus-run.jar`)
runs in the foreground, so the generator wraps it in two visible commands:

    lf-python pilot/orchestrator/component_service.py start --name core --port 8080 \
        --ready http --path /api/q/health --ready-timeout 120 --lease 1260 -- <run argv>
    lf-python pilot/orchestrator/component_service.py stop --name core --port 8080

The vendor runner (worker_commands.run_acceptance_command) runs each command
in its own session and, on TIMEOUT or OUTPUT_LIMIT_EXCEEDED, kills that
session's process group; after the first failing command it runs nothing more.
So the service must outlive `start` (it lives in a session of its own, under a
supervisor) and must stop without `stop`. The supervisor ends it when, first of:

  1. `stop` asks (stop file + SIGTERM to the supervisor);
  2. `start` dies before confirming readiness (vendor timeout of `start`):
     the supervisor's stdin pipe closes without ACK;
  3. the lease ends (seconds after readiness; the generator gives the sum of
     the timeouts of the commands after `start`, `stop` included, plus 60);
  4. the workspace (the directory `start` ran in) disappears;
  5. a new `start` on the same port takes over (a later attempt in another
     workspace, after a failed one that never reached `stop`).

It never touches a process it did not start: state lives in
/tmp/lf-component-service-<uid>/<port>/ (mode 0700), and a PID is acted on only
when /proc says it is this script's supervisor for that state directory.
Output is one JSON line (well under any visible output limit).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

NAME = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
PATH = re.compile(r"/[A-Za-z0-9/_.-]{0,200}\Z")
MAX_READY = 600
MAX_LEASE = 3 * 3600
GRACE = 10.0
TICK = 0.2
LOG_TAIL = 1500


def _out(code: int, **fields) -> int:
    print(json.dumps(fields, sort_keys=True, ensure_ascii=True), flush=True)
    return code


def state_dir(port: int) -> Path:
    base = Path("/tmp") / f"lf-component-service-{os.getuid()}"
    base.mkdir(mode=0o700, exist_ok=True)
    info = base.lstat()
    if not base.is_dir() or base.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SystemExit(_out(2, status="SERVICE_STATE_UNSAFE"))
    return base / str(port)


def _read(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write(path: Path, value: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, sort_keys=True), "utf-8")
    os.replace(tmp, path)


def _is_supervisor(pid, folder: Path) -> bool:
    """True only for this script's supervisor of `folder` (no PID reuse)."""
    if type(pid) is not int or pid <= 1:
        return False
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return (any(a.endswith(b"component_service.py") for a in argv)
            and b"_supervise" in argv and str(folder).encode() in argv)


def _alive(pid) -> bool:
    if type(pid) is not int or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:   # a zombie is not alive
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


def _killpg(pgid, sig) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError, TypeError):
        pass


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _ready(port: int, kind: str, path: str | None) -> bool:
    if kind == "tcp":
        return _port_open(port)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}{path}", timeout=2) as answer:
            return 200 <= answer.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _tail(folder: Path) -> str:
    try:
        data = (folder / "service.log").read_bytes()[-LOG_TAIL:]
    except OSError:
        return ""
    return data.decode("utf-8", "replace")


def _end_supervisor(folder: Path, wait: float) -> None:
    """Ask the supervisor of `folder` to stop its service and wait for it; kill
    both groups if it does not end in time. Never acts on a foreign PID."""
    pid = (_read(folder / "state.json") or {}).get("supervisor_pid")
    if not _is_supervisor(pid, folder):
        return
    service_pid = (_read(folder / "service.json") or {}).get("service_pid")
    try:
        (folder / "stop").touch()
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.monotonic() + wait
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(TICK)
    if _alive(pid):
        _killpg(service_pid, signal.SIGKILL)
        _killpg(pid, signal.SIGKILL)


def _clear(folder: Path) -> None:
    for name in ("stop", "final.json", "state.json", "service.json", "service.log"):
        (folder / name).unlink(missing_ok=True)
    shutil.rmtree(folder / "runtime", ignore_errors=True)


# --------------------------------------------------------------- supervisor
def supervise(folder: Path, workspace: Path, lease: int, argv: list[str]) -> int:
    """Session leader of its own session; the service in a group of its own."""
    stop = threading.Event()
    acked = threading.Event()
    abandoned = threading.Event()

    def read_ack() -> None:
        data = sys.stdin.buffer.read(4)
        if data == b"ACK\n":
            acked.set()
        else:
            abandoned.set()
    threading.Thread(target=read_ack, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    runtime = folder / "runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    env = dict(os.environ)
    # The start command's HOME/TMPDIR are removed when it ends; the service
    # keeps working directories of its own until it stops.
    env.update(HOME=str(runtime), TMPDIR=str(runtime), TMP=str(runtime), TEMP=str(runtime))
    with open(folder / "service.log", "ab") as log:
        try:
            service = subprocess.Popen(argv, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            _write(folder / "final.json", {"reason": "SERVICE_START_FAILED", "error": type(exc).__name__})
            return 1
    _write(folder / "service.json", {"service_pid": service.pid})
    reason = None
    lease_end = None
    while reason is None:
        if service.poll() is not None:
            reason = "SERVICE_EXITED"
        elif stop.is_set() or (folder / "stop").exists():
            reason = "STOP_REQUESTED"
        elif abandoned.is_set():
            reason = "START_ABANDONED"
        elif not workspace.is_dir():
            reason = "WORKSPACE_GONE"
        else:
            if acked.is_set() and lease_end is None:
                lease_end = time.monotonic() + lease
            if lease_end is not None and time.monotonic() >= lease_end:
                reason = "LEASE_EXPIRED"
            else:
                time.sleep(TICK)
    if service.poll() is None:
        _killpg(service.pid, signal.SIGTERM)
        try:
            service.wait(timeout=GRACE)
        except subprocess.TimeoutExpired:
            pass
    _killpg(service.pid, signal.SIGKILL)   # anything the service left in its group
    if service.poll() is None:
        service.wait()
    shutil.rmtree(runtime, ignore_errors=True)
    _write(folder / "final.json", {"reason": reason, "exit": service.returncode})
    return 0


# ------------------------------------------------------------------- start
def start(args, argv: list[str]) -> int:
    begun = time.monotonic()
    folder = state_dir(args.port)
    took_over = False
    if folder.exists():
        took_over = _is_supervisor((_read(folder / "state.json") or {}).get("supervisor_pid"), folder)
        _end_supervisor(folder, 30)
        _clear(folder)
    if _port_open(args.port):
        return _out(1, status="SERVICE_PORT_BUSY", name=args.name, port=args.port)
    folder.mkdir(mode=0o700, exist_ok=True)
    workspace = Path.cwd().resolve()
    supervisor = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "_supervise", "--state", str(folder),
         "--workspace", str(workspace), "--lease", str(args.lease), "--", *argv],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    _write(folder / "state.json", {"name": args.name, "port": args.port,
                                   "workspace": str(workspace), "supervisor_pid": supervisor.pid})
    deadline = begun + args.ready_timeout
    status = "SERVICE_NOT_READY"
    while time.monotonic() < deadline:
        if supervisor.poll() is not None or (folder / "final.json").exists():
            status = "SERVICE_EXITED_BEFORE_READY"
            break
        if _ready(args.port, args.ready, args.path):
            supervisor.stdin.write(b"ACK\n")
            supervisor.stdin.close()
            return _out(0, status="SERVICE_READY", name=args.name, port=args.port,
                        seconds=round(time.monotonic() - begun, 1), lease=args.lease,
                        took_over=took_over)
        time.sleep(0.5)
    supervisor.stdin.close()   # no ACK: the supervisor stops the service
    try:
        supervisor.wait(timeout=GRACE + 5)
    except subprocess.TimeoutExpired:
        _end_supervisor(folder, 5)
    return _out(1, status=status, name=args.name, port=args.port,
                seconds=round(time.monotonic() - begun, 1), log_tail=_tail(folder))


# -------------------------------------------------------------------- stop
def stop(args) -> int:
    folder = state_dir(args.port)
    state = _read(folder / "state.json")
    if state is None:
        return _out(1, status="SERVICE_NOT_STARTED", name=args.name, port=args.port)
    if state.get("name") != args.name:
        return _out(1, status="SERVICE_NAME_MISMATCH", name=args.name, port=args.port)
    final = _read(folder / "final.json")
    _end_supervisor(folder, 30)
    if final is None:
        final = _read(folder / "final.json") or {}
    left = _port_open(args.port)
    early = final.get("reason") not in (None, "STOP_REQUESTED")
    tail = _tail(folder) if early else ""
    _clear(folder)
    if left:
        return _out(1, status="SERVICE_PORT_STILL_OPEN", name=args.name, port=args.port)
    if early:
        # The service ended before `stop` (crash, lease): as spring-boot:stop
        # fails when the application is gone, this is a failure.
        return _out(1, status="SERVICE_DIED_EARLY", name=args.name, port=args.port,
                    reason=final.get("reason"), exit=final.get("exit"), log_tail=tail)
    return _out(0, status="SERVICE_STOPPED", name=args.name, port=args.port)


def _port(value: str) -> int:
    if not re.fullmatch(r"[0-9]{4,5}", value) or not 1024 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError("port")
    return int(value)


def _bounded(limit: int):
    def parse(value: str) -> int:
        if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= limit:
            raise argparse.ArgumentTypeError("seconds")
        return int(value)
    return parse


def _name(value: str) -> str:
    if not NAME.fullmatch(value):
        raise argparse.ArgumentTypeError("name")
    return value


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[argv.index("--") + 1:] if "--" in argv else []
    head = argv[:argv.index("--")] if "--" in argv else argv
    parser = argparse.ArgumentParser(prog="component_service.py")
    sub = parser.add_subparsers(dest="action", required=True)
    s = sub.add_parser("start")
    s.add_argument("--name", type=_name, required=True)
    s.add_argument("--port", type=_port, required=True)
    s.add_argument("--ready", choices=("tcp", "http"), required=True)
    s.add_argument("--path")
    s.add_argument("--ready-timeout", type=_bounded(MAX_READY), required=True)
    s.add_argument("--lease", type=_bounded(MAX_LEASE), required=True)
    t = sub.add_parser("stop")
    t.add_argument("--name", type=_name, required=True)
    t.add_argument("--port", type=_port, required=True)
    v = sub.add_parser("_supervise")
    v.add_argument("--state", required=True)
    v.add_argument("--workspace", required=True)
    v.add_argument("--lease", type=_bounded(MAX_LEASE), required=True)
    args = parser.parse_args(head)
    if args.action == "_supervise":
        return supervise(Path(args.state), Path(args.workspace), args.lease, command)
    if args.action == "stop":
        return 2 if command else stop(args)
    if not command or (args.ready == "http") != (args.path is not None) \
            or (args.path is not None and not PATH.fullmatch(args.path)):
        return _out(2, status="SERVICE_ARGUMENTS_INVALID")
    return start(args, command)


if __name__ == "__main__":
    sys.exit(main())
