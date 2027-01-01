#!/usr/bin/env python3
"""S2 manual native runner. The vendor executes every visible and hidden gate.

No hidden-oracle result, command, receipt, or output is included in feedback.
Task ex6 is intentionally NOT registered here; Claude registers it after S2.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
# Direct script entrypoints and isolated dry-runs must resolve trusted package imports.
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))

from programming_agent_runner.hashutil import canonical_json_bytes, source_snapshot_sha256, strict_json_loads
from programming_agent_runner.worker_spec import parse_worker_task
from programming_agent_runner.worker_oracle import load_hidden_oracle, assert_hidden_oracle_external
from programming_agent_runner.worker_receipt import validate_worker_receipt
from programming_agent_runner.worker_patch import PatchValidationError, parse_patch_proposal, inspect_patch
from programming_agent_runner.verified_worker import run_verified_worker, validate_verified_worker_receipt
import programming_agent_runner.verified_worker as verified_module
import programming_agent_runner.worker_oracle as worker_oracle_module
from native_proposal_client import NativeProposalClient, read_proposal_envelope
from lot_preflight import check_task, LotBlocked
from holdout_age import holdout_ref
from pilot.orchestrator.request_lifecycle import require_task_open, RequestStateError
from pilot.config.project_config import storage_path, template_path_any_request, reuse_assessment_pattern
from pilot.worker_v08.worker_db_env import worker_database_environment, reset_disposable_database

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_SHA40 = re.compile(r"[0-9a-f]{40}\Z")
_TASK_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")

def proposal_path(task: str) -> Path:
    if not isinstance(task,str) or _TASK_ID.fullmatch(task) is None:
        raise ValueError("NATIVE_TASK_ID_INVALID")
    return Path("pilot/native_proposals") / (task + ".json")


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as target:
        target.write(canonical_json_bytes(value) + b"\n")


def load_registration(control: Path, task: str) -> tuple[dict, str]:
    proposal_path(task)
    path = storage_path("registrations_root", task + ".json", root=control)
    if not path.is_file() or path.is_symlink():
        raise ValueError("NATIVE_TASK_UNREGISTERED")
    obj = strict_json_loads(path.read_text(encoding="utf-8"))
    basic = {"task_spec", "holdout_sha256"}
    optional = {"holdout_ref", "composite"}
    metadata = {"template_path", "template_sha256"}
    keys = set(obj) if isinstance(obj, dict) else set()
    if (not isinstance(obj, dict)
            or not basic.issubset(keys)
            or not (keys - basic) <= optional | metadata
            or (("template_path" in keys) != ("template_sha256" in keys))):
        raise ValueError("NATIVE_TASK_REGISTRATION_INVALID")
    if "template_path" in obj:
        from pathlib import PurePosixPath
        rel = obj["template_path"]
        template_sha = obj["template_sha256"]
        if (not isinstance(rel, str)
                or re.fullmatch(
                    r"pilot/runs/req-[1-9][0-9]*/templates/[a-z][a-z0-9_-]{0,31}[.]task[.]json",
                    rel) is None
                or ".." in PurePosixPath(rel).parts
                or not isinstance(template_sha, str)
                or _SHA.fullmatch(template_sha) is None):
            raise ValueError("NATIVE_TASK_TEMPLATE_ATTESTATION_INVALID")
    if "composite" in obj:
        from pilot.orchestrator.composite_lot import check_record
        check_record(obj["composite"])      # CHG-1142
    if "holdout_ref" in obj:
        holdout_ref(task, obj["holdout_ref"])
    sha = obj["holdout_sha256"]
    if not isinstance(sha, str) or _SHA.fullmatch(sha) is None:
        raise ValueError("NATIVE_HOLDOUT_PIN_INVALID")
    spec = parse_worker_task(obj["task_spec"])
    if spec.max_attempts != 1 or not _SHA40.fullmatch(spec.base_head_sha):
        raise ValueError("NATIVE_TASK_SPEC_INVALID")
    return obj["task_spec"], sha


def registration_holdout_ref(control: Path, task: str) -> str | None:
    """Optional private locator; preserve legacy load_registration's two-tuple."""
    load_registration(control, task)
    file = storage_path("registrations_root", task + ".json", root=control)
    return strict_json_loads(file.read_text("utf-8")).get("holdout_ref")


def preflight(control: Path, task: str, output: Path, source: Path | None = None) -> None:
    require_task_open(task, root=control)
    obj, expected = load_registration(control, task)
    spec = parse_worker_task(obj)
    # Legacy ex6/ex7/ex8 registrations are byte-identical and predated CP1.3.
    # New tasks must satisfy their general lot size/handoff gate before they
    # can reach the Worker executor.
    if task not in {"ex6", "ex7", "ex8"}:
        try:
            # CHG-1142: a remote lot's base is in its composed workspace.
            check_task(control if source is None else source, {"task_spec": obj})
        except LotBlocked as exc:
            raise ValueError("NATIVE_LOT_PREFLIGHT_BLOCKED:" + str(exc)) from exc
    # Do not publish the hidden oracle hash in a model-visible task pack.
    with output.open("a", encoding="utf-8") as f:
        f.write(f"base_sha={spec.base_head_sha}\n")
        f.write(f"holdout_sha256={expected}\n")
        ref = registration_holdout_ref(control, task)
        if ref is not None:
            f.write(f"holdout_ref={ref}\n")


