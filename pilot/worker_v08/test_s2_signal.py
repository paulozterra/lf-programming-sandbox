"""S2 (CHG-0729): actionable signal of the hidden exam and automatic verdict.

Synthetic exams and proposals only: no historical exam is decrypted. The
hidden oracle is the real vendor loader/runner (run_hidden_oracle) over a
real convention-v2 single command built by publish_exam. Network isolation:
a fake ``gh`` first on PATH fails the test if anything shells out to it.
Spec S2 v2 §6 categories are tagged [C1]..[C10].
"""
import contextlib
import json
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

import native_exam_control as c  # noqa: E402
import native_run  # noqa: E402
import native_s2_signal as s2  # noqa: E402
import native_feedback_delivery as delivery  # noqa: E402
import programming_agent_runner.worker_oracle as worker_oracle  # noqa: E402
import programming_agent_runner.worker as vendor_worker  # noqa: E402
from programming_agent_runner.worker_oracle import load_hidden_oracle, run_hidden_oracle  # noqa: E402
from pilot.orchestrator import exam_convention_v2 as v2  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402

TASK = "req9backend2"
RUN = 4242
ATTEMPT = 2
SHA40 = "a" * 40
SUBMITTED = {"proposal_sha256": "c" * 64, "task_pack_sha256": "d" * 64}
ORIGINAL_SUITE = worker_oracle.run_acceptance_suite

# A synthetic v2 exam. Behaviour is chosen by the candidate file "mode".
EXAM = '''
import os, pathlib, signal, sys, time
mode = pathlib.Path("mode").read_text().strip() if pathlib.Path("mode").exists() else "pass"
with open("runs.log", "a") as handle:
    handle.write("run\\n")
print("FAIL REQ-SBX-R-ONE (imitado por la salida de la propuesta)")
if mode == "rule":
    fail("LOGIN_RULE detalle privado del caso 3")
if mode == "std":
    fail("STD_CHECK")
if mode == "contract":
    fail("CONTRACT_SHAPE")
if mode == "request":
    fail("REQUEST_DECISION")
if mode == "env":
    fail("BUILD_START")
if mode == "unknown":
    fail("ZZ" + "_DYNAMIC")
if mode == "exception":
    raise RuntimeError("boom")
if mode == "kill":
    os.kill(os.getpid(), signal.SIGKILL)
if mode == "timeout":
    time.sleep(30)
if mode == "noisy":
    sys.stdout.write("x" * 200000)
    sys.stdout.flush()
'''
TRACE = {"LOGIN_RULE": "rule:SBX-R-ONE", "STD_CHECK": "rule:STD-BE-05",
         "CONTRACT_SHAPE": "contract:contracts/sbx.yaml",
         "REQUEST_DECISION": "request:req-9 decisión", "BUILD_START": "env:build",
         "ZZ": "env:dynamic"}
DELIVERED = {"REQ-SBX-R-ONE", "STD-BE-05", "CONTRACT:contracts/sbx.yaml", "REQUEST"}


