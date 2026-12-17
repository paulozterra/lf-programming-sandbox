"""CHG-1023: no test changes the git configuration of the checkout it runs in.

A test that opens a worktree of the real checkout and runs `git config` there
writes to the checkout's shared .git/config (a worktree has no config of its
own). test_t16_worker_e2e and test_t17_generated_standards did it with
user.name/user.email, so every later commit made from that checkout carried
the identity of the test (#1436: "T16 offline test"; 17/12/2026).

pilot/conftest.py takes a snapshot of the checkout's configuration files
before each test and compares it after: a test that changed them fails, by
name, and the files are put back as they were, so the next test and the
person who runs the suite never inherit the change. A test that needs a git
identity sets it in its environment (GIT_AUTHOR_NAME, GIT_COMMITTER_NAME,
GIT_AUTHOR_EMAIL, GIT_COMMITTER_EMAIL) or configures a repository of its own
under tmp_path.
"""
from __future__ import annotations

import subprocess
from pathlib import Path


def config_files(checkout: Path) -> list[Path]:
    """The configuration files git reads for `checkout` itself: the shared
    config and, if present, the worktree-specific config.worktree. Empty when
    `checkout` is not a git checkout (an exported tree)."""
    out = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--path-format=absolute",
         "--git-common-dir", "--git-dir"],
        capture_output=True, text=True, check=False)
    if out.returncode != 0:
        return []
    common, own = (Path(line) for line in out.stdout.splitlines()[:2])
    return [common / "config", own / "config.worktree"]


def snapshot(files: list[Path]) -> dict[Path, bytes | None]:
    return {f: (f.read_bytes() if f.is_file() else None) for f in files}


def changed_keys(before: bytes | None, after: bytes | None) -> list[str]:
    """Names of the settings that differ, for the failure message (values are
    left out: a configuration may hold a credential helper or a token)."""
    def keys(data):
        rows, section = set(), ""
        for line in (data or b"").decode("utf-8", "replace").splitlines():
            text = line.strip()
            if text.startswith("["):
                section = text.strip("[]").strip()
            elif text and not text.startswith(("#", ";")):
                rows.add((section + "." + text.split("=", 1)[0].strip(),
                          text.split("=", 1)[-1].strip()))
        return rows
    a, b = keys(before), keys(after)
    return sorted({k for k, _ in a ^ b}) or ["(formato)"]


def check_and_restore(before: dict[Path, bytes | None]) -> list[str]:
    """Compare the files with the snapshot; put back any that changed and
    return '<file>: <setting>' for each difference (empty when none)."""
    problems = []
    for path, data in before.items():
        now = path.read_bytes() if path.is_file() else None
        if now == data:
            continue
        problems.extend(f"{path.name}: {key}" for key in changed_keys(data, now))
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(data)
    return problems