def _visible_feedback(visible: dict | None, attempt: int) -> dict:
    commands = []
    if isinstance(visible, dict):
        for row in visible.get("attempts", []):
            for item in row.get("acceptance", []):
                # Intentionally only visible acceptance, never hidden oracle.
                commands.append({
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "reason": item.get("reason"),
                    "returncode": item.get("returncode"),
                    "stdout_excerpt": item.get("stdout_excerpt"),
                    "stderr_excerpt": item.get("stderr_excerpt"),
                })
    return {"schema_version": "LF_NATIVE_VISIBLE_FEEDBACK_V1",
            "attempt": attempt, "kind": "VISIBLE_ACCEPTANCE_ONLY",
            "commands": commands}


def _proof(proposal: dict, task: str, attempt: int, run_id: int) -> dict:
    return {"task_id": task, "attempt": attempt,
            "task_pack_sha256": proposal["task_pack_sha256"], "run_id": run_id}


ATTEMPT_AUTHOR_FILE = "attempt-author.json"
ATTEMPT_AUTHOR_SCHEMA = "LF_NATIVE_ATTEMPT_AUTHOR_V1"


def _attempt_author(proposal: dict, task: str, attempt: int, run_id: int) -> dict:
    return {"schema_version": ATTEMPT_AUTHOR_SCHEMA, "task_id": task, "attempt": attempt,
            "run_id": run_id, "author": proposal["author"]}


def execute_recorded(control: Path, source: Path, proposal_checkout: Path,
                     private: Path, task: str, attempt: int, run_id: int,
                     *, route_retry: bool = False, proposal_sha: str | None = None) -> bool:
    """S1 wrapper: a refusal before the attempt proof still leaves an honest,
    uncharged control receipt naming the stage that refused."""
    stage = {"phase": "INFRAESTRUCTURA", "submitted": None, "sha": None}
    try:
        return execute(control, source, proposal_checkout, private, task, attempt,
                       run_id, route_retry=route_retry, proposal_sha=proposal_sha,
                       stage=stage)
    except Exception:
        # S2 R1 B1: an error never leaves a reusable private decision.
        try:
            from native_s2_signal import discard_hidden_quietly
            discard_hidden_quietly(private)
        except Exception:
            pass
        # B2: the secondary write never replaces the original exception, and a
        # refusal before the attempt is never confused with a later control
        # verdict: after NO_ATTEMPT(EXAMINER_CONTROL) the receipt is left as is
        # and the reconciliation step settles it from the evidence.
        try:
            _pre_attempt_receipt(private / "public", task, run_id, attempt, stage)
        except Exception:
            pass
        raise


def _pre_attempt_receipt(public: Path, task: str, run_id: int, attempt: int,
                         stage: dict) -> None:
    if not public.is_dir() or (public / "attempt-proof.json").exists():
        return
    marker = public / "no-attempt.json"
    if marker.is_file() and not marker.is_symlink():
        try:
            reason = strict_json_loads(marker.read_text("utf-8")).get("reason")
        except (OSError, ValueError, AttributeError):
            reason = None
        if reason != "PRE_ATTEMPT":
            return
    _control_receipt(public, task, run_id, attempt, stage.get("submitted"), stage.get("sha"),
                     phase=stage.get("phase", "INFRAESTRUCTURA"),
                     proposal_status="NOT_EVALUATED", control_status="NOT_RUN",
                     control_reason="PRE_ATTEMPT", defect="INDETERMINADO", charged=False)