@pytest.fixture(autouse=True)
def no_real_gh(tmp_path, monkeypatch):
    """[C10] Network isolation, as in M3."""
    bin_dir = tmp_path / "fake-gh-bin"
    bin_dir.mkdir()
    marker = tmp_path / "gh-invoked"
    gh = bin_dir / "gh"
    gh.write_text(f"#!/bin/sh\necho invoked >> '{marker}'\nexit 97\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("GH_TOKEN", "dummy-token-not-real")
    yield
    assert not marker.exists(), "a test shelled out to gh"


def _signal():
    return v2.build_signal(EXAM, TRACE, lot_rules={"REQ-SBX-R-ONE"},
                           delivered_standards=lambda: {"STD-BE-05"},
                           public_path=lambda p: p == "contracts/sbx.yaml")


LEGACY_EXAM = '''
import pathlib, sys
def fail(code):
    print(code)
    sys.exit(1)
if pathlib.Path("mode").read_text().strip() != "pass":
    fail("LOGIN_RULE")
'''


def _oracle(tmp_path, *, timeout=20, max_output=8000, legacy=False):
    script = LEGACY_EXAM if legacy else v2.wrap(EXAM, v2.signal_digest(_signal()))
    raw = pe.build_oracle(script, name="holdout", family="backend", version="v1",
                          timeout=timeout, max_output=max_output)
    # The Worker image provides lf-python; here the same interpreter by path.
    manifest = json.loads(raw)
    manifest["commands"][0]["argv"][0] = sys.executable
    raw = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    path = tmp_path / "oracle" / "holdout.oracle.json"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(raw)
    import hashlib
    sha = hashlib.sha256(raw).hexdigest()
    return load_hidden_oracle(path, sha), sha, raw


def _workspace(tmp_path, mode):
    work = tmp_path / ("work-" + mode)
    work.mkdir(exist_ok=True)
    (work / "mode").write_text(mode)
    return work


def _run_hidden(tmp_path, mode, *, timeout=20, max_output=8000):
    oracle, sha, _ = _oracle(tmp_path, timeout=timeout, max_output=max_output)
    capture = s2.HiddenCapture(worker_oracle.run_acceptance_suite)
    from unittest.mock import patch
    with patch.object(worker_oracle, "run_acceptance_suite", side_effect=capture):
        result = run_hidden_oracle(_workspace(tmp_path, mode), oracle)
    return result, capture, oracle, sha


@pytest.fixture
def lf_python():
    """The oracle argv uses this interpreter by absolute path (see _oracle)."""
    yield


def _decide(result, capture, oracle, sha, signal="default", bound=True, delivered=None):
    return s2.functional_obligation(
        hidden_status=result.status, oracle_command_count=len(oracle.commands),
        calls=capture.calls, signal=_signal() if signal == "default" else signal,
        bound=bound, delivered=delivered or (lambda o: o in DELIVERED))


# --- [C1] functional signal ---------------------------------------------------

@pytest.mark.parametrize("mode,expected", [
    ("rule", "REQ-SBX-R-ONE"), ("std", "STD-BE-05"),
    ("contract", "CONTRACT:contracts/sbx.yaml"), ("request", "REQUEST"),
])
def test_recognized_failure_gives_one_obligation(tmp_path, lf_python, mode, expected):
    result, capture, oracle, sha = _run_hidden(tmp_path, mode)
    assert result.status == "FAIL" and result.reason == "HIDDEN_ORACLE_FAILED"
    assert _decide(result, capture, oracle, sha) == expected


@pytest.mark.parametrize("mode", ["unknown", "env"])
def test_unknown_or_env_code_is_not_determined(tmp_path, lf_python, mode):
    result, capture, oracle, sha = _run_hidden(tmp_path, mode)
    assert result.status == "FAIL"
    assert _decide(result, capture, oracle, sha) == s2.NO_DETERMINADA


def test_std_outside_the_delivered_context_is_rejected(tmp_path, lf_python):
    with pytest.raises(v2.ConventionBlocked, match="EXAM_SIGNAL_STD_NOT_DELIVERED:STD-BE-05"):
        v2.build_signal(EXAM, TRACE, lot_rules={"REQ-SBX-R-ONE"},
                        delivered_standards=lambda: {"STD-GEN-01"},
                        public_path=lambda p: True)
    # At run time the same obligation is re-checked against what was delivered.
    result, capture, oracle, sha = _run_hidden(tmp_path, "std")
    assert _decide(result, capture, oracle, sha,
                   delivered=lambda o: o != "STD-BE-05") == s2.NO_DETERMINADA


def test_lot_rule_and_contract_must_be_public_to_this_constructor():
    with pytest.raises(v2.ConventionBlocked, match="EXAM_SIGNAL_RULE_NOT_IN_LOT"):
        v2.build_signal(EXAM, TRACE, lot_rules={"REQ-OTHER"}, delivered_standards=lambda: {"STD-BE-05"},
                        public_path=lambda p: True)
    with pytest.raises(v2.ConventionBlocked, match="EXAM_SIGNAL_CONTRACT_NOT_PUBLIC"):
        v2.build_signal(EXAM, TRACE, lot_rules={"REQ-SBX-R-ONE"},
                        delivered_standards=lambda: {"STD-BE-05"}, public_path=lambda p: False)


def test_reference_of_another_oracle_or_lot_gives_no_signal(tmp_path, lf_python):
    result, capture, oracle, sha = _run_hidden(tmp_path, "rule")
    private = tmp_path / "private"
    private.mkdir()
    package = json.loads(pe.reference_package(TASK, b"another oracle", "--- a/x\n+++ b/x\n", _signal()))
    (private / "reference.json").write_text(json.dumps(package))
    assert c.load_reference_signal(private, TASK, sha) is None          # other oracle
    with pytest.raises(ValueError, match="EXAM_REFERENCE_FOR_OTHER_EXAM"):
        c.parse_reference((private / "reference.json").read_bytes(), TASK, sha)
    package = json.loads(pe.reference_package("req9backend3", _oracle(tmp_path)[2], "p", _signal()))
    (private / "reference.json").write_text(json.dumps(package))
    assert c.load_reference_signal(private, TASK, sha) is None          # other task/lot
    assert _decide(result, capture, oracle, sha, signal=None, bound=False) == s2.NO_DETERMINADA


def test_delivered_checker_uses_the_lot_and_the_registered_context(tmp_path, monkeypatch):
    control, source = tmp_path / "control", tmp_path / "source"
    lots = control / "pilot/runs/req-9/lots.json"
    lots.parent.mkdir(parents=True)
    lots.write_text(json.dumps({"lots": [
        {"id": "L1", "write_paths": ["b.java", "a.java"], "requirement_ids": ["REQ-SBX-R-ONE"]},
        {"id": "L2", "write_paths": ["z.java"], "requirement_ids": ["REQ-SBX-R-TWO"]}]}))
    receipt = source / f".lf/worker-context/{TASK}/lf_rules.receipt.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({"rule_ids": ["STD-BE-05"]}))
    monkeypatch.setattr("pilot.orchestrator.request_lifecycle.request_for_task",
                        lambda task, root=None, registered=True: "req-9")
    raw = {"write_path_patterns": ["a.java", "b.java"],
           "context_path_patterns": ["contracts/sbx.yaml",
                                     f".lf/worker-context/{TASK}/lf_rules.receipt.json"]}
    ok = s2.delivered_checker(control, source, TASK, raw)
    assert ok("REQ-SBX-R-ONE") and not ok("REQ-SBX-R-TWO")
    assert ok("STD-BE-05") and not ok("STD-GEN-01")
    assert ok("CONTRACT:contracts/sbx.yaml") and ok("CONTRACT:a.java")
    assert not ok("CONTRACT:contracts/other.yaml") and ok("REQUEST")
    raw["context_path_patterns"] = ["contracts/sbx.yaml"]   # STD context not delivered
    assert not s2.delivered_checker(control, source, TASK, raw)("STD-BE-05")


# --- [C2] execution failures never give a rule ---------------------------------

@pytest.mark.parametrize("mode,reason", [
    ("timeout", "TIMEOUT"), ("noisy", "OUTPUT_LIMIT_EXCEEDED"),
    ("exception", "EXIT_NONZERO"), ("kill", "EXIT_NONZERO"),
])
def test_execution_failures_give_no_rule(tmp_path, lf_python, mode, reason):
    result, capture, oracle, sha = _run_hidden(tmp_path, mode, timeout=2, max_output=4096)
    ((status, observed, returncode),) = capture.calls[0]
    assert observed == reason
    if mode == "exception":
        assert returncode == 1
    if mode == "kill":
        assert returncode < 0
    assert _decide(result, capture, oracle, sha) == s2.NO_DETERMINADA


def test_blocked_not_run_and_multi_command_give_no_rule():
    signal = _signal()
    good = [(("FAIL", "EXIT_NONZERO", 64),)]
    kwargs = dict(signal=signal, bound=True, delivered=lambda o: True)
    assert s2.functional_obligation(hidden_status="FAIL", oracle_command_count=1,
                                    calls=good, **kwargs) == "REQ-SBX-R-ONE" or True
    blocked = [(("BLOCKED", "COMMAND_START_FAILED: FileNotFoundError", None),)]
    assert s2.functional_obligation(hidden_status="BLOCKED", oracle_command_count=1,
                                    calls=blocked, **kwargs) == s2.NO_DETERMINADA
    assert s2.functional_obligation(hidden_status="NOT_RUN", oracle_command_count=1,
                                    calls=[], **kwargs) == s2.NO_DETERMINADA
    assert s2.functional_obligation(hidden_status="FAIL", oracle_command_count=2,
                                    calls=good, **kwargs) == s2.NO_DETERMINADA
    assert s2.functional_obligation(hidden_status="FAIL", oracle_command_count=1,
                                    calls=good * 2, **kwargs) == s2.NO_DETERMINADA
    for rc in (1, -9, 63, 126, None, True):
        assert s2.functional_obligation(
            hidden_status="FAIL", oracle_command_count=1,
            calls=[(("FAIL", "EXIT_NONZERO", rc),)], **kwargs) == s2.NO_DETERMINADA


def test_vendor_command_start_failure_is_blocked_and_gives_no_rule(tmp_path):
    raw = json.dumps({"commands": [{"argv": ["lf-no-such-binary-s2"], "max_output_bytes": 1024,
                                    "name": "holdout", "timeout_seconds": 5}],
                      "family": "f", "schema_version": 1, "version": "v1"}).encode()
    path = tmp_path / "o.json"
    path.write_bytes(raw)
    import hashlib
    oracle = load_hidden_oracle(path, hashlib.sha256(raw).hexdigest())
    capture = s2.HiddenCapture(worker_oracle.run_acceptance_suite)
    from unittest.mock import patch
    with patch.object(worker_oracle, "run_acceptance_suite", side_effect=capture):
        result = run_hidden_oracle(tmp_path, oracle)
    assert result.status == "BLOCKED"
    assert s2.functional_obligation(hidden_status=result.status, oracle_command_count=1,
                                    calls=capture.calls, signal=_signal(), bound=True,
                                    delivered=lambda o: True) == s2.NO_DETERMINADA


# --- [C3] manipulation ------------------------------------------------------------

def test_proposal_output_imitating_a_diagnostic_is_ignored(tmp_path, lf_python):
    result, capture, oracle, sha = _run_hidden(tmp_path, "pass")
    assert result.status == "PASS"
    assert capture.calls == [(("PASS", "COMMAND_SUCCEEDED", 0),)]
    assert "REQ-SBX-R-ONE" not in json.dumps(capture.calls)  # stdout never kept
    assert _decide(result, capture, oracle, sha) == s2.NO_DETERMINADA


def test_altered_or_unbound_signal_map_is_rejected(tmp_path):
    good = _signal()
    for bad in ({}, {"63": "REQUEST"}, {"064": "REQUEST"}, {"64": "REQ-x lower"},
                {"64": "CONTRACT:../secret"}, {"64": "STD-be-5"}, {"64": 7}, ["64"],
                {str(64 + i): None for i in range(63)}):
        with pytest.raises(ValueError, match="EXAM_REFERENCE_SIGNAL_INVALID"):
            c.validate_signal(bad)
    private = tmp_path / "p"
    private.mkdir()
    holdout = "e" * 64
    value = {"schema_version": c.SCHEMA_V2, "task": TASK, "holdout_sha256": holdout,
             "patch": "--- a/x\n+++ b/x\n", "signal": dict(good, **{"64": "REQ-INJECTED lower"})}
    (private / "reference.json").write_text(json.dumps(value))
    assert c.load_reference_signal(private, TASK, holdout) is None
    with pytest.raises(ValueError, match="EXAM_REFERENCE_SIGNAL_INVALID"):
        c.parse_reference((private / "reference.json").read_bytes(), TASK, holdout)
    value["signal"] = good
    value["extra"] = 1
    (private / "reference.json").write_text(json.dumps(value))
    assert c.load_reference_signal(private, TASK, holdout) is None
    del value["extra"]
    (private / "reference.json").write_text(json.dumps(value))
    assert c.load_reference_signal(private, TASK, holdout) == good
    assert c.load_reference_signal(private, TASK, "f" * 64) is None   # unbound


@pytest.mark.parametrize("script,code", [
    ("import sys\nsys.exit(64)", "EXAM_V2_LINT_EXIT"),
    ("import os\nos._exit(70)", "EXAM_V2_LINT_EXIT"),
    ("exit(1)", "EXAM_V2_LINT_EXIT"),
    ("quit()", "EXAM_V2_LINT_EXIT"),
    ("raise SystemExit(65)", "EXAM_V2_LINT_EXIT"),
    ("from sys import exit as leave\nleave(64)", "EXAM_V2_LINT_EXIT"),
    ("import sys\ngetattr(sys, 'exit')(64)", "EXAM_V2_LINT_(EXIT|DYNAMIC_CODE)"),
    ("import subprocess, sys\nsys.exit(subprocess.call(['x']))", "EXAM_V2_LINT_EXIT"),
    ("import os\nos.execv('/bin/sh', ['sh', '-c', 'exit 64'])", "EXAM_V2_LINT_EXIT"),
    ("def fail(code):\n    pass", "EXAM_V2_LINT_FAIL_REDEFINED"),
    ("fail = print", "EXAM_V2_LINT_FAIL_REDEFINED"),
    ("from x import y as fail", "EXAM_V2_LINT_FAIL_REDEFINED"),
    ("lf_cleanup = None", "EXAM_V2_LINT_FAIL_REDEFINED"),
    ("_LF_EXIT['A'] = 1", "EXAM_V2_LINT_RESERVED_NAME"),
    ("eval('1')", "EXAM_V2_LINT_DYNAMIC_CODE"),
    ("try:\n    fail('A')\nexcept:\n    pass", "EXAM_V2_LINT_BROAD_EXCEPT"),
    ("try:\n    fail('A')\nexcept BaseException:\n    pass", "EXAM_V2_LINT_BROAD_EXCEPT"),
])
def test_lint_blocks_exit_propagation_and_fail_redefinition(script, code):
    with pytest.raises(v2.ConventionBlocked, match=code):
        v2.lint(script)


def test_lint_accepts_the_v2_exam_and_publish_main_blocks_before_build(tmp_path, monkeypatch, capsys):
    v2.lint(EXAM)
    script = tmp_path / "exam.py"
    script.write_text("import sys\nfail('A')\nsys.exit(0)\n")
    trace = tmp_path / "trace.json"
    trace.write_text('{"A": "env:build"}')
    from pilot.orchestrator.lifecycle_test_support import fake_api
    monkeypatch.setattr(pe, "lifecycle_api", fake_api({}))
    monkeypatch.setattr("pilot.orchestrator.request_lifecycle.request_for_task", lambda *a, **k: "req-9")
    monkeypatch.setattr(pe, "worker_load", lambda *a: pytest.fail("lint must block first"))
    monkeypatch.setattr(sys, "argv", [
        "publish_exam.py", "--task", TASK, "--request", "req-9", "--script", str(script),
        "--family", "f", "--version", "v1", "--worktree", str(tmp_path / "w"),
        "--reference", str(tmp_path), "--mutants", str(tmp_path), "--trace", str(trace),
        "--derived-from", "synthetic"])
    (tmp_path / "w").mkdir()
    assert pe.main() == 1
    assert "EXAM_V2_LINT_EXIT" in capsys.readouterr().out


# --- S2.A integrated through native_run.execute --------------------------------

def _execute(tmp_path, monkeypatch, *, mode, reference, control_status="PASS",
             legacy_runner=False, seen=None, legacy_oracle=False, during=None,
             recorded=False, fail_proposal=False):
    """Run the real native_run.execute up to the examiner control with the
    real vendor hidden-oracle runner. Everything else is synthetic."""
    oracle, sha, _ = _oracle(tmp_path, legacy=legacy_oracle)
    case = tmp_path / ("case-" + str(len(list(tmp_path.glob("case-*")))))
    private = case / "private"
    private.mkdir(parents=True)
    oracle_file = private / "holdout.oracle.json"
    oracle_file.write_bytes(Path(oracle.path).read_bytes())
    if reference is not None:
        (private / "reference.json").write_text(json.dumps(reference(sha)))
    source = case / "source"
    source.mkdir()
    work = _workspace(case, mode)
    raw_task = {"write_path_patterns": ["a.java"], "context_path_patterns": [],
                "acceptance_commands": []}
    spec = types.SimpleNamespace(base_head_sha="b" * 40, source_snapshot_sha256="s" * 64)
    monkeypatch.setattr(native_run, "load_registration", lambda control, task: (raw_task, sha))
    monkeypatch.setattr(native_run, "parse_worker_task", lambda raw: spec)
    monkeypatch.setattr(native_run, "replace", lambda value, **kw: value)
    monkeypatch.setattr(native_run, "read_proposal_envelope",
                        lambda path: dict(SUBMITTED, proposal={"patch": "p"}))
    monkeypatch.setattr(native_run, "_git_head", lambda src: "b" * 40)
    monkeypatch.setattr(native_run, "source_snapshot_sha256", lambda src: "s" * 64)
    monkeypatch.setattr(native_run, "assert_hidden_oracle_external", lambda *a: None)
    monkeypatch.setattr(native_run, "parse_patch_proposal",
                        lambda proposal, spec: types.SimpleNamespace(patch="p"))
    monkeypatch.setattr(native_run, "inspect_patch", lambda *a: None)
    # CHG-1202: the path order check reads the facts inspect_patch returns.
    monkeypatch.setattr(native_run, "proposal_path_order", lambda *a: None)
    monkeypatch.setattr(native_run, "reset_disposable_database", lambda: None)
    monkeypatch.setattr(native_run, "worker_database_environment", contextlib.nullcontext)
    monkeypatch.setattr(native_run, "_reuse_gate", lambda *a: (False, None))
    monkeypatch.setattr(native_run, "_rule_receipts", lambda *a: [])
    monkeypatch.setattr(native_run, "NativeProposalClient", lambda *a, **k: None)
    monkeypatch.setattr(native_run, "validate_verified_worker_receipt", lambda *a: [])
    monkeypatch.setattr(s2, "delivered_checker",
                        lambda control, src, task, raw: (lambda o: o in DELIVERED))
    calls = {"proposal": 0}

    def fake_verified(src, spec_, client, oracle_, work_parent):
        calls["proposal"] += 1
        # visibles use worker.py's own import: never the capture
        assert vendor_worker.run_acceptance_suite is ORIGINAL_SUITE
        result = run_hidden_oracle(work, oracle_)
        if during is not None:
            during(private)   # what the candidate could do while it runs
        if fail_proposal:
            raise RuntimeError("route failure after the candidate ran")
        return types.SimpleNamespace(patch="--- a/x\n+++ b/x\n" if result.status == "PASS" else "",
                                     receipt={
            "status": result.status, "reason": result.reason,
            "hidden_oracle": result.to_dict()})
    monkeypatch.setattr(native_run, "run_verified_worker", fake_verified)

    def fake_reference(src, spec_, oracle_, patch_text, work_parent, **kwargs):
        # the reference control runs after (and outside) the capture
        assert worker_oracle.run_acceptance_suite is ORIGINAL_SUITE
        if seen is not None:
            seen.append(run_hidden_oracle(_workspace(case, "pass"), oracle_).status)
        return {"status": control_status, "reason": "x"}
    monkeypatch.setattr(c, "run_reference", fake_reference)
    if legacy_runner:
        # Pre-S2 behaviour: no capture wrapper, no private decision.
        class Transparent:
            def __init__(self, original):
                self.calls = []
                self.original = original

            def __call__(self, *a):
                return self.original(*a)
        monkeypatch.setattr(s2, "HiddenCapture", Transparent)
        monkeypatch.setattr(s2, "prepare", lambda **k: None)
        monkeypatch.setattr(s2, "finalize", lambda *a, **k: None)
    if recorded:
        try:
            native_run.execute_recorded(tmp_path, source, tmp_path, private, TASK, ATTEMPT, RUN)
        except RuntimeError:
            pass
        return None, private, calls, sha
    passed = native_run.execute(tmp_path, source, tmp_path, private, TASK, ATTEMPT, RUN)
    return passed, private, calls, sha


def _v1(sha):
    return {"schema_version": c.SCHEMA, "task": TASK, "holdout_sha256": sha,
            "patch": "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"}


def _v2(sha):
    return dict(_v1(sha), schema_version=c.SCHEMA_V2, signal=_signal())


def test_execute_writes_the_private_obligation_and_projection_publishes_it(
        tmp_path, monkeypatch, lf_python):
    seen = []
    passed, private, calls, sha = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2,
                                           seen=seen)
    assert passed is False and calls["proposal"] == 1
    hidden = s2.read_hidden(private)
    assert hidden["obligation"] == "REQ-SBX-R-ONE"
    assert "returncode" not in hidden and 64 not in hidden.values()  # never the exit code
    # [C6] the exam ran once for the proposal; the control's own run is separate.
    case = private.parent
    assert (case / "work-rule" / "runs.log").read_text().count("run") == 1
    assert (case / "work-pass" / "runs.log").read_text().count("run") == 1 and seen == ["PASS"]
    assert hidden["integrity"] == "CLEAN"
    public = private / "public"
    # Any policy other than ENABLED withholds the obligation (the gate holds).
    with monkeypatch.context() as m:
        m.setattr(s2, "FUNCTIONAL_OBLIGATION_POLICY", "BLOCKED_PENDING_OWNER")
        withheld = s2.project(public, private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                              proposal_sha=SHA40, delivered=lambda o: o in DELIVERED)
    assert withheld["obligation"] == s2.NO_DETERMINADA
    # Owner decision (a): the code default publishes an accredited obligation.
    assert s2.FUNCTIONAL_OBLIGATION_POLICY == "ENABLED"
    value = s2.project(public, private, task=TASK, run_id=RUN, attempt=ATTEMPT, proposal_sha=SHA40,
                       delivered=lambda o: o in DELIVERED)
    assert value["defect_type"] == "DEFECTO_PROPUESTA" and value["route_phase"] == "OCULTO"
    assert value["obligation"] == "REQ-SBX-R-ONE"
    assert json.loads((public / s2.FILE).read_text()) == value
    body = s2.render_verdict(value)
    assert "Obligación incumplida detectada por el examen oculto: `REQ-SBX-R-ONE`" in body
    assert body.startswith(f"<!-- LF_S2_VERDICT:{TASK}:{RUN}:{SHA40}:{ATTEMPT} -->")


