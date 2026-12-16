"""S2 (CHG-0729): exam convention v2 at publication and in the T40 rehearsal.

Synthetic exams, references and mutants in a scratch git worktree; nothing
is encrypted with the real recipient and no historical exam is read.
Spec S2 v2 §6.8 (and §6.3 for the lint at publication).
"""
import hashlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))

from pilot.orchestrator import exam_convention_v2 as v2  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402
import native_exam_control as c  # noqa: E402

TASK = "req9backend2"
EXAM = '''
import pathlib, sys, time
value = pathlib.Path("src/value.txt").read_text().strip()
helper = lf_popen([sys.executable, "-c", "import time; time.sleep(60)"])
@lf_cleanup
def stop():
    pathlib.Path("cleaned").write_text("yes")
if value == "slow":
    time.sleep(60)
if value == "orphan":
    import subprocess
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                     start_new_session=True)
    fail("RULE_ONE")
if value == "env-only":
    fail("BUILD_START")
if value == "crash":
    raise RuntimeError("boom")
if value != "reference":
    fail("RULE_ONE")
'''
TRACE = {"RULE_ONE": "rule:SBX-R-ONE", "BUILD_START": "env:build"}


@pytest.fixture(autouse=True)
def no_real_gh(tmp_path, monkeypatch):
    """Network isolation, as in M3: any gh invocation fails the test."""
    bin_dir = tmp_path / "fake-gh-bin"
    bin_dir.mkdir()
    marker = tmp_path / "gh-invoked"
    gh = bin_dir / "gh"
    gh.write_text(f"#!/bin/sh\necho invoked >> '{marker}'\nexit 97\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setattr(pe, "command_env", lambda: dict(os.environ))
    # Deterministic: the interpreter by absolute path, never a host lf-python.
    monkeypatch.setattr(pe, "VENDOR_PATH", str(bin_dir))
    yield
    assert not marker.exists(), "a test shelled out to gh"


def _signal():
    return v2.build_signal(EXAM, TRACE, lot_rules={"REQ-SBX-R-ONE"},
                           delivered_standards=lambda: set(), public_path=lambda p: False)


def _raw(script=EXAM, timeout=30, max_output=8000):
    return pe.build_oracle(v2.wrap(script, v2.signal_digest(_signal())), name="holdout",
                           family="backend", version="v1", timeout=timeout, max_output=max_output)


def _worktree(tmp_path):
    work = tmp_path / "main"
    work.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "src").mkdir()
    (work / "src/value.txt").write_text("base")
    subprocess.run(["git", "add", "."], cwd=work, check=True)
    return work


def _overlay(tmp_path, name, value):
    folder = tmp_path / "overlays" / name
    (folder / "src").mkdir(parents=True)
    (folder / "src/value.txt").write_text(value)
    return folder


def test_vendor_loader_accepts_the_single_command_v2_oracle(tmp_path):
    raw = _raw()
    manifest = json.loads(raw)
    assert manifest["schema_version"] == 1 and len(manifest["commands"]) == 1
    pe.worker_load(raw, ROOT)   # real vendor load_hidden_oracle + external check
    assert v2.exit_map(EXAM) == {"BUILD_START": 64, "RULE_ONE": 65}
    assert _signal() == {"64": None, "65": "REQ-SBX-R-ONE"}


def test_reference_passes_and_functional_mutants_are_required(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "CLEANUP_PROBE_SECONDS", 1)
    work = _worktree(tmp_path)
    reference = _overlay(tmp_path, "ref", "reference")
    good = _overlay(tmp_path / "m", "wrong-value", "mutant")
    out = pe.exercise_v2(_raw(), work, reference, [good], sys.executable, _signal())
    assert out["results"] == {"reference": ("PASS", "COMMAND_SUCCEEDED", 0),
                              "wrong-value": ("FAIL", "EXIT_NONZERO", 65)}
    for value, label in (("env-only", "env"), ("crash", "crash"), ("slow", "slow")):
        weak = _overlay(tmp_path / ("w-" + label), label, value)
        raw = _raw(timeout=2) if value == "slow" else _raw()
        with pytest.raises(pe.ExamBlocked, match="EXAM_MUTANTS_NOT_FUNCTIONAL:" + label):
            pe.exercise_v2(raw, work, reference, [good, weak], sys.executable, _signal())
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_DOES_NOT_PASS"):
        pe.exercise_v2(_raw(), work, good, [good], sys.executable, _signal())
    with pytest.raises(pe.ExamBlocked, match="EXAM_WITHOUT_MUTANTS"):
        pe.exercise_v2(_raw(), work, reference, [], sys.executable, _signal())


