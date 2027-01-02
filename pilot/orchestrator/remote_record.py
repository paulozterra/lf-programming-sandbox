"""CHG-1332: the commit CP3.5 built for a lot of another repository, written
in the route before its branch exists there.

`remote_branch.is_lot_commit` only proves that a commit has the shape of a
lot's: whoever can merge in the product can make one that names any patch.
This record says which commit came from the verified patch, and remote_chain
counts no other one.

`draft` opens ``DRAFT_PREFIX`` + ``<request>-<commit12>`` with that single file,
like destination_draft: the owner labels it, the Train merges it and
Policy C never labels it. CP3.5 calls it just before it creates the branch in
the product, so today (without E4's permission) it is never reached.
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import json
import re
from pathlib import Path

from pilot.config import project_config, route_identity

SCHEMA = "LF_REMOTE_VERIFIED_LOT_V1"
FOLDER = "remote_lots"
KEYS = {"schema_version", "request", "task", "run_id", "product_repo", "base", "commit", "patch_sha256"}
DRAFT_PREFIX = next(x for x in route_identity.BRANCH_PREFIXES if x.endswith("/chain-lot/"))
SHA = re.compile(r"[0-9a-f]{40}\Z")


class RemoteRecordBlocked(ValueError):
    """The message is the code."""


def relative(requests_root: str, request: str, task: str) -> str:
    return f"{requests_root}/{request}/{FOLDER}/{task}.json"


def check(value: object, request: str, task: str, composite: dict) -> dict:
    """The record of exactly this lot, over the product commit it registered."""
    if (type(value) is not dict or set(value) != KEYS or value["schema_version"] != SCHEMA
            or (value["request"], value["task"]) != (request, task)
            or (value["product_repo"], value["base"]) != (composite["product_repo"], composite["product_sha"])
            or type(value["run_id"]) is not int or value["run_id"] < 1
            or not isinstance(value["commit"], str) or SHA.match(value["commit"]) is None
            or not isinstance(value["patch_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", value["patch_sha256"]) is None):
        raise RemoteRecordBlocked("REMOTE_RECORD_INVALID")
    return value


def read(control: Path, request: str, task: str) -> object | None:
    """What the route's files record for the lot, unchecked; None without it."""
    path = (project_config.storage_path("requests_root", root=control) / request / FOLDER / f"{task}.json")
    if not path.exists() and not path.is_symlink():
        return None
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise RemoteRecordBlocked("REMOTE_RECORD_INVALID") from None


def value_for(lot: dict, built: dict, run_id: int) -> dict:
    return check({"schema_version": SCHEMA, "request": lot["request"], "task": lot["task"], "run_id": run_id,
                  "product_repo": lot["product_repo"], "base": built["base"], "commit": built["commit"],
                  "patch_sha256": built["patch_sha256"]}, lot["request"], lot["task"], lot)


def draft(root: Path, lot: dict, built: dict, run_id: int) -> str:
    """"RECORDED", "PENDING" or "DRAFTED". Repeating it opens nothing twice."""
    value = value_for(lot, built, run_id)
    request, task = lot["request"], lot["task"]
    found = read(root, request, task)
    if found is not None:
        # Another run of the same lot may have built the same commit.
        if check(found, request, task, lot)["commit"] != value["commit"]:
            raise RemoteRecordBlocked("REMOTE_RECORD_CONFLICT")
        return "RECORDED"
    from pilot.orchestrator import chain_lots as cl
    branch = f"{DRAFT_PREFIX}{request}-{value['commit'][:12]}"
    if cl.pending_draft(branch):
        return "PENDING"
    if cl.run("git", "ls-remote", "--heads", "origin", branch):
        raise RemoteRecordBlocked("REMOTE_RECORD_BRANCH_WITHOUT_PR")

    def prepare(tree: Path):
        target = project_config.storage_path("requests_root", root=tree) / request / FOLDER / f"{task}.json"
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(cl.canonical(value))
        return cl.draft(tree, branch, request, [target.relative_to(tree).as_posix()],
                        f"Lote verificado {task} (run {run_id}): commit {value['commit']} para "
                        f"{value['product_repo']}, parche SHA-256 {value['patch_sha256']}. Fusionar antes "
                        f"que la rama del producto; Policy C never labels it.",
                        f"VERIFIED_LOT {task} ({value['product_repo']})")
    cl.worktree(cl.run("git", "rev-parse", "HEAD"), branch, prepare)
    return "DRAFTED"