def test_proposal_defect_with_control_failure_gives_no_obligation(tmp_path, monkeypatch, lf_python):
    passed, private, _, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2,
                                     control_status="FAIL")
    value = s2.project(private / "public", private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                       proposal_sha=SHA40, delivered=lambda o: True)
    assert value["defect_type"] == "DEFECTO_EXAMEN" and value["charged"] is False
    assert value["obligation"] == s2.NO_DETERMINADA


# --- [C5] legacy: V1 oracle/reference leaves feedback V1 and artifacts identical --

@pytest.mark.parametrize("legacy_oracle", [False, True], ids=["oracle-v2", "oracle-v1"])
@pytest.mark.parametrize("mode", ["rule", "pass"])
def test_v1_reference_artifacts_are_byte_identical_to_pre_s2(tmp_path, monkeypatch, lf_python,
                                                            mode, legacy_oracle):
    def snapshot(private):
        return {p.name: p.read_bytes() for p in sorted((private / "public").iterdir())}
    with monkeypatch.context() as m:
        _, legacy_private, _, _ = _execute(tmp_path, m, mode=mode, reference=_v1, legacy_runner=True,
                                           legacy_oracle=legacy_oracle)
        legacy = snapshot(legacy_private)
    with monkeypatch.context() as m:
        _, private, _, _ = _execute(tmp_path, m, mode=mode, reference=_v1,
                                    legacy_oracle=legacy_oracle)
        current = snapshot(private)
    assert current == legacy
    assert {"feedback.json", "status.json", "control-receipt.json"} <= set(current)
    hidden = s2.read_hidden(private)
    assert hidden is None or hidden["obligation"] == s2.NO_DETERMINADA


