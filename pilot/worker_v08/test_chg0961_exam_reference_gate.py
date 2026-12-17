"""CHG-0961: before an exam is published, the examiner's reference faces the
controls the Worker applies to a proposal (T7, T8, then the T40's derivation),
with the task specification the route will register; the T40 of an exam
branch whose task is not registered yet rehearses it instead of skipping it.

Synthetic repositories, tasks, patches and files only (rule 4): nothing here
is an exam, a reference or a mutant. The end-to-end cases on the real tree
(req-1338) are the route-rehearsal kind exam-reference-gate."""
from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("vendor/programming-agent/src", "pilot/worker_v08", "pilot/orchestrator"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

from pilot import pinned_repo                                  # noqa: E402
from pilot.orchestrator import exam_reference_gate as gate   # noqa: E402
from pilot.orchestrator import publish_exam as pe            # noqa: E402
from pilot.worker_v08 import exam_rehearsal as er            # noqa: E402
import exam_rehearsal as rh                                  # noqa: E402  (as the T40 imports it)

TASK, REQUEST = "req1backend2", "req-1"
ORACLE = f"pilot/holdouts/{TASK}.oracle.json.age"
REFERENCE = f"pilot/holdouts/{TASK}.reference.json.age"
META = f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json"
PLAN = f"pilot/runs/{REQUEST}/chain_plan.json"
REGISTRATION = f"pilot/worker_v08/native_tasks/{TASK}.json"
SHA = "c" * 64


# --- the gates: same code, the motive a proposal gets ----------------------------

def test_t7_motive_is_the_reuse_guard_reason_a_proposal_gets(monkeypatch):
    import native_run
    monkeypatch.setattr(native_run, "_reuse_gate", lambda s, t, p: (
        True, "DUPLICA_COMPONENTE_EXISTENTE:endpoint:POST /api/x:apps/X.java"))
    found = rh.reference_gate_detail(ROOT, ROOT, {}, TASK, "patch")
    assert found == ("REFERENCE_T7", "DUPLICA_COMPONENTE_EXISTENTE:endpoint:POST /api/x:apps/X.java")
    # The T40 output stays the fixed code only (public log).
    assert rh.reference_gate_failure(ROOT, ROOT, {}, TASK, "patch") == "REFERENCE_T7"


def test_t8_motive_lists_rule_and_code_per_violation(monkeypatch):
    import native_run
    monkeypatch.setattr(native_run, "_reuse_gate", lambda s, t, p: (True, None))
    monkeypatch.setattr(native_run, "_rule_receipts", lambda t, n: ["receipt"])
    monkeypatch.setattr(native_run, "_rule_gate", lambda *a: ({"status": "FAIL", "violations": [
        {"rule_id": "STD-SEC-01", "code": "SECRET_LITERAL", "path": "x"},
        {"rule_id": "STD-LOG-02", "code": "PRINT_STACK", "path": "y"}]}, []))
    assert rh.reference_gate_detail(ROOT, ROOT, {}, TASK, "patch") == (
        "REFERENCE_T8", "STD-SEC-01:SECRET_LITERAL,STD-LOG-02:PRINT_STACK")
    assert rh.reference_gate_failure(ROOT, ROOT, {}, TASK, "patch") == "REFERENCE_T8"


def test_a_reference_that_passes_or_where_the_gates_do_not_apply(monkeypatch):
    import native_run
    monkeypatch.setattr(native_run, "_reuse_gate", lambda s, t, p: (False, None))
    monkeypatch.setattr(native_run, "_rule_receipts", lambda t, n: [])
    assert rh.reference_gate_detail(ROOT, ROOT, {}, TASK, "patch") is None
    assert rh.reference_gate_failure(ROOT, ROOT, {}, TASK, "patch") is None


# --- publish_exam: the examiner gets a clear code, nothing is published -----------

def test_publish_blocks_with_the_code_and_the_public_motive(monkeypatch):
    monkeypatch.setattr(gate, "gate_detail", lambda *a: ("REFERENCE_T7", "REUTILIZACION_INDETERMINADA"))
    a = types.SimpleNamespace(task=TASK)
    with pytest.raises(pe.ExamBlocked) as exc:
        pe.check_reference_gates(a, {}, ROOT, "patch")
    assert str(exc.value) == "EXAM_REFERENCE_GATE:REFERENCE_T7:REUTILIZACION_INDETERMINADA"
    monkeypatch.setattr(gate, "gate_detail", lambda *a: None)
    pe.check_reference_gates(a, {}, ROOT, "patch")   # passes


def test_publish_reports_an_unresolvable_registration(monkeypatch, tmp_path):
    def unresolved(*a, **k):
        raise gate.GateSpecUnresolved("CP34_SCOPE_MISMATCH")
    monkeypatch.setattr(gate, "simulated_registration", unresolved)
    monkeypatch.setattr(pe.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="b" * 40))
    a = types.SimpleNamespace(task=TASK, request=REQUEST, worktree=tmp_path, project_ref="lf_java")
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_REFERENCE_GATE:SPEC_UNRESOLVED:CP34_SCOPE_MISMATCH$"):
        with pe.gate_source(tmp_path, a):
            pass


