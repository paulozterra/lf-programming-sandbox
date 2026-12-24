#!/usr/bin/env python3
"""CP3.6: fail-closed DAG/merge/failure reducer. No hidden oracle or model.

Inputs are trusted main lot files and independently verified GitHub metadata;
in particular a user-supplied completed lot ID is never a handoff proof.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re

from native_lot_binding import next_ready, NativeLotBlocked
from native_lot_registration import canonical

# CHG-1211 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
PR_HEAD = re.compile(r"lf/native-integration/([a-z][a-z0-9_-]{0,31})-run-([1-9][0-9]*)\Z")
TRIES = 3
BLOCK_CODE = "CP36_MAX_VERIFIED_ATTEMPTS_EXCEEDED"
FORMAT_BLOCK_CODE = "FORMAT_REJECTION_LIMIT_EXCEEDED"


class ChainBlocked(ValueError):
    pass


def deny(code: str):
    raise ChainBlocked("CP36_" + code)


def validate_plan(plan: dict, lots: dict, request: str) -> dict[str, dict]:
    if (not isinstance(plan, dict) or plan.get("schema_version") != "CP36_CHAIN_PLAN_V1"
            or plan.get("request_id") != request or plan.get("production_authority") is not False
            or plan.get("lots_sha256") != hashlib.sha256(canonical(lots)).hexdigest()):
        deny("CHAIN_PLAN_DRIFT")
    rows = plan.get("bindings")
    if not isinstance(rows, list) or len(rows) != len(lots.get("lots", [])):
        deny("BINDING_COUNT_MISMATCH")
    by_lot = {lot["id"]: lot for lot in lots["lots"]}
    if len(by_lot) != len(lots["lots"]):
        deny("DUPLICATE_LOTS")
    found, tasks = {}, set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
                "lot_id", "task_name", "template_path", "holdout_metadata_path"}:
            deny("BINDING_SHAPE_INVALID")
        lot, task = row["lot_id"], row["task_name"]
        if (lot not in by_lot or lot in found or not isinstance(task, str)
                or not ID.fullmatch(task) or task in tasks):
            deny("BINDING_ID_INVALID")
        legacy = {
            "template_path": f"pilot/orchestrator/native_inputs/{task}.task.json",
            "holdout_metadata_path": f"pilot/orchestrator/native_inputs/{task}.holdout.json",
        }
        request_paths = {
            "template_path": f"pilot/runs/{request}/templates/{task}.task.json",
            "holdout_metadata_path": f"pilot/runs/{request}/claude_meta/{task}.json",
        }
        # Bind both paths to one canonical layout. No mixing layouts or paths
        # outside the owner-selected request and task are accepted.
        if not (all(row[key] == legacy[key] for key in legacy)
                or all(row[key] == request_paths[key] for key in request_paths)):
            deny("BINDING_PATH_INVALID")
        tasks.add(task)
        found[lot] = row
    if set(found) != set(by_lot):
        deny("BINDING_INCOMPLETE")
    next_ready(lots, set())  # validate dependency references and flags
    return found


def attest_merge(merge_sha: str, pr: dict, lots: dict,
                 bindings: dict[str, dict], changes: set[str]) -> tuple[str, dict]:
    """The caller separately verifies the merge's two parents on main."""
    if not isinstance(merge_sha, str) or not SHA40.fullmatch(merge_sha):
        deny("MERGE_SHA_INVALID")
    if (pr.get("merged") is not True or pr.get("base", {}).get("ref") != "main"
            or pr.get("base", {}).get("repo", {}).get("full_name") !=
            route_identity.ROUTE_REPO
            or pr.get("merge_commit_sha") != merge_sha
            or pr.get("head", {}).get("repo", {}).get("full_name") !=
            route_identity.ROUTE_REPO):
        deny("PR_NOT_MERGED_ON_MAIN")
    branch = pr.get("head", {}).get("ref", "")
    match = PR_HEAD.fullmatch(branch)
    if not match:
        deny("NOT_NATIVE_INTEGRATION")
    task = match.group(1)
    # A retry uses an immutable monotonic suffix, but still represents the
    # same owner-enrolled lot in the DAG.
    matching = [lot for lot, value in bindings.items()
                if (value["task_name"] == task
                    or re.fullmatch(re.escape(value["task_name"]) + r"(?:[2-9]|[1-9][0-9]+)", task))]
    if len(matching) != 1:
        deny("INTEGRATION_TASK_UNBOUND")
    lot_id = matching[0]
    lot = next(x for x in lots["lots"] if x["id"] == lot_id)
    allowed = set(lot["write_paths"])
    # T26.1: a contract lot's integration also carries the outputs of the
    # trusted CP3.5 generator (T25). Accept exactly those generator outputs,
    # and only for a lot that integrates an OpenAPI contract.
    from native_derived_generation import generated_output, needs_contract_derivatives
    if needs_contract_derivatives(lot["write_paths"]):
        allowed |= {p for p in changes if generated_output(p)}
    actual = changes - {p for p in changes if p.startswith("standards/changes/")} - {"standards/CAMBIOS.md"}
    if not actual or not actual.issubset(allowed):
        deny("INTEGRATION_SCOPE_MISMATCH")
    return lot_id, {"lot_id": lot_id, "merge_sha": merge_sha,
                    # T43: write_paths is the allowed scope, not a list of
                    # mandatory files (an EXTEND lot may touch only part of it).
                    "expected_files": sorted(actual & set(lot["write_paths"])),
                    "integration_pr": pr["number"], "task_name": task}