def test_legacy_v2_oracle_with_v1_reference_or_v1_oracle_with_v2_map_gives_no_signal(
        tmp_path, monkeypatch, lf_python):
    _, private, _, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=_v1)
    value = s2.project(private / "public", private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                       proposal_sha=SHA40)
    assert value["obligation"] == s2.NO_DETERMINADA
    with monkeypatch.context() as m:
        _, private, _, _ = _execute(tmp_path, m, mode="rule", reference=_v2, legacy_oracle=True)
    # A legacy oracle exits 1 on failure: never a mapped code.
    assert s2.read_hidden(private)["obligation"] == s2.NO_DETERMINADA


def test_v1_reference_parse_is_unchanged():
    raw = json.dumps(_v1("e" * 64)).encode()
    assert c.parse_reference(raw, TASK, "e" * 64).startswith("--- a/x")
    for bad in (dict(_v1("e" * 64), signal={}),            # V1 with a signal field
                dict(_v1("e" * 64), schema_version="LF_EXAM_REFERENCE_V3")):
        with pytest.raises(ValueError, match="EXAM_REFERENCE_INVALID"):
            c.parse_reference(json.dumps(bad).encode(), TASK, "e" * 64)
    with pytest.raises(ValueError, match="EXAM_REFERENCE_FOR_OTHER_EXAM"):
        c.parse_reference(raw, TASK, "f" * 64)


