"""S1 (CHG-0705): sanitized receipt of the positive control on every path,
route phase, conservative defect type and charging reconciled with the
existing T40 capa 2 / NO_ATTEMPT(EXAMINER_CONTROL) mechanism."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

import native_exam_control as c  # noqa: E402
import native_run  # noqa: E402
import exam_rehearsal  # noqa: E402
import native_control_reconcile as rec  # noqa: E402

SHA = "a" * 64
SUBMITTED = {"proposal_sha256": "c" * 64, "task_pack_sha256": "d" * 64}
TASK = "req9backend2"


def _public(tmp_path):
    public = tmp_path / "public"
    public.mkdir()
    (public / "attempt-proof.json").write_text("{}")
    (public / "feedback.json").write_text(json.dumps(native_run._visible_feedback(None, 2)))
    (public / "status.json").write_text("{}")
    return public


def _receipt(public):
    value = json.loads((public / c.RECEIPT_FILE).read_text())
    assert c.validate_receipt(value) == []
    return value


def _visible(*reasons, status="FAIL"):
    return {"status": status, "attempts": [{"acceptance": [
        {"name": f"cmd{i}", "status": "FAIL", "reason": r, "returncode": 1,
         "stdout_excerpt": "secret-ish output", "stderr_excerpt": "x"}
        for i, r in enumerate(reasons)]}]}


VISIBLE_FAIL = {"status": "FAIL", "reason": "VISIBLE_MAX_ATTEMPTS_EXHAUSTED",
                "hidden_oracle": {"status": "NOT_RUN"}}
HIDDEN_FAIL = {"status": "FAIL", "reason": "HIDDEN_ORACLE_FAILED",
               "hidden_oracle": {"status": "FAIL", "reason": "HIDDEN_ORACLE_FAILED",
                                 "passed_count": 0, "result_sha256": "e" * 64}}


def _control(tmp_path, monkeypatch, public, *, reference="patch", result=None,
             outcome=VISIBLE_FAIL, visible=None, seen=None):
    if isinstance(reference, Exception):
        def load(p, t, s):
            raise reference
        monkeypatch.setattr(c, "load_reference", load)
    else:
        monkeypatch.setattr(c, "load_reference", lambda p, t, s: reference)

    def run(source, spec, oracle, patch, work, **kwargs):
        if seen is not None:
            seen.append(kwargs)
        return result
    monkeypatch.setattr(c, "run_reference", run)
    return native_run._examiner_control(tmp_path, None, None, tmp_path, public, TASK, 7,
                                        SHA, 2, visible if visible is not None else _visible("EXIT_NONZERO"),
                                        SUBMITTED, outcome=outcome)


# --- schema -----------------------------------------------------------------

def _valid():
    return c.build_receipt(task=TASK, run_id=7, attempt=2, submitted=SUBMITTED,
                           holdout_sha256=SHA, reference_cipher_sha256="f" * 64, route_phase="VISIBLE",
                           proposal_status="FAIL", control_status="PASS",
                           control_reason="REFERENCE_PASSED", control_scope="WORKER",
                           defect_type="DEFECTO_PROPUESTA", charged=True)


def test_receipt_schema_is_closed_and_sealed():
    value = _valid()
    assert c.validate_receipt(value) == []
    extra = dict(value, stdout="x")
    assert "RECEIPT_FIELDS" in c.validate_receipt(extra)
    tampered = dict(value, charged=False)
    assert "RECEIPT_SHA256" in c.validate_receipt(tampered)
    for field, bad in (("route_phase", "HIDDEN_CASE_3"), ("control_reason", "HIDDEN_ORACLE_FAILED"),
                       ("defect_type", "DEFECTO_PLANIFICACION"), ("holdout_sha256", "nothex")):
        broken = dict(value, **{field: bad})
        broken["receipt_sha256"] = c._receipt_digest(broken)
        assert c.validate_receipt(broken), field


@pytest.mark.parametrize("field", ["route_phase", "proposal_status", "control_status",
                                   "control_reason", "control_scope", "defect_type"])
@pytest.mark.parametrize("bad", [["PASS"], {"x": 1}, {"PASS"}])
def test_unhashable_enum_values_are_invalid_not_type_errors(field, bad):
    """M2: unhashable values in enumerated fields are reported, never raised."""
    value = dict(_valid(), **{field: bad})
    problems = c.validate_receipt(value)
    assert "RECEIPT_" + field.upper() in problems


def test_absent_or_invalid_reference_can_never_be_pass_or_proposal_defect():
    for reason in ("REFERENCE_MISSING", "REFERENCE_INVALID"):
        for status, defect in (("PASS", "DEFECTO_PROPUESTA"), ("NOT_RUN", "DEFECTO_PROPUESTA")):
            value = dict(_valid(), control_status=status, control_reason=reason,
                         defect_type=defect, reference_cipher_sha256=None)
            value["receipt_sha256"] = c._receipt_digest(value)
            assert c.validate_receipt(value)


def test_receipt_carries_no_exam_or_output_detail():
    serialized = json.dumps(_valid())
    for forbidden in ("stdout", "stderr", "argv", "result_sha256", "passed_count", "command"):
        assert forbidden not in serialized


# --- classification -----------------------------------------------------------

@pytest.mark.parametrize("phase,status,reason,infra,expected", [
    ("NINGUNA", "NOT_RUN", "PROPOSAL_PASSED", False, ("NINGUNO", True)),
    ("VISIBLE", "PASS", "REFERENCE_PASSED", False, ("DEFECTO_PROPUESTA", True)),
    ("VISIBLE", "PASS", "REFERENCE_PASSED", True, ("INDETERMINADO", True)),
    ("INFRAESTRUCTURA", "PASS", "REFERENCE_PASSED", False, ("INDETERMINADO", True)),
    ("T7", "PASS", "REFERENCE_GATE_PASSED", False, ("DEFECTO_PROPUESTA", True)),
    ("T8", "FAIL", "REFERENCE_GATE_FAILED", False, ("DEFECTO_EXAMEN", False)),
    ("OCULTO", "FAIL", "REFERENCE_FAILED", False, ("DEFECTO_EXAMEN", False)),
    ("OCULTO", "BLOCKED", "REFERENCE_BLOCKED", False, ("DEFECTO_EXAMEN", False)),
    ("OCULTO", "ERROR", "CONTROL_ERROR", False, ("INDETERMINADO", False)),
    ("OCULTO", "ERROR", "CONTROL_INFRA_DB_RESET", False, ("DEFECTO_INFRAESTRUCTURA", False)),
    ("VISIBLE", "NOT_RUN", "REFERENCE_MISSING", False, ("INDETERMINADO", True)),
    ("VISIBLE", "NOT_RUN", "REFERENCE_INVALID", False, ("INDETERMINADO", True)),
])
def test_classification_is_conservative(phase, status, reason, infra, expected):
    assert c.classify(phase, status, reason, infra_like=infra) == expected


def test_control_fields_use_fixed_codes_only():
    assert c.control_fields({"status": "PASS", "reason": "x"}) == ("PASS", "REFERENCE_PASSED")
    assert c.control_fields({"status": "FAIL", "reason": "HIDDEN_ORACLE_FAILED"}) == ("FAIL", "REFERENCE_FAILED")
    assert c.control_fields({"status": "BLOCKED", "reason": "y"}) == ("BLOCKED", "REFERENCE_BLOCKED")
    assert c.control_fields({"status": "ERROR", "reason": "CONTROL_ERROR:OSError"}) == ("ERROR", "CONTROL_ERROR")
    assert c.control_fields({"status": "ERROR", "reason": c.CONTROL_INFRA_DB_RESET}) == ("ERROR", c.CONTROL_INFRA_DB_RESET)
    assert c.control_fields(None) == ("ERROR", "CONTROL_ERROR")


# --- capa 2 after the verified Worker -------------------------------------------

def test_missing_reference_is_not_accredited_and_stays_charged(tmp_path, monkeypatch):
    public = _public(tmp_path)
    assert _control(tmp_path, monkeypatch, public, reference=None) is False
    r = _receipt(public)
    assert (r["control_status"], r["control_reason"], r["defect_type"], r["charged"]) == (
        "NOT_RUN", "REFERENCE_MISSING", "INDETERMINADO", True)
    assert r["reference_cipher_sha256"] is None
    assert (public / "attempt-proof.json").exists() and not (public / "no-attempt.json").exists()


def test_invalid_reference_is_not_accredited(tmp_path, monkeypatch):
    public = _public(tmp_path)
    assert _control(tmp_path, monkeypatch, public, reference=ValueError("EXAM_REFERENCE_INVALID")) is False
    r = _receipt(public)
    assert (r["control_status"], r["control_reason"], r["charged"]) == ("NOT_RUN", "REFERENCE_INVALID", True)


def test_control_pass_after_visible_failure_is_a_charged_proposal_defect(tmp_path, monkeypatch):
    public = _public(tmp_path)
    seen = []
    assert _control(tmp_path, monkeypatch, public, result={"status": "PASS", "reason": "x"},
                    seen=seen) is False
    r = _receipt(public)
    assert (r["route_phase"], r["control_status"], r["control_scope"], r["defect_type"], r["charged"]) == (
        "VISIBLE", "PASS", "WORKER", "DEFECTO_PROPUESTA", True)
    assert r["reference_cipher_sha256"] is None  # no trusted checkout given: never the plaintext hash
    assert seen == [{"detail": False}]  # no third Worker run at capa 2
    assert (public / "attempt-proof.json").exists()


def test_control_pass_after_visible_timeout_is_indeterminate(tmp_path, monkeypatch):
    public = _public(tmp_path)
    _control(tmp_path, monkeypatch, public, result={"status": "PASS", "reason": "x"},
             visible=_visible("TIMEOUT"))
    r = _receipt(public)
    assert (r["route_phase"], r["defect_type"], r["charged"]) == ("VISIBLE", "INDETERMINADO", True)


def test_hidden_failure_phase_uses_status_codes_only(tmp_path, monkeypatch):
    public = _public(tmp_path)
    _control(tmp_path, monkeypatch, public, result={"status": "PASS", "reason": "x"},
             outcome=HIDDEN_FAIL)
    r = _receipt(public)
    assert (r["route_phase"], r["defect_type"]) == ("OCULTO", "DEFECTO_PROPUESTA")
    assert "e" * 64 not in json.dumps(r)


def test_vendor_command_start_failure_is_infrastructure_phase(tmp_path, monkeypatch):
    public = _public(tmp_path)
    _control(tmp_path, monkeypatch, public, result={"status": "PASS", "reason": "x"},
             outcome=dict(VISIBLE_FAIL, status="BLOCKED"),
             visible=_visible("COMMAND_START_FAILED: OSError", status="BLOCKED"))
    r = _receipt(public)
    assert (r["route_phase"], r["proposal_status"], r["defect_type"], r["charged"]) == (
        "INFRAESTRUCTURA", "BLOCKED", "INDETERMINADO", True)


def test_reference_failure_is_exam_defect_not_charged(tmp_path, monkeypatch):
    public = _public(tmp_path)
    assert _control(tmp_path, monkeypatch, public,
                    result={"status": "FAIL", "reason": "HIDDEN_ORACLE_FAILED"}) is True
    r = _receipt(public)
    assert (r["control_status"], r["defect_type"], r["charged"]) == ("FAIL", "DEFECTO_EXAMEN", False)
    assert not (public / "attempt-proof.json").exists()
    marker = json.loads((public / "no-attempt.json").read_text())
    assert marker["reason"] == "EXAMINER_CONTROL"  # existing reason, no new category
    assert json.loads((public / "status.json").read_text())["status"] == "BLOCKED"


def test_control_error_stays_uncharged_as_chg0199(tmp_path, monkeypatch):
    public = _public(tmp_path)
    assert _control(tmp_path, monkeypatch, public,
                    result={"status": "ERROR", "reason": "CONTROL_ERROR:RuntimeError"}) is True
    r = _receipt(public)
    assert (r["control_status"], r["control_reason"], r["defect_type"], r["charged"]) == (
        "ERROR", "CONTROL_ERROR", "INDETERMINADO", False)
    assert not (public / "attempt-proof.json").exists()
    assert json.loads((public / "no-attempt.json").read_text())["reason"] == "EXAMINER_CONTROL"


def test_gate_control_error_stays_uncharged(tmp_path, monkeypatch):
    public = _public(tmp_path)
    monkeypatch.setattr(c, "load_reference", lambda p, t, s: "ref")

    def broken(*a):
        raise RuntimeError("gate")
    monkeypatch.setattr(native_run, "_reuse_gate", broken)
    feedback = native_run._visible_feedback(None, 2)
    assert native_run._gate_control("T7", tmp_path, tmp_path, {}, tmp_path, public, TASK,
                                    7, 2, SHA, SUBMITTED, feedback) is True
    r = _receipt(public)
    assert (r["control_status"], r["defect_type"], r["charged"]) == ("ERROR", "INDETERMINADO", False)
    assert not (public / "attempt-proof.json").exists()


def test_accredited_control_infrastructure_failure_is_not_charged(tmp_path, monkeypatch):
    public = _public(tmp_path)
    assert _control(tmp_path, monkeypatch, public,
                    result={"status": "ERROR", "reason": c.CONTROL_INFRA_DB_RESET}) is True
    r = _receipt(public)
    assert (r["defect_type"], r["charged"]) == ("DEFECTO_INFRAESTRUCTURA", False)
    assert json.loads((public / "no-attempt.json").read_text())["reason"] == "EXAMINER_CONTROL"


# --- run_reference error codes ----------------------------------------------------

def test_run_reference_maps_db_reset_and_errors_to_fixed_codes(tmp_path, monkeypatch):
    from pilot.worker_v08 import worker_db_env
    import programming_agent_runner.verified_worker as verified

    def broken_reset():
        raise RuntimeError("db down")
    monkeypatch.setattr(worker_db_env, "reset_disposable_database", broken_reset)
    assert c.run_reference(tmp_path, None, None, "p", tmp_path / "w") == {
        "status": "ERROR", "reason": c.CONTROL_INFRA_DB_RESET}
    monkeypatch.setattr(worker_db_env, "reset_disposable_database", lambda: None)

    def boom(*a, **k):
        raise RuntimeError("worker")
    monkeypatch.setattr(verified, "run_verified_worker", boom)
    result = c.run_reference(tmp_path, None, None, "p", tmp_path / "w")
    assert result["status"] == "ERROR" and result["reason"].startswith("CONTROL_ERROR")


# --- T7/T8 rejections: control applied to the reference ------------------------------

def _gate(tmp_path, monkeypatch, kind, *, reference="ref", passes=True):
    public = _public(tmp_path)
    monkeypatch.setattr(c, "load_reference", lambda p, t, s: reference)
    calls = []
    if kind == "T7":
        def gate(source, raw, patch):
            calls.append(patch)
            return True, None if passes else "DUPLICA_COMPONENTE_EXISTENTE: FooWidgetComponent"
        monkeypatch.setattr(native_run, "_reuse_gate", gate)
    else:
        def gate(source, control, raw, task, patch):
            calls.append(patch)
            return {"status": "PASS" if passes else "FAIL", "violations": []}, []
        monkeypatch.setattr(native_run, "_rule_gate", gate)
    feedback = native_run._visible_feedback(None, 2)
    result = native_run._gate_control(kind, tmp_path, tmp_path, {}, tmp_path, public, TASK,
                                      7, 2, SHA, SUBMITTED, feedback)
    return public, result, calls


@pytest.mark.parametrize("kind", ["T7", "T8"])
def test_gate_rejection_with_passing_reference_stays_charged(tmp_path, monkeypatch, kind):
    public, result, calls = _gate(tmp_path, monkeypatch, kind)
    assert result is False and calls == ["ref"]
    r = _receipt(public)
    assert (r["route_phase"], r["control_status"], r["control_reason"], r["control_scope"],
            r["defect_type"], r["charged"]) == (kind, "PASS", "REFERENCE_GATE_PASSED", "GATES",
                                                "DEFECTO_PROPUESTA", True)
    assert (public / "attempt-proof.json").exists()


@pytest.mark.parametrize("kind", ["T7", "T8"])
def test_gate_rejection_also_of_reference_is_not_charged(tmp_path, monkeypatch, kind):
    public, result, _ = _gate(tmp_path, monkeypatch, kind, passes=False)
    assert result is True
    r = _receipt(public)
    assert (r["control_status"], r["defect_type"], r["charged"]) == ("FAIL", "DEFECTO_EXAMEN", False)
    assert not (public / "attempt-proof.json").exists()
    assert json.loads((public / "no-attempt.json").read_text())["reason"] == "EXAMINER_CONTROL"
    feedback = json.loads((public / "feedback.json").read_text())
    assert feedback["commands"][-1]["reason"] == c.VERDICT_DEFECT
    assert "FooWidget" not in json.dumps(r)  # no component name in the receipt


def test_gate_rejection_without_reference_is_charged_indeterminate(tmp_path, monkeypatch):
    public, result, calls = _gate(tmp_path, monkeypatch, "T7", reference=None)
    assert result is False and calls == []
    r = _receipt(public)
    assert (r["route_phase"], r["control_status"], r["control_reason"], r["defect_type"]) == (
        "T7", "NOT_RUN", "REFERENCE_MISSING", "INDETERMINADO")


# --- capa 1: rehearsal applies the same gates to the reference ------------------------

def test_rehearsal_reports_only_fixed_gate_codes(tmp_path, monkeypatch):
    monkeypatch.setattr(native_run, "_reuse_gate", lambda s, r, p: (True, "DUPLICA_COMPONENTE_EXISTENTE: Foo.bar"))
    assert exam_rehearsal.reference_gate_failure(tmp_path, tmp_path, {}, TASK, "p") == "REFERENCE_T7"
    monkeypatch.setattr(native_run, "_reuse_gate", lambda s, r, p: (False, None))
    monkeypatch.setattr(native_run, "_rule_receipts", lambda raw, task: ["x"])
    monkeypatch.setattr(native_run, "_rule_gate", lambda *a: ({"status": "FAIL", "violations": [{"rule_id": "R"}]}, []))
    assert exam_rehearsal.reference_gate_failure(tmp_path, tmp_path, {}, TASK, "p") == "REFERENCE_T8"
    monkeypatch.setattr(native_run, "_rule_gate", lambda *a: ({"status": "PASS", "violations": []}, []))
    assert exam_rehearsal.reference_gate_failure(tmp_path, tmp_path, {}, TASK, "p") is None


# --- execute: receipts before and around the attempt -----------------------------------

def test_refusal_before_attempt_leaves_uncharged_receipt(tmp_path):
    private = tmp_path / "private"
    with pytest.raises(Exception):
        native_run.execute_recorded(tmp_path, tmp_path / "src", tmp_path / "prop", private,
                                    TASK, 1, 99)
    r = _receipt(private / "public")
    assert (r["control_reason"], r["charged"], r["defect_type"]) == ("PRE_ATTEMPT", False, "INDETERMINADO")
    assert json.loads((private / "public/no-attempt.json").read_text())["reason"] == "PRE_ATTEMPT"


def test_gate_helpers_keep_proposal_decisions(tmp_path):
    # No reuse assessment / rule receipt in the task: both gates do not apply.
    assert native_run._reuse_gate(tmp_path, {"context_path_patterns": []}, "p") == (False, None)
    assert native_run._rule_receipts({"context_path_patterns": []}, TASK) == []
    raw = {"context_path_patterns": ["pilot/runs/req-9/reuse_assessment.json"]}
    assert native_run._reuse_gate(tmp_path, raw, "p") == (True, "REUTILIZACION_INDETERMINADA")
    gate, table = native_run._rule_gate(
        tmp_path, tmp_path, {"context_path_patterns": [f".lf/worker-context/{TASK}/lf_rules.receipt.json"]},
        TASK, "p")
    assert gate["violations"][0]["code"] == "LF_RULE_CONTEXT_INVALID" and table == []


# --- workflow and consumers ---------------------------------------------------------

def test_workflow_uploads_receipt_separately_and_bounds_worker_step():
    text = (ROOT / ".github/workflows/worker-native.yml").read_text("utf-8")
    worker = text.split("      - name: Execute original run_verified_worker", 1)[1].split("      - name:", 1)[0]
    assert "timeout-minutes: 35" in worker and "    timeout-minutes: 45\n" in text
    upload = text.split("      - name: Upload sanitized positive-control receipt (S1)", 1)[1].split("      - name:", 1)[0]
    assert "if: ${{ always() && steps.reconcile.outcome == 'success' }}" in upload
    assert "name: native-exam-control" in upload
    assert "native-private/public/control-receipt.json" in upload
    bundle = text.split("      - name: Upload cost and visible-only feedback", 1)[1].split("      - name:", 1)[0]
    assert "control-receipt" not in bundle  # closed 3-file inventory is unchanged


def test_no_new_no_attempt_reason_for_consumers():
    for path in ("pilot/worker_v08/native_run_history.py", "pilot/orchestrator/intervention_report.py"):
        assert '("PRE_ATTEMPT", "EXAMINER_CONTROL")' in (ROOT / path).read_text("utf-8")
    source = (ROOT / "pilot/worker_v08/native_run.py").read_text("utf-8")
    assert '"reason": "EXAMINER_CONTROL"' in source and "NO_ATTEMPT_" not in source.replace("LF_NATIVE_NO_ATTEMPT_V1", "")


# --- O1: only the public ciphertext is hashed ------------------------------------------

def test_reference_hash_is_of_the_ciphertext_never_the_plaintext(tmp_path, monkeypatch):
    import hashlib
    cipher = tmp_path / "pilot/holdouts" / f"{TASK}.reference.json.age"
    cipher.parent.mkdir(parents=True)
    cipher.write_bytes(b"age-encrypted-bytes")
    public = _public(tmp_path)
    monkeypatch.setattr(c, "load_reference", lambda p, t, s: "patch")
    monkeypatch.setattr(c, "run_reference", lambda *a, **k: {"status": "PASS", "reason": "x"})
    native_run._examiner_control(tmp_path, None, None, tmp_path, public, TASK, 7, SHA, 2,
                                 _visible("EXIT_NONZERO"), SUBMITTED, outcome=VISIBLE_FAIL,
                                 control=tmp_path)
    r = _receipt(public)
    assert r["reference_cipher_sha256"] == hashlib.sha256(b"age-encrypted-bytes").hexdigest()
    assert hashlib.sha256(b"patch").hexdigest() not in json.dumps(r)
    assert "reference_sha256" not in r


# --- B1: reconciliation with the attempt evidence ---------------------------------------

EXPECTED = (TASK, 7, 2)


def _evidence(public, *, proof=False, marker=None, run_id=7, task=TASK, raw_proof=None, raw_marker=None):
    for name in ("attempt-proof.json", "no-attempt.json", "feedback.json", "status.json"):
        if (public / name).exists():
            (public / name).unlink()
    if proof:
        (public / "attempt-proof.json").write_text(raw_proof if raw_proof is not None else json.dumps(
            {"task_id": task, "attempt": 2, "task_pack_sha256": "d" * 64, "run_id": run_id}))
    if marker:
        (public / "no-attempt.json").write_text(raw_marker if raw_marker is not None else json.dumps(
            {"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": task, "run_id": run_id,
             "attempt": 2, "reason": marker}))


def _write(public, **overrides):
    value = dict(_valid(), **overrides)
    value["receipt_sha256"] = c._receipt_digest(value)
    assert c.validate_receipt(value) == []
    c.write_receipt(public, value)
    return value


def _dir(tmp_path):
    public = tmp_path / "public"
    public.mkdir()
    return public


def test_reconcile_keeps_a_receipt_consistent_with_the_evidence(tmp_path):
    public = _dir(tmp_path)
    before = _write(public)  # charged True
    _evidence(public, proof=True)
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_CONSISTENT"
    assert _receipt(public) == before


def test_reconcile_derives_charge_from_evidence_on_conflict(tmp_path):
    public = _dir(tmp_path)
    _write(public, control_status="FAIL", control_reason="REFERENCE_FAILED",
           defect_type="DEFECTO_EXAMEN", charged=False)
    _evidence(public, proof=True)  # injected fault: the proof survived
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_CHARGE_CONFLICT"
    r = _receipt(public)
    assert (r["control_status"], r["defect_type"], r["charged"]) == ("INDETERMINADO", "INDETERMINADO", True)
    assert (public / "attempt-proof.json").exists() and not (public / "no-attempt.json").exists()


def test_receipt_never_forgives_without_no_attempt_marker(tmp_path):
    public = _dir(tmp_path)
    _write(public, route_phase="CONTROL", control_status="ERROR", control_reason="CONTROL_ERROR",
           defect_type="INDETERMINADO", charged=False)
    _evidence(public, proof=True)
    rec.reconcile(public, EXPECTED)
    assert _receipt(public)["charged"] is True


@pytest.mark.parametrize("proof,marker,expected", [
    (True, "EXAMINER_CONTROL", "RECONCILE_EVIDENCE_AMBIGUOUS"),
    (False, None, "RECONCILE_EVIDENCE_MISSING"),
    (False, "SOMETHING_ELSE", "RECONCILE_EVIDENCE_AMBIGUOUS"),
])
def test_reconcile_missing_or_ambiguous_evidence_is_indeterminate(tmp_path, proof, marker, expected):
    public = _dir(tmp_path)
    _write(public)
    _evidence(public, proof=proof, marker=marker)
    assert rec.reconcile(public, EXPECTED) == expected
    r = _receipt(public)
    assert (r["control_status"], r["control_reason"], r["charged"]) == ("INDETERMINADO", expected, None)


MALFORMED_PROOFS = [
    json.dumps({"task_id": TASK, "attempt": 2, "task_pack_sha256": "d" * 64, "run_id": 7, "extra": 1}),
    json.dumps({"task_id": TASK, "attempt": 4, "task_pack_sha256": "d" * 64, "run_id": 7}),
    json.dumps({"task_id": TASK, "attempt": "2", "task_pack_sha256": "d" * 64, "run_id": 7}),
    json.dumps({"task_id": TASK, "attempt": 2, "task_pack_sha256": "nothex", "run_id": 7}),
    json.dumps({"task_id": "Bad Task", "attempt": 2, "task_pack_sha256": "d" * 64, "run_id": 7}),
    json.dumps({"task_id": TASK, "attempt": 2, "task_pack_sha256": "d" * 64, "run_id": 7, "pad": "x" * 5000}),
    "not json", "[1]",
]
MALFORMED_MARKERS = [
    json.dumps({"schema_version": "LF_NATIVE_NO_ATTEMPT_V0", "task_id": TASK, "run_id": 7, "attempt": 2, "reason": "EXAMINER_CONTROL"}),
    json.dumps({"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": TASK, "run_id": 7, "attempt": 0, "reason": "EXAMINER_CONTROL"}),
    json.dumps({"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": TASK, "run_id": 7, "attempt": 2}),
    json.dumps({"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": TASK, "run_id": True, "attempt": 2, "reason": "EXAMINER_CONTROL"}),
]


@pytest.mark.parametrize("raw", MALFORMED_PROOFS)
def test_malformed_proof_is_ambiguous_evidence_with_final_content(tmp_path, raw):
    public = _dir(tmp_path)
    before = _write(public)
    _evidence(public, proof=True, raw_proof=raw)
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_EVIDENCE_AMBIGUOUS"
    r = _receipt(public)
    assert (r["task_id"], r["run_id"], r["attempt"]) == EXPECTED
    assert (r["control_status"], r["control_reason"], r["defect_type"], r["charged"]) == (
        "INDETERMINADO", "RECONCILE_EVIDENCE_AMBIGUOUS", "INDETERMINADO", None)
    assert r["route_phase"] == before["route_phase"]  # own valid context kept, nothing else


@pytest.mark.parametrize("raw", MALFORMED_MARKERS)
def test_malformed_marker_is_ambiguous_evidence_with_final_content(tmp_path, raw):
    public = _dir(tmp_path)
    _write(public, control_status="FAIL", control_reason="REFERENCE_FAILED",
           defect_type="DEFECTO_EXAMEN", charged=False)
    _evidence(public, marker="EXAMINER_CONTROL", raw_marker=raw)
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_EVIDENCE_AMBIGUOUS"
    r = _receipt(public)
    assert (r["control_status"], r["charged"], r["defect_type"]) == ("INDETERMINADO", None, "INDETERMINADO")


def test_evidence_for_another_identity_does_not_transfer_the_charge(tmp_path):
    public = _dir(tmp_path)
    _write(public)  # receipt for the expected run
    _evidence(public, marker="EXAMINER_CONTROL", run_id=8)  # forgiveness of another run
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_IDENTITY_MISMATCH"
    r = _receipt(public)
    assert (r["task_id"], r["run_id"], r["attempt"], r["charged"]) == (TASK, 7, 2, None)
    assert (r["control_status"], r["defect_type"]) == ("INDETERMINADO", "INDETERMINADO")


def test_receipt_for_another_identity_is_replaced_by_the_expected_one(tmp_path):
    public = _dir(tmp_path)
    foreign = _write(public, run_id=99, holdout_sha256="b" * 64)
    _evidence(public, proof=True)  # valid evidence for the expected run
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_IDENTITY_MISMATCH"
    r = _receipt(public)
    assert (r["task_id"], r["run_id"], r["attempt"], r["charged"]) == (TASK, 7, 2, None)
    assert r["holdout_sha256"] is None and r["holdout_sha256"] != foreign["holdout_sha256"]
    assert r["route_phase"] == "NINGUNA"  # foreign context dropped


def test_same_identity_different_task_pack_is_conflict(tmp_path):
    """O2: receipt and proof of the same run but different task packs."""
    public = _dir(tmp_path)
    _write(public)  # task_pack_sha256 = "d" * 64, charged True
    _evidence(public, proof=True, raw_proof=json.dumps(
        {"task_id": TASK, "attempt": 2, "task_pack_sha256": "9" * 64, "run_id": 7}))
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_CHARGE_CONFLICT"
    r = _receipt(public)
    assert (r["control_status"], r["defect_type"], r["charged"]) == ("INDETERMINADO", "INDETERMINADO", True)


def test_reconcile_flags_pre_attempt_vs_control_marker_confusion(tmp_path):
    public = _dir(tmp_path)
    _write(public, route_phase="INFRAESTRUCTURA", proposal_status="NOT_EVALUATED",
           control_status="NOT_RUN", control_reason="PRE_ATTEMPT", control_scope="NONE",
           defect_type="INDETERMINADO", charged=False)
    _evidence(public, marker="EXAMINER_CONTROL")
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_CHARGE_CONFLICT"
    assert _receipt(public)["charged"] is False


def test_reconcile_rebuilds_invalid_or_missing_receipt_from_evidence(tmp_path):
    public = _dir(tmp_path)
    (public / c.RECEIPT_FILE).write_text('{"stdout": "leak"}')  # injected corrupt receipt
    _evidence(public, marker="EXAMINER_CONTROL")
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_RECEIPT_INVALID"
    r = _receipt(public)
    assert (r["task_id"], r["run_id"], r["charged"], r["control_status"]) == (TASK, 7, False, "INDETERMINADO")
    assert "leak" not in json.dumps(r)
    (public / c.RECEIPT_FILE).unlink()
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_RECEIPT_INVALID"


def test_reconcile_skips_when_there_is_no_evidence_at_all(tmp_path):
    public = _dir(tmp_path)
    assert rec.reconcile(public, EXPECTED) == "RECONCILE_SKIPPED_NO_EVIDENCE"
    assert not (public / c.RECEIPT_FILE).exists()
    assert rec.reconcile(tmp_path / "absent", EXPECTED) == "RECONCILE_SKIPPED_NO_PUBLIC"


@pytest.mark.parametrize("task,run_id,attempt", [("", "7", "2"), (TASK, "", "2"), (TASK, "7", "4"),
                                                 ("Bad", "7", "2"), (TASK, "0", "1")])
def test_invalid_expected_identity_discards_the_receipt(tmp_path, capsys, task, run_id, attempt):
    public = _dir(tmp_path)
    _write(public)
    _evidence(public, proof=True)
    assert rec.main(["--public", str(public), "--task", task, "--run-id", run_id,
                     "--attempt", attempt]) == 1
    assert not (public / c.RECEIPT_FILE).exists()
    assert capsys.readouterr().out.strip() == "RECONCILE_ERROR:ValueError"


def test_write_error_while_reconciling_contradiction_leaves_no_receipt(tmp_path, monkeypatch, capsys):
    """T1: valid but contradictory receipt + forced write failure -> nothing to upload."""
    public = _dir(tmp_path)
    _write(public, control_status="FAIL", control_reason="REFERENCE_FAILED",
           defect_type="DEFECTO_EXAMEN", charged=False)
    _evidence(public, proof=True)
    real = c.write_receipt

    def failing(target, value):
        (Path(target) / (c.RECEIPT_FILE + ".tmp")).write_text("partial")
        raise OSError("disk full")
    monkeypatch.setattr(c, "write_receipt", failing)
    assert rec.main(["--public", str(public), "--task", TASK, "--run-id", "7", "--attempt", "2"]) == 1
    assert not (public / c.RECEIPT_FILE).exists()
    assert not (public / (c.RECEIPT_FILE + ".tmp")).exists()
    assert capsys.readouterr().out.strip() == "RECONCILE_ERROR:OSError"
    assert (public / "attempt-proof.json").exists()  # evidence untouched
    monkeypatch.setattr(c, "write_receipt", real)


def test_reconcile_cli_discards_receipt_on_any_error(tmp_path, monkeypatch, capsys):
    public = _dir(tmp_path)
    _write(public)  # a perfectly valid receipt is still discarded on error

    def boom(public, expected):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(rec, "reconcile", boom)
    assert rec.main(["--public", str(public), "--task", TASK, "--run-id", "7", "--attempt", "2"]) == 1
    out = capsys.readouterr().out
    assert out.strip() == "RECONCILE_ERROR:RuntimeError" and "secret" not in out
    assert not (public / c.RECEIPT_FILE).exists()


def test_combined_write_and_delete_failure_exits_1_and_blocks_upload(tmp_path, monkeypatch, capsys):
    """R2-B1: write fails AND cleanup fails -> exit 1, so the step outcome is
    failure and the upload condition (outcome == 'success') is not met."""
    import yaml
    public = _dir(tmp_path)
    _write(public, control_status="FAIL", control_reason="REFERENCE_FAILED",
           defect_type="DEFECTO_EXAMEN", charged=False)
    _evidence(public, proof=True)  # contradiction -> reconcile must write

    def failing_write(target, value):
        raise OSError("disk full")
    real_unlink = Path.unlink

    def failing_unlink(self, *a, **k):
        if self.name.startswith("control-receipt"):
            raise PermissionError("read-only")
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(c, "write_receipt", failing_write)
    monkeypatch.setattr(Path, "unlink", failing_unlink)
    rc = rec.main(["--public", str(public), "--task", TASK, "--run-id", "7", "--attempt", "2"])
    assert rc == 1
    assert capsys.readouterr().out.strip() == "RECONCILE_ERROR:OSError"
    assert (public / c.RECEIPT_FILE).exists()  # cleanup failed: the draft is still on disk...
    workflow = yaml.safe_load((ROOT / ".github/workflows/worker-native.yml").read_text("utf-8"))
    steps = {s.get("name"): s for s in workflow["jobs"]["native"]["steps"]}
    step = steps["Reconcile control receipt with attempt evidence (S1)"]
    upload = steps["Upload sanitized positive-control receipt (S1)"]
    outcome = "success" if rc == 0 else "failure"  # GitHub step outcome for this exit code
    condition = str(upload["if"]).replace("${{", "").replace("}}", "").strip()
    assert condition == "always() && steps.reconcile.outcome == 'success'"
    assert step["id"] == "reconcile" and step["continue-on-error"] is True
    assert eval(condition.replace("always()", "True").replace("&&", "and")
                .replace("steps.reconcile.outcome", repr(outcome))) is False  # ...but never uploaded


def test_receipt_upload_requires_successful_reconciliation():
    """B1.R1: a reconcile step that dies (timeout, cancellation, argparse
    SystemExit) must never let the unreconciled draft be uploaded."""
    import yaml
    workflow = yaml.safe_load((ROOT / ".github/workflows/worker-native.yml").read_text("utf-8"))
    steps = workflow["jobs"]["native"]["steps"]
    names = [s.get("name") for s in steps]
    reconcile = steps[names.index("Reconcile control receipt with attempt evidence (S1)")]
    upload = steps[names.index("Upload sanitized positive-control receipt (S1)")]
    assert reconcile.get("id") == "reconcile"
    assert names.index("Reconcile control receipt with attempt evidence (S1)") + 1 == names.index(
        "Upload sanitized positive-control receipt (S1)")
    condition = str(upload.get("if", "")).replace("${{", "").replace("}}", "").strip()
    assert condition == "always() && steps.reconcile.outcome == 'success'"
    assert upload["with"]["name"] == "native-exam-control"
    # outcome (not conclusion): continue-on-error keeps the job verdict but a
    # failed reconcile still blocks the upload.
    assert reconcile.get("continue-on-error") is True
    # No other step uploads the receipt file.
    others = [s for s in steps if s is not upload and "control-receipt" in str(s.get("with", {}))]
    assert others == []


def test_workflow_reconciles_before_uploading_receipt():
    text = (ROOT / ".github/workflows/worker-native.yml").read_text("utf-8")
    i = text.index("      - name: Reconcile control receipt with attempt evidence (S1)")
    j = text.index("      - name: Upload sanitized positive-control receipt (S1)")
    k = text.index("      - name: Upload CI-generated attempt proof for future run admission")
    step = text[i:j]
    worker = text.split("      - name: Execute original run_verified_worker", 1)[1].split("      - name:", 1)[0]
    assert k < i < j and "if: always()" in step
    assert "native_control_reconcile.py" in step
    for env in ("NATIVE_TASK: ${{ steps.source.outputs.task }}",
                "NATIVE_ATTEMPT: ${{ steps.history.outputs.attempt }}",
                "NATIVE_RUN_ID: ${{ github.run_id }}"):
        assert env in step and env in worker  # same identity as the Worker step
    assert '--task "$NATIVE_TASK" --run-id "$NATIVE_RUN_ID" --attempt "$NATIVE_ATTEMPT"' in step


# --- T2: integrated uncharged control ERROR (real run_reference, synthetic collaborators) --

def test_integrated_control_error_is_not_charged_and_reconciles(tmp_path, monkeypatch):
    import contextlib
    from pilot.worker_v08 import worker_db_env
    import programming_agent_runner.verified_worker as verified
    private = tmp_path / "private"
    public = private / "public"
    public.mkdir(parents=True)
    # Real attempt evidence as execute() leaves it right before the control.
    (public / "attempt-proof.json").write_text(json.dumps(
        {"task_id": TASK, "attempt": 2, "task_pack_sha256": "d" * 64, "run_id": 7}))
    (public / "feedback.json").write_text(json.dumps(native_run._visible_feedback(None, 2)))
    (public / "status.json").write_text("{}")
    # Real reference file read by the real load_reference.
    (private / "reference.json").write_text(json.dumps(
        {"schema_version": c.SCHEMA, "task": TASK, "holdout_sha256": SHA,
         "patch": "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"}))
    # Synthetic collaborators only: disposable DB and a vendor Worker that crashes.
    monkeypatch.setattr(worker_db_env, "reset_disposable_database", lambda: None)
    monkeypatch.setattr(worker_db_env, "worker_database_environment", contextlib.nullcontext)

    def crash(*a, **k):
        raise RuntimeError("synthetic worker crash")
    monkeypatch.setattr(verified, "run_verified_worker", crash)

    assert native_run._examiner_control(tmp_path, None, None, private, public, TASK, 7, SHA, 2,
                                        _visible("EXIT_NONZERO"), SUBMITTED,
                                        outcome=VISIBLE_FAIL, control=tmp_path) is True
    assert not (public / "attempt-proof.json").exists()
    assert json.loads((public / "no-attempt.json").read_text())["reason"] == "EXAMINER_CONTROL"
    assert rec.main(["--public", str(public), "--task", TASK, "--run-id", "7", "--attempt", "2"]) == 0
    r = _receipt(public)
    assert (r["control_status"], r["control_reason"], r["defect_type"], r["charged"]) == (
        "ERROR", "CONTROL_ERROR", "INDETERMINADO", False)
    assert (r["task_id"], r["run_id"], r["attempt"]) == EXPECTED


# --- B2: the secondary write never hides the original failure ----------------------------

def test_secondary_receipt_failure_does_not_replace_original_exception(tmp_path, monkeypatch):
    def original(*a, **k):
        raise LookupError("ORIGINAL")
    monkeypatch.setattr(native_run, "execute", original)

    def broken(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(native_run, "_control_receipt", broken)
    (tmp_path / "public").mkdir()
    with pytest.raises(LookupError, match="ORIGINAL"):
        native_run.execute_recorded(tmp_path, tmp_path, tmp_path, tmp_path, TASK, 1, 9)


def test_no_pre_attempt_receipt_after_examiner_control_marker(tmp_path, monkeypatch):
    public = tmp_path / "public"; public.mkdir()
    settled = _write(public, control_status="FAIL", control_reason="REFERENCE_FAILED",
                     defect_type="DEFECTO_EXAMEN", charged=False)
    _evidence(public, marker="EXAMINER_CONTROL")

    def late_failure(*a, **k):
        raise RuntimeError("after control")
    monkeypatch.setattr(native_run, "execute", late_failure)
    with pytest.raises(RuntimeError):
        native_run.execute_recorded(tmp_path, tmp_path, tmp_path, tmp_path, TASK, 2, 7)
    assert _receipt(public) == settled


def test_pre_attempt_receipt_still_written_for_real_pre_attempt_refusal(tmp_path, monkeypatch):
    public = tmp_path / "public"; public.mkdir()
    _evidence(public, marker="PRE_ATTEMPT")

    def refusal(*a, stage=None, **k):
        stage["phase"] = "PREVALIDACION"
        raise ValueError("NATIVE_PATCH_INVALID")
    monkeypatch.setattr(native_run, "execute", refusal)
    with pytest.raises(ValueError):
        native_run.execute_recorded(tmp_path, tmp_path, tmp_path, tmp_path, TASK, 2, 7)
    r = _receipt(public)
    assert (r["route_phase"], r["control_reason"], r["charged"]) == ("PREVALIDACION", "PRE_ATTEMPT", False)


def test_run_reference_workspace_creation_failure_is_a_control_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    result = c.run_reference(tmp_path, None, None, "p", blocker / "sub")
    assert result["status"] == "ERROR" and result["reason"].startswith("CONTROL_ERROR")


# --- B3: rehearsal text for the accredited infrastructure code ---------------------------

def test_rehearsal_reports_infra_code_and_chain_lots_copies_it(tmp_path, monkeypatch):
    """Drive the real rehearse() with injected collaborators up to run_reference."""
    import dataclasses
    import subprocess
    import holdout_age
    import chain_lots
    import programming_agent_runner.worker_spec as ws
    import programming_agent_runner.worker_oracle as wo
    from pilot.config.project_config import storage_path

    data = tmp_path / "data"
    data.mkdir()
    subprocess.run(["git", "init", "-q", str(data)], check=True)
    (data / "f").write_text("x")
    subprocess.run(["git", "-C", str(data), "add", "f"], check=True)
    subprocess.run(["git", "-C", str(data), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-qm", "base"], check=True)
    base = subprocess.run(["git", "-C", str(data), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    import shutil
    shutil.copytree(tmp_path / "pilot", data / "pilot", dirs_exist_ok=True)
    reg = storage_path("registrations_root", root=data) / f"{TASK}.json"
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(json.dumps({"holdout_ref": "x"}))

    @dataclasses.dataclass(frozen=True)
    class Spec:
        base_head_sha: str
        max_attempts: int = 1

    monkeypatch.setattr(native_run, "load_registration", lambda d, t: ({}, SHA))
    monkeypatch.setattr(ws, "parse_worker_task", lambda raw: Spec(base))
    monkeypatch.setattr(holdout_age, "decrypt_private", lambda *a: None)
    monkeypatch.setattr(holdout_age, "decrypt_reference", lambda *a: True)
    monkeypatch.setattr(c, "load_reference", lambda p, t, s: "patch")
    monkeypatch.setattr(exam_rehearsal, "reference_gate_failure", lambda *a: None)
    monkeypatch.setattr(exam_rehearsal, "derivation_failure", lambda *a: (None, False))   # CHG-0916
    monkeypatch.setattr(exam_rehearsal, "contract_notes", lambda *a: "")   # CHG-0931
    monkeypatch.setattr(exam_rehearsal, "rule_coverage_failure", lambda *a, **k: None)   # CHG-0937
    monkeypatch.setattr(wo, "load_hidden_oracle", lambda path, sha: object())
    monkeypatch.setattr(c, "run_reference", lambda *a, **k: {"status": "ERROR", "reason": c.CONTROL_INFRA_DB_RESET})
    verdict = exam_rehearsal.rehearse(ROOT, data, TASK, tmp_path / "private", "age", "k")
    assert verdict == "REHEARSAL_FAIL:CONTROL_INFRA_DB_RESET"
    # Its only consumer copies it verbatim as the retire reason.
    monkeypatch.setattr(chain_lots, "github_api_raw",
                        lambda path: f"2026 {TASK}: {verdict}\n".encode())
    assert chain_lots.rehearsal_reason(TASK, {"job_id": 1}) == verdict