def execute(control: Path, source: Path, proposal_checkout: Path,
            private: Path, task: str, attempt: int, run_id: int,
            *, route_retry: bool = False, proposal_sha: str | None = None,
            stage: dict | None = None) -> bool:
    stage = stage if stage is not None else {}
    public = private / "public"
    public.mkdir(parents=True, exist_ok=True)
    # S2 R1 B1: no previous private decision survives into this run.
    from native_s2_signal import discard_hidden_quietly, HiddenCapture, prepare, census, finalize
    s2_clean_start = discard_hidden_quietly(private)
    # This marker is written by trusted runner code before any possibility of
    # spending an attempt. The proof replaces it immediately before acceptance.
    # Either artifact is tied to this Actions run by its immutable job archive.
    no_attempt = public / "no-attempt.json"
    _write(no_attempt, {"schema_version": "LF_NATIVE_NO_ATTEMPT_V1",
                        "task_id": task, "run_id": run_id, "attempt": attempt,
                        "reason": "PRE_ATTEMPT"})
    # S1: a receipt exists from the first moment; later stages replace it. A
    # run cut short (timeout, crash) keeps the last honest state.
    _control_receipt(public, task, run_id, attempt, None, None,
                     phase="NINGUNA", proposal_status="NOT_EVALUATED",
                     control_status="INDETERMINADO", control_reason="NOT_STARTED",
                     defect="INDETERMINADO", charged=False)
    stage["phase"] = "INFRAESTRUCTURA"
    raw_task, expected_sha = load_registration(control, task)
    stage["sha"] = expected_sha
    spec = replace(parse_worker_task(raw_task), max_attempts=1)
    proposal_file = proposal_checkout / proposal_path(task)
    # Read only this fixed proposal path from the untrusted checkout.
    stage["phase"] = "PREVALIDACION"
    # CHG-1028: the author must be the lot's assigned programmer (main, never
    # proposal data). No assignment file: GPT_NATIVE, as before.
    from pilot.orchestrator.programmer_assignment import assigned_author
    submitted = read_proposal_envelope(proposal_file)
    if submitted.get("author", "GPT_NATIVE") != assigned_author(task, root=control):
        from programming_agent_runner.model_client import ModelError
        raise ModelError("NATIVE_AUTHOR_MISMATCH")
    stage["submitted"] = submitted
    stage["phase"] = "INFRAESTRUCTURA"
    _write(public / "cost.json", {
        "schema_version": "LF_NATIVE_INCREMENTAL_API_COST_V1",
        "cost_scope": "incremental_api",
        "real_api_usage": False, "api_calls": 0, "total_usd": 0,
        "subscription_cost": "NOT_EVALUATED",
        "tokens": "NOT_REPORTED",
    })
    _write(public / "feedback.json", _visible_feedback(None, attempt))
    if source.resolve() == control.resolve() or private.resolve().is_relative_to(source.resolve()):
        raise ValueError("NATIVE_WORKSPACE_BOUNDARY_INVALID")
    if (spec.base_head_sha != _git_head(source) or
        spec.source_snapshot_sha256 != source_snapshot_sha256(source)):
        raise ValueError("NATIVE_BASE_OR_SOURCE_SNAPSHOT_DRIFT")
    oracle_path = private / "holdout.oracle.json"
    if oracle_path.is_symlink() or not oracle_path.is_file():
        raise ValueError("NATIVE_HOLDOUT_NOT_LOADED")
    oracle = load_hidden_oracle(oracle_path, expected_sha)
    assert_hidden_oracle_external(source, oracle)
    # Check the proposal using the vendored schema/scope before consuming an attempt.
    stage["phase"] = "PREVALIDACION"
    proposal_patch_size(submitted["proposal"], spec)
    proposal = parse_patch_proposal(submitted["proposal"], spec)
    facts = inspect_patch(proposal, spec)
    # CHG-1202: a proposal that leaves main with a file next to a folder the
    # Worker lists in another order is refused here, before the attempt is
    # charged: once on main it would make the Worker refuse every task.
    proposal_path_order(source, facts)
    stage["phase"] = "INFRAESTRUCTURA"
    # The trusted lifecycle step authorizes this job immediately before execute.
    # Do not read GitHub state here: acceptance commands run in this token-free step.
    # A failed database preparation is a route failure, not a spent attempt.
    reset_disposable_database()
    _write(public / "attempt-proof.json", _proof(submitted, task, attempt, run_id))
    # CHG-1028: who wrote this charged attempt, apart from the proof (whose
    # shape native_attempt_guard reads); artifact native-attempt-author. Only
    # for a programmer other than GPT: a GPT run leaves the same files as before.
    if submitted.get("author", "GPT_NATIVE") != "GPT_NATIVE":
        _write(public / ATTEMPT_AUTHOR_FILE, _attempt_author(submitted, task, attempt, run_id))
    no_attempt.unlink()
    _control_receipt(public, task, run_id, attempt, submitted, expected_sha,
                     phase="NINGUNA", proposal_status="NOT_EVALUATED",
                     control_status="INDETERMINADO", control_reason="IN_PROGRESS",
                     defect="INDETERMINADO", charged=True)
    # T7 duplicate detection is a trusted pre-acceptance gate, after the
    # attempt proof has been emitted: a rejection is a spent FAIL, never PASS.
    # Legacy registrations without a reuse assessment remain untouched.
    applies, component = _reuse_gate(source, raw_task, proposal.patch)
    if applies:
        if component is not None:
            (public / "feedback.json").unlink()
            feedback = _visible_feedback({"attempts":[{"acceptance":[{
                "name":"reuse-component-guard", "status":"FAIL",
                "reason":component, "returncode":1,
                "stdout_excerpt":"", "stderr_excerpt":""}]}]}, attempt)
            _write(public / "feedback.json", feedback)
            _write(public / "status.json", {
                "feedback_sha256": hashlib.sha256(canonical_json_bytes(feedback)).hexdigest(),
                "schema_version":"LF_NATIVE_RESULT_SUMMARY_V1",
                "task_id":task, "attempt":attempt,
                "proposal_sha256":submitted["proposal_sha256"],
                "task_pack_sha256":submitted["task_pack_sha256"],
                "status":"FAIL", "authority":"REAL_SANDBOX_UNAUTHENTICATED",
                "production_authority":False,"receipt_authenticated":False,
            })
            _gate_control("T7", source, control, raw_task, private, public, task,
                          run_id, attempt, expected_sha, submitted, feedback)
            return False
    # T8: a failed deterministic standard is a spent, visible FAIL. The
    # examiner's oracle is not inspected or reflected in this report.
    rule_receipts = _rule_receipts(raw_task, task)
    if rule_receipts:
        gate, table = _rule_gate(source, control, raw_task, task, proposal.patch)
        _write(public / "lf-rule-report.json", {
            "schema_version":"T8_RULE_REPORT_V1",
            "status":gate["status"], "rules":table,
            "violations":gate["violations"]})
        if gate["status"] != "PASS":
            (public / "feedback.json").unlink()
            visible = {"attempts":[{"acceptance":[{
                "name":v["rule_id"], "status":"FAIL", "reason":v["code"],
                "returncode":1, "stdout_excerpt":"", "stderr_excerpt":""}
                for v in gate["violations"]]}]}
            feedback = _visible_feedback(visible, attempt)
            _write(public / "feedback.json", feedback)
            _write(public / "status.json", {
                "schema_version":"LF_NATIVE_RESULT_SUMMARY_V1",
                "task_id":task, "attempt":attempt,
                "proposal_sha256":submitted["proposal_sha256"],
                "task_pack_sha256":submitted["task_pack_sha256"],
                "feedback_sha256":hashlib.sha256(canonical_json_bytes(feedback)).hexdigest(),
                "status":"FAIL", "authority":"REAL_SANDBOX_UNAUTHENTICATED",
                "production_authority":False, "receipt_authenticated":False})
            _gate_control("T8", source, control, raw_task, private, public, task,
                          run_id, attempt, expected_sha, submitted, feedback)
            return False
    compatibility = None
    if route_retry:
        from native_route_defect import verified_migration
        registration = strict_json_loads(storage_path("registrations_root", task + ".json", root=control).read_text("utf-8"))
        compatibility = verified_migration(control, task, registration,
                                           proposal_sha=proposal_sha)
        if compatibility is None or attempt != 1:
            raise ValueError("NATIVE_ROUTE_RETRY_MIGRATION_UNVERIFIED")
    client = NativeProposalClient(proposal_file, compatibility=compatibility,
                                  author=submitted.get("author", "GPT_NATIVE"))
    seen = []
    original = verified_module.run_worker

    def collect(*args, **kwargs):
        result = original(*args, **kwargs)
        if validate_worker_receipt(result.receipt, result.patch):
            raise ValueError("NATIVE_VISIBLE_RECEIPT_INVALID")
        seen.append(result.receipt)
        return result

    # S2 (CHG-0729): capture only status/reason/returncode of the hidden
    # oracle of THIS proposal call (worker_oracle's own import; the visible
    # commands use worker.py's import and are not touched). The exam runs once
    # and its original result goes back to the vendor unchanged.
    # R1 B1: the private map, the delivered obligations and a process census
    # are taken here, BEFORE any candidate code runs, and kept in memory.
    try:
        s2_state = (prepare(control=control, source=source, private=private, task=task,
                            expected_sha=expected_sha, raw_task=raw_task, oracle=oracle)
                    if s2_clean_start else None)
    except Exception:
        s2_state = None
    capture = HiddenCapture(worker_oracle_module.run_acceptance_suite)
    with worker_database_environment(task), patch.object(
            verified_module, "run_worker", side_effect=collect), patch.object(
            worker_oracle_module, "run_acceptance_suite", side_effect=capture):
        outcome = run_verified_worker(source, spec, client, oracle, work_parent=private)
    if s2_state is not None:
        s2_state["after_proposal"] = census()
    if validate_verified_worker_receipt(outcome.receipt, outcome.patch):
        raise ValueError("NATIVE_VERIFIED_RECEIPT_INVALID")
    visible = seen[0] if seen else None
    if rule_receipts:
        from lf_rule_gate import verified_visible_commands
        report_file = public / "lf-rule-report.json"
        report = strict_json_loads(report_file.read_text("utf-8"))
        report["rules"] = verified_visible_commands(
            report["rules"], visible, raw_task["acceptance_commands"])
        report_file.write_bytes(canonical_json_bytes(report) + b"\n")
    (public / "feedback.json").unlink()
    feedback = _visible_feedback(visible, attempt)
    _write(public / "feedback.json", feedback)
    feedback_sha256 = hashlib.sha256(canonical_json_bytes(feedback)).hexdigest()
    _write(public / "status.json", {
        "feedback_sha256": feedback_sha256,
        "schema_version": "LF_NATIVE_RESULT_SUMMARY_V1",
        "task_id": task, "attempt": attempt,
        "proposal_sha256": submitted["proposal_sha256"],
        "task_pack_sha256": submitted["task_pack_sha256"],
        "status": outcome.receipt["status"],
        "authority": "REAL_SANDBOX_UNAUTHENTICATED",
        "production_authority": False,
        "receipt_authenticated": False,
    })
    if outcome.receipt["status"] != "PASS":
        _examiner_control(source, spec, oracle, private, public, task, run_id,
                          expected_sha, attempt, visible, submitted,
                          outcome=outcome.receipt, control=control)
        # R1 B1: decision only after the reference control, from memory,
        # and only with a clean process census. Errors leave no decision.
        try:
            finalize(s2_state, private=private, public=public, task=task, run_id=run_id,
                     attempt=attempt, expected_sha=expected_sha, receipt=outcome.receipt,
                     calls=capture.calls, fails=capture.fails)
        except Exception:
            discard_hidden_quietly(private)
        # CHG-0964: last, after every existing step of a failed attempt, so it
        # can neither delay nor change them: the formatter's whole diff on the
        # proposal's own patch when a visible format check failed.
        _format_fix(source, spec, proposal, visible, private, public)
        return False
    if not outcome.patch:
        raise ValueError("NATIVE_EMPTY_PASS_PATCH")
    _control_receipt(public, task, run_id, attempt, submitted, expected_sha,
                     phase="NINGUNA", proposal_status="PASS", control_status="NOT_RUN",
                     control_reason="PROPOSAL_PASSED", defect="NINGUNO", charged=True)
    with (public / "worker.patch").open("xb") as target:
        target.write(outcome.patch.encode("utf-8"))
    return True


