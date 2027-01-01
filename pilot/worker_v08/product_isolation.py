#!/usr/bin/env python3
"""CHG-1248: a product's own code runs apart from everything the exam's key
trusts.

A lot of another repository needs that product's build before its exam is
decrypted: to fill Maven's cache (CHG-1142, CHG-1146) and to check the format
of a proposal. Until now that build ran as the runner's account, which can use
sudo without a password: it could have changed control/, the Python runtime or
the age program, and the next step uses all three with the key that opens
every exam.

Here it runs as another account, inside a systemd unit:

- the whole file system is read-only except its own folder, /home is hidden
  and /tmp is its own;
- no way back to more privileges, no container engine, no process of others;
- nothing of the job's environment but what is named, and never a credential;
- when it ends, every process it left is killed with the unit.

It works on copies. What comes back is data, read without following links and
checked entry by entry: ordinary files with ordinary names, within a limit,
and never over a file that is already there.

A lot of the sandbox never gets here. Without sudo or systemd this stops with
a code; it never falls back to running the product as the runner.

    python3 product_isolation.py format -- <native_format_admission.py arguments>

After the exam is open (CHG-1322) the product's code still has to run: the
Worker runs the proposal and the T40 runs the reference. Both run here too,
whole, in the same job. The key stays with the runner's agent, whose memory
and environment this account cannot read. The exam of that one lot is in the
copy, as it always was next to the code it examines.

    python3 product_isolation.py worker -- <native_run.py execute arguments>
    python3 product_isolation.py rehearse -- <exam_rehearsal.py arguments>
"""
from __future__ import annotations

import argparse
import os
import pwd
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

ACCOUNT = "lf-product"
BASE = Path("/var/lib/lf-product")        # root's; the account owns only what is inside
HOME = BASE / "home"
SUDO = ("sudo", "-n")
PATH = "/usr/local/bin:/usr/bin:/bin"
# None of these may be in the job step that calls this, or reach the unit.
CREDENTIAL = re.compile(r"(?:TOKEN|SECRET|AGE_KEY|API_KEY|PRIVATE_KEY)", re.I)
NAME = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
PROPERTIES = (
    "User=" + ACCOUNT, "NoNewPrivileges=yes", "CapabilityBoundingSet=", "RestrictSUIDSGID=yes",
    "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes", "PrivateDevices=yes",
    "ProtectProc=invisible", "ProtectKernelTunables=yes", "ProtectControlGroups=yes",
    "InaccessiblePaths=-/run/docker.sock -/run/containerd -/run/user",
    "KillMode=control-group", "TimeoutStopSec=10",
    # The two runtimes the acceptance commands use by their fixed path.
    "BindReadOnlyPaths=-/tmp/lf-python-runtime -/tmp/lf-playwright-browsers",
)
# Below the Worker step's 35 minutes: what it wrote still comes back.
WORKER_SECONDS = 33 * 60
REHEARSE_SECONDS = 40 * 60
# What the steps after the Worker read; anything else it leaves stays there.
PUBLIC = ("attempt-proof.json", "attempt-author.json", "no-attempt.json", "control-receipt.json", "cost.json",
          "feedback.json", "status.json", "format-fix.json", "format-fix.diff", "lf-rule-report.json", "worker.patch")
MAX_FILES, MAX_BYTES = 60_000, 3 * 1024 ** 3


class IsolationBlocked(RuntimeError):
    """The message is the code."""