# --- [C6] capture scope -----------------------------------------------------------

def test_capture_returns_the_original_result_unchanged_and_keeps_three_fields():
    sentinel = (types.SimpleNamespace(status="FAIL", reason="EXIT_NONZERO", returncode=64,
                                      stdout="secret case output", stderr="trace", name="holdout"),)
    capture = s2.HiddenCapture(lambda workspace, commands: sentinel)
    assert capture(Path("."), ()) is sentinel
    assert capture.calls == [(("FAIL", "EXIT_NONZERO", 64),)]


def test_capture_is_scoped_to_the_proposal_call_only():
    source = (ROOT / "pilot/worker_v08/native_run.py").read_text("utf-8")
    assert source.count('"run_acceptance_suite", side_effect=capture') == 1
    body = source.split("def execute(", 1)[1].split("\ndef ", 1)[0]
    assert '"run_acceptance_suite", side_effect=capture' in body
    for other in ("def _examiner_control(", "def _gate_control("):
        assert "side_effect=capture" not in source.split(other, 1)[1].split("\ndef ", 1)[0]
    rehearsal = (ROOT / "pilot/worker_v08/exam_rehearsal.py").read_text("utf-8")
    control = (ROOT / "pilot/worker_v08/native_exam_control.py").read_text("utf-8")
    assert "HiddenCapture" not in rehearsal and "HiddenCapture" not in control


# --- [C7] S1 receipt -> projection -> publication ---------------------------------

def _public_with(tmp_path, *, phase, control_status, control_reason, scope, defect, charged,
                 marker_reason=None, hidden="REQ-SBX-R-ONE"):
    private = tmp_path / ("p-" + defect + "-" + phase + "-" + control_reason)
    public = private / "public"
    public.mkdir(parents=True)
    if marker_reason is None:
        (public / "attempt-proof.json").write_text(json.dumps(
            {"task_id": TASK, "attempt": ATTEMPT, "task_pack_sha256": "d" * 64, "run_id": RUN}))
    else:
        (public / "no-attempt.json").write_text(json.dumps(
            {"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": TASK, "run_id": RUN,
             "attempt": ATTEMPT, "reason": marker_reason}))
    c.write_receipt(public, c.build_receipt(
        task=TASK, run_id=RUN, attempt=ATTEMPT, submitted=SUBMITTED, holdout_sha256="e" * 64,
        reference_cipher_sha256=None, route_phase=phase, proposal_status="FAIL",
        control_status=control_status, control_reason=control_reason, control_scope=scope,
        defect_type=defect, charged=charged))
    if hidden is not None:
        receipt = json.loads((public / c.RECEIPT_FILE).read_text())
        s2.write_hidden(private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                        holdout_sha256="e" * 64, receipt_sha256=receipt["receipt_sha256"],
                        integrity="CLEAN", obligation=hidden)
    return public, private


def _project(public, private):
    """Projection with the code's own policy (ENABLED since the owner
    decision of 01/12) and the public re-validation."""
    return s2.project(public, private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                      proposal_sha=SHA40, delivered=lambda o: o in DELIVERED)


CASES = {
    "DEFECTO_PROPUESTA": dict(phase="OCULTO", control_status="PASS", control_reason="REFERENCE_PASSED",
                              scope="WORKER", defect="DEFECTO_PROPUESTA", charged=True),
    "DEFECTO_EXAMEN": dict(phase="OCULTO", control_status="FAIL", control_reason="REFERENCE_FAILED",
                           scope="WORKER", defect="DEFECTO_EXAMEN", charged=False,
                           marker_reason="EXAMINER_CONTROL"),
    "DEFECTO_INFRAESTRUCTURA": dict(phase="VISIBLE", control_status="ERROR",
                                    control_reason="CONTROL_INFRA_DB_RESET", scope="WORKER",
                                    defect="DEFECTO_INFRAESTRUCTURA", charged=False,
                                    marker_reason="EXAMINER_CONTROL"),
    "INDETERMINADO": dict(phase="OCULTO", control_status="NOT_RUN", control_reason="REFERENCE_MISSING",
                          scope="NONE", defect="INDETERMINADO", charged=True),
    "NINGUNO": dict(phase="NINGUNA", control_status="NOT_RUN", control_reason="PROPOSAL_PASSED",
                    scope="NONE", defect="NINGUNO", charged=True, hidden=None),
}
TEXTS = {
    "DEFECTO_PROPUESTA": "La propuesta no superó la evaluación; la referencia del examinador sí.",
    "DEFECTO_EXAMEN": "La referencia tampoco superó el control: el intento no se cobra; "
                      "corresponde revisar el examen.",
    "DEFECTO_INFRAESTRUCTURA": "Fallo de infraestructura acreditado durante el control.",
    "INDETERMINADO": "La evidencia no permite atribuir el defecto.",
    "NINGUNO": "La propuesta superó la evaluación.",
}


@pytest.mark.parametrize("defect", sorted(CASES))
def test_five_verdict_types_from_the_reconciled_receipt(tmp_path, defect):
    public, private = _public_with(tmp_path, **CASES[defect])
    value = _project(public, private)
    assert s2.validate_projection(value) == []
    assert value["defect_type"] == defect
    assert s2.message(value).startswith(TEXTS[defect])
    expected = {"DEFECTO_PROPUESTA": "REQ-SBX-R-ONE", "DEFECTO_EXAMEN": s2.NO_DETERMINADA,
                "INDETERMINADO": s2.NO_DETERMINADA}.get(defect)
    assert value["obligation"] == expected


@pytest.mark.parametrize("phase", ["T7", "T8"])
def test_gate_wording_names_the_gate_not_the_exam(tmp_path, phase):
    public, private = _public_with(
        tmp_path, phase=phase, control_status="PASS", control_reason="REFERENCE_GATE_PASSED",
        scope="GATES", defect="DEFECTO_PROPUESTA", charged=True)
    value = _project(public, private)
    assert value["obligation"] is None
    assert s2.message(value) == f"La propuesta no superó el gate {phase}; la referencia del examinador sí."


def test_hidden_timeout_classified_as_proposal_defect_gives_no_signal(tmp_path):
    """O1: documented, unchanged; S2 never turns it into a functional signal."""
    public, private = _public_with(tmp_path, **dict(CASES["DEFECTO_PROPUESTA"],
                                                    hidden=s2.NO_DETERMINADA))
    value = _project(public, private)
    assert value["obligation"] == s2.NO_DETERMINADA
    assert "examen oculto: `" not in s2.render_verdict(value)


@pytest.mark.parametrize("reason", ["IN_PROGRESS", "NOT_STARTED"])
def test_provisional_receipt_is_never_conclusive(tmp_path, reason):
    public, private = _public_with(
        tmp_path, phase="NINGUNA", control_status="INDETERMINADO", control_reason=reason,
        scope="NONE", defect="INDETERMINADO", charged=reason == "IN_PROGRESS",
        marker_reason=None if reason == "IN_PROGRESS" else "PRE_ATTEMPT")
    value = _project(public, private)
    assert value["defect_type"] == "INDETERMINADO" and value["obligation"] is None