# CHG-0964: the attempt's formatter run is bounded below the registered check
# timeout, so the 35-minute Worker step keeps its margin.
FORMAT_FIX_TIMEOUT_SECONDS = 240


def _format_fix(source: Path, spec, proposal, visible: dict | None,
                private: Path, public: Path) -> None:
    """Write public/format-fix.json (+ .diff) when a visible format check failed.

    Never raises and never touches feedback.json, status.json or the receipts."""
    try:
        import native_format_fix
        failed = native_format_fix.violation_names(
            item for row in (visible or {}).get("attempts", [])
            for item in row.get("acceptance", []))
        if not native_format_fix.failed_format_commands(spec, failed):
            return
        facts = inspect_patch(proposal, spec)
        report = native_format_fix.build(
            source, spec, proposal, facts, failed, private,
            timeout_cap=FORMAT_FIX_TIMEOUT_SECONDS)
        native_format_fix.write(public, report)
    except Exception:
        pass


def _control_receipt(public, task, run_id, attempt, submitted, holdout_sha, *,
                     phase, proposal_status, control_status, control_reason,
                     scope="NONE", cipher_sha=None, defect=None, charged=None,
                     infra_like=False) -> None:
    """S1: write the sanitized public control receipt (closed schema)."""
    from native_exam_control import build_receipt, write_receipt, classify
    if defect is None or charged is None:
        defect, charged = classify(phase, control_status, control_reason,
                                   infra_like=infra_like)
    write_receipt(public, build_receipt(
        task=task, run_id=run_id, attempt=attempt, submitted=submitted,
        holdout_sha256=holdout_sha, reference_cipher_sha256=cipher_sha, route_phase=phase,
        proposal_status=proposal_status, control_status=control_status,
        control_reason=control_reason, control_scope=scope, defect_type=defect,
        charged=charged))


