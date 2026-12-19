"""T40: positive control of the hidden exam with the examiner's reference.

The examiner publishes, next to each exam, an age-encrypted reference package
pilot/holdouts/<task>.reference.json.age (plaintext schema LF_EXAM_REFERENCE_V1:
task, holdout_sha256, patch). The reference is a correct solution written by
the examiner; it is bound to one exam version by holdout_sha256.

Two uses, same code path (the original vendored run_verified_worker):

* rehearsal (capa 1): before a lot or exam change is merged, the reference must
  pass visible + hidden acceptance on the registered base (exam_rehearsal.py);
* control (capa 2): when a constructor proposal does not pass, the Worker runs
  the reference in the same job. If the reference does not pass either, the
  defect is the examiner's (or the route's): the attempt is not charged.

Nothing here is shown to the constructor except the verdict line
EXAMINER_DEFECT_NOT_CHARGED.

S2 (CHG-0729): a convention-v2 reference is LF_EXAM_REFERENCE_V2 and adds the
private ``signal`` map (exit code -> public obligation | null). parse_reference
keeps its contract for both versions; load_reference_signal returns the map
only for V2 bound to the exact oracle (V1 never gives a signal).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from programming_agent_runner.hashutil import canonical_json_bytes, strict_json_loads
from programming_agent_runner.model_client import ModelError, ModelResponse

SCHEMA = "LF_EXAM_REFERENCE_V1"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
VERDICT_DEFECT = "EXAMINER_DEFECT_NOT_CHARGED"
MAX_BYTES = 1_000_000
CONTROL_INFRA_DB_RESET = "CONTROL_INFRA_DB_RESET"


def reference_ref(task: str) -> str:
    if not isinstance(task, str) or not TASK.fullmatch(task):
        raise ValueError("EXAM_REFERENCE_TASK_INVALID")
    return f"pilot/holdouts/{task}.reference.json.age"


def changed_paths(patch: str) -> list[str]:
    paths = []
    for line in patch.splitlines():
        if line.startswith("+++ "):
            target = line[4:].split("\t", 1)[0]
            if target != "/dev/null":
                paths.append(target[2:] if target.startswith("b/") else target)
    # deletions: "--- a/x" followed by "+++ /dev/null"
    lines = patch.splitlines()
    for i, line in enumerate(lines[:-1]):
        if line.startswith("--- a/") and lines[i + 1].startswith("+++ /dev/null"):
            paths.append(line[6:].split("\t", 1)[0])
    return sorted(set(paths))


def _parse_reference_data(raw: bytes, task: str, holdout_sha256: str) -> dict:
    """Validated reference package (V1, S2 V2, V3 with derivation or V4 with
    the per-rule coverage declaration), or raise ValueError."""
    if len(raw) > MAX_BYTES:
        raise ValueError("EXAM_REFERENCE_TOO_LARGE")
    data = strict_json_loads(raw.decode("utf-8"))
    schema = data.get("schema_version") if isinstance(data, dict) else None
    fields = ({"schema_version", "task", "holdout_sha256", "patch", "signal", "derivation", "rule_coverage"}
              if schema == SCHEMA_V4 else
              {"schema_version", "task", "holdout_sha256", "patch", "signal", "derivation"}
              if schema == SCHEMA_V3 else
              {"schema_version", "task", "holdout_sha256", "patch", "signal"}
              if schema == SCHEMA_V2 else
              {"schema_version", "task", "holdout_sha256", "patch"})
    if (not isinstance(data, dict)
            or set(data) != fields
            or data["schema_version"] not in (SCHEMA, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4) or data["task"] != task
            or not isinstance(data["holdout_sha256"], str)
            or not SHA64.fullmatch(data["holdout_sha256"])
            or not isinstance(data["patch"], str) or not data["patch"].strip()):
        raise ValueError("EXAM_REFERENCE_INVALID")
    if schema in (SCHEMA_V2, SCHEMA_V3, SCHEMA_V4):
        validate_signal(data["signal"])
    if schema in (SCHEMA_V3, SCHEMA_V4):
        import sys
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        from exam_derivation import valid_package_derivation
        if not valid_package_derivation(data["derivation"], data["signal"]):
            raise ValueError("EXAM_REFERENCE_INVALID")
    if schema == SCHEMA_V4:
        # Cut 2 of the rule ledger: the examiner's per-rule declaration, sealed.
        from exam_rule_coverage import valid_sealed
        if not valid_sealed(data["rule_coverage"]):
            raise ValueError("EXAM_REFERENCE_INVALID")
    if data["holdout_sha256"] != holdout_sha256:
        raise ValueError("EXAM_REFERENCE_FOR_OTHER_EXAM")
    return data


def parse_reference(raw: bytes, task: str, holdout_sha256: str) -> str:
    """Return the reference patch, or raise ValueError."""
    return _parse_reference_data(raw, task, holdout_sha256)["patch"]


def load_reference(private: Path, task: str, holdout_sha256: str) -> str | None:
    """Reference patch decrypted by the workflow into private/reference.json."""
    file = Path(private) / "reference.json"
    if file.is_symlink() or not file.is_file():
        return None
    return parse_reference(file.read_bytes(), task, holdout_sha256)


# ---------------------------------------------------------------------------
# S2 (convention v2): private, immutable map exit code -> public obligation.
#
# Only an LF_EXAM_REFERENCE_V2 package carries it; it is bound to the exact
# oracle by holdout_sha256 and stays in the private runner directory. A V1
# (legacy) reference never gives a signal.
# ---------------------------------------------------------------------------
SCHEMA_V2 = "LF_EXAM_REFERENCE_V2"
# CHG-0916: V2 plus the per-case derivation (keyed by exit code, private).
SCHEMA_V3 = "LF_EXAM_REFERENCE_V3"
# Rule ledger cut 2 (owner decision 16/12/2026): V3 plus ``rule_coverage``
# (exam_rule_coverage.py), sealed with the exam. Signal and derivation as V3.
SCHEMA_V4 = "LF_EXAM_REFERENCE_V4"
SIGNAL_EXIT_MIN = 64
SIGNAL_EXIT_MAX = 125
OBLIGATION = re.compile(
    r"(?:REQ-[A-Z0-9][A-Z0-9_.-]{0,127}"
    r"|STD-[A-Z]{2,8}-[0-9]{2,3}"
    r"|CONTRACT:[A-Za-z0-9_.-][A-Za-z0-9_./-]{0,199}"
    r"|REQUEST)\Z")


def valid_obligation(value) -> bool:
    if not isinstance(value, str) or OBLIGATION.fullmatch(value) is None:
        return False
    if value.startswith("CONTRACT:"):
        parts = value[len("CONTRACT:"):].split("/")
        if any(part in ("", ".", "..") for part in parts):
            return False
    return True


def validate_signal(value) -> dict:
    """Closed shape of the private signal map, or raise ValueError."""
    if (not isinstance(value, dict) or not value
            or len(value) > SIGNAL_EXIT_MAX - SIGNAL_EXIT_MIN + 1):
        raise ValueError("EXAM_REFERENCE_SIGNAL_INVALID")
    for key, obligation in value.items():
        if (not isinstance(key, str) or not key.isdigit() or key != str(int(key))
                or not SIGNAL_EXIT_MIN <= int(key) <= SIGNAL_EXIT_MAX):
            raise ValueError("EXAM_REFERENCE_SIGNAL_INVALID")
        if obligation is not None and not valid_obligation(obligation):
            raise ValueError("EXAM_REFERENCE_SIGNAL_INVALID")
    return value


def load_reference_signal(private: Path, task: str, holdout_sha256: str) -> dict | None:
    """The V2 signal map bound to this exact oracle, or None (absent, legacy
    V1, invalid or bound to another exam). Never raises: no signal is the
    safe outcome."""
    file = Path(private) / "reference.json"
    try:
        if file.is_symlink() or not file.is_file():
            return None
        data = _parse_reference_data(file.read_bytes(), task, holdout_sha256)
    except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
        return None
    return dict(data["signal"]) if data["schema_version"] in (SCHEMA_V2, SCHEMA_V3, SCHEMA_V4) else None


def load_reference_derivation(private: Path, task: str, holdout_sha256: str) -> dict | None:
    """CHG-0916: the per-case derivation of a V3 reference bound to this exact
    oracle, or None for a legacy (V1/V2) reference. Raises ValueError for an
    invalid package (the caller already validated it with load_reference)."""
    file = Path(private) / "reference.json"
    data = _parse_reference_data(file.read_bytes(), task, holdout_sha256)
    if data["schema_version"] not in (SCHEMA_V3, SCHEMA_V4):
        return None
    return {"signal": dict(data["signal"]), "derivation": dict(data["derivation"])}


def load_reference_rule_coverage(private: Path, task: str, holdout_sha256: str) -> dict | None:
    """Rule ledger cut 2: the sealed per-rule declaration of a V4 reference
    bound to this exact oracle (with its signal and derivation), or None for
    an exam published before it (V1/V2/V3). Raises ValueError for an invalid
    package (the caller already validated it with load_reference)."""
    file = Path(private) / "reference.json"
    data = _parse_reference_data(file.read_bytes(), task, holdout_sha256)
    if data["schema_version"] != SCHEMA_V4:
        return None
    return {"rule_coverage": dict(data["rule_coverage"]), "signal": dict(data["signal"]),
            "derivation": dict(data["derivation"])}


class ReferenceClient:
    """Model-client stand-in that answers with the examiner's reference."""
    provider = "native-subscription"
    model = "gpt-native"

    def __init__(self, patch: str) -> None:
        self.patch = patch
        self.calls = 0

    def generate(self, system_instruction: str, user_payload: dict[str, Any]) -> ModelResponse:
        self.calls += 1
        if self.calls != 1:
            raise ModelError("NATIVE_SINGLE_ATTEMPT_ONLY")
        proposal = {"schema_version": 1, "summary": "examiner reference (control)",
                    "patch": self.patch, "changed_paths": changed_paths(self.patch)}
        text = canonical_json_bytes(proposal).decode("utf-8")
        return ModelResponse(response_id="examiner-reference", requested_model=self.model,
                             resolved_model="gpt-native:chat-subscription",
                             output_text=text, usage={})