def test_publish_runs_the_t40_derivation_on_the_exact_package(monkeypatch, tmp_path):
    seen = {}

    def derivation_failure(control, data, task, private, holdout_sha, raw_task, source, patch, *, request):
        seen.update(package=json.loads((private / "reference.json").read_text()), request=request,
                    patch=patch, sha=holdout_sha)
        return "EXAM_CASE_UNDERIVABLE:exit=65:SIN_DERIVACION", False
    monkeypatch.setattr(rh, "derivation_failure", derivation_failure)
    package = pe.reference_package(TASK, b"oracle", "diff --git a/x b/x\n", {"65": None},
                                   {"65": {"kind": "rule"}})
    a = types.SimpleNamespace(task=TASK, request=REQUEST)
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_REFERENCE_GATE:EXAM_CASE_UNDERIVABLE:exit=65:SIN_DERIVACION$"):
        pe.check_reference_package(ROOT, a, {}, tmp_path, tmp_path, package, SHA)
    assert seen["request"] == REQUEST and seen["patch"] == "diff --git a/x b/x\n" and seen["sha"] == SHA
    assert seen["package"]["schema_version"] == "LF_EXAM_REFERENCE_V3"
    assert not (tmp_path / "private").exists()   # the plaintext package does not stay


def test_rehearse_calls_the_gate_after_the_overlay_scope_and_before_the_doctor(monkeypatch, tmp_path):
    order = []
    script = tmp_path / "exam.py"
    script.write_text('fail("EXAM_A")\n')
    trace = tmp_path / "trace.json"
    trace.write_text('{"EXAM_A": "env:build"}')
    (tmp_path / "mut").mkdir()
    for name in ("worker_load", "check_trace", "check_trace_lot", "check_api_contract"):
        monkeypatch.setattr(pe, name, lambda *a, **k: None)
    monkeypatch.setattr(pe, "lint_overlay_scope", lambda *a: order.append("scope"))

    def doctor(*a):
        order.append("doctor")
        raise pe.ExamBlocked("STOP")
    monkeypatch.setattr(pe, "environment_doctor", doctor)
    a = types.SimpleNamespace(script=script, trace=trace, timeout=300, name="h", family="f", version="v",
                              max_output=8000, worktree=tmp_path, reference=tmp_path, request=REQUEST,
                              task=TASK, mutants=tmp_path / "mut", python=sys.executable,
                              reference_gate=lambda: order.append("gate"))
    with pytest.raises(pe.ExamBlocked, match="STOP"):
        pe.rehearse(tmp_path, a, False)
    assert order == ["scope", "gate", "doctor"]
    # The examiner canary (no reference_gate) keeps its sequence.
    order.clear()
    del a.reference_gate
    with pytest.raises(pe.ExamBlocked, match="STOP"):
        pe.rehearse(tmp_path, a, False)
    assert order == ["scope", "doctor"]


# --- the template binding the route registers --------------------------------------

@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """CHG-0972: req-1338 as on main at 7e5c611, never the live tree (a plan
    refresh or a closure changes its files legitimately)."""
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", pinned_repo.MAIN_7E5C611)


def test_the_template_binding_of_a_real_lot_is_the_one_the_route_registers(pinned):
    folder, lot, template = gate.template_binding(pinned, "req-1338", "req1338backend2")
    assert folder == pinned / "pilot/runs/req-1338"
    assert lot["id"] == "SOL-002" and lot["area"] == "BACKEND"
    assert sorted(template["task_spec"]["write_path_patterns"]) == sorted(lot["write_paths"])
    assert "pilot/runs/req-1338/reuse_assessment.json" in template["task_spec"]["context_path_patterns"]


def test_an_unbound_task_has_no_template(pinned):
    with pytest.raises(gate.GateSpecUnresolved, match="TEMPLATE_BINDING"):
        gate.template_binding(pinned, "req-1338", "req1338backend9")