# CHG-1203: the lot's patch budget, checked by the route before the Worker's
# own check (worker_patch: "proposal patch exceeds max_patch_bytes", same
# bytes, same limit), so the refusal names both numbers. Never charged: the
# programmer's precheck and the submission both run it in PREVALIDACION.
PATCH_SIZE_CODE = "PARCHE_EXCEDE_TOPE"


def patch_size_text(size: int, limit: int) -> str:
    return (f"{PATCH_SIZE_CODE}:{size}:{limit} el parche pesa {size} bytes y el tope del lote "
            f"(max_patch_bytes) es {limit}: quita lo que no exige la tarea (comentarios, "
            "archivos o cambios de formato de más); si aun así no cabe, avisa: es de la ruta.")


def proposal_patch_size(value, spec) -> None:
    """CHG-1203: raises PatchValidationError(PARCHE_EXCEDE_TOPE:<bytes>:<limit> ...)
    when the proposal's patch (UTF-8 bytes, as the Worker counts them) is
    over the lot's max_patch_bytes. Anything else is left to the Worker."""
    patch = value.get("patch") if isinstance(value, dict) else None
    limit = getattr(spec, "max_patch_bytes", None)
    if not isinstance(patch, str) or type(limit) is not int:
        return
    try:
        size = len(patch.encode("utf-8"))
    except UnicodeEncodeError:
        return
    if size > limit:
        raise PatchValidationError(patch_size_text(size, limit))


def proposal_path_order(source: Path, facts) -> None:
    """CHG-1202: the source with the proposal's paths written (and its deleted
    paths gone) sorts the same as text and as the Worker's folder walk.
    Raises PatchValidationError(ORDEN_RUTAS_INCOMPATIBLE:...) otherwise."""
    from path_order import PathOrderConflict, check_tree
    try:
        check_tree(source, add=facts.changed_paths, remove=facts.deleted_paths)
    except PathOrderConflict as exc:
        raise PatchValidationError(str(exc)) from None