def visible_failures(receipt: dict) -> list[str]:
    """Names of the last attempt's VISIBLE acceptance commands that did not pass.
    Visible commands are public (task template) and already returned to the
    constructor as feedback; the hidden oracle is never part of this list."""
    attempts = receipt.get("attempts") if isinstance(receipt, dict) else None
    last = attempts[-1] if isinstance(attempts, list) and attempts else None
    items = last.get("acceptance") if isinstance(last, dict) else None
    if not isinstance(items, list):
        return []
    return [str(item.get("name")) for item in items
            if isinstance(item, dict) and item.get("status") != "PASS"
            and isinstance(item.get("name"), str)][:10]


VISIBLE_REASONS = ("EXIT_NONZERO", "TIMEOUT", "OUTPUT_LIMIT_EXCEEDED", "COMMAND_START_FAILED")


def visible_failure_reasons(receipt: dict) -> list[str]:
    """CHG-1026: how each command of visible_failures() ended, in the same
    order, as the vendor executor's fixed reason (one of VISIBLE_REASONS, else
    OTHER). Never its output, return code or any exam content: the examiner
    only learns, e.g., that backend-package passed the 32 KB output limit."""
    attempts = receipt.get("attempts") if isinstance(receipt, dict) else None
    last = attempts[-1] if isinstance(attempts, list) and attempts else None
    items = last.get("acceptance") if isinstance(last, dict) else None
    if not isinstance(items, list):
        return []
    reasons = []
    for item in items:
        if (isinstance(item, dict) and item.get("status") != "PASS"
                and isinstance(item.get("name"), str)):
            reason = str(item.get("reason") or "")
            reasons.append(next((r for r in VISIBLE_REASONS if reason.startswith(r)), "OTHER"))
    return reasons[:10]