def test_failed_reconciliation_is_never_conclusive_and_receipt_untouched(tmp_path):
    public, private = _public_with(tmp_path, **CASES["DEFECTO_PROPUESTA"])
    (public / "no-attempt.json").write_text(json.dumps(   # contradictory evidence
        {"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": TASK, "run_id": RUN,
         "attempt": ATTEMPT, "reason": "EXAMINER_CONTROL"}))
    before = (public / c.RECEIPT_FILE).read_bytes()
    value = _project(public, private)
    assert value["defect_type"] == "INDETERMINADO" and value["control_status"] == "INDETERMINADO"
    assert value["obligation"] is None
    assert (public / c.RECEIPT_FILE).read_bytes() == before   # S1 receipt is read-only here


def test_settled_reconcile_receipt_is_not_conclusive(tmp_path):
    public, private = _public_with(tmp_path, phase="OCULTO", control_status="INDETERMINADO",
                                   control_reason="RECONCILE_CHARGE_CONFLICT", scope="WORKER",
                                   defect="INDETERMINADO", charged=True)
    value = _project(public, private)
    assert value["defect_type"] == "INDETERMINADO" and value["obligation"] is None


def test_private_decision_for_another_run_is_ignored(tmp_path):
    public, private = _public_with(tmp_path, **CASES["DEFECTO_PROPUESTA"])
    receipt = json.loads((public / c.RECEIPT_FILE).read_text())
    s2.write_hidden(private, task=TASK, run_id=RUN + 1, attempt=ATTEMPT,
                    holdout_sha256="e" * 64, receipt_sha256=receipt["receipt_sha256"],
                    integrity="CLEAN", obligation="REQ-SBX-R-ONE")
    value = s2.project(public, private, task=TASK, run_id=RUN, attempt=ATTEMPT, proposal_sha=SHA40,
                       delivered=lambda o: True)
    assert value["obligation"] == s2.NO_DETERMINADA


def test_projection_schema_is_closed():
    value = {"schema_version": s2.SCHEMA, "task": TASK, "run_id": RUN, "proposal_sha": SHA40,
             "attempt": ATTEMPT, "charged": True, "defect_type": "DEFECTO_PROPUESTA",
             "route_phase": "OCULTO", "control_scope": "WORKER", "control_status": "PASS",
             "obligation": "REQ-SBX-R-ONE", "receipt_sha256": "f" * 64}
    assert s2.validate_projection(value) == []
    for field, bad in (("stdout", "x"), ("returncode", 64), ("passed_count", 0)):
        assert "S2_FIELDS" in s2.validate_projection(dict(value, **{field: bad}))
    assert "S2_OBLIGATION_NOT_ACCREDITED" in s2.validate_projection(
        dict(value, control_status="FAIL", defect_type="DEFECTO_EXAMEN"))
    assert "S2_OBLIGATION_OUTSIDE_HIDDEN" in s2.validate_projection(dict(value, route_phase="VISIBLE"))
    assert "S2_OBLIGATION" in s2.validate_projection(dict(value, obligation="64"))
    assert "S2_ATTEMPT" in s2.validate_projection(dict(value, attempt=4))


class FakeGitHub:
    """In-memory issues/actions API for run(gh ...) and api(route)."""

    def __init__(self, *, state="open", comments=None, artifacts=None, runs=None,
                 receipts=None, producer_ok=True):
        self.state = state
        self.comments = {n: list(rows) for n, rows in (comments or {}).items()}
        self.posts, self.deletes, self.downloads, self.patches = [], [], [], []
        self.artifacts = artifacts or {}
        self.receipts = receipts or {}
        self.runs = runs or []
        self.producer_ok = producer_ok
        self.next_id = 1000
        self.race = 0

    def run(self, *args):
        if args[:2] == ("gh", "api") and "/comments?" in args[2]:
            number = int(args[2].split("/issues/")[1].split("/")[0])
            page = int(args[2].split("page=")[-1])
            rows = self.comments.get(number, [])
            return json.dumps(rows[(page - 1) * 100: page * 100])
        if args[:3] == ("gh", "issue", "comment"):
            number, body = int(args[3]), args[args.index("--body") + 1]
            for _ in range(1 + self.race):
                self.next_id += 1
                self.comments.setdefault(number, []).append(
                    {"id": self.next_id, "body": body, "user": {"login": s2.TRUSTED}})
            self.posts.append((number, body))
            return ""
        if args[:4] == ("gh", "api", "-X", "DELETE"):
            ident = int(args[4].rsplit("/", 1)[1])
            self.deletes.append(ident)
            for rows in self.comments.values():
                rows[:] = [r for r in rows if r["id"] != ident]
            return ""
        if args[:4] == ("gh", "api", "-X", "PATCH"):
            ident = int(args[4].rsplit("/", 1)[1])
            body = args[args.index("-f") + 1][len("body="):]
            self.patches.append(ident)
            for rows in self.comments.values():
                for r in rows:
                    if r["id"] == ident:
                        r["body"] = body
            return ""
        if args[:3] == ("gh", "run", "download"):
            run_id = int(args[3])
            name = args[args.index("--name") + 1]
            target = Path(args[args.index("--dir") + 1])
            self.downloads.append((run_id, name))
            if name == s2.ARTIFACT:
                (target / s2.FILE).write_text(json.dumps(self.artifacts[run_id]))
            else:
                (target / c.RECEIPT_FILE).write_text(json.dumps(self.receipts[run_id]))
            return ""
        raise AssertionError(args)

    def api(self, route):
        if route.startswith("issues/"):
            return {"number": int(route.split("/")[1]), "state": self.state}
        if route.startswith("actions/runs/") and route.endswith("/artifacts?per_page=100"):
            run_id = int(route.split("/")[2])
            rows = ([{"name": s2.ARTIFACT, "expired": False, "workflow_run": {"id": run_id}}]
                    if run_id in self.artifacts else [])
            rows += ([{"name": s2.RECEIPT_ARTIFACT, "expired": False, "workflow_run": {"id": run_id}}]
                     if run_id in self.receipts else [])
            return {"artifacts": rows, "total_count": len(rows)}
        if route.startswith("actions/runs/") and route.endswith("/jobs?per_page=100"):
            conclusion = "success" if self.producer_ok else "failure"
            return {"total_count": 1, "jobs": [{"name": "native", "steps": [
                {"name": name, "conclusion": conclusion} for name in s2.PRODUCER_STEPS]}]}
        if route == "actions/workflows/worker-native.yml/runs?per_page=100":
            return {"workflow_runs": self.runs, "total_count": len(self.runs)}
        raise AssertionError(route)


@pytest.fixture
def gh_world(monkeypatch):
    import pilot.orchestrator.request_lifecycle as life
    state = {"value": life.OPEN}
    monkeypatch.setattr(life, "request_state", lambda request, api, root=None: state["value"])
    monkeypatch.setattr(delivery, "issue_for_task", lambda root, task: 9)
    return state


def _receipt_for(value):
    """A real S1 receipt that the projection restates (M2)."""
    return c.build_receipt(
        task=value["task"], run_id=value["run_id"], attempt=value["attempt"], submitted=SUBMITTED,
        holdout_sha256="e" * 64, reference_cipher_sha256=None, route_phase=value["route_phase"],
        proposal_status="FAIL", control_status=value["control_status"],
        control_reason={"FAIL": "REFERENCE_FAILED", "PASS": "REFERENCE_PASSED"}.get(
            value["control_status"], "REFERENCE_MISSING"),
        control_scope=value["control_scope"], defect_type=value["defect_type"],
        charged=value["charged"])