def _reuse_gate(source: Path, raw_task: dict, patch_text: str) -> tuple[bool, str | None]:
    """T7 gate on one patch: (applies, None on PASS | public failure text).

    Same decision and failure text the proposal always had (extracted, not
    changed). Legacy registrations without a reuse assessment do not apply."""
    # CHG-1021: the report listed in the context, or the one the lot's view
    # (reutilizacion_lote.json) was cut from; the gate always reads it whole.
    from reuse_view import report_refs, ReuseViewInvalid
    try:
        reports = report_refs(raw_task.get("context_path_patterns", []), source)
    except ReuseViewInvalid:
        return True, "REUTILIZACION_INDETERMINADA"
    if not reports:
        return False, None
    from reuse_guard import check as check_reuse, DuplicateComponent
    try:
        if len(reports) != 1:
            raise DuplicateComponent("REUTILIZACION_INDETERMINADA")
        source_report = source / reports[0]
        if source_report.is_symlink() or not source_report.is_file():
            raise DuplicateComponent("REUTILIZACION_INDETERMINADA")
        document = strict_json_loads(source_report.read_text("utf-8"))
        if (document.get("schema_version") != "T7_REUSE_ASSESSMENT_V1"
                or not isinstance(document.get("obligations"), list)):
            raise DuplicateComponent("REUTILIZACION_INDETERMINADA")
        reuse_context = []
        for row in document["obligations"]:
            if not isinstance(row, dict) or not isinstance(row.get("reuse_context"), list):
                raise DuplicateComponent("REUTILIZACION_INDETERMINADA")
            for ref in row["reuse_context"]:
                if isinstance(ref, dict) and ref.get("path") in raw_task.get("context_path_patterns", []):
                    reuse_context.append(ref)
        # CHG-0913: same criterion as the registration for a reused file an
        # earlier lot of this request changed (attested integration only).
        check_reuse(source, patch_text, reuse_context,
                    writable=raw_task.get("write_path_patterns", []),
                    evidence_report=reports[0])
    except (DuplicateComponent, OSError, ValueError, KeyError) as exc:
        code = str(exc).split(":", 1)[0]
        if code not in ("DUPLICA_COMPONENTE_EXISTENTE", "REUTILIZACION_INDETERMINADA"):
            code = "REUTILIZACION_INDETERMINADA"
        return True, (str(exc)[:500] if code == "DUPLICA_COMPONENTE_EXISTENTE" else code)
    return True, None


def _rule_receipts(raw_task: dict, task: str) -> list[str]:
    return [p for p in raw_task.get("context_path_patterns", [])
            if p == f".lf/worker-context/{task}/lf_rules.receipt.json"]


def _rule_gate(source: Path, control: Path, raw_task: dict, task: str,
               patch_text: str) -> tuple[dict, list]:
    """T8 gate on one patch: (gate report, coverage table). Extracted, unchanged."""
    from lf_rule_gate import evaluate, coverage, RuleGateBlocked
    try:
        manifest_path = source / _rule_receipts(raw_task, task)[0]
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise RuleGateBlocked("LF_RULE_CONTEXT_MISSING")
        manifest = strict_json_loads(manifest_path.read_text("utf-8"))
        if manifest.get("schema_version") not in (None, "T8_LF_RULE_CONTEXT_V1"):
            raise RuleGateBlocked("LF_RULE_CONTEXT_INVALID")
        gate = evaluate(patch_text, manifest["rule_ids"], root=control)
        table = coverage(gate)
    except (RuleGateBlocked, ValueError, KeyError, TypeError, OSError, IndexError):
        gate = {"status":"FAIL", "violations":[{
            "rule_id":"LF_RULE_CONTEXT", "code":"LF_RULE_CONTEXT_INVALID",
            "path":"context"}]}
        table = []
    return gate, table


def _not_charged(public, task, run_id, attempt, expected_sha, control_status,
                 feedback, submitted) -> None:
    """Existing T40 capa 2 outcome: the examiner's reference fails the same
    route, so the attempt is not charged (NO_ATTEMPT EXAMINER_CONTROL)."""
    from native_exam_control import defect_record, feedback_line, write_json
    proof = public / "attempt-proof.json"
    if proof.is_file() and not proof.is_symlink():
        proof.unlink()  # no proof artifact: the run is not an attempt
    _write(public / "no-attempt.json", {
        "schema_version": "LF_NATIVE_NO_ATTEMPT_V1",
        "task_id": task, "run_id": run_id, "attempt": attempt,
        "reason": "EXAMINER_CONTROL"})
    write_json(public / "examiner-control.json",
               defect_record(task, run_id, expected_sha, {"status": control_status}))
    feedback["commands"].append(feedback_line())
    for name in ("feedback.json", "status.json"):
        if (public / name).is_file():
            (public / name).unlink()
    _write(public / "feedback.json", feedback)
    _write(public / "status.json", {
        "feedback_sha256": hashlib.sha256(canonical_json_bytes(feedback)).hexdigest(),
        "schema_version": "LF_NATIVE_RESULT_SUMMARY_V1",
        "task_id": task, "attempt": attempt,
        "proposal_sha256": submitted["proposal_sha256"],
        "task_pack_sha256": submitted["task_pack_sha256"],
        "status": "BLOCKED", "authority": "REAL_SANDBOX_UNAUTHENTICATED",
        "production_authority": False, "receipt_authenticated": False,
    })