def patch_rejection(receipt: dict) -> str | None:
    """Category and path of a reference patch rejected before any command ran
    (scope/protection), e.g. 'PATCH_REJECTED: cumulative path is protected: x'.
    Paths only, never patch or exam content."""
    attempts = receipt.get("attempts") if isinstance(receipt, dict) else None
    last = attempts[-1] if isinstance(attempts, list) and attempts else None
    reason = last.get("proposal_reason") if isinstance(last, dict) else None
    if not isinstance(reason, str) or not reason.startswith(("PATCH_REJECTED", "PROPOSAL_")):
        return None
    return re.sub(r"[^\w ./:-]", "", reason)[:200]


def run_reference(source: Path, spec, oracle, patch: str, work_parent: Path,
                  *, detail: bool = True) -> dict:
    """Run the reference through the same verified Worker. Returns
    {"status": PASS|FAIL|BLOCKED|ERROR, "reason": str} without any exam detail.

    S1: an exception of the control itself is reported as ERROR, distinct from
    a reference BLOCKED by the exam. As in CHG-0199 it is a route defect and is
    not charged; only the fixed code CONTROL_INFRA_DB_RESET (disposable
    database could not be prepared) is typed as infrastructure.
    ``detail=False`` (run-time control, capa 2) skips the extra visible-only
    re-run, which only serves rehearsal diagnostics and costs job time."""
    from programming_agent_runner.verified_worker import run_verified_worker
    try:
        work_parent = Path(work_parent)
        work_parent.mkdir(parents=True, exist_ok=True)
        from pilot.worker_v08.worker_db_env import (native_task_name, reset_disposable_database,
                                                   worker_database_environment)
        task = native_task_name(getattr(spec, "task_id", None))   # CHG-0761
        try:
            reset_disposable_database()
        except Exception:
            return {"status": "ERROR", "reason": CONTROL_INFRA_DB_RESET}
        with worker_database_environment(task):
            outcome = run_verified_worker(source, spec, ReferenceClient(patch), oracle,
                                          work_parent=work_parent)
        receipt = outcome.receipt
        result = {"status": str(receipt.get("status")), "reason": str(receipt.get("reason"))}
        if detail and result["status"] != "PASS" and result["reason"].startswith("VISIBLE_"):
            # The verified receipt keeps only the visible receipt's hash. Re-run
            # the visible part alone (never the hidden oracle) for public detail.
            from programming_agent_runner.worker import run_worker
            reset_disposable_database()
            with worker_database_environment(task):
                visible = run_worker(source, spec, ReferenceClient(patch),
                                     work_parent=work_parent)
            result["visible_failed"] = visible_failures(visible.receipt)
            result["visible_reasons"] = visible_failure_reasons(visible.receipt)
            result["patch_reason"] = patch_rejection(visible.receipt)
        return result
    except Exception as exc:  # the control itself failed: no evidence either way
        return {"status": "ERROR", "reason": "CONTROL_ERROR:" + type(exc).__name__}