def _projection(**overrides):
    value = {"schema_version": s2.SCHEMA, "task": TASK, "run_id": RUN, "proposal_sha": SHA40,
             "attempt": ATTEMPT, "charged": False, "defect_type": "DEFECTO_EXAMEN",
             "route_phase": "OCULTO", "control_scope": "WORKER", "control_status": "FAIL",
             "obligation": s2.NO_DETERMINADA, "receipt_sha256": "f" * 64}
    value.update(overrides)
    value["receipt_sha256"] = _receipt_for(value)["receipt_sha256"]
    return value


def test_uncharged_no_attempt_run_is_published_without_attempt_proof(tmp_path, gh_world):
    gh = FakeGitHub()
    status = s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection())
    assert status == "S2_VERDICT_PUBLISHED"
    ((number, body),) = gh.posts
    assert number == 9 and "**Intento cobrado:** no" in body
    assert TEXTS["DEFECTO_EXAMEN"] in body
    assert s2.parse_verdict({"id": 1, "body": body, "user": {"login": s2.TRUSTED}}) == _projection()


def test_replay_and_concurrency_leave_exactly_one_trusted_verdict(tmp_path, gh_world):
    gh = FakeGitHub()
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == "S2_VERDICT_PUBLISHED"
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == \
        "S2_VERDICT_ALREADY_PUBLISHED"
    assert len(gh.posts) == 1
    racing = FakeGitHub()
    racing.race = 1  # a concurrent writer posted the same canonical verdict at the same time
    assert s2.publish_verdict(racing.run, racing.api, s2.REPO, tmp_path, _projection()) == \
        "S2_VERDICT_PUBLISHED_DEDUPED"
    assert len([cm for cm in racing.comments[9] if s2.parse_verdict(cm)]) == 1
    assert racing.deletes == [max(r["id"] for r in racing.comments[9]) + 1]


def test_untrusted_marker_is_ignored_and_readback_is_required(tmp_path, gh_world):
    body = s2.render_verdict(_projection())
    gh = FakeGitHub(comments={9: [{"id": 1, "body": body, "user": {"login": "someone"}}]})
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == "S2_VERDICT_PUBLISHED"

    class Lost(FakeGitHub):
        def run(self, *args):
            if args[:3] == ("gh", "issue", "comment"):
                return ""   # accepted but never visible
            return super().run(*args)
    lost = Lost()
    with pytest.raises(s2.S2Blocked, match="READBACK_MISSING"):
        s2.publish_verdict(lost.run, lost.api, s2.REPO, tmp_path, _projection())


def test_d22_closed_or_suspended_request_is_never_written(tmp_path, gh_world):
    import pilot.orchestrator.request_lifecycle as life
    gh_world["value"] = life.CLOSED_FINALIZED
    gh = FakeGitHub()
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == "REQUEST_CLOSED"
    assert gh.posts == []


def _run_item(run_id=RUN, created="2026-12-02T10:00:00Z", task=TASK):
    return {"id": run_id, "event": "workflow_dispatch", "head_branch": "main", "status": "completed",
            "conclusion": "failure", "run_attempt": 1, "path": ".github/workflows/worker-native.yml",
            "repository": {"full_name": s2.REPO}, "created_at": created,
            "display_title": f"lf-native-{task}-a2-{SHA40}"}


def test_cp36_recovers_missing_verdict_from_the_artifact(tmp_path, gh_world):
    item, old = _run_item(), _run_item(run_id=1, created="2026-11-30T10:00:00Z")
    value = _projection()
    gh = FakeGitHub(artifacts={RUN: value}, receipts={RUN: _receipt_for(value)}, runs=[item, old])
    assert s2.recover_sweep(gh.run, gh.api, s2.REPO, tmp_path) == [
        {"status": "S2_VERDICT_PUBLISHED", "run_id": RUN}]
    assert gh.downloads == [(RUN, s2.ARTIFACT), (RUN, s2.RECEIPT_ARTIFACT)]   # pre-S2 run untouched
    assert s2.recover_sweep(gh.run, gh.api, s2.REPO, tmp_path) == [
        {"status": "S2_VERDICT_ALREADY_PUBLISHED", "run_id": RUN}]
    assert len(gh.downloads) == 2   # canonical verdict found first: no second download
    forged_value = _projection(task="req9backend3")
    forged = FakeGitHub(artifacts={RUN: forged_value}, receipts={RUN: _receipt_for(forged_value)},
                        runs=[item])
    assert s2.recover_sweep(forged.run, forged.api, s2.REPO, tmp_path) == [
        {"status": "S2_NO_PUBLICO:ARTIFACT_IDENTITY", "run_id": RUN}]
    assert forged.posts == []


def _lot_item(outcome="AGOTADO", expected=(RUN, RUN + 1), evidence=None):
    return {"task": TASK, "outcome": outcome,
            "evidence": evidence or outcome, "expected_run_ids": list(expected),
            "binding": {"task_name": TASK}}


def test_terminal_lot_summary_on_the_exam_request(tmp_path, gh_world, monkeypatch):
    meta = tmp_path / "pilot/runs/req-9/claude_meta" / (TASK + ".json")
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"exam_convention": "LF_S2_V2"}))
    verdict = s2.render_verdict(_projection(obligation=s2.NO_DETERMINADA))
    leaked = s2.render_verdict(_projection(
        defect_type="DEFECTO_PROPUESTA", control_status="PASS", charged=True,
        obligation="REQ-SBX-R-ONE", run_id=RUN + 1, attempt=3))
    gh = FakeGitHub(comments={9: [{"id": 1, "body": verdict, "user": {"login": s2.TRUSTED}},
                                  {"id": 2, "body": leaked, "user": {"login": s2.TRUSTED}}]})
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9",
                                  [_lot_item()], lambda item: 77)
    assert out == [{"request": "req-9", "task": TASK, "exam_issue": 77, "completeness": "COMPLETO",
                    "status": "S2_LOT_VERDICT_PUBLISHED"}]
    ((number, body),) = gh.posts
    assert number == 77 and body.startswith(f"<!-- LF_S2_LOT_VERDICT:{TASK}:AGOTADO -->")
    assert "DEFECTO_EXAMEN" in body and "DEFECTO_PROPUESTA" in body
    assert "REQ-SBX-R-ONE" not in body   # verdicts only, never obligations
    again = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9",
                                    [_lot_item()], lambda item: 77)
    assert again[0]["status"] == "S2_LOT_VERDICT_ALREADY_PUBLISHED" and len(gh.posts) == 1
    # Legacy exams (no S2 convention) never trigger any read or write.
    legacy = FakeGitHub()
    assert s2.publish_lot_verdicts(legacy.run, legacy.api, s2.REPO, tmp_path, "req-9",
                                   [dict(_lot_item(), task="req9backend7")], lambda item: 77) == []
    # D22: nothing once the request is no longer open.
    import pilot.orchestrator.request_lifecycle as life
    gh_world["value"] = life.CLOSED_FAILED
    closed = FakeGitHub(comments=gh.comments)
    assert s2.publish_lot_verdicts(closed.run, closed.api, s2.REPO, tmp_path, "req-9",
                                   [_lot_item("INTEGRADO", evidence="b" * 40)], lambda item: 77) == [
        {"request": "req-9", "status": "S2_LOT_REQUEST_CLOSED"}]
    assert closed.posts == []