def _gate_control(kind, source, control, raw_task, private, public, task, run_id,
                  attempt, expected_sha, submitted, feedback) -> bool:
    """S1: the proposal was rejected by T7/T8 before acceptance. Apply the same
    deterministic gate to the examiner's reference (no Worker, no oracle). If
    the reference fails it too, the defect is the gate's or the exam's and the
    attempt is not charged; otherwise it stays charged. True = not charged."""
    from native_exam_control import load_reference_state, classify, reference_cipher_sha256
    reference, missing = load_reference_state(private, task, expected_sha)
    if reference is None:
        _control_receipt(public, task, run_id, attempt, submitted, expected_sha,
                         phase=kind, proposal_status="FAIL", control_status="NOT_RUN",
                         control_reason=missing,
                         cipher_sha=reference_cipher_sha256(control, task))
        return False
    try:
        if kind == "T7":
            applies, failure = _reuse_gate(source, raw_task, reference)
            passed = applies and failure is None
        else:
            gate, _ = _rule_gate(source, control, raw_task, task, reference)
            passed = gate.get("status") == "PASS"
    except Exception:
        status, reason = "ERROR", "CONTROL_ERROR"
    else:
        status = "PASS" if passed else "FAIL"
        reason = "REFERENCE_GATE_PASSED" if passed else "REFERENCE_GATE_FAILED"
    defect, charged = classify(kind, status, reason)
    if not charged:
        _not_charged(public, task, run_id, attempt, expected_sha, status,
                     feedback, submitted)
    _control_receipt(public, task, run_id, attempt, submitted, expected_sha,
                     phase=kind, proposal_status="FAIL", control_status=status,
                     control_reason=reason, scope="GATES",
                     cipher_sha=reference_cipher_sha256(control, task),
                     defect=defect, charged=charged)
    return not charged


def _proposal_phase(outcome: dict | None, visible: dict | None) -> tuple[str, str, bool]:
    """(route_phase, proposal_status, infra_like) from the vendor receipts.
    Uses only status/reason codes; never hidden counts or result_sha256."""
    from native_exam_control import INFRA_LIKE_VISIBLE_REASONS
    outcome = outcome if isinstance(outcome, dict) else {}
    status = outcome.get("status")
    proposal_status = status if status in ("PASS", "FAIL", "BLOCKED") else "NOT_EVALUATED"
    reason = str(outcome.get("reason") or "")
    if reason.startswith("VISIBLE_"):
        attempts = visible.get("attempts") if isinstance(visible, dict) else None
        last = attempts[-1] if isinstance(attempts, list) and attempts else {}
        last = last if isinstance(last, dict) else {}
        acceptance = last.get("acceptance") if isinstance(last.get("acceptance"), list) else []
        failed = [str(a.get("reason") or "") for a in acceptance
                  if isinstance(a, dict) and a.get("status") != "PASS"]
        if not acceptance and str(last.get("proposal_reason") or "").startswith(
                ("PATCH_REJECTED", "PROPOSAL_")):
            return "PREVALIDACION", proposal_status, False
        if (status == "BLOCKED" or not acceptance
                or any(r.startswith("COMMAND_START_FAILED") for r in failed)):
            return "INFRAESTRUCTURA", proposal_status, True
        return "VISIBLE", proposal_status, any(r in INFRA_LIKE_VISIBLE_REASONS for r in failed)
    hidden = outcome.get("hidden_oracle") if isinstance(outcome.get("hidden_oracle"), dict) else {}
    if hidden.get("status") == "FAIL":
        return "OCULTO", proposal_status, False
    if hidden.get("status") == "BLOCKED":
        return "OCULTO", proposal_status, True
    return "INFRAESTRUCTURA", proposal_status, True


def _examiner_control(source, spec, oracle, private, public, task, run_id,
                      expected_sha, attempt, visible, submitted, *, outcome=None,
                      control=None) -> bool:
    """T40 capa 2: the constructor's proposal did not pass. Run the examiner's
    reference through the same Worker; if it does not pass either, the defect
    is the examiner's or the route's and this attempt is not charged.

    S1: every outcome writes the control receipt. A missing/invalid reference
    is never PASS and stays charged (INDETERMINADO). An error of the control
    itself stays uncharged as in CHG-0199 (INDETERMINADO, or
    DEFECTO_INFRAESTRUCTURA for CONTROL_INFRA_DB_RESET). True = not charged."""
    from native_exam_control import (load_reference_state, run_reference,
                                     control_fields, classify, reference_cipher_sha256)
    phase, proposal_status, infra_like = _proposal_phase(outcome, visible)
    cipher_sha = reference_cipher_sha256(control, task)
    patch_text, missing = load_reference_state(private, task, expected_sha)
    if patch_text is None:
        _control_receipt(public, task, run_id, attempt, submitted, expected_sha,
                         phase=phase, proposal_status=proposal_status,
                         control_status="NOT_RUN", control_reason=missing,
                         cipher_sha=cipher_sha, infra_like=infra_like)
        return False
    result = run_reference(source, spec, oracle, patch_text, private / "control",
                           detail=False)
    control_status, control_reason = control_fields(result)
    defect, charged = classify(phase, control_status, control_reason, infra_like=infra_like)
    if not charged:
        _not_charged(public, task, run_id, attempt, expected_sha, result.get("status"),
                     _visible_feedback(visible, attempt), submitted)
    _control_receipt(public, task, run_id, attempt, submitted, expected_sha,
                     phase=phase, proposal_status=proposal_status,
                     control_status=control_status, control_reason=control_reason,
                     scope="WORKER", cipher_sha=cipher_sha, defect=defect, charged=charged)
    return not charged