def verified_failures(task: str, runs: list[dict], proofs: dict[int, dict | None],
                      *, route_defects: dict[int, str] | None = None) -> list[int]:
    """Count only three authenticated, spent native attempts; not queued or preflight.

    The proof is the trusted Actions 'native-attempt-proof' artifact, never
    a proposal-branch file or a model response.
    """
    if not ID.fullmatch(task):
        deny("TASK_INVALID")
    matched = {}
    route_defects = route_defects or {}
    for run in runs:
        if run.get("status") != "completed" or run.get("conclusion") != "failure":
            continue
        if (run.get("head_branch") != "main" or run.get("run_attempt") != 1
                or run.get("event") not in ("workflow_dispatch", "workflow_run")):
            continue
        run_id = run.get("id")
        if type(run_id) is not int or run_id <= 0:
            continue
        proof = proofs.get(run_id)
        if proof is None:
            continue
        if (not isinstance(proof, dict) or set(proof) !=
                {"task_id", "attempt", "task_pack_sha256", "run_id"}
                or proof.get("task_id") != task or proof.get("run_id") != run_id
                or type(proof.get("attempt")) is not int
                or not 1 <= proof["attempt"] <= TRIES
                or not isinstance(proof.get("task_pack_sha256"), str)
                or not SHA64.fullmatch(proof["task_pack_sha256"])):
            deny("ATTEMPT_PROOF_INVALID")
        # T23: exempt only the trusted migration's original run ID and exact
        # registered legacy task-pack SHA-256. Other failures still count.
        if run_id in route_defects:
            if proof["task_pack_sha256"] != route_defects[run_id]:
                deny("ROUTE_DEFECT_PROOF_MISMATCH")
            continue
        n = proof["attempt"]
        if n in matched or (matched and any(existing == run_id for existing in matched.values())):
            deny("ATTEMPT_DUPLICATE")
        matched[n] = run_id
    if matched and set(matched) != set(range(1, max(matched) + 1)):
        deny("ATTEMPT_GAP")
    ordered = [matched[k] for k in sorted(matched)]
    if ordered != sorted(ordered):
        deny("ATTEMPT_OUT_OF_ORDER")
    return ordered


def progress(lots: dict, completed: dict[str, dict], failures: dict[str, list[int]],
             bindings: dict[str, dict]) -> dict:
    if not isinstance(completed, dict) or not set(completed).issubset(bindings):
        deny("COMPLETION_UNTRUSTED")
    for lot_id, proof in completed.items():
        if not isinstance(proof, dict) or proof.get("lot_id") != lot_id:
            deny("COMPLETION_UNTRUSTED")
    for lot_id, attempts in failures.items():
        if lot_id not in bindings or not isinstance(attempts, list):
            deny("FAILURE_LEDGER_INVALID")
        if len(attempts) > TRIES or len(set(attempts)) != len(attempts):
            deny("FAILURE_LEDGER_INVALID")
    bad = sorted(lot for lot, attempts in failures.items()
                 if len(attempts) >= TRIES and lot not in completed)
    if bad:
        return {"stage": "BLOCKED", "reason_code": BLOCK_CODE,
                "blocked_lot_ids": bad, "ready_lot_ids": [],
                "production_authority": False, "handoff_allowed": False}
    eligible = next_ready(lots, set(completed))
    already = set(completed)
    return {"stage": "CHAIN_READY" if eligible else "CHAIN_COMPLETE_CANDIDATE",
            "reason_code": None,
            "blocked_lot_ids": [],
            "ready_lot_ids": [lot["id"] for lot in eligible if lot["id"] not in already],
            "production_authority": False, "handoff_allowed": False}


def blocked_state(original: dict, result: dict) -> dict:
    if result.get("stage") != "BLOCKED" or result.get("reason_code") not in (BLOCK_CODE, FORMAT_BLOCK_CODE):
        deny("BLOCK_STATE_NOT_REQUIRED")
    if original.get("stage") not in ("LOTS_PLANNED", "BLOCKED"):
        deny("STATE_NOT_PLANNED")
    state = dict(original, stage="BLOCKED",
                 reason_code=result["reason_code"],
                 blocked_lot_ids=result["blocked_lot_ids"],
                 production_authority=False, handoff_allowed=False,
                 downstream_authorized=False)
    return state
