#!/usr/bin/env python3
"""CHG-1323: a PASS delivers the patch of the proposal, and no other.

CP3.5 integrates the `worker.patch` a run leaves. The code of the proposal
runs next to the Worker that writes it, so that file is checked here, after
the Worker and by the runner's account: the proposal is read again from its
commit and applied, with the Worker's own functions, to the registered
source. The patch must be the same bytes, which is stricter than the same
files and needs no parsing of a patch nobody checked. The attempt proof and
the summary must name this task, attempt, run and proposal.

It says nothing of the verdict: a program could still make its own proposal
look as if it passed. Never prints content, only a code.
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from native_proposal_client import read_proposal_envelope  # noqa: E402
from native_run import _proof, load_registration, proposal_path  # noqa: E402
from programming_agent_runner.hashutil import strict_json_loads  # noqa: E402
from programming_agent_runner.worker_patch import apply_patch_to_workspace, inspect_patch, parse_patch_proposal  # noqa: E402
from programming_agent_runner.worker_spec import parse_worker_task  # noqa: E402
from programming_agent_runner.worker_workspace import (  # noqa: E402
    _git, create_disposable_workspace, cumulative_patch, verify_source_repository)

SHA40 = re.compile(r"[0-9a-f]{40}\Z")


class DeliveryBlocked(RuntimeError):
    """The message is the code."""


def _read(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise DeliveryBlocked("DELIVERY_EVIDENCE_MISSING")
    return path.read_bytes()


def _object(path: Path) -> dict:
    try:
        value = strict_json_loads(_read(path, 32_000).decode("utf-8"))
    except (UnicodeError, ValueError):
        value = None
    if not isinstance(value, dict):
        raise DeliveryBlocked("DELIVERY_EVIDENCE_INVALID")
    return value


def submitted(checkout: Path, task: str, sha: str, folder: Path) -> dict:
    """The envelope of the reviewed commit, not of the working copy."""
    if SHA40.fullmatch(sha) is None:
        raise DeliveryBlocked("DELIVERY_IDENTITY_INVALID")
    done = _git(checkout.resolve(), ["--no-replace-objects", "cat-file", "blob", f"{sha}:{proposal_path(task)}"])
    if done.returncode:
        raise DeliveryBlocked("DELIVERY_PROPOSAL_UNREADABLE")
    file = folder / "proposal.json"
    file.write_bytes(done.stdout)
    return read_proposal_envelope(file)


def proposed_patch(control: Path, source: Path, value: dict, task: str, folder: Path) -> str:
    """What the Worker delivers for this proposal when it passes."""
    spec = parse_worker_task(load_registration(control, task)[0])
    proposal = parse_patch_proposal(value["proposal"], spec)
    facts = inspect_patch(proposal, spec)
    create_disposable_workspace(source, folder / "workspace", verify_source_repository(source, spec))
    apply_patch_to_workspace(folder / "workspace", proposal, facts)
    return cumulative_patch(folder / "workspace")


def check(control: Path, source: Path, checkout: Path, private: Path, task: str, attempt: int, run_id: int,
          sha: str) -> None:
    public = private / "public"
    with tempfile.TemporaryDirectory(prefix="lf-delivery-") as temporary:
        folder = Path(temporary)
        value = submitted(checkout, task, sha, folder)
        if _object(public / "attempt-proof.json") != _proof(value, task, attempt, run_id):
            raise DeliveryBlocked("DELIVERY_PROOF_MISMATCH")
        status = _object(public / "status.json")
        expected = {"task_id": task, "attempt": attempt, "proposal_sha256": value["proposal_sha256"],
                    "task_pack_sha256": value["task_pack_sha256"], "status": "PASS"}
        if type(status.get("attempt")) is not int or {k: status.get(k) for k in expected} != expected:
            raise DeliveryBlocked("DELIVERY_SUMMARY_MISMATCH")
        patch = proposed_patch(control, source, value, task, folder).encode("utf-8")
        if not patch or _read(public / "worker.patch", 1_000_000) != patch:
            raise DeliveryBlocked("DELIVERY_PATCH_IS_NOT_THE_PROPOSAL")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="verified_delivery.py")
    for name in ("control", "source", "proposal", "private"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--attempt", type=int, required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--proposal-sha", required=True)
    a = parser.parse_args(argv)
    try:
        check(a.control, a.source, a.proposal, a.private, a.task, a.attempt, a.run_id, a.proposal_sha)
    except DeliveryBlocked as exc:
        print("BLOCKED:" + str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # its message may carry content of the proposal
        print("BLOCKED:DELIVERY_ERROR_" + type(exc).__name__, file=sys.stderr)
        return 1
    print("DELIVERY_IS_THE_PROPOSAL")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