def test_generated_context_is_only_written_under_the_worker_context(tmp_path):
    gate.write_artifacts(tmp_path, {f".lf/worker-context/{TASK}/receipt.json": b"{}"})
    assert (tmp_path / f".lf/worker-context/{TASK}/receipt.json").read_bytes() == b"{}"
    with pytest.raises(gate.GateSpecUnresolved, match="CONTEXT_PATH"):
        gate.write_artifacts(tmp_path, {"apps/x.java": b"x"})


# --- T40 selection: the exam branch of a task not registered yet -------------------

def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
         "--allow-empty", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _meta(sha: str = SHA, ref: str = ORACLE) -> str:
    return json.dumps({"holdout_ref": ref, "holdout_sha256": sha, "project_ref": "lf_java",
                       "written_by": "claude", "derived_from": "synthetic",
                       "exam_convention": "LF_S2_V2"})


@pytest.fixture
def planned(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, PLAN, json.dumps({"request_id": REQUEST, "bindings": [
        {"lot_id": "SOL-002", "task_name": TASK,
         "template_path": f"pilot/runs/{REQUEST}/templates/{TASK}.task.json"}]}))
    return tmp_path, _commit(tmp_path, "planned request")


def _publish(root: Path, *, meta: str | None = None, skip: str | None = None) -> None:
    for rel, text in ((ORACLE, "cipher\n"), (REFERENCE, "cipher\n"), (META, meta or _meta())):
        if rel != skip:
            _write(root, rel, text)
    _commit(root, f"exam({TASK}): examen oculto BACKEND (cifrado)")


def test_the_exam_branch_of_an_unregistered_task_is_now_rehearsed(planned):
    root, base = planned
    _publish(root)
    assert er.pending_exam(root, TASK) == {"request": REQUEST, "holdout_ref": ORACLE,
                                           "holdout_sha256": SHA, "project_ref": "lf_java"}
    assert er.changed_tasks(root, base) == [TASK]


@pytest.mark.parametrize("skip", [ORACLE, REFERENCE, META])
def test_an_incomplete_exam_is_not_selected(planned, skip):
    root, base = planned
    _publish(root, skip=skip)
    assert er.pending_exam(root, TASK) is None
    assert er.changed_tasks(root, base) == []


@pytest.mark.parametrize("meta", [_meta(sha="x"), _meta(ref="pilot/holdouts/other.oracle.json.age")])
def test_a_metadata_that_does_not_bind_the_exam_is_not_selected(planned, meta):
    root, base = planned
    _publish(root, meta=meta)
    assert er.changed_tasks(root, base) == []


