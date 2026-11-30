#!/usr/bin/env python3
"""CHG-0709 (M1/M2): read an artifact already integrated in the planning base.

Re-planning a screen over a baseline that already holds artifacts of an earlier
request (a characterization suite, a module contract) must reuse them instead of
re-creating them. "Integrated" means the bytes versioned in the base commit
(``git HEAD`` of the trusted checkout), never an untracked or locally edited
working-tree file.

``versioned(root, rel)`` returns:
  ("ABSENT", None)   neither the working tree nor HEAD has the path;
  ("OK", bytes)      a regular file versioned in HEAD whose working-tree bytes
                     are identical to the versioned blob;
  ("INVALID", None)  anything else (symlink, untracked, mode 120000, missing
                     from the working tree, edited locally, git unavailable).
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path, PurePosixPath

ABSENT, OK, INVALID = "ABSENT", "OK", "INVALID"


def _safe(rel: str) -> bool:
    if not isinstance(rel, str) or not rel or "\\" in rel:
        return False
    path = PurePosixPath(rel)
    return not path.is_absolute() and ".." not in path.parts and path.as_posix() == rel


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)


def versioned(root, rel: str) -> tuple[str, bytes | None]:
    root = Path(root)
    if not _safe(rel):
        return INVALID, None
    local = root / rel
    try:
        entry = _git(root, "ls-files", "-s", "--error-unmatch", "--", rel)
    except OSError:
        entry = None
    tracked = entry is not None and entry.returncode == 0 and entry.stdout.strip()
    if not tracked and not local.exists() and not local.is_symlink():
        return ABSENT, None
    if not tracked or local.is_symlink() or not local.is_file():
        return INVALID, None
    fields = entry.stdout.split(b"\n")[0].split()
    if len(fields) < 2 or fields[0] != b"100644":
        return INVALID, None
    blob = _git(root, "cat-file", "blob", "HEAD:" + rel)
    if blob.returncode != 0:
        return INVALID, None
    try:
        if local.read_bytes() != blob.stdout:
            return INVALID, None
    except OSError:
        return INVALID, None
    return OK, blob.stdout


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