def _root(*argv: str) -> None:
    try:
        done = subprocess.run([*SUDO, *argv], stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        raise IsolationBlocked("PRODUCT_ISOLATION_UNAVAILABLE") from None
    if done.returncode:
        raise IsolationBlocked("PRODUCT_ISOLATION_UNAVAILABLE:" + Path(argv[0]).name)


def inside() -> bool:
    """True when this process is already the account's."""
    try:
        return pwd.getpwuid(os.getuid()).pw_name == ACCOUNT
    except KeyError:
        return False


def begin() -> None:
    """The account and its folder; a second call keeps both (and the cache)."""
    named = sorted(k for k, v in os.environ.items() if v and CREDENTIAL.search(k))
    if named:
        raise IsolationBlocked("PRODUCT_ISOLATION_CREDENTIAL_PRESENT")
    if subprocess.run(["id", "-u", ACCOUNT], capture_output=True).returncode:
        _root("useradd", "--system", "--user-group", "--no-create-home", "--home-dir", str(HOME),
              "--shell", "/usr/sbin/nologin", ACCOUNT)
        _root("install", "-d", "-o", "root", "-g", "root", "-m", "0755", str(BASE))
        _root("install", "-d", "-o", ACCOUNT, "-g", ACCOUNT, "-m", "0700", str(HOME))


def stage(label: str, trees: dict[str, Path]) -> Path:
    """Copies of `trees` that the account owns, in a new folder of root's."""
    folder = BASE / label
    if NAME.fullmatch(label) is None or label == HOME.name or any(NAME.fullmatch(n) is None for n in trees):
        raise IsolationBlocked("PRODUCT_ISOLATION_ARGUMENTS")
    _root("rm", "-rf", "--one-file-system", "--", str(folder))
    _root("mkdir", "-m", "0755", "--", str(folder))
    for name, tree in trees.items():
        _root("cp", "-R", "-P", "--no-preserve=ownership", "--", str(Path(tree).resolve()), str(folder / name))
    _root("install", "-d", "-m", "0700", "--", str(folder / "out"))
    _root("chown", "-R", "-h", f"{ACCOUNT}:{ACCOUNT}", "--", *(str(folder / n) for n in (*trees, "out")))
    return folder


def command(label: str, argv: list[str], env: dict[str, str], seconds: int) -> list[str]:
    """The systemd-run that runs `argv` as the account."""
    if any(CREDENTIAL.search(k) for k in env):
        raise IsolationBlocked("PRODUCT_ISOLATION_CREDENTIAL_PRESENT")
    env = {"PATH": PATH, "HOME": str(HOME), "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, **env}
    return [*SUDO, "systemd-run", "--quiet", "--pipe", "--wait", "--collect",
            f"--unit=lf-product-{label}-{os.getpid()}", f"--working-directory={BASE / label}",
            *(x for p in (*PROPERTIES, f"RuntimeMaxSec={seconds}", f"ReadWritePaths={HOME} {BASE / label}")
              for x in ("-p", p)),
            *(f"--setenv={k}={v}" for k, v in sorted(env.items())), "--", *argv]


def run(label: str, argv: list[str], env: dict[str, str], seconds: int) -> int:
    """Run it; its output is this step's. The code is the program's own."""
    try:
        return subprocess.run(command(label, argv, env, seconds), stdin=subprocess.DEVNULL,
                              timeout=seconds + 60).returncode
    except (OSError, subprocess.TimeoutExpired):
        raise IsolationBlocked("PRODUCT_ISOLATION_UNAVAILABLE") from None


def _entry(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (path.is_absolute() or ".." in path.parts or len(name) > 1024
            or any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in name)):
        raise IsolationBlocked("PRODUCT_ISOLATION_OUTPUT_INVALID")
    return path


def receive(stream, dest: Path, *, only: frozenset[str] | None = None, max_files: int = MAX_FILES,
            max_bytes: int = MAX_BYTES) -> int:
    """Write a tar of the account's files under `dest`: folders and ordinary
    files only; one already there is kept. Returns how many were written."""
    files = size = 0
    seen = 0
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for item in tar:
            path = _entry(item.name)
            seen += 1
            if seen > 2 * max_files or not (item.isreg() or item.isdir()):
                raise IsolationBlocked("PRODUCT_ISOLATION_OUTPUT_INVALID")
            target = dest.joinpath(*path.parts)
            if item.isdir():
                if only is None:
                    target.mkdir(mode=0o755, parents=True, exist_ok=True)
                continue
            size += item.size
            if size > max_bytes or files >= max_files or (only is not None and path.as_posix() not in only):
                raise IsolationBlocked("PRODUCT_ISOLATION_OUTPUT_INVALID")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                handle = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644)
            except FileExistsError:
                continue
            with os.fdopen(handle, "wb") as out:
                source = tar.extractfile(item)
                while block := source.read(1 << 20):
                    out.write(block)
            files += 1
    return files


def bring(folder: Path, dest: Path, names: tuple[str, ...] | None = None, **limits) -> int:
    """receive() of `folder`, read as the account itself (never as root: a
    link it left there opens nothing it could not open). With `names`, only
    those files, if they are there."""
    what = ["."]
    if names is not None:
        what = [n for n in names if subprocess.run(
            [*SUDO, "-u", ACCOUNT, "test", "-e", str(folder / n)], cwd="/", capture_output=True).returncode == 0]
        limits["only"] = frozenset(names)
        if not what:
            return 0
    argv = [*SUDO, "-u", ACCOUNT, "tar", "-C", str(folder), "-cf", "-", "--", *what]
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd="/") as tar:
        try:
            count = receive(tar.stdout, dest, **limits)
            while tar.stdout.read(1 << 20):
                pass
        except (tarfile.TarError, OSError, UnicodeError):
            raise IsolationBlocked("PRODUCT_ISOLATION_OUTPUT_INVALID") from None
        finally:
            tar.stdout.close()
    if tar.returncode:
        raise IsolationBlocked("PRODUCT_ISOLATION_OUTPUT_INVALID")
    return count