def test_cleanup_is_accredited_after_fail_and_after_timeout(tmp_path):
    work = _worktree(tmp_path)
    for value in ("mutant", "slow"):
        case = tmp_path / ("case-" + value)
        case.mkdir()
        (case / "src").mkdir()
        (case / "src/value.txt").write_text(value)
        result, _ = pe.run_oracle_v2(_raw(), case, sys.executable,
                                     timeout=2 if value == "slow" else None)
        if value == "mutant":
            assert (result.status, result.reason, result.returncode) == ("FAIL", "EXIT_NONZERO", 65)
            assert (case / "cleaned").read_text() == "yes"   # finally ran
        else:
            assert result.reason == "TIMEOUT"   # whole group killed, nothing survives
    orphan = tmp_path / "case-orphan"
    (orphan / "src").mkdir(parents=True)
    (orphan / "src/value.txt").write_text("orphan")
    with pytest.raises(pe.ExamBlocked, match="EXAM_CLEANUP_LEAK"):
        pe.run_oracle_v2(_raw(), orphan, sys.executable)
    assert work.exists()


def test_time_budget_blocks_publication():
    pe.time_budget(600, 300)       # 2 x 15 min = 30 min: fits 35 - 3
    with pytest.raises(pe.ExamBlocked, match="EXAM_TIME_BUDGET_EXCEEDED"):
        pe.time_budget(700, 300)   # 2 x 16.7 min > 32 min


def test_reference_package_v2_round_trip_and_v1_unchanged():
    raw = _raw()
    sha = hashlib.sha256(raw).hexdigest()
    package = pe.reference_package(TASK, raw, "--- a/x\n+++ b/x\n", _signal())
    data = json.loads(package)
    assert data["schema_version"] == "LF_EXAM_REFERENCE_V2" and data["signal"] == _signal()
    assert c.parse_reference(package, TASK, sha) == "--- a/x\n+++ b/x\n"
    legacy = json.loads(pe.reference_package(TASK, raw, "p"))
    assert legacy == {"schema_version": "LF_EXAM_REFERENCE_V1", "task": TASK,
                      "holdout_sha256": sha, "patch": "p"}


