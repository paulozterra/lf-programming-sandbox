"""CHG-1143 (E3 B4): the branch of a verified lot in its product's repository.

`build` turns the Worker's verified patch into one commit on the product's
registered commit; the same patch gives the same SHA. Only the lot's own
paths, only added or modified files, never a folder of the route.
`publish` creates `lf/<request>/<task>` there: it never forces, never writes
another branch and repeating it changes nothing.

CP3.5 calls it (CHG-1147) without `push`: it holds no credential, the caller
hands it over, and the permission to write in another repository is E4's. With the destination
off, or without `push`, it stops before touching anything.
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import hashlib
import re
import tempfile
from pathlib import Path
from typing import Callable

from pilot.config import destinations
from pilot.orchestrator import composite_source as cs

MAX_PATCH_BYTES = 1_000_000                 # as native_verified_integration
IDENTITY = {"GIT_AUTHOR_NAME": "lf-route", "GIT_AUTHOR_EMAIL": "lf-route@invalid.local",
            "GIT_COMMITTER_NAME": "lf-route", "GIT_COMMITTER_EMAIL": "lf-route@invalid.local"}


class RemoteBranchBlocked(ValueError):
    """The message is the code."""


def _deny(code: str) -> None:
    raise RemoteBranchBlocked(code)


def _git(repo: Path, code: str, *args: str, **more) -> bytes:
    try:
        return cs._git(repo, *args, **more)
    except cs.CompositeError:
        _deny(code)


def branch_name(request: str, task: str) -> str:
    asked = cs.REQUEST.match(request) if isinstance(request, str) else None
    lot = cs.TASK.match(task) if isinstance(task, str) else None
    if asked is None or lot is None or asked.group(1) != lot.group(1):
        _deny("REMOTE_BRANCH_TASK_INVALID")
    return f"lf/{request}/{task}"


def build(product: Path, product_sha: str, patch: bytes, *, request: str, task: str,
          allowed: set[str]) -> dict:
    """The commit of `patch` over `product_sha`, written only as objects of the
    local clone `product`: no branch, index or file of it changes."""
    branch = branch_name(request, task)
    if not isinstance(patch, bytes) or not patch or len(patch) > MAX_PATCH_BYTES or b"\0" in patch:
        _deny("REMOTE_BRANCH_PATCH_INVALID")
    try:
        cs.product_entries(product, product_sha)
    except cs.CompositeError as exc:
        _deny(str(exc))
    with tempfile.TemporaryDirectory(prefix="lf-remote-branch-") as tmp:
        index = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        _git(product, "REMOTE_BRANCH_GIT_FAILED", "read-tree", product_sha, extra=index)
        _git(product, "REMOTE_BRANCH_PATCH_DOES_NOT_APPLY", "apply", "--cached", "--whitespace=nowarn", "-",
             data=patch, extra=index)
        tree = _git(product, "REMOTE_BRANCH_GIT_FAILED", "write-tree", extra=index).decode("ascii").strip()
    raw = _git(product, "REMOTE_BRANCH_GIT_FAILED", "diff-tree", "-r", "-z", "--no-renames", "--name-status",
               product_sha, tree).decode("utf-8", "surrogateescape").split("\0")[:-1]
    changed = dict(zip(raw[1::2], raw[::2], strict=True))
    if not changed:
        _deny("REMOTE_BRANCH_PATCH_EMPTY")
    for path, state in sorted(changed.items()):
        if (path not in allowed or state not in ("A", "M")
                or path.split("/", 1)[0].casefold() in cs.RESERVED):
            _deny("REMOTE_BRANCH_SCOPE_INVALID")
    try:                                    # regular files only, after the patch too
        cs._regular(cs._tree(product, tree, *changed))
    except cs.CompositeError:
        _deny("REMOTE_BRANCH_SCOPE_INVALID")
    patch_sha = hashlib.sha256(patch).hexdigest()
    commit = _lot_commit(product, tree, product_sha, task, patch_sha)
    return {"branch": branch, "commit": commit, "base": product_sha, "patch_sha256": patch_sha,
            "changed_paths": sorted(changed)}


def _lot_commit(product: Path, tree: str, product_sha: str, task: str, patch_sha: str) -> str:
    # The product commit's own date: the same input gives the same SHA.
    date = _git(product, "REMOTE_BRANCH_GIT_FAILED", "show", "-s", "--format=%ct", product_sha).decode().strip()
    return _git(product, "REMOTE_BRANCH_GIT_FAILED", "commit-tree", tree, "-p", product_sha,
                data=f"{task}: lote verificado\n\nLF-Patch-SHA256: {patch_sha}\n".encode(),
                extra={**IDENTITY, "GIT_AUTHOR_DATE": f"{date} +0000",
                       "GIT_COMMITTER_DATE": f"{date} +0000"}).decode("ascii").strip()


def is_lot_commit(product: Path, commit: str, product_sha: str, task: str) -> bool:
    """CHG-1147: `commit` is one `build` makes for `task` over `product_sha`:
    made again from its tree and the patch it names, it has the same SHA.
    It does not say that patch was ever verified: remote_record does."""
    body = _git(product, "REMOTE_BRANCH_GIT_FAILED", "show", "-s", "--format=%B", commit).decode("utf-8", "replace")
    named = re.fullmatch(re.escape(task) + r": lote verificado\n\nLF-Patch-SHA256: ([0-9a-f]{64})\n*", body)
    if named is None:
        return False
    tree = _git(product, "REMOTE_BRANCH_GIT_FAILED", "rev-parse", commit + "^{tree}").decode("ascii").strip()
    return _lot_commit(product, tree, product_sha, task, named.group(1)) == commit


def publish(product: Path, built: dict, *, destination: str, root: Path = destinations.ROOT,
            existing: Callable[[str, str], str | None] | None = None,
            push: Callable[[str, Path, str, str], None] | None = None,
            record: Callable[[], object] | None = None) -> str:
    """"CREATED" or "ALREADY_THERE". `existing(repo, branch)` answers the SHA
    of the branch or None; `push(repo, clone, commit, branch)` creates it and
    must fail when it exists (`git_push` does). CHG-1332: `record()` writes
    the commit in the route; it runs before the branch exists, and if it
    fails nothing is created."""
    try:
        item = destinations.load(root=root).get(destination)
    except destinations.DestinationError as exc:
        _deny(str(exc))
    if item is None or item["mode"] != "remote" or not item["enabled"]:
        _deny("REMOTE_BRANCH_NOT_ENABLED")
    if push is None or existing is None:
        _deny("REMOTE_BRANCH_NO_PERMISSION")
    if not built["branch"].startswith("lf/req-"):
        _deny("REMOTE_BRANCH_TASK_INVALID")
    found = existing(item["repo"], built["branch"])
    if found not in (None, built["commit"]):    # somebody's work: never over it
        _deny("REMOTE_BRANCH_CONFLICT")
    if record is not None:
        record()
    if found is not None:
        return "ALREADY_THERE"
    push(item["repo"], product, built["commit"], built["branch"])
    if existing(item["repo"], built["branch"]) != built["commit"]:
        _deny("REMOTE_BRANCH_NOT_CONFIRMED")
    return "CREATED"


def git_push(url: str, clone: Path, commit: str, branch: str) -> None:
    """Create `branch`; the empty lease makes Git refuse one that exists."""
    ref = "refs/heads/" + branch
    _git(clone, "REMOTE_BRANCH_PUSH_REFUSED", "push", "-q", f"--force-with-lease={ref}:", url, f"{commit}:{ref}")