def defect_record(task: str, run_id: int, holdout_sha256: str, control: dict) -> dict:
    return {"schema_version": "LF_EXAM_CONTROL_V1", "task": task, "run_id": run_id,
            "holdout_sha256": holdout_sha256, "verdict": VERDICT_DEFECT,
            "reference_status": control.get("status")}


def feedback_line() -> dict:
    return {"name": "examiner-control", "status": "BLOCKED", "reason": VERDICT_DEFECT,
            "returncode": None,
            "stdout_excerpt": "La solución de referencia del examinador tampoco pasa: "
                              "el defecto es del examen o de la ruta. Este intento NO se cobra; "
                              "el examinador debe corregirlo antes de un nuevo envío.",
            "stderr_excerpt": ""}


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n", "utf-8")


# ---------------------------------------------------------------------------
# S1 (CHG-0705): sanitized public receipt of the positive control.
#
# One closed-schema JSON per Worker run, uploaded as its own Actions artifact
# (native-exam-control). It never carries stdout/stderr, command or case names,
# exam paths, hidden counts or result_sha256. It records where the route
# stopped (route_phase), what the examiner's reference did (control_*), a
# conservative defect type and whether the attempt is charged. Charging still
# happens only through the existing attempt-proof / NO_ATTEMPT(EXAMINER_CONTROL)
# artifacts; this receipt explains them and never forgives by itself.
# ---------------------------------------------------------------------------
RECEIPT_SCHEMA = "LF_NATIVE_CONTROL_RECEIPT_V1"
RECEIPT_FILE = "control-receipt.json"
RECEIPT_FIELDS = frozenset({
    "schema_version", "task_id", "run_id", "attempt", "proposal_sha256",
    "task_pack_sha256", "holdout_sha256", "reference_cipher_sha256", "route_phase",
    "proposal_status", "control_status", "control_reason", "control_scope",
    "defect_type", "charged", "receipt_sha256"})
PHASES = frozenset({"NINGUNA", "PREVALIDACION", "T7", "T8", "VISIBLE", "OCULTO",
                    "CONTROL", "INFRAESTRUCTURA"})
PROPOSAL_STATUSES = frozenset({"PASS", "FAIL", "BLOCKED", "NOT_EVALUATED"})
CONTROL_STATUSES = frozenset({"PASS", "FAIL", "BLOCKED", "NOT_RUN", "ERROR",
                              "INDETERMINADO"})