def test_exam_signal_uses_lot_rules_and_delivered_standards(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    folder = root / "pilot/runs/req-9"
    (folder / "templates").mkdir(parents=True)
    (folder / "templates" / f"{TASK}.task.json").write_text(json.dumps(
        {"task_spec": {"write_path_patterns": ["a.java"]}}))
    (folder / "lots.json").write_text(json.dumps({"lots": [
        {"id": "L1", "area": "BACKEND", "write_paths": ["a.java"],
         "requirement_ids": ["REQ-SBX-R-ONE"]}]}))
    monkeypatch.setattr(pe, "public_task", lambda root, request, task, lot=None: task)
    worktree = tmp_path / "wt"
    receipt = worktree / ".lf/worker-context" / TASK / "lf_rules.receipt.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({"rule_ids": ["STD-BE-05"]}))
    (worktree / "contracts").mkdir()
    (worktree / "contracts/x.yaml").write_text("openapi: 3.0.0")
    trace = {"RULE_ONE": "rule:STD-BE-05", "BUILD_START": "contract:contracts/x.yaml"}
    assert pe.exam_signal(root, "req-9", TASK, EXAM, trace, worktree) == {
        "64": "CONTRACT:contracts/x.yaml", "65": "STD-BE-05"}
    with pytest.raises(pe.ExamBlocked, match="EXAM_SIGNAL_STD_NOT_DELIVERED:STD-GEN-01"):
        pe.exam_signal(root, "req-9", TASK, EXAM, dict(trace, RULE_ONE="rule:STD-GEN-01"), worktree)
    with pytest.raises(pe.ExamBlocked, match="EXAM_SIGNAL_CONTRACT_NOT_PUBLIC"):
        pe.exam_signal(root, "req-9", TASK, EXAM,
                       dict(trace, BUILD_START="contract:contracts/hidden.yaml"), worktree)
    assert pe.exam_signal(root, "req-9", TASK, EXAM,
                          dict(trace, BUILD_START="contract:a.java"), worktree)["64"] == "CONTRACT:a.java"


def _main_args(tmp_path, *extra, script=EXAM):
    exam = tmp_path / "exam.py"
    exam.write_text(script)
    trace = tmp_path / "trace.json"
    trace.write_text(json.dumps(TRACE))
    (tmp_path / "w").mkdir(exist_ok=True)
    (tmp_path / "mut").mkdir(exist_ok=True)
    return ["publish_exam.py", "--task", TASK, "--request", "req-9", "--script", str(exam),
            "--family", "backend", "--version", "v1", "--worktree", str(tmp_path / "w"),
            "--reference", str(tmp_path), "--mutants", str(tmp_path / "mut"),
            "--trace", str(trace), "--derived-from", "synthetic", *extra]


def _derivation():
    return {exit_code: {"kind": "rule", "derived_from": ["rule:SBX-R-ONE"], "expects": {}}
            for exit_code in _signal()}


def _stub_pipeline(tmp_path, monkeypatch, written):
    from pilot.orchestrator.lifecycle_test_support import fake_api
    monkeypatch.setattr(pe, "lifecycle_api", fake_api({}))
    monkeypatch.setattr("pilot.orchestrator.request_lifecycle.request_for_task", lambda *a, **k: "req-9")
    monkeypatch.setattr(pe, "ROOT", tmp_path)
    monkeypatch.setattr(pe, "storage_path", lambda key, root=None: tmp_path / "runs")
    for name in ("check_trace", "check_trace_lot", "lint_overlay_scope"):
        monkeypatch.setattr(pe, name, lambda *a, **k: None)
    monkeypatch.setattr(pe, "exam_signal", lambda *a: _signal())
    # CHG-0916: the per-case derivation is checked in its own tests
    # (test_chg0916_exam_derivation); here it is the validated result.
    monkeypatch.setattr(pe, "check_derivation", lambda *a: _derivation())
    # Rule ledger cut 2: the lot of the stubbed trace (its one rule has cases);
    # the declaration has its own tests (test_ledger_cut2_exam_rule_coverage).
    monkeypatch.setattr(pe, "lot_row", lambda *a: {"id": "SOL-001", "requirement_ids": ["REQ-SBX-R-ONE"]})
    # CHG-0755: the environment doctor checks the real session (fixed PATH, DB);
    # these tests stub every runtime step after the static checks.
    monkeypatch.setattr(pe, "environment_doctor", lambda *a: None)
    monkeypatch.setattr(pe, "visible_preflight", lambda *a: 60.0)
    monkeypatch.setattr(pe, "exercise_v2", lambda *a: {
        "results": {"reference": ("PASS", "COMMAND_SUCCEEDED", 0), "m": ("FAIL", "EXIT_NONZERO", 65)},
        "reference_seconds": 60.0})
    monkeypatch.setattr(pe, "reference_patch", lambda *a: "--- a/x\n+++ b/x\n")
    # CHG-0961: the reference gates have their own tests
    # (test_chg0961_exam_reference_gate); here they pass and are recorded.
    import contextlib

    @contextlib.contextmanager
    def gate_source(root, a):
        written.setdefault("_gates", []).append("source")
        yield {}, tmp_path, tmp_path
    monkeypatch.setattr(pe, "gate_source", gate_source)
    monkeypatch.setattr(pe, "check_reference_gates",
                        lambda *a: written.setdefault("_gates", []).append("T7/T8"))
    monkeypatch.setattr(pe, "check_reference_package",
                        lambda *a: written.setdefault("_gates", []).append("derivation"))
    (tmp_path / "pilot/holdouts").mkdir(parents=True)

    def encrypt(raw, recipient, identity, out):
        written[out.name] = raw
        out.write_bytes(b"cipher")
    monkeypatch.setattr(pe, "encrypt_roundtrip", encrypt)


def test_main_publishes_v2_reference_and_public_convention_marker(tmp_path, monkeypatch, capsys):
    written = {}
    _stub_pipeline(tmp_path, monkeypatch, written)
    monkeypatch.setattr(sys, "argv", _main_args(tmp_path))
    assert pe.main() == 0
    oracle = written[f"{TASK}.oracle.json.age"]
    assert "_LFExamFail" in "".join(json.loads(oracle)["commands"][0]["argv"])
    reference = json.loads(written[f"{TASK}.reference.json.age"])
    # CHG-0916: a new exam's reference carries its private derivation; rule
    # ledger cut 2: V4, V3 plus the sealed per-rule declaration.
    assert reference["schema_version"] == "LF_EXAM_REFERENCE_V4" and reference["signal"] == _signal()
    assert reference["derivation"] == _derivation()
    assert reference["rule_coverage"]["covered"] == {"REQ-SBX-R-ONE": sorted(_signal(), key=lambda c: (len(c), c))}
    meta = json.loads((tmp_path / "runs/req-9/claude_meta" / f"{TASK}.json").read_text())
    assert meta["exam_convention"] == "LF_S2_V2"
    assert set(meta) == {"holdout_ref", "holdout_sha256", "project_ref", "written_by",
                         "derived_from", "exam_convention",   # never the signal map
                         "rule_coverage_sha256", "not_examinable"}   # cut 2: never a case
    assert meta["not_examinable"] == []
    assert "EXAM_READY_TO_PUBLISH" in capsys.readouterr().out
    # CHG-0961: a new exam passes the reference gates, then the T40 derivation.
    assert written["_gates"] == ["source", "T7/T8", "derivation"]


def test_main_budget_overrun_blocks_before_encrypting(tmp_path, monkeypatch, capsys):
    written = {}
    _stub_pipeline(tmp_path, monkeypatch, written)
    monkeypatch.setattr(pe, "visible_preflight", lambda *a: 1000.0)
    monkeypatch.setattr(sys, "argv", _main_args(tmp_path))
    assert pe.main() == 1
    assert "EXAM_TIME_BUDGET_EXCEEDED" in capsys.readouterr().out
    assert written == {"_gates": ["source", "T7/T8"]}   # nothing encrypted


def test_v1_convention_only_adds_a_reference_to_a_legacy_exam(tmp_path, monkeypatch, capsys):
    written = {}
    _stub_pipeline(tmp_path, monkeypatch, written)
    monkeypatch.setattr(pe, "exercise", lambda *a: {"reference": True, "m": False})
    legacy = "import sys\ndef fail(c):\n    sys.exit(1)\nfail('RULE_ONE')\n"
    monkeypatch.setattr(sys, "argv", _main_args(tmp_path, "--convention", "v1", script=legacy))
    assert pe.main() == 1
    assert "EXAM_CONVENTION_V1_ONLY_FOR_LEGACY_REFERENCE" in capsys.readouterr().out
    raw = pe.build_oracle(legacy, name="holdout", family="backend", version="v1",
                          timeout=300, max_output=8000)
    meta = tmp_path / "runs/req-9/claude_meta" / f"{TASK}.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"holdout_sha256": hashlib.sha256(raw).hexdigest()}))
    (tmp_path / "pilot/holdouts" / f"{TASK}.oracle.json.age").write_bytes(b"old cipher")
    monkeypatch.setattr(sys, "argv", _main_args(tmp_path, "--convention", "v1", "--add-reference",
                                                script=legacy))
    assert pe.main() == 0
    reference = json.loads(written[f"{TASK}.reference.json.age"])
    assert reference["schema_version"] == "LF_EXAM_REFERENCE_V1" and "signal" not in reference
    assert (tmp_path / "pilot/holdouts" / f"{TASK}.oracle.json.age").read_bytes() == b"old cipher"
    assert "_gates" not in written   # CHG-0961: an exam already published keeps its controls


# --- T40 rehearsal: reference PASS on the original Worker within 35 min -------------

def _rehearse(tmp_path, monkeypatch, *, signal, seconds, status="PASS", derivation=None):
    import exam_rehearsal as rh
    import native_run
    import holdout_age
    data = tmp_path / "data"
    reg = data / "pilot/worker_v08/native_tasks" / f"{TASK}.json"
    reg.parent.mkdir(parents=True)
    reg.write_text(json.dumps({"holdout_ref": f"pilot/holdouts/{TASK}.oracle.json.age"}))
    monkeypatch.setattr(native_run, "load_registration", lambda d, t: ({}, "e" * 64))
    monkeypatch.setattr(holdout_age, "decrypt_private", lambda *a: None)
    monkeypatch.setattr(holdout_age, "decrypt_reference", lambda *a: Path("x"))
    monkeypatch.setattr(c, "load_reference", lambda p, t, s: "patch")
    monkeypatch.setattr(c, "load_reference_signal", lambda p, t, s: signal)
    monkeypatch.setattr(c, "load_reference_derivation", lambda p, t, s: derivation)
    monkeypatch.setattr("programming_agent_runner.worker_spec.parse_worker_task",
                        lambda raw: types.SimpleNamespace(base_head_sha="b" * 40, max_attempts=1))
    monkeypatch.setattr("dataclasses.replace", lambda value, **k: value)
    monkeypatch.setattr(rh.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(rh, "reference_gate_failure", lambda *a: None)
    monkeypatch.setattr("programming_agent_runner.worker_oracle.load_hidden_oracle", lambda *a: "oracle")
    import time as real_time
    clock = iter([1000.0, 1000.0 + seconds])
    monkeypatch.setattr(rh, "time", types.SimpleNamespace(
        monotonic=lambda: next(clock), monotonic_ns=real_time.monotonic_ns))
    ran = []

    def run_reference(*args, **kwargs):
        ran.append(kwargs)   # the original Worker path; no S2 capture involved
        return {"status": status, "reason": "x"}
    monkeypatch.setattr(c, "run_reference", run_reference)
    verdict = rh.rehearse(ROOT, data, TASK, tmp_path / "private", "age", "AGE-SECRET-KEY-1X")
    return verdict, ran


def test_rehearsal_accredits_the_measured_time_for_v2_exams(tmp_path, monkeypatch):
    verdict, ran = _rehearse(tmp_path, monkeypatch, signal=_signal(), seconds=600)
    # CHG-0916: a V2 reference has no per-case derivation: legacy, only noted.
    assert verdict == "REHEARSAL_PASS time_budget=21/35min derivation=LEGADO_SIN_DERIVACION" and len(ran) == 1


def test_rehearsal_blocks_a_v2_exam_that_does_not_fit(tmp_path, monkeypatch):
    verdict, _ = _rehearse(tmp_path, monkeypatch, signal=_signal(), seconds=1000)
    assert verdict.startswith("REHEARSAL_FAIL:EXAM_TIME_BUDGET_EXCEEDED")


def test_rehearsal_of_legacy_exams_is_unchanged(tmp_path, monkeypatch):
    verdict, _ = _rehearse(tmp_path, monkeypatch, signal=None, seconds=5000)
    assert verdict == "REHEARSAL_PASS derivation=LEGADO_SIN_DERIVACION"   # CHG-0916: still passes, noted


# --- CHG-0742: every exam case starts on a clean disposable database ---------

def _stateful(db):
    """A synthetic exam that depends on the database state: every case leaves
    a row; a case that finds a row already there fails with an env: code
    (not functional), as a mutant inheriting the reference's accounts did.
    CHG-0746: the case takes a stable minimum time inside the part the
    executor controls, so the timeout probe (<= reference / 2) always fires;
    a near-instant script could finish before it on a loaded runner."""
    script = (
        "import pathlib, time\n"
        "time.sleep(0.5)\n"
        f"db = pathlib.Path({str(db)!r})\n"
        "value = pathlib.Path('src/value.txt').read_text().strip()\n"
        "dirty = db.exists()\n"
        "db.write_text('row')\n"
        "if dirty:\n"
        "    fail('DB_DIRTY')\n"
        "if value != 'reference':\n"
        "    fail('RULE_ONE')\n")
    trace = {"RULE_ONE": "rule:SBX-R-ONE", "DB_DIRTY": "env:database"}
    signal = v2.build_signal(script, trace, lot_rules={"REQ-SBX-R-ONE"},
                             delivered_standards=lambda: set(), public_path=lambda p: False)
    raw = pe.build_oracle(v2.wrap(script, v2.signal_digest(signal)), name="holdout",
                          family="backend", version="v1", timeout=30, max_output=8000)
    return raw, signal


def _fake_database(monkeypatch, db, *, cleans=True, fails=False):
    """Stand-in for worker_db_env.reset_disposable_database (the disposable
    database is the file ``db``). Records every call."""
    from pilot.worker_v08 import worker_db_env
    calls = []

    def reset():
        calls.append("reset")
        if fails:
            raise ValueError("WORKER_DB_RESET_FAILED")
        if cleans:
            db.unlink(missing_ok=True)
    monkeypatch.setattr(worker_db_env, "reset_disposable_database", reset)
    return calls


def test_chg0742_mutant_is_functional_only_on_a_clean_database(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "CLEANUP_PROBE_SECONDS", 1)
    db = tmp_path / "disposable-db"
    raw, signal = _stateful(db)
    work = _worktree(tmp_path)
    reference = _overlay(tmp_path, "ref", "reference")
    mutant = _overlay(tmp_path / "m", "wrong-value", "mutant")
    # Before CHG-0742 (no reset between cases): the mutant inherits the
    # reference's row and fails for the env: code -> not functional.
    _fake_database(monkeypatch, db, cleans=False)
    with pytest.raises(pe.ExamBlocked, match="EXAM_MUTANTS_NOT_FUNCTIONAL:wrong-value"):
        pe.exercise_v2(raw, work, reference, [mutant], sys.executable, signal)
    # With the reset (Worker parity): the mutant fails on the lot rule.
    db.unlink(missing_ok=True)
    _fake_database(monkeypatch, db)
    out = pe.exercise_v2(raw, work, reference, [mutant], sys.executable, signal)
    assert out["results"] == {"reference": ("PASS", "COMMAND_SUCCEEDED", 0),
                              "wrong-value": ("FAIL", "EXIT_NONZERO", v2.exit_map(
                                  "fail('RULE_ONE')\nfail('DB_DIRTY')")["RULE_ONE"])}


def test_chg0742_reset_once_before_every_case_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "CLEANUP_PROBE_SECONDS", 1)
    db = tmp_path / "disposable-db"
    raw, signal = _stateful(db)
    work = _worktree(tmp_path)
    reference = _overlay(tmp_path, "ref", "reference")
    mutants = [_overlay(tmp_path / "m1", "a-mutant", "mutant-a"),
               _overlay(tmp_path / "m2", "b-mutant", "mutant-b")]
    calls = _fake_database(monkeypatch, db)
    original = pe.run_oracle_v2

    def run(raw, case, python, *, timeout=None):
        label = (case / "src/value.txt").read_text().strip()
        calls.append(("probe:" if timeout is not None else "run:") + label)
        return original(raw, case, python, timeout=timeout)
    monkeypatch.setattr(pe, "run_oracle_v2", run)
    pe.exercise_v2(raw, work, reference, mutants, sys.executable, signal)
    cases = calls[:6]
    assert cases == ["reset", "run:reference", "reset", "run:mutant-a", "reset", "run:mutant-b"]
    probes = calls[6:]
    assert probes and len(probes) % 2 == 0
    assert probes[0::2] == ["reset"] * (len(probes) // 2)          # one reset per probe attempt
    assert set(probes[1::2]) == {"probe:reference"}


def test_chg0742_failed_reset_blocks_with_its_own_code(tmp_path, monkeypatch):
    db = tmp_path / "disposable-db"
    raw, signal = _stateful(db)
    work = _worktree(tmp_path)
    reference = _overlay(tmp_path, "ref", "reference")
    mutant = _overlay(tmp_path / "m", "wrong-value", "mutant")
    calls = _fake_database(monkeypatch, db, fails=True)
    monkeypatch.setattr(pe, "run_oracle_v2",
                        lambda *a, **k: pytest.fail("no case may run on an unreset database"))
    with pytest.raises(pe.ExamBlocked) as blocked:
        pe.exercise_v2(raw, work, reference, [mutant], sys.executable, signal)
    assert str(blocked.value) == "EXAM_DB_RESET_FAILED" and calls == ["reset"]


def test_rejections_carry_only_the_executor_reason_and_exit_code(tmp_path, monkeypatch):
    """CHG-0755 (A3): the public block code says why, never what the oracle printed."""
    monkeypatch.setattr(pe, "CLEANUP_PROBE_SECONDS", 1)
    work = _worktree(tmp_path)
    crash = _overlay(tmp_path, "crash", "crash")              # RuntimeError("boom") -> 1
    with pytest.raises(pe.ExamBlocked) as blocked:
        pe.exercise_v2(_raw(), work, crash, [crash], sys.executable, _signal())
    assert str(blocked.value) == "EXAM_REFERENCE_DOES_NOT_PASS:EXIT_NONZERO:1"
    reference = _overlay(tmp_path, "ref", "reference")
    env_only = _overlay(tmp_path / "m1", "env", "env-only")   # BUILD_START -> 64, env: (no signal)
    with pytest.raises(pe.ExamBlocked) as blocked:
        pe.exercise_v2(_raw(), work, reference, [env_only, crash], sys.executable, _signal())
    assert str(blocked.value) == "EXAM_MUTANTS_NOT_FUNCTIONAL:crash=EXIT_NONZERO:1,env=EXIT_NONZERO:64"
    assert "boom" not in str(blocked.value) and "FAIL" not in str(blocked.value).split(":", 1)[1]
