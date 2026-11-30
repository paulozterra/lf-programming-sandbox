#!/usr/bin/env python3
"""CHG-0709 (M1/M2): read an artifact already integrated in the planning base.

Re-planning a screen over a baseline that already holds artifacts of an earlier
request (a characterization suite, a module contract) must reuse them instead of
re-creating them. "Integrated" means the blob committed in the base commit
(``git HEAD`` of the trusted checkout). HEAD is the primary source; the index
and the working tree must agree with it exactly, so a staged deletion, a mode
change, an untracked file or a local edit never counts as integrated.

``versioned(root, rel)`` returns:
  ("ABSENT", None)   the path is in neither HEAD, the index nor the working tree;
  ("OK", bytes)      HEAD has a regular blob (mode 100644) at the path, the index
                     has the same mode and blob, and the working tree holds a
                     regular, non-symlink file with exactly the committed bytes;
  ("INVALID", None)  anything else (a symlinked intermediate directory, a NUL
                     byte in the path, absent from HEAD but present elsewhere,
                     another mode such as 100755 or 120000, removed with
                     ``git rm``, edited locally, git unavailable or failing).
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path, PurePosixPath

ABSENT, OK, INVALID = "ABSENT", "OK", "INVALID"
REGULAR = b"100644"


def _safe(rel: str) -> bool:
    # R5.1: a NUL byte can never reach git or the filesystem (ValueError).
    if not isinstance(rel, str) or not rel or "\\" in rel or "\x00" in rel:
        return False
    path = PurePosixPath(rel)
    return not path.is_absolute() and ".." not in path.parts and path.as_posix() == rel


def _git(root: Path, *args: str):
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    except OSError:
        return None


def _entry(output: bytes) -> list[bytes] | None:
    """One `<mode> <type|sha> <sha|stage>\t<path>` line, or None if absent."""
    lines = [line for line in output.split(b"\n") if line]
    if not lines:
        return None
    if len(lines) != 1:
        return []
    meta, _, _ = lines[0].partition(b"\t")
    return meta.split()


def versioned(root, rel: str) -> tuple[str, bytes | None]:
    root = Path(root)
    if not _safe(rel):
        return INVALID, None
    # R1.1: every intermediate directory under the root must be a real
    # directory; a symlinked parent could point at look-alike content.
    parts = PurePosixPath(rel).parts
    for depth in range(1, len(parts)):
        if (root.joinpath(*parts[:depth])).is_symlink():
            return INVALID, None
    local = root / rel
    present = local.exists() or local.is_symlink()
    tree = _git(root, "ls-tree", "HEAD", "--", rel)
    index = _git(root, "ls-files", "-s", "--", rel)
    if tree is None or index is None or tree.returncode != 0 or index.returncode != 0:
        # Not a usable repository: nothing to reuse, or unverifiable bytes.
        return (INVALID, None) if present else (ABSENT, None)
    head = _entry(tree.stdout)
    staged = _entry(index.stdout)
    if head is None:
        # Not committed in the base: absent only if nothing else claims it.
        return (INVALID, None) if (present or staged is not None) else (ABSENT, None)
    # HEAD first: exactly one regular blob (never 100755, 120000 or a tree).
    if len(head) != 3 or head[0] != REGULAR or head[1] != b"blob":
        return INVALID, None
    blob_sha = head[2]
    # The index must still hold the same mode and blob (catches `git rm`,
    # staged edits and staged mode changes).
    if not staged or len(staged) != 3 or staged[0] != REGULAR or staged[1] != blob_sha \
            or staged[2] != b"0":
        return INVALID, None
    if local.is_symlink() or not local.is_file():
        return INVALID, None
    blob = _git(root, "cat-file", "blob", blob_sha.decode("ascii", "replace"))
    if blob is None or blob.returncode != 0:
        return INVALID, None
    try:
        if local.read_bytes() != blob.stdout:
            return INVALID, None
    except OSError:
        return INVALID, None
    return OK, blob.stdout


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