CONTROL_REASONS = frozenset({
    "NOT_STARTED", "IN_PROGRESS", "PRE_ATTEMPT", "PROPOSAL_PASSED",
    "REFERENCE_MISSING", "REFERENCE_INVALID", "REFERENCE_PASSED",
    "REFERENCE_FAILED", "REFERENCE_BLOCKED", "REFERENCE_GATE_PASSED",
    "REFERENCE_GATE_FAILED", "CONTROL_ERROR", CONTROL_INFRA_DB_RESET,
    # B1: set only by the trusted reconciliation step after the Worker.
    "RECONCILE_CHARGE_CONFLICT", "RECONCILE_EVIDENCE_MISSING",
    "RECONCILE_EVIDENCE_AMBIGUOUS", "RECONCILE_IDENTITY_MISMATCH",
    "RECONCILE_RECEIPT_INVALID"})
RECONCILE_REASONS = frozenset(r for r in CONTROL_REASONS if r.startswith("RECONCILE_"))
SCOPES = frozenset({"NONE", "GATES", "WORKER"})
DEFECTS = frozenset({"NINGUNO", "DEFECTO_PROPUESTA", "DEFECTO_EXAMEN",
                     "DEFECTO_INFRAESTRUCTURA", "INDETERMINADO"})
# Visible acceptance reasons that can be the environment as much as the code.
INFRA_LIKE_VISIBLE_REASONS = frozenset({"TIMEOUT", "OUTPUT_LIMIT_EXCEEDED"})


def _sha_or_none(value) -> bool:
    return value is None or (isinstance(value, str) and SHA64.fullmatch(value) is not None)


def _receipt_digest(value: dict) -> str:
    import hashlib
    body = {k: v for k, v in value.items() if k != "receipt_sha256"}
    return hashlib.sha256(canonical_json_bytes(body)).hexdigest()


def _member(value, allowed) -> bool:
    """Enum membership that treats unhashable values as invalid (no TypeError)."""
    return isinstance(value, str) and value in allowed


def validate_receipt(value) -> list[str]:
    """Closed-schema check shared by the writer and its consumers."""
    if not isinstance(value, dict) or set(value) != RECEIPT_FIELDS:
        return ["RECEIPT_FIELDS"]
    problems = []
    if value["schema_version"] != RECEIPT_SCHEMA:
        problems.append("RECEIPT_SCHEMA")
    if not isinstance(value["task_id"], str) or not TASK.fullmatch(value["task_id"]):
        problems.append("RECEIPT_TASK")
    for field in ("run_id", "attempt"):
        if type(value[field]) is not int or value[field] < 0:
            problems.append("RECEIPT_" + field.upper())
    for field in ("proposal_sha256", "task_pack_sha256", "holdout_sha256", "reference_cipher_sha256"):
        if not _sha_or_none(value[field]):
            problems.append("RECEIPT_" + field.upper())
    for field, allowed in (("route_phase", PHASES), ("proposal_status", PROPOSAL_STATUSES),
                           ("control_status", CONTROL_STATUSES),
                           ("control_reason", CONTROL_REASONS),
                           ("control_scope", SCOPES), ("defect_type", DEFECTS)):
        if not _member(value[field], allowed):
            problems.append("RECEIPT_" + field.upper())
    # charged is derived from the attempt evidence; null only when the
    # reconciliation could not derive it (missing or ambiguous evidence).
    if value["charged"] is None:
        if value["control_reason"] not in ("RECONCILE_EVIDENCE_MISSING",
                                           "RECONCILE_EVIDENCE_AMBIGUOUS",
                                           "RECONCILE_IDENTITY_MISMATCH"):
            problems.append("RECEIPT_CHARGED")
    elif type(value["charged"]) is not bool:
        problems.append("RECEIPT_CHARGED")
    if _member(value["control_reason"], RECONCILE_REASONS) and (
            value["control_status"] != "INDETERMINADO" or value["defect_type"] != "INDETERMINADO"):
        problems.append("RECEIPT_RECONCILE_NOT_INDETERMINATE")
    if value["control_status"] == "PASS" and value["control_reason"] not in (
            "REFERENCE_PASSED", "REFERENCE_GATE_PASSED"):
        problems.append("RECEIPT_PASS_WITHOUT_REFERENCE")
    if value["control_reason"] in ("REFERENCE_MISSING", "REFERENCE_INVALID") and (
            value["control_status"] != "NOT_RUN" or value["defect_type"] == "DEFECTO_PROPUESTA"):
        problems.append("RECEIPT_ABSENT_REFERENCE_ACCREDITED")
    try:
        sealed = value["receipt_sha256"] == _receipt_digest(value)
    except (TypeError, ValueError):  # not JSON-serializable: invalid, never raised
        sealed = False
    if not sealed:
        problems.append("RECEIPT_SHA256")
    return problems


