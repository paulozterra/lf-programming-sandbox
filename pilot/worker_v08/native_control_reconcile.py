#!/usr/bin/env python3
"""S1 B1 (CHG-0705): reconcile the public control receipt with the attempt
evidence produced in the same job, immediately before it is uploaded.

``charged`` is derived only from the existing evidence: a single
``attempt-proof.json`` means charged; a single ``no-attempt.json`` means not
charged. The receipt never authorizes a forgiveness and this step never writes
or removes attempt evidence. On contradiction, missing or ambiguous evidence,
or an unreadable receipt, the receipt becomes INDETERMINADO with a fixed
RECONCILE_* reason (``charged`` null when it cannot be derived).

Always exits 0: it is an evidence step after the Worker and must not change
the job's verdict. It only prints one fixed status code.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

PROOF = "attempt-proof.json"
MARKER = "no-attempt.json"
NOT_YET_DECIDED = ("NOT_STARTED", "PRE_ATTEMPT", "IN_PROGRESS")


def _load(path: Path):
    """dict, None (absent) or False (present but unusable)."""
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        return False
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return False
    return value if isinstance(value, dict) else False


def _identity(value) -> tuple | None:
    if not isinstance(value, dict):
        return None
    ident = (value.get("task_id"), value.get("run_id"), value.get("attempt"))
    if not isinstance(ident[0], str) or type(ident[1]) is not int or type(ident[2]) is not int:
        return None
    return ident


def reconcile(public: Path) -> str:
    import native_exam_control as c
    public = Path(public)
    if not public.is_dir():
        return "RECONCILE_SKIPPED_NO_PUBLIC"
    receipt_path = public / c.RECEIPT_FILE
    receipt = _load(receipt_path)
    proof = _load(public / PROOF)
    marker = _load(public / MARKER)
    if receipt is None and proof is None and marker is None:
        return "RECONCILE_SKIPPED_NO_EVIDENCE"  # e.g. format refusal: no receipt by design

    base = receipt if isinstance(receipt, dict) and not c.validate_receipt(receipt) else None

    # Derive the charge from the evidence alone.
    charged = None
    if proof is not None and marker is not None:
        reason, evidence = "RECONCILE_EVIDENCE_AMBIGUOUS", None
    elif proof is None and marker is None:
        reason, evidence = "RECONCILE_EVIDENCE_MISSING", None
    elif proof is not None:
        evidence = proof if _identity(proof) else None
        reason = None if evidence else "RECONCILE_EVIDENCE_AMBIGUOUS"
        charged = True if evidence else None
    else:
        evidence = marker if _identity(marker) else None
        if evidence is None or marker.get("reason") not in ("PRE_ATTEMPT", "EXAMINER_CONTROL"):
            reason, evidence = "RECONCILE_EVIDENCE_AMBIGUOUS", None
        else:
            reason, charged = None, False

    if reason is None:
        if base is None:
            reason = "RECONCILE_RECEIPT_INVALID"
        elif (_identity(base) != _identity(evidence) or base["charged"] is not charged
              or (charged is False and marker.get("reason") == "PRE_ATTEMPT"
                  and base["control_reason"] not in ("NOT_STARTED", "PRE_ATTEMPT"))
              or (charged is False and marker.get("reason") == "EXAMINER_CONTROL"
                  and base["control_reason"] in NOT_YET_DECIDED)
              or (charged is True and base["control_reason"] in ("NOT_STARTED", "PRE_ATTEMPT"))):
            reason = "RECONCILE_CHARGE_CONFLICT"
        else:
            return "RECONCILE_CONSISTENT"

    # Settle as INDETERMINADO with a fixed reason. Keep the receipt's own
    # sanitized context when it is valid; otherwise only the evidence identity.
    ident = _identity(base) or _identity(evidence) or _identity(proof) or _identity(marker)
    if ident is None or not c.TASK.fullmatch(ident[0]):
        if receipt_path.exists() or receipt_path.is_symlink():
            receipt_path.unlink()  # never upload an unverifiable receipt
        return "RECONCILE_UNBUILDABLE"
    keep = base or {}
    submitted = {"proposal_sha256": keep.get("proposal_sha256"),
                 "task_pack_sha256": keep.get("task_pack_sha256")}
    value = c.build_receipt(
        task=ident[0], run_id=ident[1], attempt=ident[2], submitted=submitted,
        holdout_sha256=keep.get("holdout_sha256"),
        reference_cipher_sha256=keep.get("reference_cipher_sha256"),
        route_phase=keep.get("route_phase", "NINGUNA"),
        proposal_status=keep.get("proposal_status", "NOT_EVALUATED"),
        control_status="INDETERMINADO", control_reason=reason,
        control_scope=keep.get("control_scope", "NONE"),
        defect_type="INDETERMINADO", charged=charged)
    c.write_receipt(public, value)
    return reason


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--public", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(reconcile(args.public))
    except Exception as exc:  # never fail the job; never print content
        print("RECONCILE_ERROR:" + type(exc).__name__)
        try:
            import native_exam_control as c
            target = Path(args.public) / c.RECEIPT_FILE
            if target.exists() and c.validate_receipt(json.loads(target.read_text("utf-8"))):
                target.unlink()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
