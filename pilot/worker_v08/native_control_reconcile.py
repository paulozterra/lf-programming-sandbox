#!/usr/bin/env python3
"""S1 B1 (CHG-0705): reconcile the public control receipt with the attempt
evidence produced in the same job, immediately before it is uploaded.

The workflow passes the expected identity (task, run id, attempt) with the
same values the Worker step used. ``charged`` is derived only from the
existing evidence, validated with the same rules as native_run_history: a
single valid ``attempt-proof.json`` means charged; a single valid
``no-attempt.json`` means not charged. The receipt never authorizes a
forgiveness and this step never writes or removes attempt evidence.

Contradiction, missing, ambiguous or malformed evidence, an identity that is
not the expected one, or an unreadable receipt leave the receipt INDETERMINADO
with a fixed RECONCILE_* reason. When the charge cannot be derived for the
expected identity, ``charged`` is null.

``charged`` describes only the local evidence this producer job left
(attempt-proof.json / no-attempt.json in its own public directory). It is not
the remote accreditation of the attempt (native_run_history, CP3.6, T0) nor
the effective budget: those are decided by their own consumers.

Any internal error removes the receipt (best effort) and exits 1. The workflow
step has continue-on-error, so the job verdict does not change, and the upload
of native-exam-control requires the step outcome to be success: an
unreconciled receipt is never published. Prints one fixed status code.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

PROOF = "attempt-proof.json"
MARKER = "no-attempt.json"
MAX_EVIDENCE_BYTES = 4096  # same bound as native_run_history
NOT_YET_DECIDED = ("NOT_STARTED", "PRE_ATTEMPT", "IN_PROGRESS")
_TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
_SHA64 = re.compile(r"[0-9a-f]{64}\Z")


def expected_identity(task, run_id, attempt) -> tuple[str, int, int]:
    """Parse the identity the workflow passed (same values as the Worker step)."""
    try:
        run_id, attempt = int(str(run_id)), int(str(attempt))
    except ValueError:
        raise ValueError("RECONCILE_EXPECTED_IDENTITY_INVALID") from None
    if (not isinstance(task, str) or not _TASK.fullmatch(task)
            or run_id <= 0 or not 1 <= attempt <= 3):
        raise ValueError("RECONCILE_EXPECTED_IDENTITY_INVALID")
    return task, run_id, attempt


def _load(path: Path):
    """dict, None (absent) or False (present but unusable)."""
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        return False
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_EVIDENCE_BYTES:
            return False
        value = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return False
    return value if isinstance(value, dict) else False


def _proof_shape(value) -> bool:
    """Exact keys, types and bounds (native_run_history / intervention_report)."""
    return (isinstance(value, dict)
            and set(value) == {"task_id", "attempt", "task_pack_sha256", "run_id"}
            and isinstance(value["task_id"], str) and _TASK.fullmatch(value["task_id"]) is not None
            and type(value["run_id"]) is int and value["run_id"] > 0
            and type(value["attempt"]) is int and 1 <= value["attempt"] <= 3
            and isinstance(value["task_pack_sha256"], str)
            and _SHA64.fullmatch(value["task_pack_sha256"]) is not None)


def _marker_shape(value) -> bool:
    """Exact keys, schema, types, bounds and reason (native_run_history L192-202)."""
    return (isinstance(value, dict)
            and set(value) == {"schema_version", "task_id", "run_id", "attempt", "reason"}
            and value["schema_version"] == "LF_NATIVE_NO_ATTEMPT_V1"
            and isinstance(value["task_id"], str) and _TASK.fullmatch(value["task_id"]) is not None
            and type(value["run_id"]) is int and value["run_id"] > 0
            and type(value["attempt"]) is int and 1 <= value["attempt"] <= 3
            and value["reason"] in ("PRE_ATTEMPT", "EXAMINER_CONTROL"))


def _identity(value) -> tuple:
    return (value.get("task_id"), value.get("run_id"), value.get("attempt"))


def reconcile(public: Path, expected: tuple[str, int, int]) -> str:
    import native_exam_control as c
    public = Path(public)
    if not public.is_dir():
        return "RECONCILE_SKIPPED_NO_PUBLIC"
    receipt_path = public / c.RECEIPT_FILE
    receipt = _load_receipt(receipt_path)
    proof = _load(public / PROOF)
    marker = _load(public / MARKER)
    if receipt is None and proof is None and marker is None:
        return "RECONCILE_SKIPPED_NO_EVIDENCE"  # e.g. format refusal: no receipt by design

    base = receipt if isinstance(receipt, dict) and not c.validate_receipt(receipt) else None

    # 1. Evidence alone decides the charge, for the expected identity only.
    charged, reason = None, None
    if (proof is not None and not _proof_shape(proof)) or (
            marker is not None and not _marker_shape(marker)):
        reason = "RECONCILE_EVIDENCE_AMBIGUOUS"      # present but malformed
    elif proof is not None and marker is not None:
        reason = "RECONCILE_EVIDENCE_AMBIGUOUS"
    elif proof is None and marker is None:
        reason = "RECONCILE_EVIDENCE_MISSING"
    else:
        evidence = proof if proof is not None else marker
        if _identity(evidence) != expected:
            reason = "RECONCILE_IDENTITY_MISMATCH"
        else:
            charged = proof is not None
    # 2. The receipt must describe the same run.
    if reason is None and base is not None and _identity(base) != expected:
        reason, charged = "RECONCILE_IDENTITY_MISMATCH", None
    # 3. The receipt must agree with the evidence.
    if reason is None:
        if base is None:
            reason = "RECONCILE_RECEIPT_INVALID"
        elif (base["charged"] is not charged
              or (charged is False and marker["reason"] == "PRE_ATTEMPT"
                  and base["control_reason"] not in ("NOT_STARTED", "PRE_ATTEMPT"))
              or (charged is False and marker["reason"] == "EXAMINER_CONTROL"
                  and base["control_reason"] in NOT_YET_DECIDED)
              or (charged is True and base["control_reason"] in ("NOT_STARTED", "PRE_ATTEMPT"))
              # O2: same run, different task pack -> the receipt is not about this proof.
              or (charged is True and base["task_pack_sha256"] != proof["task_pack_sha256"])):
            reason = "RECONCILE_CHARGE_CONFLICT"
        else:
            return "RECONCILE_CONSISTENT"

    # Settle as INDETERMINADO for the expected identity. Keep the receipt's own
    # sanitized context only when it is valid and describes the expected run.
    keep = base if base is not None and _identity(base) == expected else {}
    value = c.build_receipt(
        task=expected[0], run_id=expected[1], attempt=expected[2],
        submitted={"proposal_sha256": keep.get("proposal_sha256"),
                   "task_pack_sha256": keep.get("task_pack_sha256")},
        holdout_sha256=keep.get("holdout_sha256"),
        reference_cipher_sha256=keep.get("reference_cipher_sha256"),
        route_phase=keep.get("route_phase", "NINGUNA"),
        proposal_status=keep.get("proposal_status", "NOT_EVALUATED"),
        control_status="INDETERMINADO", control_reason=reason,
        control_scope=keep.get("control_scope", "NONE"),
        defect_type="INDETERMINADO", charged=charged)
    c.write_receipt(public, value)
    return reason


def _load_receipt(path: Path):
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        return False
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return False
    return value if isinstance(value, dict) else False


def _discard_receipt(public: Path) -> None:
    """Unconditional: an unreconciled receipt is never published."""
    for name in ("control-receipt.json", "control-receipt.json.tmp"):
        try:
            (Path(public) / name).unlink(missing_ok=True)
        except OSError:
            pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--public", type=Path, required=True)
    parser.add_argument("--task", default="")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--attempt", default="")
    args = parser.parse_args(argv)
    try:
        print(reconcile(args.public, expected_identity(args.task, args.run_id, args.attempt)))
    except Exception as exc:  # never print content
        _discard_receipt(args.public)  # best effort
        print("RECONCILE_ERROR:" + type(exc).__name__)
        return 1  # step outcome failure: the upload is not authorized
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