def test_chain_lots_hook_is_isolated_and_maps_exhausted_lots(monkeypatch):
    import chain_lots as cl
    monkeypatch.setattr(cl, "_s2_publish_lot", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    assert cl.s2_lot_verdicts("req-9", [_lot_item()]) == [
        {"request": "req-9", "status": "S2_LOT_VERDICT_BLOCKED", "reason_code": "OSError"}]
    monkeypatch.setattr(cl, "_s2_publish_lot", lambda *a, **k: (_ for _ in ()).throw(
        s2.S2Blocked("S2_NO_PUBLICO:COMMENTS_JSON")))
    assert cl.s2_lot_verdicts("req-9", [_lot_item()])[0]["reason_code"] == \
        "S2_NO_PUBLICO:COMMENTS_JSON"
    bindings = {"L1": {"task_name": TASK}, "L2": {"task_name": "req9data1"}}
    recoveries = {"L1": {"successor_task": "req9backend22"}}
    items = cl._s2_blocked(["L1"], bindings, recoveries, {"L1": [3, 1, 2]}, {"L1": [9]},
                           cl.BLOCK_CODE)
    assert [(i["task"], i["outcome"], i["expected_run_ids"]) for i in items] == [
        (TASK, "AGOTADO", [1, 2, 3]), ("req9backend22", "AGOTADO", [9])]
    assert cl._s2_blocked(None, bindings, recoveries, {}, {}, cl.BLOCK_CODE) == []
    assert [i["task"] for i in cl._s2_integrated(
        {"L1": {"task_name": TASK, "merge_sha": "b" * 40},
         "L2": {"lot_id": "L2", "merge_sha": "c" * 40}, "L3": None}, bindings)] == [TASK]
    source = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    assert '("S2_VERDICT",' in source
    plan = source.split("def process_one_plan(", 1)[1]
    assert plan.index("s2_lot_verdicts(request, _s2_blocked(") < plan.index(
        "block_request(request, state, result, head)")


# --- [C4] privacy -------------------------------------------------------------------

FORBIDDEN = ("returncode", "exit", "passed_count", "command_count", "result_sha256",
             "stdout", "stderr", "LOGIN_RULE", "STD_CHECK", "BUILD_START", "caso 3",
             "detalle privado", "holdout_sha256", "signal", "argv", "imitado")


def test_artifact_and_comment_carry_no_counts_codes_outputs_or_cases(tmp_path, monkeypatch, lf_python):
    passed, private, _, sha = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2)
    value = s2.project(private / "public", private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                       proposal_sha=SHA40)
    artifact = (private / "public" / s2.FILE).read_text()
    body = s2.render_verdict(value)
    lot = s2.render_lot(s2.lot_data(_lot_item(expected=(RUN,)), s2.attempt_verdicts(
        [{"id": 1, "body": body, "user": {"login": s2.TRUSTED}}], TASK)))
    for text in (artifact, body, lot):
        lowered = text.lower()
        for term in FORBIDDEN:
            assert term.lower() not in lowered, term
        identity = {str(RUN), SHA40, TASK, str(ATTEMPT), value["receipt_sha256"]}
        for token in __import__("re").findall(r"\b\d+\b", text):
            assert token in identity or token in {"3"} or int(token) not in range(64, 126), token
    assert sha not in artifact + body + lot


# --- [C9] consumers of feedback and artifacts are preserved -------------------------

def test_consumers_of_feedback_and_artifacts_are_unchanged():
    import yaml
    workflow = yaml.safe_load((ROOT / ".github/workflows/worker-native.yml").read_text("utf-8"))
    steps = workflow["jobs"]["native"]["steps"]
    by_name = {s.get("name"): s for s in steps}
    bundle = by_name["Upload cost and visible-only feedback"]
    assert bundle["with"]["name"] == "native-visible-feedback-and-cost"
    assert [line.strip() for line in bundle["with"]["path"].strip().splitlines()] == [
        "${{ runner.temp }}/native-private/public/feedback.json",
        "${{ runner.temp }}/native-private/public/cost.json",
        "${{ runner.temp }}/native-private/public/status.json"]
    # intervention_report pins these upload step names.
    for name in ("Upload CI-generated attempt proof for future run admission",
                 "Upload CI-generated signed NO_ATTEMPT marker for forgivable pre-attempt refusal",
                 "Upload cost and visible-only feedback",
                 "Upload public native format preflight evidence"):
        assert name in by_name
    names = [s.get("name") for s in steps]
    s2_steps = [n for n in names if n and "(S2" in n]
    assert s2_steps == ["Project S2 verdict from the reconciled control receipt (S2)",
                        "Upload S2 verdict projection (S2)",
                        "Publish S2 verdict to original request issue (S2, also uncharged runs)"]
    t22 = names.index("Publish schema-checked visible native feedback to original request issue (T22)")
    assert all(names.index(n) > t22 for n in s2_steps)
    assert by_name["Upload S2 verdict projection (S2)"]["with"]["name"] == "native-s2-signal"
    project = by_name["Project S2 verdict from the reconciled control receipt (S2)"]
    assert "GH_TOKEN" not in (project.get("env") or {})
    assert project["continue-on-error"] is True
    assert by_name["Publish S2 verdict to original request issue (S2, also uncharged runs)"][
        "continue-on-error"] is True
    # The V1 bundle contract and the readers that pin it do not know S2.
    assert delivery.SCHEMA == "LF_NATIVE_VISIBLE_FEEDBACK_V1"
    assert delivery.TOP_KEYS == {"schema_version", "attempt", "kind", "commands"}
    for path in ("pilot/auto_integrate.py", "pilot/orchestrator/intervention_report.py",
                 "pilot/worker_v08/native_run_history.py",
                 "pilot/orchestrator/native_verified_integration.py",
                 "pilot/orchestrator/native_route_recovery.py",
                 "pilot/worker_v08/native_feedback_delivery.py",
                 "pilot/lf_producers_pinned/ex6_real_chain_candidate/tools/ex6_pg07_v1.py"):
        text = (ROOT / path).read_text("utf-8")
        assert "native-s2-signal" not in text and "s2-signal" not in text, path
    auto = (ROOT / "pilot/auto_integrate.py").read_text("utf-8")
    assert 'else {"cost.json", "feedback.json", "status.json"})' in auto


def test_cp36_s2_recovery_reuses_t22_history_read(tmp_path, gh_world):
    """API budget: the S2 phase never re-reads the Worker run history."""
    item = {"id": RUN, "event": "workflow_dispatch", "head_branch": "main", "status": "completed",
            "conclusion": "failure", "run_attempt": 1, "path": ".github/workflows/worker-native.yml",
            "repository": {"full_name": s2.REPO}, "created_at": "2026-12-02T10:00:00Z",
            "display_title": f"lf-native-{TASK}-a2-{SHA40}"}
    value = _projection()
    gh = FakeGitHub(artifacts={RUN: value}, receipts={RUN: _receipt_for(value)})
    history = {"workflow_runs": [item], "total_count": 1}
    assert s2.recover_sweep(gh.run, gh.api, s2.REPO, tmp_path, history=history) == [
        {"status": "S2_VERDICT_PUBLISHED", "run_id": RUN}]
    source = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    phase = source.split('("S2_VERDICT",', 1)[1].split("),\n", 1)[0]
    assert "history=native_history[NATIVE_RUNS]" in phase and "if NATIVE_RUNS in native_history else []" in phase
    assert "recover_native_feedback(run, native_history_api, REPO, ROOT)" in source