def test_a_task_no_chain_plan_binds_is_not_selected(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    base = _commit(tmp_path, "empty")
    _publish(tmp_path)
    assert er.changed_tasks(tmp_path, base) == []


def test_a_registered_task_keeps_its_selection_and_its_path(planned):
    root, base = planned
    _publish(root)
    _write(root, REGISTRATION, '{"holdout_sha256":"' + SHA + '"}\n')
    _commit(root, "registered")
    assert er.pending_exam(root, TASK) is None           # the registration decides, as before
    assert er.changed_tasks(root, base) == [TASK]


def test_the_e2_retire_of_an_unregistered_exam_is_not_selected(planned):
    root, _ = planned
    _publish(root)
    published = _git(root, "rev-parse", "HEAD")
    for rel in (ORACLE, REFERENCE, META):
        (root / rel).unlink()
    _commit(root, "[E2] retiro")
    assert er.changed_tasks(root, published) == []


# --- T40 rehearse(): the exam branch path -----------------------------------------

def _pending_rehearsal(monkeypatch, tmp_path, *, simulated, gate_code=None):
    import holdout_age
    import native_exam_control as c
    data = tmp_path / "data"
    data.mkdir()
    calls = {}
    monkeypatch.setattr(rh, "pending_exam", lambda d, t: {
        "request": REQUEST, "holdout_ref": ORACLE, "holdout_sha256": SHA, "project_ref": "lf_java"})
    monkeypatch.setattr(holdout_age, "decrypt_private",
                        lambda root, task, ref, sha, *a: calls.update(decrypt=(ref, sha)))
    monkeypatch.setattr(holdout_age, "decrypt_reference", lambda *a: Path("x"))
    monkeypatch.setattr(c, "load_reference", lambda p, t, s: "patch")
    monkeypatch.setattr(c, "load_reference_signal", lambda p, t, s: None)
    monkeypatch.setattr(rh, "exam_branch_base", lambda d: "a" * 40)
    # CHG-1010: the dependency guard has its own tests (test_e2_stale_exam).
    monkeypatch.setattr(rh, "exam_branch_dependency_failure", lambda d, r, t: None)
    monkeypatch.setattr(rh.subprocess, "run", lambda argv, **k: calls.setdefault("git", []).append(argv[3:5] if argv[3] == "worktree" else argv[3:4]))
    monkeypatch.setattr(rh, "exam_branch_task", simulated)
    monkeypatch.setattr("programming_agent_runner.worker_spec.parse_worker_task",
                        lambda raw: types.SimpleNamespace(base_head_sha=raw["base_head_sha"], max_attempts=1))
    monkeypatch.setattr("dataclasses.replace", lambda value, **k: value)

    def gate_failure(control, source, raw_task, task, patch):
        calls["gate"] = raw_task
        return gate_code
    monkeypatch.setattr(rh, "reference_gate_failure", gate_failure)

    def derivation(control, data, task, private, sha, raw_task, source, patch, *, request):
        calls["derivation_request"] = request
        return None, True
    monkeypatch.setattr(rh, "derivation_failure", derivation)
    monkeypatch.setattr("programming_agent_runner.worker_oracle.load_hidden_oracle", lambda *a: "oracle")
    monkeypatch.setattr(c, "run_reference", lambda *a, **k: {"status": "PASS", "reason": "x"})
    verdict = rh.rehearse(ROOT, data, TASK, tmp_path / "private", "age", "AGE-SECRET-KEY-1X")
    return verdict, calls


def test_the_exam_branch_is_rehearsed_with_its_template_registration(monkeypatch, tmp_path):
    spec = {"base_head_sha": "d" * 40, "task_id": "LF-WORKER-NATIVE-REQ1BACKEND2"}
    verdict, calls = _pending_rehearsal(monkeypatch, tmp_path, simulated=lambda *a: spec)
    assert verdict == "REHEARSAL_PASS derivation=LEGADO_SIN_DERIVACION registration=simulada"
    assert calls["decrypt"] == (ORACLE, SHA)               # the exam the metadata binds
    assert calls["gate"] is spec and calls["derivation_request"] == REQUEST
    assert calls["git"] == [["worktree", "add"], ["worktree", "remove"]]


def test_the_exam_branch_fails_with_the_gate_code_only(monkeypatch, tmp_path):
    verdict, _ = _pending_rehearsal(monkeypatch, tmp_path, simulated=lambda *a: {"base_head_sha": "d" * 40},
                                    gate_code="REFERENCE_T7")
    assert verdict == "REHEARSAL_FAIL:REFERENCE_T7"


def test_an_exam_branch_whose_registration_cannot_be_simulated_fails_clearly(monkeypatch, tmp_path):
    def unresolved(*a):
        raise gate.GateSpecUnresolved("LOTE_BASE_INVALIDA")
    verdict, calls = _pending_rehearsal(monkeypatch, tmp_path, simulated=unresolved)
    assert verdict == "REHEARSAL_FAIL:EXAM_REFERENCE_GATE:SPEC_UNRESOLVED:LOTE_BASE_INVALIDA"
    assert "gate" not in calls and calls["git"][-1] == ["worktree", "remove"]


def test_a_task_neither_registered_nor_published_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(rh, "pending_exam", lambda d, t: None)
    (tmp_path / "data").mkdir()
    assert rh.rehearse(ROOT, tmp_path / "data", TASK, tmp_path / "p", "age", "k") == \
        "REHEARSAL_FAIL:EXAM_TASK_NOT_REGISTERED_OR_PUBLISHED"


def test_exam_branch_task_commits_the_registration_and_pins_the_task(monkeypatch, tmp_path):
    """The registration is written and committed in the disposable worktree,
    and the task is pinned to that commit with its snapshot (as CP3.4)."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, "apps/a.txt", "base\n")
    base = _commit(tmp_path, "base")
    artifacts = {f".lf/worker-context/{TASK}/receipt.json": b"{}\n"}
    seen = {}

    def simulated(control, data, request, task, source, at, *, project):
        seen.update(request=request, at=at, project=project)
        return {"task_id": "x", "base_head_sha": at}, artifacts
    monkeypatch.setattr(gate, "simulated_registration", simulated)
    pending = {"request": REQUEST, "holdout_ref": ORACLE, "holdout_sha256": SHA, "project_ref": "lf_java"}
    spec = rh.exam_branch_task(ROOT, tmp_path, pending, TASK, tmp_path)
    head = _git(tmp_path, "rev-parse", "HEAD")
    assert seen == {"request": REQUEST, "at": base, "project": "lf_java"}
    assert spec["base_head_sha"] == head != base
    assert _git(tmp_path, "show", "--name-only", "--format=", "HEAD").splitlines() == sorted(artifacts)
    from programming_agent_runner.hashutil import source_snapshot_sha256
    assert spec["source_snapshot_sha256"] == source_snapshot_sha256(tmp_path)