def format_admission(arguments: list[str], *, seconds: int = 340) -> int:
    """native_format_admission.py on copies; only its two public files return."""
    trees, rest = _split(arguments, "control", "source", "proposal", "output")
    output = trees.pop("output")
    begin()
    folder = stage("format", trees)
    from pilot.config.project_config import ACTIVE_PROJECT_ENV
    env = {k: os.environ[k] for k in (ACTIVE_PROJECT_ENV,) if os.environ.get(k)}
    code = run("format", [sys.executable, str(folder / "control/pilot/worker_v08/native_format_admission.py"),
                          *(x for name in trees for x in ("--" + name, str(folder / name))),
                          "--output", str(folder / "out/public"), *rest], env, seconds)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    bring(folder / "out/public", output, only=frozenset({"format-result.json", "no-attempt.json"}),
          max_files=2, max_bytes=1 << 20)
    return code


def _split(arguments: list[str], *names: str) -> tuple[dict[str, Path], list[str]]:
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    for name in names:
        parser.add_argument("--" + name, type=Path, required=True)
    trees, rest = parser.parse_known_args(arguments)
    return {name.replace("_", "-"): path for name, path in vars(trees).items()}, rest


def _program(label: str, script: str, trees: dict[str, Path], rest: list[str], seconds: int, *,
             hidden: tuple[str, ...] = ()) -> tuple[Path, int]:
    """`script` of the control copy, on the copies of `trees` (`hidden`: the
    ones that are not an argument of their own)."""
    from pilot.config.project_config import ACTIVE_PROJECT_ENV
    folder = stage(label, trees)
    env = {k: os.environ[k] for k in (ACTIVE_PROJECT_ENV, "DB_URL", "DB_USERNAME", "DB_PASSWORD") if os.environ.get(k)}
    return folder, run(label, [sys.executable, str(folder / "control/pilot/worker_v08" / script), *rest,
                               *(x for name in trees if name not in hidden
                                 for x in ("--" + name, str(folder / name)))], env, seconds)


def worker(arguments: list[str]) -> int:
    """native_run.py execute of a product's lot. Its public files come back to
    the same folder, and the private S2 decision next to them."""
    trees, rest = _split(arguments, "control", "source", "proposal", "private")
    begin()
    private = trees["private"]
    folder, code = _program("worker", "native_run.py", trees, ["execute", *rest], WORKER_SECONDS)
    small = {"max_files": len(PUBLIC), "max_bytes": 64 << 20}
    bring(folder / "private/public", private / "public", PUBLIC, **small)
    bring(folder / "private", private, ("s2-hidden.json",), **small)
    return code


def rehearse(arguments: list[str]) -> int:
    """exam_rehearsal.py of a product's lot whose exam is already open. The
    authorization is used once: it moves to a folder of its own, because the
    program removes it when it uses it."""
    trees, rest = _split(arguments, "control", "data", "private", "gate-receipt")
    begin()
    receipt = trees.pop("gate-receipt")
    if receipt.is_symlink() or not receipt.is_file():
        raise IsolationBlocked("PRODUCT_ISOLATION_ARGUMENTS")
    with tempfile.TemporaryDirectory(prefix="lf-gate-") as gate:
        shutil.move(receipt, Path(gate) / "receipt")
        folder = BASE / "rehearse"
        return _program("rehearse", "exam_rehearsal.py", {**trees, "gate": Path(gate)},
                        [*rest, "--gate-receipt", str(folder / "gate/receipt")], REHEARSE_SECONDS, hidden=("gate",))[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="product_isolation.py")
    parser.add_argument("what", choices=("format", "worker", "rehearse"))
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        what = {"format": format_admission, "worker": worker, "rehearse": rehearse}[args.what]
        return what([a for i, a in enumerate(args.arguments) if i or a != "--"])
    except IsolationBlocked as exc:
        print("BLOCKED:" + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    raise SystemExit(main())