def classify(route_phase: str, control_status: str, control_reason: str,
             *, infra_like: bool = False) -> tuple[str, bool]:
    """Conservative (defect_type, charged). Only accredited evidence moves a
    run away from INDETERMINADO. An absent or invalid reference is charged (as
    before); a failure of the control itself is not charged (CHG-0199, as
    before). Any later restitution goes through a governed mechanism."""
    if control_reason == "PROPOSAL_PASSED":
        return "NINGUNO", True
    if control_status == "PASS":
        if route_phase == "INFRAESTRUCTURA" or infra_like:
            return "INDETERMINADO", True
        return "DEFECTO_PROPUESTA", True
    if control_status in ("FAIL", "BLOCKED"):
        # The examiner's reference fails the same route: exam (or gate) defect.
        return "DEFECTO_EXAMEN", False
    if control_status == "ERROR":
        # CHG-0199 rule kept: the control itself failing is a route defect and
        # the attempt is not charged. Only the fixed DB-reset code accredits
        # infrastructure; any other control error stays INDETERMINADO.
        if control_reason == CONTROL_INFRA_DB_RESET:
            return "DEFECTO_INFRAESTRUCTURA", False
        return "INDETERMINADO", False
    return "INDETERMINADO", True


def control_fields(result: dict | None) -> tuple[str, str]:
    """Map a run_reference result to fixed (control_status, control_reason)."""
    status = (result or {}).get("status")
    reason = str((result or {}).get("reason") or "")
    if status == "PASS":
        return "PASS", "REFERENCE_PASSED"
    if status == "FAIL":
        return "FAIL", "REFERENCE_FAILED"
    if status == "BLOCKED":
        return "BLOCKED", "REFERENCE_BLOCKED"
    if status == "ERROR" and reason == CONTROL_INFRA_DB_RESET:
        return "ERROR", CONTROL_INFRA_DB_RESET
    return "ERROR", "CONTROL_ERROR"


def build_receipt(*, task: str, run_id: int, attempt: int, submitted: dict | None,
                  holdout_sha256: str | None, reference_cipher_sha256: str | None,
                  route_phase: str, proposal_status: str, control_status: str,
                  control_reason: str, control_scope: str, defect_type: str,
                  charged: bool | None) -> dict:
    submitted = submitted if isinstance(submitted, dict) else {}
    value = {
        "schema_version": RECEIPT_SCHEMA, "task_id": task, "run_id": run_id,
        "attempt": attempt,
        "proposal_sha256": submitted.get("proposal_sha256"),
        "task_pack_sha256": submitted.get("task_pack_sha256"),
        "holdout_sha256": holdout_sha256,
        # O1: hash of the public ciphertext only, never of the plaintext patch.
        "reference_cipher_sha256": reference_cipher_sha256,
        "route_phase": route_phase, "proposal_status": proposal_status,
        "control_status": control_status, "control_reason": control_reason,
        "control_scope": control_scope, "defect_type": defect_type,
        "charged": charged, "receipt_sha256": "0" * 64,
    }
    value["receipt_sha256"] = _receipt_digest(value)
    return value


def write_receipt(public: Path, value: dict) -> None:
    """Validate then replace atomically; an invalid receipt is a route error."""
    import os
    problems = validate_receipt(value)
    if problems:
        raise ValueError("CONTROL_RECEIPT_INVALID:" + ",".join(problems))
    target = Path(public) / RECEIPT_FILE
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(canonical_json_bytes(value) + b"\n")
    os.replace(temporary, target)


def load_reference_state(private: Path, task: str, holdout_sha256: str) -> tuple[str | None, str | None]:
    """(patch, None) or (None, REFERENCE_MISSING|REFERENCE_INVALID). Never PASS."""
    try:
        patch = load_reference(private, task, holdout_sha256)
    except (OSError, UnicodeError, ValueError):
        return None, "REFERENCE_INVALID"
    if patch is None:
        return None, "REFERENCE_MISSING"
    return patch, None


def reference_cipher_sha256(root: Path | None, task: str) -> str | None:
    """SHA-256 of the published ciphertext pilot/holdouts/<task>.reference.json.age
    in the trusted checkout, or None. Never derived from the decrypted patch."""
    import hashlib
    if root is None:
        return None
    try:
        path = Path(root) / reference_ref(task)
        if path.is_symlink() or not path.is_file():
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, ValueError):
        return None