def _git_head(source: Path) -> str:
    import subprocess
    return subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"],
                                   text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("preflight", "execute", "dry-run-reuse", "dry-run-lf-rules"))
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--proposal", type=Path)
    parser.add_argument("--private", type=Path)
    parser.add_argument("--task", required=True)
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--route-retry", action="store_true")
    parser.add_argument("--proposal-sha")
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--reuse-context", type=Path)
    parser.add_argument("--rule-receipt", type=Path)
    a = parser.parse_args()
    if a.phase == "dry-run-lf-rules":
        # Same trusted gate, without model, hidden oracle or paid attempt.
        from lf_rule_gate import evaluate, coverage, RuleGateBlocked
        try:
            if not a.proposal or not a.rule_receipt:
                raise RuleGateBlocked("LF_RULE_CONTEXT_MISSING")
            proposal = strict_json_loads(a.proposal.read_text("utf-8"))
            receipt = strict_json_loads(a.rule_receipt.read_text("utf-8"))
            if (not isinstance(proposal, dict)
                    or set(proposal) != {"schema_version", "summary", "patch", "changed_paths"}
                    or proposal.get("schema_version") != 1
                    or not isinstance(proposal.get("patch"), str)):
                raise RuleGateBlocked("LF_PATCH_INVALID")
            result = evaluate(proposal["patch"], receipt["rule_ids"], root=a.control)
            print(json.dumps({"result": result, "coverage": coverage(result)},
                             sort_keys=True))
            if result["status"] != "PASS":
                print("NATIVE_LF_RULE_DRY_RUN_BLOCKED:" +
                      ",".join(sorted({v["code"] for v in result["violations"]})),
                      file=sys.stderr)
                raise SystemExit(1)
            return
        except (RuleGateBlocked, OSError, ValueError, KeyError, TypeError) as exc:
            print("NATIVE_LF_RULE_DRY_RUN_BLOCKED:LF_RULE_CONTEXT_INVALID",
                  file=sys.stderr)
            raise SystemExit(1)
    if a.phase == "dry-run-reuse":
        # Explicit offline rehearsal; no vendor invocation, no model, no
        # hidden oracle, no native PASS receipt and no attempt registration.
        from reuse_guard import check as check_reuse, DuplicateComponent
        try:
            if not a.source or not a.proposal or not a.reuse_context:
                raise DuplicateComponent("REUTILIZACION_INDETERMINADA")
            candidate = strict_json_loads(a.proposal.read_text("utf-8"))
            if (not isinstance(candidate, dict)
                    or set(candidate) != {"schema_version", "summary", "patch", "changed_paths"}
                    or candidate["schema_version"] != 1
                    or not isinstance(candidate["patch"], str)
                    or not isinstance(candidate["changed_paths"], list)):
                raise DuplicateComponent("REUTILIZACION_INDETERMINADA")
            context = strict_json_loads(a.reuse_context.read_text("utf-8"))
            check_reuse(a.source, candidate["patch"], context)
        except (DuplicateComponent, OSError, ValueError, KeyError) as exc:
            reason = str(exc)
            code = reason.split(":", 1)[0]
            if code not in ("DUPLICA_COMPONENTE_EXISTENTE", "REUTILIZACION_INDETERMINADA"):
                code = "REUTILIZACION_INDETERMINADA"
            print("NATIVE_REUSE_DRY_RUN_BLOCKED:" + (
                reason[:500] if code == "DUPLICA_COMPONENTE_EXISTENTE" else code),
                file=sys.stderr)
            raise SystemExit(1)
        print("NATIVE_REUSE_DRY_RUN_PASS_UNAUTHENTICATED")
        return
    try:
        if a.phase == "preflight":
            preflight(a.control, a.task, a.github_output, a.source)
        else:
            # CHG-1322: set only for a lot of a product in another repository,
            # whose code never runs as the account that can reach the key.
            from pilot.config.project_config import ACTIVE_PROJECT_ENV
            from pilot.worker_v08 import product_isolation
            if os.environ.get(ACTIVE_PROJECT_ENV) and not product_isolation.inside():
                raise ValueError("NATIVE_PRODUCT_NOT_ISOLATED")
            if not execute_recorded(a.control, a.source, a.proposal, a.private,
                           a.task, a.attempt, a.run_id,
                           route_retry=a.route_retry, proposal_sha=a.proposal_sha):
                raise ValueError("NATIVE_VERIFIED_NONPASS")
    except RequestStateError as exc:
        # Machine-readable lifecycle refusal; no attempt proof or feedback.
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
    except Exception:
        # No exception messages: they may contain untrusted stdout or secrets.
        print("NATIVE_RUN_BLOCKED_OR_FAILED", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
