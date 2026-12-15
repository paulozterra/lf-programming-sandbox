"""CHG-0972 (TEST_BOUND_TO_REPO_STATE): tests that use REAL requests read them
pinned to a commit, never from the live tree.

A request's files change legitimately while the route runs: its state.json
goes from LOTS_PLANNED to BLOCKED or CHAIN_COMPLETE_CANDIDATE, a closure adds
files. A test that documents what a real request looked like reads that
request at the commit it documents, so a legitimate change on main never
breaks it (req-1338's closure, #1361, broke two CHG-0966 tests that read its
live state.json).

    show(path, sha)          bytes of a tracked file at ``sha``
    read_json(path, sha)     its JSON
    files(prefix, sha)       tracked paths under ``prefix`` at ``sha``
    checkout(dest, sha)      a shared, sparse, detached clone of the repo at
                             ``sha`` with the request data (REQUEST_PATHS;
                             ``paths=None``: the whole tree): pass it as
                             ``root=`` to the code under test.
                             It is a real Git checkout, so code that reads
                             history (lot_recovery) behaves as on main.

Needs the full history (the CI jobs check out with fetch-depth: 0).
Test-only: no route code imports it.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# main after the whole CHG-0963..CHG-0969 stack (Merge PR #1360): req-1323
# and req-1306 BLOCKED, req-1338 LOTS_PLANNED, profile v1.1, ficha v6.2.
MAIN_7E5C611 = "7e5c61114d33841e95c14d4d903762373b889ca7"



def storage_roots() -> tuple[str, ...]:
    """The request storage roots declared in pilot/config (T54: never literals)."""
    from pilot.config.project_config import repo_storage
    storage = repo_storage(None)
    return tuple(storage[kind] for kind in ("requests_root", "registrations_root", "chain_plans_root"))


# Where the route keeps request data (the storage roots plus the lot recovery
# ledger); a pinned checkout holds only these.
REQUEST_PATHS = (*storage_roots(), "pilot/orchestrator/lot_recovery.json")

_SHA = re.compile(r"[0-9a-f]{40}")


class PinnedRepoError(RuntimeError):
    pass


def _git(*args: str, cwd: Path = ROOT, binary: bool = False):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=120)
    if done.returncode:
        raise PinnedRepoError("PINNED_REPO_GIT_FAILED " + " ".join(args[:2]) + ": "
                              + done.stderr.decode("utf-8", "replace").strip()[:300])
    return done.stdout if binary else done.stdout.decode("utf-8")


def _commit(sha: str) -> str:
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise PinnedRepoError("PINNED_REPO_SHA_INVALID")
    if _git("cat-file", "-t", sha).strip() != "commit":
        raise PinnedRepoError("PINNED_REPO_NOT_A_COMMIT")
    return sha


def show(path: str, sha: str = MAIN_7E5C611) -> bytes:
    return _git("show", f"{_commit(sha)}:{path}", binary=True)


def read_json(path: str, sha: str = MAIN_7E5C611):
    return json.loads(show(path, sha).decode("utf-8"))


def files(prefix: str, sha: str = MAIN_7E5C611) -> list[str]:
    return sorted(_git("ls-tree", "-r", "--name-only", _commit(sha), "--", prefix).splitlines())


def checkout(dest: Path, sha: str = MAIN_7E5C611, paths=REQUEST_PATHS) -> Path:
    sha = _commit(sha)
    dest = Path(dest)
    _git("clone", "--quiet", "--shared", "--no-checkout", str(ROOT), str(dest))
    if paths is not None:   # None: the whole tree at ``sha``
        _git("sparse-checkout", "set", "--no-cone", *paths, cwd=dest)
    _git("-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", sha, cwd=dest)
    if _git("rev-parse", "HEAD", cwd=dest).strip() != sha:
        raise PinnedRepoError("PINNED_REPO_HEAD_MISMATCH")
    return dest
