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
                           holdout_sha256=SHA, reference_patch="p", route_phase="VISIBLE",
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


def test_absent_or_invalid_reference_can_never_be_pass_or_proposal_defect():
    for reason in ("REFERENCE_MISSING", "REFERENCE_INVALID"):
        for status, defect in (("PASS", "DEFECTO_PROPUESTA"), ("NOT_RUN", "DEFECTO_PROPUESTA")):
            value = dict(_valid(), control_status=status, control_reason=reason,
                         defect_type=defect, reference_sha256=None)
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
    assert r["reference_sha256"] is None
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
    assert r["reference_sha256"] == __import__("hashlib").sha256(b"patch").hexdigest()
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
    assert "if: always()" in upload and "name: native-exam-control" in upload
    assert "native-private/public/control-receipt.json" in upload
    bundle = text.split("      - name: Upload cost and visible-only feedback", 1)[1].split("      - name:", 1)[0]
    assert "control-receipt" not in bundle  # closed 3-file inventory is unchanged


def test_no_new_no_attempt_reason_for_consumers():
    for path in ("pilot/worker_v08/native_run_history.py", "pilot/orchestrator/intervention_report.py"):
        assert '("PRE_ATTEMPT", "EXAMINER_CONTROL")' in (ROOT / path).read_text("utf-8")
    source = (ROOT / "pilot/worker_v08/native_run.py").read_text("utf-8")
    assert '"reason": "EXAMINER_CONTROL"' in source and "NO_ATTEMPT_" not in source.replace("LF_NATIVE_NO_ATTEMPT_V1", "")
