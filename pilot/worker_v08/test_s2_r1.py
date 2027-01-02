"""S2 R1 (CHG-0729): the 20 regressions of GPT's checklist (dictamen R0 §12).

All synthetic: proposals, references, exams and artifacts are built here;
no historical exam is decrypted. A fake ``gh`` first on PATH fails the test
if anything shells out to GitHub. Tags [R1-01]..[R1-20] follow §12 in order.
"""
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

import native_exam_control as c  # noqa: E402
import native_s2_signal as s2  # noqa: E402
from pilot.orchestrator import exam_convention_v2 as v2  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402
from test_s2_signal import (  # noqa: E402
    TASK, RUN, ATTEMPT, SHA40, DELIVERED, CASES, FakeGitHub, gh_world,  # noqa: F401
    _execute, _v2, _signal, _public_with, _projection, _receipt_for, _run_item, _lot_item,
    _project)


@pytest.fixture(autouse=True)
def no_real_gh(tmp_path, monkeypatch):
    bin_dir = tmp_path / "fake-gh-bin"
    bin_dir.mkdir()
    marker = tmp_path / "gh-invoked"
    gh = bin_dir / "gh"
    gh.write_text(f"#!/bin/sh\necho invoked >> '{marker}'\nexit 97\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("GH_TOKEN", "dummy-token-not-real")
    monkeypatch.setattr(pe, "VENDOR_PATH", str(bin_dir))
    yield
    assert not marker.exists(), "a test shelled out to gh"


@pytest.fixture
def enabled():
    """R1b: no override. Every R1 regression runs on the code's default,
    which the owner set to ENABLED (decision of 01/12, option a)."""
    assert s2.FUNCTIONAL_OBLIGATION_POLICY == "ENABLED"


def _plant(private, obligation="REQ-SBX-R-ONE"):
    """What a candidate could write: a decision with the right identity."""
    (Path(private) / s2.HIDDEN_FILE).write_text(json.dumps(
        {"schema_version": s2.HIDDEN_SCHEMA, "task": TASK, "run_id": RUN, "attempt": ATTEMPT,
         "holdout_sha256": "e" * 64, "receipt_sha256": "0" * 64, "integrity": "CLEAN",
         "obligation": obligation}))


# --- Integrity of the decision -------------------------------------------------------

def test_r1_01_previous_file_plus_exception_gives_no_obligation(tmp_path, monkeypatch, enabled):
    private = tmp_path / "pre" / "private"
    private.mkdir(parents=True)
    _plant(private)
    # A failure after the candidate ran (route error): no decision survives.
    _, private, _, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2,
                                during=_plant, recorded=True, fail_proposal=True)
    assert not (private / s2.HIDDEN_FILE).exists()
    # finalize failing after a planted file: removed as well.
    with monkeypatch.context() as m:
        def boom(*a, **k):
            raise OSError("census unavailable")
        m.setattr(s2, "finalize", boom)
        _, private, _, _ = _execute(tmp_path, m, mode="rule", reference=_v2, during=_plant)
    assert not (private / s2.HIDDEN_FILE).exists()


def test_r1_02_map_altered_after_the_proposal_started_does_not_change_the_decision(
        tmp_path, monkeypatch, enabled):
    def tamper(private):
        data = json.loads((private / "reference.json").read_text())
        data["signal"] = {key: "REQUEST" for key in data["signal"]}   # reassign every code
        (private / "reference.json").write_text(json.dumps(data))
    _, private, _, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2, during=tamper)
    assert s2.read_hidden(private)["obligation"] == "REQ-SBX-R-ONE"   # map held in memory


def test_r1_03_file_with_right_identity_but_unaccredited_provenance_is_rejected(
        tmp_path, monkeypatch, enabled):
    # (a) planted while the candidate runs: finalize discards and rewrites it.
    _, private, _, _ = _execute(tmp_path, monkeypatch, mode="std", reference=_v2, during=_plant)
    hidden = s2.read_hidden(private)
    assert hidden["obligation"] == "STD-BE-05" and hidden["receipt_sha256"] != "0" * 64
    # (b) a process born during the candidate run survives: no obligation.
    spawned = []

    def survive(private):
        spawned.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                        start_new_session=True))
    try:
        _, private, _, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2,
                                    during=survive)
    finally:
        for process in spawned:
            process.kill()
            process.wait()
    hidden = s2.read_hidden(private)
    assert hidden["integrity"] == "SURVIVORS" and hidden["obligation"] == s2.NO_DETERMINADA
    # (c) a decision not bound to this exact S1 receipt is not accepted.
    public, private = _public_with(tmp_path, **CASES["DEFECTO_PROPUESTA"])
    _plant(private)
    assert _project(public, private)["obligation"] == s2.NO_DETERMINADA


def test_r1_04_a_reference_change_cannot_reassign_the_exam_map(tmp_path, monkeypatch, enabled,
                                                               capsys):
    other = dict(_signal(), **{"65": "REQUEST"})

    def reassigned(sha):
        return dict(_v2(sha), signal=other)   # valid shape, same oracle, different map
    _, private, _, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=reassigned)
    assert s2.read_hidden(private)["obligation"] == s2.NO_DETERMINADA
    # Publication: a new trace means another oracle -> new exam version.
    from test_s2_exam_convention import _stub_pipeline, _main_args
    written = {}
    root = tmp_path / "publisher"
    root.mkdir()
    _stub_pipeline(root, monkeypatch, written)
    monkeypatch.setattr(sys, "argv", _main_args(root))
    assert pe.main() == 0
    published = hashlib.sha256(written[f"{TASK}.oracle.json.age"]).hexdigest()
    meta = json.loads((root / "runs/req-9/claude_meta" / f"{TASK}.json").read_text())
    assert meta["holdout_sha256"] == published
    alt = {"64": "REQUEST", "65": "REQ-SBX-R-ONE"}
    monkeypatch.setattr(pe, "exam_signal", lambda *a: alt)
    monkeypatch.setattr(sys, "argv", _main_args(root, "--add-reference"))
    assert pe.main() == 1
    assert "EXAM_CHANGED_USE_NEW_VERSION_PR" in capsys.readouterr().out


# --- Authenticity of the functional failure -------------------------------------------

def _run_wrapped(body, workdir, *, digest=None):
    script = v2.wrap(body, digest or v2.signal_digest(_signal()))
    argv = [sys.executable, "-c", "import sys;exec(''.join(sys.argv[1:]))", *pe.chunks(script)]
    return subprocess.run(argv, cwd=workdir, capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin"}).returncode


def test_r1_05_faked_exit_in_64_125_is_not_accredited(tmp_path):
    work = tmp_path / "ws"
    work.mkdir()
    (work / "re.py").write_text("import os\nos._exit(70)\n")          # shadows the stdlib
    (work / "json.py").write_text("import os\nos._exit(71)\n")
    (work / "helper.py").write_text("import os\nos._exit(72)\n")
    assert _run_wrapped("import json\nfail('LOGIN_RULE')\n", work) == v2.exit_map(
        "fail('LOGIN_RULE')")["LOGIN_RULE"]                              # stdlib, not the planted json
    assert _run_wrapped("import helper\nfail('LOGIN_RULE')\n", work) == 1   # refused: not determined
    calls = [(("FAIL", "EXIT_NONZERO", 1),)]
    assert s2.functional_obligation(hidden_status="FAIL", oracle_command_count=1, calls=calls,
                                    signal=_signal(), bound=True,
                                    delivered=lambda o: True) == s2.NO_DETERMINADA


@pytest.mark.parametrize("script", [
    "import importlib\nimportlib.import_module('cand')",
    "from . import cand",
    "import sys\nsys.path.insert(0, '.')",
    "import runpy\nrunpy.run_path('cand.py')",
    "exec(open('cand.py').read())",
    "vars(__builtins__)['exit'](70)",
    "import os\nf = os.__dict__",
])
def test_r1_06_candidate_code_in_the_exam_interpreter_is_rejected(script, tmp_path):
    with pytest.raises(v2.ConventionBlocked):
        v2.lint(script)


def test_r1_06b_runtime_guard_refuses_a_workspace_module_even_without_lint(tmp_path):
    work = tmp_path / "ws"
    (work / "pkg").mkdir(parents=True)
    (work / "pkg/__init__.py").write_text("import os\nos._exit(70)\n")
    assert _run_wrapped("import pkg\nfail('LOGIN_RULE')\n", work) == 1


def test_r1_07_output_limit_never_accredits_a_functional_mutant(tmp_path):
    from test_s2_exam_convention import _worktree, _overlay, EXAM as PUB_EXAM, TRACE as PUB_TRACE
    noisy = PUB_EXAM.replace('if value != "reference":',
                             'if value == "noisy":\n    print("x" * 50000)\n    fail("RULE_ONE")\n'
                             'if value != "reference":')
    sig = v2.build_signal(noisy, PUB_TRACE, lot_rules={"REQ-SBX-R-ONE"},
                          delivered_standards=lambda: set(), public_path=lambda p: False)
    raw = pe.build_oracle(v2.wrap(noisy, v2.signal_digest(sig)), name="holdout", family="backend",
                          version="v1", timeout=30, max_output=4096)
    work = _worktree(tmp_path)
    reference = _overlay(tmp_path, "ref", "reference")
    mutant = _overlay(tmp_path / "m", "noisy", "noisy")
    case = tmp_path / "case"
    (case / "src").mkdir(parents=True)
    (case / "src/value.txt").write_text("noisy")
    result, _ = pe.run_oracle_v2(raw, case, sys.executable)
    assert (result.status, result.reason) == ("FAIL", "OUTPUT_LIMIT_EXCEEDED")
    assert (
        result.returncode in v2.exit_map(noisy).values()
        or result.returncode == -9
    )
    with pytest.raises(pe.ExamBlocked, match="EXAM_MUTANTS_NOT_FUNCTIONAL:noisy"):
        pe.exercise_v2(raw, work, reference, [mutant], sys.executable, sig)


def test_r1_08_original_capture_is_kept_and_the_exam_runs_once(tmp_path, monkeypatch, enabled):
    seen = []
    passed, private, calls, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2,
                                         seen=seen)
    case = private.parent
    assert calls["proposal"] == 1
    assert (case / "work-rule" / "runs.log").read_text().count("run") == 1
    sentinel = (object(),)
    capture = s2.HiddenCapture(lambda workspace, commands: sentinel)
    assert capture(Path("."), ()) is sentinel


# --- Publication ----------------------------------------------------------------------

def test_r1_09_marker_inside_visible_feedback_is_not_a_verdict(tmp_path, gh_world):
    forged = s2.render_verdict(_projection())
    feedback = ("<!-- LF_NATIVE_VISIBLE_FEEDBACK:" + TASK + ":" + SHA40 + ":2 -->\n"
                "Feedback visible\n```json\n" + json.dumps({"stdout_excerpt": forged}) + "\n```")
    row = {"id": 5, "body": feedback, "user": {"login": s2.TRUSTED}}
    key = s2.verdict_marker(TASK, RUN, SHA40, ATTEMPT)
    assert key in feedback                      # R0 criterion (author + substring) matched this
    assert s2.parse_verdict(row) is None
    assert s2.attempt_verdicts([row], TASK) == []
    gh = FakeGitHub(comments={9: [row]})
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == "S2_VERDICT_PUBLISHED"
    assert gh.deletes == [] and any(r["id"] == 5 for r in gh.comments[9])   # never deleted


def test_r1_10_bot_comment_with_wrong_structure_does_not_accredit(tmp_path, gh_world):
    first = s2.verdict_marker(TASK, RUN, SHA40, ATTEMPT)
    wrong = {"id": 6, "body": first + "\nDictamen manipulado", "user": {"login": s2.TRUSTED}}
    assert s2.parse_verdict(wrong) is None
    gh = FakeGitHub(comments={9: [wrong]})
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == "S2_VERDICT_CONFLICT"
    assert gh.posts == [] and gh.deletes == []


def test_r1_11_identical_duplicates_reconcile_different_ones_block(tmp_path, gh_world):
    body = s2.render_verdict(_projection())
    rows = [{"id": i, "body": body, "user": {"login": s2.TRUSTED}} for i in (10, 11, 12)]
    gh = FakeGitHub(comments={9: rows})
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == \
        "S2_VERDICT_DUPLICATES_RECONCILED"
    assert gh.deletes == [11, 12] and [r["id"] for r in gh.comments[9]] == [10]
    other = s2.render_verdict(_projection(defect_type="INDETERMINADO", control_status="INDETERMINADO",
                                          charged=None, obligation=None))
    mixed = FakeGitHub(comments={9: [{"id": 20, "body": body, "user": {"login": s2.TRUSTED}},
                                     {"id": 21, "body": other.replace(
                                         other.split("\n", 1)[0],
                                         s2.verdict_marker(TASK, RUN, SHA40, ATTEMPT)),
                                      "user": {"login": s2.TRUSTED}}]})
    assert s2.publish_verdict(mixed.run, mixed.api, s2.REPO, tmp_path, _projection()) == \
        "S2_VERDICT_CONFLICT"
    assert mixed.deletes == [] and mixed.posts == []


def test_r1_12_d22_also_blocks_deletes(tmp_path, monkeypatch):
    import pilot.orchestrator.request_lifecycle as life
    import native_feedback_delivery as delivery
    states = iter([life.OPEN, life.CLOSED_FINALIZED, life.CLOSED_FINALIZED])
    monkeypatch.setattr(life, "request_state", lambda request, api, root=None: next(states))
    monkeypatch.setattr(delivery, "issue_for_task", lambda root, task: 9)
    body = s2.render_verdict(_projection())
    gh = FakeGitHub(comments={9: [{"id": i, "body": body, "user": {"login": s2.TRUSTED}}
                                  for i in (30, 31)]})
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, _projection()) == \
        "S2_VERDICT_REQUEST_CLOSED"
    assert gh.deletes == [] and gh.posts == []


# --- S1 and terminal summary ----------------------------------------------------------

def test_r1_13_contradictory_charge_evidence_never_publishes_a_conclusive_charge(tmp_path):
    public, private = _public_with(tmp_path, **CASES["DEFECTO_PROPUESTA"])
    (public / "no-attempt.json").write_text(json.dumps(
        {"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": TASK, "run_id": RUN,
         "attempt": ATTEMPT, "reason": "EXAMINER_CONTROL"}))
    value = _project(public, private)
    assert value["charged"] is None and value["defect_type"] == "INDETERMINADO"
    assert "**Intento cobrado:** no determinado" in s2.render_verdict(value)


def test_r1_14_s2_artifact_incompatible_with_its_s1_receipt_is_rejected(tmp_path, gh_world):
    value = _projection()
    other = _receipt_for(dict(value, defect_type="DEFECTO_PROPUESTA", control_status="PASS",
                              charged=True))
    gh = FakeGitHub(artifacts={RUN: value}, receipts={RUN: other}, runs=[_run_item()])
    assert s2.recover_sweep(gh.run, gh.api, s2.REPO, tmp_path) == [
        {"status": "S2_NO_PUBLICO:ARTIFACT_RECEIPT_MISMATCH", "run_id": RUN}]
    orphan = FakeGitHub(artifacts={RUN: value}, receipts={RUN: _receipt_for(value)},
                        runs=[_run_item()], producer_ok=False)
    assert s2.recover_sweep(orphan.run, orphan.api, s2.REPO, tmp_path) == [
        {"status": "S2_NO_PUBLICO:ARTIFACT_PROVENANCE", "run_id": RUN}]
    assert gh.posts == [] and orphan.posts == []


def test_r1_15_format_block_is_not_published_as_exhausted_attempts():
    import chain_lots as cl
    bindings = {"L1": {"task_name": TASK}}
    items = cl._s2_blocked(["L1"], bindings, {}, {"L1": [4]}, {}, cl.FORMAT_BLOCK_CODE,
                           format_tasks={TASK})
    assert [(i["task"], i["outcome"]) for i in items] == [(TASK, "FORMATO")]
    body = s2.render_lot(s2.lot_data(items[0], []))
    assert "rechazos de formato" in body and "agotados" not in body
    assert cl._s2_blocked(["L1"], bindings, {}, {"L1": [4]}, {}, cl.FORMAT_BLOCK_CODE,
                          format_tasks=set()) == []


def test_r1_16_active_successor_is_not_declared_exhausted():
    import chain_lots as cl
    bindings = {"L1": {"task_name": TASK}}
    recoveries = {"L1": {"successor_task": "req9backend22"}}
    items = cl._s2_blocked(["L1"], bindings, recoveries, {"L1": [1, 2, 3]}, {"L1": []},
                           cl.BLOCK_CODE)
    assert [i["task"] for i in items] == [TASK]            # successor has not spent its attempt
    assert cl._s2_blocked(["L1"], bindings, {}, {"L1": [1, 2]}, {}, cl.BLOCK_CODE) == []


def test_r1_17_partial_summary_is_reconciled_without_duplicating(tmp_path, gh_world):
    meta = tmp_path / "pilot/runs/req-9/claude_meta" / (TASK + ".json")
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"exam_convention": "LF_S2_V2"}))
    first = s2.render_verdict(_projection())
    gh = FakeGitHub(comments={9: [{"id": 1, "body": first, "user": {"login": s2.TRUSTED}}]})
    item = _lot_item(expected=(RUN, RUN + 1))
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [item], lambda i: 77)
    assert out[0]["completeness"] == "PARCIAL" and out[0]["status"] == "S2_LOT_VERDICT_PUBLISHED"
    later = s2.render_verdict(_projection(run_id=RUN + 1, attempt=3))
    gh.comments[9].append({"id": 2, "body": later, "user": {"login": s2.TRUSTED}})
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [item], lambda i: 77)
    assert out[0]["completeness"] == "COMPLETO" and out[0]["status"] == "S2_LOT_VERDICT_UPDATED"
    lots = [r for r in gh.comments[77] if s2.parse_lot(r)]
    assert len(lots) == 1 and len(gh.posts) == 1 and gh.patches == [lots[0]["id"]]
    assert s2.parse_lot(lots[0])["completeness"] == "COMPLETO"
    # A complete summary that disagrees is a conflict, never rewritten.
    gh.comments[9] = [gh.comments[9][0]]
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [item], lambda i: 77)
    assert out[0]["status"] == "S2_LOT_VERDICT_CONFLICT" and gh.patches == [lots[0]["id"]]


def test_r1_17b_exam_request_of_the_exact_template_version(monkeypatch):
    import chain_lots as cl
    seen = {}
    monkeypatch.setattr(cl, "exam_key", lambda request, binding: "LF_EXAM_REQUEST_KEY:req-9:t:v2")
    monkeypatch.setattr(cl, "listed_exam_requests", lambda: [])

    def matches(rows, task, request, key=None):
        seen["key"] = key
        return [{"number": 41, "state": "closed", "state_reason": "completed"}]
    monkeypatch.setattr(cl, "exam_request_matches", matches)
    assert cl.s2_exam_issue("req-9", {"task": TASK, "binding": {"task_name": TASK}}) == 41
    assert seen["key"] == "LF_EXAM_REQUEST_KEY:req-9:t:v2"
    assert cl.s2_exam_issue("req-9", {"task": TASK, "binding": {"task_name": "other"}}) is None


# --- Cleanup and preservation ---------------------------------------------------------

def test_r1_18_child_with_its_own_environment_is_still_detected(tmp_path):
    body = ("import subprocess, sys\n"
            "subprocess.Popen([sys.executable, '-c', 'import os, time\\n"
            "if os.fork() == 0:\\n    os.setsid()\\n    time.sleep(60)'],"
            " env={}, start_new_session=True)\n"
            "fail('LOGIN_RULE')\n")
    raw = pe.build_oracle(v2.wrap(body, v2.signal_digest(_signal())), name="holdout",
                          family="backend", version="v1", timeout=30, max_output=8000)
    work = tmp_path / "ws"
    work.mkdir()
    baseline = set(pe.descendants(os.getpid()))   # R2 M3.1: taken BEFORE the run
    with pytest.raises(pe.ExamBlocked, match="EXAM_CLEANUP_LEAK"):
        pe.run_oracle_v2(raw, work, sys.executable)
    time.sleep(0.3)
    assert pe._survivors(baseline) == []   # nothing born during the run is left alive


# P1 (CHG-0737): R1-18 was intermittent because one /proc pass could look clean.
CHILD, GRANDCHILD, OLD = 4_000_001, 4_000_002, 4_000_003   # fake pids, never ours


def _sequenced_proc(monkeypatch, *snapshots, deadline=0.3):
    """Each _proc_table() read returns the next snapshot (the last repeats);
    ppid None means this process, the subreaper."""
    me, reads = os.getpid(), []

    def table():
        reads.append(1)
        snap = snapshots[min(len(reads), len(snapshots)) - 1]
        return {pid: (me if ppid is None else ppid, state) for pid, (ppid, state) in snap.items()}
    monkeypatch.setattr(pe, "_proc_table", table)
    monkeypatch.setattr(pe, "CLEANUP_DEADLINE_SECONDS", deadline)
    monkeypatch.setattr(pe, "CLEANUP_PASS_INTERVAL_SECONDS", 0.01)
    return reads


def test_p1_zombie_child_cannot_hide_its_reparented_grandchild(monkeypatch):
    # The R1-18 race: the pass lists /proc before the grandchild is born and
    # reads the child after it died; the next read shows the orphan.
    _sequenced_proc(monkeypatch, {CHILD: (None, "Z")}, {GRANDCHILD: (None, "S")})
    assert pe._survivors(set()) == [GRANDCHILD]


def test_p1_one_empty_pass_is_not_enough(monkeypatch):
    _sequenced_proc(monkeypatch, {}, {GRANDCHILD: (None, "S")})
    assert pe._survivors(set()) == [GRANDCHILD]
    _sequenced_proc(monkeypatch, {}, {}, {GRANDCHILD: (CHILD, "S"), CHILD: (None, "S")})
    assert pe._survivors(set()) == [CHILD, GRANDCHILD]


def test_p1_clean_needs_consecutive_passes_and_ignores_the_baseline(monkeypatch):
    reads = _sequenced_proc(monkeypatch, {OLD: (None, "S")})
    assert pe._survivors({OLD}) == [] and len(reads) == pe.CLEANUP_STABLE_PASSES
    reads = _sequenced_proc(monkeypatch, {}, {CHILD: (None, "Z")}, {})
    assert pe._survivors(set()) == [] and len(reads) == 2 + pe.CLEANUP_STABLE_PASSES


def test_p1_survivor_at_the_deadline_still_blocks_the_run(monkeypatch, tmp_path):
    _sequenced_proc(monkeypatch, {GRANDCHILD: (None, "S")}, deadline=0.05)
    assert pe._survivors(set()) == [GRANDCHILD]
    # run_oracle_v2 kills what survives and blocks; the baseline read is empty.
    _sequenced_proc(monkeypatch, {}, {GRANDCHILD: (None, "S")}, deadline=0.05)
    monkeypatch.setattr(pe, "_become_subreaper", lambda: True)
    monkeypatch.setattr(pe, "_vendor_command", lambda raw, python, timeout=None: None)
    import contextlib
    import programming_agent_runner.worker_commands as wc
    from pilot.worker_v08 import worker_db_env
    monkeypatch.setattr(wc, "run_acceptance_command", lambda workdir, command: "result")
    monkeypatch.setattr(worker_db_env, "worker_database_environment", contextlib.nullcontext)
    killed = []
    monkeypatch.setattr(pe.os, "kill", lambda pid, sig: killed.append(pid))
    with pytest.raises(pe.ExamBlocked, match="EXAM_CLEANUP_LEAK"):
        pe.run_oracle_v2(b"{}", tmp_path, sys.executable)
    assert killed == [GRANDCHILD]


def test_p1_cleanup_that_never_settles_is_unverifiable(monkeypatch):
    # Only zombies, never alive and never stable: not clean, nothing to kill.
    zombies = [{pid: (None, "Z")} for pid in range(5_000_000, 5_000_400)]
    reads = _sequenced_proc(monkeypatch, *zombies, deadline=0.05)
    with pytest.raises(pe.ExamBlocked, match="EXAM_CLEANUP_UNVERIFIABLE"):
        pe._survivors(set())
    assert len(reads) < len(zombies)


def test_p1_cleanup_diagnostic_is_opt_in_and_reports_each_cleanup(monkeypatch):
    # CHG-0737 (diagnostic): passes, seconds, PIDs alive or reaped, outcome.
    assert pe.CLEANUP_DIAGNOSTIC is None
    _sequenced_proc(monkeypatch, {CHILD: (None, "Z")}, {})
    assert pe._survivors(set()) == []               # no hook: same result
    seen = []
    monkeypatch.setattr(pe, "CLEANUP_DIAGNOSTIC", seen.append)
    _sequenced_proc(monkeypatch, {CHILD: (None, "Z")}, {})
    assert pe._survivors(set()) == []
    event = seen[-1]
    assert event["event"] == "cleanup" and event["outcome"] == "clean"
    assert event["passes"] == 1 + pe.CLEANUP_STABLE_PASSES and event["zombies"] == [CHILD]
    assert event["alive"] == [] and event["seconds"] >= 0
    _sequenced_proc(monkeypatch, {GRANDCHILD: (None, "S")}, deadline=0.05)
    assert pe._survivors(set()) == [GRANDCHILD]
    assert seen[-1]["outcome"] == "survivors"
    assert seen[-1]["alive"] == [{"pid": GRANDCHILD, "state": "S", "comm": "?"}]
    zombies = [{pid: (None, "Z")} for pid in range(5_000_000, 5_000_400)]
    _sequenced_proc(monkeypatch, *zombies, deadline=0.05)
    with pytest.raises(pe.ExamBlocked, match="EXAM_CLEANUP_UNVERIFIABLE"):
        pe._survivors(set())
    assert seen[-1]["outcome"] == "unverifiable"
    monkeypatch.setattr(pe, "CLEANUP_DIAGNOSTIC", lambda event: 1 / 0)
    _sequenced_proc(monkeypatch, {})
    assert pe._survivors(set()) == []               # hook errors ignored


def test_r1_19_forced_probe_really_times_out(tmp_path, monkeypatch):
    from test_s2_exam_convention import _worktree, _overlay, _raw
    work = _worktree(tmp_path)
    reference = _overlay(tmp_path, "ref", "reference")
    mutant = _overlay(tmp_path / "m", "wrong", "mutant")
    sig = v2.build_signal(__import__("test_s2_exam_convention").EXAM,
                          __import__("test_s2_exam_convention").TRACE,
                          lot_rules={"REQ-SBX-R-ONE"}, delivered_standards=lambda: set(),
                          public_path=lambda p: False)
    timeouts = []
    original = pe.run_oracle_v2

    def spy(raw, case, python, *, timeout=None):
        result, seconds = original(raw, case, python, timeout=timeout)
        if timeout is not None:
            timeouts.append(result.reason)
        return result, seconds
    monkeypatch.setattr(pe, "run_oracle_v2", spy)
    pe.exercise_v2(_raw(), work, reference, [mutant], sys.executable, sig)
    assert timeouts and timeouts[-1] == "TIMEOUT"

    class Never:
        status, reason, returncode = "PASS", "COMMAND_SUCCEEDED", 0

    def never_times_out(raw, case, python, *, timeout=None):
        if timeout is None:
            return original(raw, case, python)
        return Never(), 1.0   # the probe finished before its deadline every time
    monkeypatch.setattr(pe, "run_oracle_v2", never_times_out)
    with pytest.raises(pe.ExamBlocked, match="EXAM_TIMEOUT_PROBE_NOT_TRIGGERED"):
        pe.exercise_v2(_raw(), work, reference, [mutant], sys.executable, sig)


PINNED = {   # byte-identical to base c91e2305 (S2 never edits these consumers)
    "pilot/lf_producers_pinned/ex6_real_chain_candidate/tools/ex6_pg07_v1.py":
        "2149ae63b2a283cd300f13506d8ca427145173d1c08e95e4072c3be324b113e1",
    # CHG-0788 (owner-approved 2026-12-03): verify_generated_content recomputes a
    # T7 receipt's open-finding policy on trusted main (+22/-1, nothing else).
    # CHG-0798 (owner-approved 2026-12-04): the closed-PR listing uses the shared
    # CLOSED_PULLS_MAX_PAGES bound and blocks with its real code; a full last page
    # still blocks (test_auto_integrate: test_closed_pulls_full_bound_still_blocks).
    # CHG-0838 (owner-requested 2026-12-06): the accepted standards job must have
    # run and passed the C9 baseline step (test_auto_integrate: C9BaselineGate).
    # CHG-0834 (owner-approved 2026-12-06): a conflicted human PR labeled by an
    # admin gets one Train dispatch per label, a real conflict one typed notice,
    # and T42 counts the label's own pull_request Train (no duplicate Train).
    # Widened (owner-approved 2026-12-07) to any PR, bot-authored too.
    # CHG-0915 (design "ficha lista para programar" approved by the coordinator
    # 2026-12-10): a T7-generated PR may carry ficha_gaps.json, only if it equals
    # the one recomputed from analysis.json (GENERATED_CONTENT_DRIFT otherwise).
    # CHG-0919 (same design, part D): verify_exam_retire also accepts an E2 PR
    # whose commit names an owner withdrawal of that exact exam (exam_withdrawals.json).
    # CHG-0925 (design approved by the coordinator 2026-12-10): verify_exam_reanchor
    # checks a re-anchor draft (registration + T32 record) against trusted main.
    # CHG-0928 (design approved by the coordinator 2026-12-11): it also checks the
    # real attempt proofs of the runs the T32 record gives back (H3).
    # CHG-0979 (owner, 15/12/2026 11:11: the T26 plan PR of a registered lot "no se
    # etiqueta solo: lo etiqueta el owner"): registered_plan_needs_owner refuses to
    # label a plan-<task> PR whose task is registered on main; the owner's label path
    # and every other PR are unchanged (test_chg0979_registered_pages).
    # CHG-0984 (coordinator's brief by owner decision, 15/12/2026: callers that resolve
    # successors also resolve registration variants): verify_exam_retire binds the
    # retired exam of a successor or variant to its lot via lot_recovery.public_task
    # (test_chg0984_variant_callers).
    # CHG-1001 (owner-approved 16/12/2026): is_prohibited adds pilot/prototypes/, the
    # private screen prototypes of the UX stage (CHG-1000); a bot PR touching them is
    # PR_PATH_PROHIBITED and every accepted branch is unchanged (test_forbidden_paths).
    # CHG-1008 (owner-approved 16/12/2026): Policy C accepts the UX routine's PR
    # (lf/ux/<fixture>) like exam: ux_request.verify_issue binds it to one open bot
    # ux-request issue, ux_policy.identity fixes its paths and ux_policy.classify
    # (trusted main, blobs at the exact head) labels AUTO; a new image or font
    # needs the owner's label (UX_PR_OWNER_REQUIRED). Every other family unchanged
    # (pilot/test_chg1008_ux_policy_c.py).
    # CHG-1110 (owner decision 21/12/2026): Policy C also integrates a request's
    # closure drafts (lf/evidence/, lf/chain-complete/, lf/deploy-package/) once
    # closure_policy verifies them on trusted main (lots integrated by first-parent
    # history, report, state and package regenerated byte for byte); otherwise it
    # says the code once on the request. A closure draft the owner already
    # labeled keeps the owner-label path (evaluate_human_labeled, rule 8); every
    # other family unchanged (pilot/test_chg1110_closure_policy.py,
    # pilot/test_policy_c_human_conflict.py).
    # Merged with CHG-1048 (Policy C accepts the plan-split draft of CP3.6).
    # CHG-1201 (owner decision 21/12/2026): an admin's ready-to-merge label on a
    # PR that is clean now but started no Train (labeled while in conflict, or
    # its pull_request Train cancelled by a later one) gets one Train by
    # workflow_dispatch after a 2-minute grace; a cancelled one is re-dispatched
    # up to TRAIN_REDISPATCH_LIMIT. Bot labels keep R4 (test_chg1201_clean_label_train).
    # CHG-1213 (E0, PR 6b, aprobado por el owner el 24/12/2026): el repo, el bot, el
    # asunto del merge y los checks requeridos se leen de pilot/config/route_identity.py,
    # con los mismos valores; nada más cambia (test_chg1213_identity_zone6b).
    # CHG-1148 (E3): el análisis de un pedido de otro producto se recalcula con la
    # configuración de ese producto; el de un pedido del sandbox no cambia
    # (test_chg1148_remote_t7).
    # CHG-1329: la política de hallazgos de un pedido de otro producto se recalcula en
    # el commit del producto que anotó su recibo; la de un pedido del sandbox no cambia
    # (test_chg1329_product_findings).
    # CHG-1330: el análisis de un pedido de otro producto se repite en el árbol de ese
    # producto, en el commit que anotó su recibo; el de un pedido del sandbox no cambia
    # (test_chg1330_product_plan_check).
    "pilot/auto_integrate.py": "7f98aa0649dcf98b41e209c1f000234a44108ce01182b9963675d43915083df9",
    # CHG-1209 (E0, PR 5b, aprobado por el owner el 24/12/2026): el repo y el bot se
    # leen de pilot/config/route_identity.py, con los mismos valores; nada más cambia
    # (test_chg1209_identity_zone4b).
    "pilot/worker_v08/native_feedback_delivery.py":
        "490f2ed2b4db1c3dad519adbf47e107f8df8a9928542738ef4f194dce4abdf38",
    # CHG-1027 (owner, 17/12/2026: raise the visible output limit of the
    # test-suite commands): F1C accepts a registered command equal to the
    # template's or to it with that limit (visible_output_limit.same_command);
    # nothing else changes (test_chg1027_visible_output_limit).
    # CHG-1028 (owner, 17/12/2026: Claude as a per-lot programmer): actor
    # PROGRAMADOR_CLAUDE by its own git identity, and F1C accepts the
    # submission contract of either admitted author (V1 GPT byte for byte,
    # V2 Claude); nothing else changes (test_chg1028_true_author).
    # CHG-1029 (owner, 17/12/2026: owner label per lot): the owner-merged
    # draft lf/chain-programmer/<req>-<sha12> belongs to its request, like
    # chain-blocked; nothing else changes (test_chg1029_owner_label).
    # CHG-1049 (owner, 21/12/2026: exact references on demand): F1C binds the
    # material read by reference (referencias/) to the receipt's own list;
    # nothing else changes (test_chg1049_context_references).
    # CHG-1114 (encargo del 23/12/2026: T9 dentro de su tiempo): report() acepta una
    # traza opcional (una línea por fase con su tiempo y sus lecturas) que no cambia el
    # informe; sin traza todo queda igual (test_chg1114_t9_time).
    # CHG-1207 (E0, PR 4, aprobado por el owner el 23/12/2026): el correo y los nombres
    # del bot y el asunto del merge del Train se leen de pilot/config/route_identity.py,
    # con los mismos valores; nada más cambia (test_chg1207_identity_zone3).
    # CHG-1225 (E2-e): el borrador lf/chain-destination/<req>-<sha12> pertenece a su
    # pedido, como chain-programmer; nada más cambia (test_chg1225_destination_draft).
    # CHG-1332: el borrador lf/chain-lot/<req>-<commit12> pertenece a su pedido, como
    # chain-destination; nada más cambia (test_chg1332_verified_record).
    "pilot/orchestrator/intervention_report.py":
        "cb55104950439b79d1eba3a34ba592bdb5ed45a380fa66aac6f7462109b25256",
    # CHG-1035 (owner, 18/12/2026: a successor has 1 to 3 attempts): the
    # Worker admits a successor attempt while its effective attempts stay
    # under its row's budget (lot_recovery.require_available; with budget 1,
    # exactly require_unused); nothing else changes (test_chg1035_successor_budget).
    # CHG-1209 (E0, PR 5b, aprobado por el owner el 24/12/2026): el repo y el bot se
    # leen de pilot/config/route_identity.py, con los mismos valores; nada más cambia
    # (test_chg1209_identity_zone4b).
    "pilot/worker_v08/native_run_history.py":
        "2c6d9ed8b952f30fe559a2d7f8d93f47fdd57cd33ac98644061cf7cde0b35534",
    # CHG-1024 (encargo del owner, 15/12/2026, retomado el 17/12/2026): allowed_paths
    # acota el alcance con frontend_routes.write_scope_fits (6 archivos más hasta 12
    # páginas del export, las vistas de referencia) en vez de len(paths) > 6; el
    # resto de la integración no cambia (test_chg1024_route_lists).
    # CHG-1065 (decisión del owner, 19/12/2026): next_chg numera solo dentro del rango
    # de la ruta (standards/changes/ranges.json, 2000-2999); el resto de la
    # integración no cambia (test_chg1065_ranges).
    # CHG-1213 (E0, PR 6b): el repo (aprobado por el owner el 24/12/2026) y, con una
    # segunda aprobación del owner del mismo día, el login que aprueba los CHG de
    # CP3.5 (approved_by) se leen de pilot/config/route_identity.py, con los mismos
    # valores; nada más cambia (test_chg1213_identity_zone6b).
    # CHG-1233 (encargo del owner, 29 y 30/12/2026; contenido aprobado por el owner el 30/12/2026): CP3.5
    # avisa al workflow (main_moved) cuando main avanzó antes de publicar; el resto de la
    # integración no cambia (test_chg1233_main_moved_relaunch).
    # CHG-1147 (E3): un lote cuyo producto vive en otro repositorio va a su rama allí
    # (publish_remote), que hoy se detiene sin escribir; la integración de un lote de la
    # ruta no cambia (test_chg1147_remote_chain).
    # CHG-1332: publish_remote anota en la ruta el commit verificado antes de crear la
    # rama en el producto; hoy se sigue deteniendo antes, sin permiso. La integración de
    # un lote de la ruta no cambia (test_chg1332_verified_record).
    "pilot/orchestrator/native_verified_integration.py":
        "edefa6d3511fc5f87d568cec70bc1c43eefde891d2130af5fc582f80488cb9e6",
}


@pytest.mark.parametrize("legacy_oracle", [False, True], ids=["oracle-v2", "oracle-v1"])
def test_r1_20_v1_artifacts_and_pg07_mechanisms_stay_intact(tmp_path, monkeypatch, legacy_oracle):
    for path, digest in PINNED.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path
    pg07 = (ROOT / "pilot/lf_producers_pinned/ex6_real_chain_candidate/tools/ex6_pg07_v1.py").read_text()
    assert '"required_evidence":["native-verified-patch","status.json","feedback.json"]' in pg07

    def snapshot(private):
        return {p.name: p.read_bytes() for p in sorted((private / "public").iterdir())}
    from test_s2_signal import _v1
    with monkeypatch.context() as m:
        _, before, _, _ = _execute(tmp_path, m, mode="rule", reference=_v1, legacy_runner=True,
                                   legacy_oracle=legacy_oracle)
        legacy = snapshot(before)
    with monkeypatch.context() as m:
        _, after, _, _ = _execute(tmp_path, m, mode="rule", reference=_v1,
                                  legacy_oracle=legacy_oracle)
        current = snapshot(after)
    assert current == legacy


# --- R1b: owner decision (a), the functional obligation is published ------------

def test_r1b_code_default_policy_is_enabled():
    source = (ROOT / "pilot/worker_v08/native_s2_signal.py").read_text("utf-8")
    assert '\nFUNCTIONAL_OBLIGATION_POLICY = "ENABLED"\n' in source
    assert s2.FUNCTIONAL_OBLIGATION_POLICY == "ENABLED"


def test_r1b_accredited_functional_failure_publishes_one_obligation(tmp_path, monkeypatch, gh_world):
    """End to end with the default policy: hidden FAIL with a mapped code,
    reference PASS, clean census -> exactly one obligation in the artifact
    and in the canonical comment."""
    _, private, _, _ = _execute(tmp_path, monkeypatch, mode="rule", reference=_v2)
    value = s2.project(private / "public", private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                       proposal_sha=SHA40, delivered=lambda o: o in DELIVERED)
    assert (value["defect_type"], value["control_status"], value["obligation"]) == (
        "DEFECTO_PROPUESTA", "PASS", "REQ-SBX-R-ONE")
    gh = FakeGitHub()
    assert s2.publish_verdict(gh.run, gh.api, s2.REPO, tmp_path, value) == "S2_VERDICT_PUBLISHED"
    ((_, body),) = gh.posts
    assert body.count("Obligación incumplida detectada por el examen oculto: `REQ-SBX-R-ONE`") == 1
    assert s2.parse_verdict({"id": 1, "body": body, "user": {"login": s2.TRUSTED}}) == value


def test_r1b_enabled_still_withholds_on_any_doubt(tmp_path, monkeypatch):
    """ENABLED does not relax R1: survivors, a decision not bound to the S1
    receipt, or a failed public re-validation all give NO_DETERMINADA."""
    public, private = _public_with(tmp_path, **CASES["DEFECTO_PROPUESTA"])
    assert s2.project(public, private, task=TASK, run_id=RUN, attempt=ATTEMPT, proposal_sha=SHA40,
                      delivered=lambda o: False)["obligation"] == s2.NO_DETERMINADA
    assert s2.project(public, private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                      proposal_sha=SHA40)["obligation"] == s2.NO_DETERMINADA   # no re-validation
    hidden = s2.read_hidden(private)
    s2.write_hidden(private, **{k: hidden[k] for k in ("task", "run_id", "attempt", "holdout_sha256",
                                                        "receipt_sha256", "obligation")},
                    integrity="SURVIVORS")
    assert _project(public, private)["obligation"] == s2.NO_DETERMINADA


# --- R2: terminal summaries of an already BLOCKED request (B6.1, B6.2) ----------

SUCCESSOR = "req9backend22"


def _worker_runs(runs: dict):
    """Synthetic Worker run listing (R3): {task: [run ids]}, every run with an
    accredited S2 projection and S1 receipt, charged or not."""
    items, artifacts, receipts = [], {}, {}
    for task, ids in runs.items():
        for run_id in ids:
            items.append(_run_item(run_id=run_id, task=task))
            value = _projection(task=task, run_id=run_id)
            artifacts[run_id], receipts[run_id] = value, _receipt_for(value)
    return items, artifacts, receipts


def _blocked_world(tmp_path, monkeypatch, *, reason, recoveries, ledgers, tasks, format_exhausted=(),
                   runs=None):
    """process_one_plan on a request whose state is already BLOCKED. Only the
    GitHub surface is faked (FakeGitHub); the chain code is real. ``ledgers``
    is the attempt ledger (decides AGOTADO); ``runs`` the Worker run listing
    that the S2 universe reads (R3)."""
    import chain_lots as cl
    import pilot.orchestrator.request_lifecycle as life
    for task in tasks:
        meta = tmp_path / "pilot/runs/req-9/claude_meta" / (task + ".json")
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"exam_convention": "LF_S2_V2"}))
    items, artifacts, receipts = _worker_runs(runs or {})
    gh = FakeGitHub(runs=items, artifacts=artifacts, receipts=receipts)
    reads = []
    history_reads = []

    def counting_api(route):
        if route.startswith("actions/"):
            history_reads.append(route)
        return gh.api(route)

    def failed(bindings, *, strict=False):
        ((lot, binding),) = bindings.items()
        reads.append((binding["task_name"], strict))
        return {lot: list(ledgers[binding["task_name"]])}
    monkeypatch.setattr(cl, "ROOT", tmp_path)
    monkeypatch.setattr(cl, "run", gh.run)
    monkeypatch.setattr(cl, "lifecycle_api", gh.api)
    monkeypatch.setattr(cl, "api", counting_api)
    monkeypatch.setattr(cl, "request_state", lambda request, api, root=None: life.OPEN)
    monkeypatch.setattr(life, "request_state", lambda request, api, root=None: life.OPEN)
    monkeypatch.setattr(cl, "completed_lots", lambda lots, bindings, history: {})
    monkeypatch.setattr(cl, "lot_recoveries", lambda root, request, bindings: recoveries)
    monkeypatch.setattr(cl, "failed_lots", failed)
    monkeypatch.setattr(cl, "s2_exam_issue", lambda request, item: 77)
    state = {"stage": "BLOCKED", "reason_code": reason, "blocked_lot_ids": ["L1"]}
    lots = {"lots": [{"id": "L1", "depends_on": []}, {"id": "L2", "depends_on": ["L1"]}]}
    bindings = {"L1": {"task_name": TASK}, "L2": {"task_name": "req9backend9"}}

    def sweep():
        cl._S2_RUNS.clear()          # each CP3.6 sweep is a new process
        return cl.process_one_plan("req-9", lots, state, bindings, "h" * 40, "TRAIN", True,
                                   None, None, [], format_exhausted=format_exhausted)
    sweep.history_reads = history_reads
    return gh, sweep, reads


def _verdict(task, run_id, attempt=1):
    value = _projection(task=task, run_id=run_id, attempt=attempt)
    return {"id": 100 + run_id, "body": s2.render_verdict(value), "user": {"login": s2.TRUSTED}}


def _lots(gh):
    return [s2.parse_lot(c) for c in gh.comments.get(77, []) if s2.parse_lot(c)]


def test_r2_b6_1_format_block_two_sweeps_publish_then_complete(tmp_path, monkeypatch):
    import chain_lots as cl
    gh, sweep, reads = _blocked_world(tmp_path, monkeypatch, reason=cl.FORMAT_BLOCK_CODE,
                                      recoveries={}, ledgers={TASK: [11, 12]}, tasks=[TASK],
                                      format_exhausted={TASK}, runs={TASK: [11, 12]})
    gh.comments[9] = [_verdict(TASK, 11)]
    first = sweep()
    assert {"request": "req-9", "status": "ALREADY_BLOCKED"} in first
    (summary,) = _lots(gh)                                  # absent -> published
    assert (summary["outcome"], summary["completeness"], summary["missing"]) == (
        "FORMATO", "PARCIAL", ["12"])
    gh.comments[9].append(_verdict(TASK, 12, attempt=2))    # the missing verdict appears
    second = sweep()
    assert any(o.get("status") == "S2_LOT_VERDICT_UPDATED" for o in second)
    (summary,) = _lots(gh)                                  # PARCIAL -> COMPLETO by PATCH
    assert summary["completeness"] == "COMPLETO" and len(gh.comments[77]) == 1
    assert len(gh.posts) == 1 and len(gh.patches) == 1 and gh.deletes == []


def test_r2_b6_1_exhausted_successor_two_sweeps_publish_then_complete(tmp_path, monkeypatch):
    import chain_lots as cl
    gh, sweep, reads = _blocked_world(
        tmp_path, monkeypatch, reason=cl.BLOCK_CODE,
        recoveries={"L1": {"successor_task": SUCCESSOR}},
        ledgers={TASK: [1, 2, 3], SUCCESSOR: [9]}, tasks=[TASK, SUCCESSOR],
        runs={TASK: [1, 2, 3], SUCCESSOR: [9]})
    gh.comments[9] = [_verdict(TASK, 1), _verdict(TASK, 2, 2), _verdict(TASK, 3, 3)]
    sweep()
    by_task = {d["task"]: d for d in _lots(gh)}
    assert by_task[TASK]["completeness"] == "COMPLETO"                 # the original's own ledger
    assert (by_task[SUCCESSOR]["outcome"], by_task[SUCCESSOR]["completeness"],
            by_task[SUCCESSOR]["expected_run_ids"]) == ("AGOTADO", "PARCIAL", [9])
    assert (SUCCESSOR, True) in reads                                 # successor ledger: strict
    gh.comments[9].append(_verdict(SUCCESSOR, 9))
    out = sweep()
    statuses = {o.get("task"): o.get("status") for o in out if o.get("task")}
    assert statuses == {TASK: "S2_LOT_VERDICT_ALREADY_PUBLISHED", SUCCESSOR: "S2_LOT_VERDICT_UPDATED"}
    by_task = {d["task"]: d for d in _lots(gh)}
    assert by_task[SUCCESSOR]["completeness"] == "COMPLETO"
    assert len(gh.comments[77]) == 2 and len(gh.posts) == 2 and gh.deletes == []
    assert 1 not in by_task[SUCCESSOR]["expected_run_ids"]          # never the predecessor's runs


def test_r2_b6_1_legacy_blocked_request_makes_no_extra_reads(tmp_path, monkeypatch):
    import chain_lots as cl
    gh, sweep, reads = _blocked_world(tmp_path, monkeypatch, reason=cl.FORMAT_BLOCK_CODE,
                                      recoveries={}, ledgers={TASK: [11]}, tasks=[],
                                      format_exhausted={TASK})
    assert sweep() == [{"request": "req-9", "status": "ALREADY_BLOCKED"}]
    assert reads == [] and sweep.history_reads == [] and gh.posts == []


def test_r2_b6_2_unaccredited_universe_is_partial(tmp_path, gh_world, monkeypatch):
    import chain_lots as cl
    meta = tmp_path / "pilot/runs/req-9/claude_meta" / (TASK + ".json")
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"exam_convention": "LF_S2_V2"}))
    gh = FakeGitHub(comments={9: [_verdict(TASK, 11)]})

    def unreadable(route):
        raise ValueError("GITHUB_TRANSITORIO:API")
    monkeypatch.setattr(cl, "api", unreadable)
    cl._S2_RUNS.clear()
    # FORMATO whose run listing could not be read: every known verdict present, still PARCIAL.
    (fmt,) = cl._s2_blocked(["L1"], {"L1": {"task_name": TASK}}, {}, {}, {},
                            cl.FORMAT_BLOCK_CODE, format_tasks={TASK})
    assert fmt["universe_complete"] is False
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [fmt], lambda i: 77)
    assert out[0]["completeness"] == "PARCIAL"
    assert _lots(gh)[0]["missing"] == ["UNIVERSE_UNRESOLVED"]
    # INTEGRADO: the integration run alone is not the universe; it is resolved lazily.
    (integrated,) = cl._s2_integrated({"L1": {"task_name": TASK, "merge_sha": "b" * 40}},
                                      {"L1": {"task_name": TASK}})
    integrated["resolve_expected"] = lambda: ([11, 12], True)
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [integrated],
                                  lambda i: 77)
    assert out[0]["completeness"] == "PARCIAL"
    unresolved = dict(integrated, resolve_expected=lambda: (_ for _ in ()).throw(OSError("x")))
    data = s2.lot_data(dict(unresolved, universe_complete=False), [])
    assert data["completeness"] == "PARCIAL" and "UNIVERSE_UNRESOLVED" in data["missing"]


def test_r2_b6_2_two_different_verdicts_for_one_run_are_a_conflict(tmp_path, gh_world):
    meta = tmp_path / "pilot/runs/req-9/claude_meta" / (TASK + ".json")
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"exam_convention": "LF_S2_V2"}))
    one = _verdict(TASK, 11)
    other = {"id": 300, "user": {"login": s2.TRUSTED}, "body": s2.render_verdict(_projection(
        task=TASK, run_id=11, attempt=1, defect_type="INDETERMINADO",
        control_status="INDETERMINADO", charged=None, obligation=None))}
    same = dict(one, id=301)                       # byte-identical copy: not a conflict
    assert s2.attempt_verdicts_checked([one, same], TASK)[1] == []
    assert s2.attempt_verdicts_checked([one, other], TASK)[1] == [11]
    with pytest.raises(s2.S2Blocked, match="VERDICT_CONFLICT"):
        s2.attempt_verdicts([one, other], TASK)
    gh = FakeGitHub(comments={9: [one, other]})
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9",
                                  [_lot_item(expected=(11,))], lambda i: 77)
    assert out == [{"request": "req-9", "task": TASK, "exam_issue": 77,
                    "status": "S2_LOT_VERDICT_CONFLICT"}]
    assert gh.posts == [] and gh.patches == [] and gh.deletes == []


# --- R3: the summary universe is not the attempt ledger (B6.2a, B6.2b) ----------

FAKE_GH = r"""#!{python}
import json, os, re, sys
path = os.environ["LF_FAKE_GH_WORLD"]
with open(path) as handle:
    w = json.load(handle)
a = sys.argv[1:]
w["calls"].append(a)
prefix = "repos/{repo}/"

def done(out=""):
    with open(path, "w") as handle:
        json.dump(w, handle)
    sys.stdout.write(out)
    sys.exit(0)

if a[:1] == ["api"] and a[1] != "-X":
    assert a[1].startswith(prefix), a
    route = a[1][len(prefix):]
    if route in w["fail"]:
        with open(path, "w") as handle:
            json.dump(w, handle)
        sys.stderr.write("gh: Not Found (HTTP 404)\n")
        sys.exit(1)
    if route == "actions/workflows/worker-native.yml/runs?per_page=100":
        done(json.dumps({{"workflow_runs": w["runs"], "total_count": w.get("total", len(w["runs"]))}}))
    m = re.fullmatch(r"actions/runs/([0-9]+)/artifacts\?per_page=100", route)
    if m:
        rows = [n if isinstance(n, dict) else
                {{"name": n, "expired": False, "workflow_run": {{"id": int(m.group(1))}}}}
                for n in w["artifacts"].get(m.group(1), [])]
        done(json.dumps({{"artifacts": rows, "total_count": len(rows)}}))
    m = re.fullmatch(r"actions/runs/([0-9]+)/jobs\?per_page=100", route)
    if m:
        failed = w.get("step_failures", {{}}).get(m.group(1), [])
        steps = [{{"name": n, "conclusion": "failure" if n in failed else "success"}}
                 for n in w["steps"]]
        done(json.dumps({{"total_count": 1, "jobs": [{{"name": "native", "steps": steps}}]}}))
    m = re.fullmatch(r"issues/([0-9]+)/comments\?per_page=100&page=([0-9]+)", route)
    if m:
        rows = w["comments"].get(m.group(1), [])
        page = int(m.group(2))
        done(json.dumps(rows[(page - 1) * 100: page * 100]))
if a[:2] == ["issue", "comment"]:
    w["next"] += 1
    w["comments"].setdefault(a[2], []).append(
        {{"id": w["next"], "body": a[a.index("--body") + 1], "user": {{"login": "{trusted}"}}}})
    w["posts"] += 1
    done()
if a[:3] == ["api", "-X", "PATCH"]:
    ident = int(a[3].rsplit("/", 1)[1])
    for rows in w["comments"].values():
        for row in rows:
            if row["id"] == ident:
                row["body"] = a[a.index("-f") + 1][len("body="):]
    w["patches"] += 1
    done()
sys.exit(98)
"""


def _real_reader_world(tmp_path, monkeypatch, *, runs, artifacts, comments, fail=(),
                       step_failures=None):
    """R3: the REAL reader (chain_lots.api / run -> subprocess `gh`) against
    synthetic GitHub responses served by a fake `gh` first on PATH. Nothing in
    the reading path (history, artifacts, jobs, comments) is mocked; only D22,
    the plan state and the exam-request number are fixed."""
    import chain_lots as cl
    import pilot.orchestrator.request_lifecycle as life
    bin_dir = tmp_path / "synthetic-gh"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable, repo=s2.REPO, trusted=s2.TRUSTED))
    gh.chmod(0o755)
    world = tmp_path / "world.json"
    world.write_text(json.dumps({
        "runs": runs, "artifacts": {str(k): v for k, v in artifacts.items()},
        "steps": list(s2.PRODUCER_STEPS), "fail": list(fail),
        "step_failures": {str(k): v for k, v in (step_failures or {}).items()},
        "comments": {str(k): v for k, v in comments.items()},
        "calls": [], "next": 5000, "posts": 0, "patches": 0}))
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("LF_FAKE_GH_WORLD", str(world))
    meta = tmp_path / "pilot/runs/req-9/claude_meta" / (TASK + ".json")
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text(json.dumps({"exam_convention": "LF_S2_V2"}))

    def ledger_must_not_be_the_universe(*args, **kwargs):
        raise AssertionError("failed_lots() was used as the S2 universe")
    monkeypatch.setattr(cl, "ROOT", tmp_path)
    monkeypatch.setattr(cl, "request_state", lambda request, api, root=None: life.OPEN)
    monkeypatch.setattr(life, "request_state", lambda request, api, root=None: life.OPEN)
    monkeypatch.setattr(cl, "completed_lots", lambda lots, bindings, history: {})
    monkeypatch.setattr(cl, "lot_recoveries", lambda root, request, bindings: {})
    monkeypatch.setattr(cl, "failed_lots", ledger_must_not_be_the_universe)
    monkeypatch.setattr(cl, "s2_exam_issue", lambda request, item: 77)
    state = {"stage": "BLOCKED", "reason_code": cl.FORMAT_BLOCK_CODE, "blocked_lot_ids": ["L1"]}
    lots = {"lots": [{"id": "L1", "depends_on": []}]}

    def sweep():
        cl._S2_RUNS.clear()
        return cl.process_one_plan("req-9", lots, state, {"L1": {"task_name": TASK}}, "h" * 40,
                                   "TRAIN", True, None, None, [], format_exhausted={TASK})

    def read():
        return json.loads(world.read_text())

    def write(update):
        value = read()
        update(value)
        world.write_text(json.dumps(value))
    return sweep, read, write


def _uncharged(run_id, conclusion="failure"):
    return dict(_run_item(run_id=run_id), conclusion=conclusion)


def test_r3_01_02_03_format_uncharged_runs_with_the_real_reader(tmp_path, monkeypatch):
    """Contraejemplo de GPT: two uncharged runs (no native-attempt-proof), one
    verdict published and one pending. The attempt ledger gives [] for them;
    the S2 universe does not (R3-01), the summary is PARCIAL (R3-02) and it is
    completed by PATCH, without duplicates, when the verdict appears (R3-03)."""
    from pilot.orchestrator.chain_contract import verified_failures
    a101, a102 = _uncharged(101), _uncharged(102, "success")
    other = _run_item(run_id=103, task="req9backend9")
    preflight = _uncharged(104)                       # no receipt, no projection
    old = _run_item(run_id=50, created="2026-11-30T10:00:00Z")
    both = [s2.ARTIFACT, s2.RECEIPT_ARTIFACT]
    # The ledger the R2 universe relied on: uncharged runs have no attempt proof.
    assert verified_failures(TASK, [a101, a102], {}) == []
    sweep, read, write = _real_reader_world(
        tmp_path, monkeypatch, runs=[other, preflight, a102, a101, old],
        artifacts={101: both, 102: both, 103: both}, comments={9: [_verdict(TASK, 101)]})
    first = sweep()
    assert {"request": "req-9", "status": "ALREADY_BLOCKED"} in first
    w = read()
    (summary,) = [s2.parse_lot(c) for c in w["comments"]["77"]]
    assert summary["outcome"] == "FORMATO"
    assert summary["expected_run_ids"] == [101, 102]                       # R3-01
    assert (summary["completeness"], summary["missing"]) == ("PARCIAL", ["102"])   # R3-02
    assert ["api", "repos/%s/actions/workflows/worker-native.yml/runs?per_page=100" % s2.REPO] in w["calls"]
    assert not any("/actions/runs/50/" in " ".join(call) for call in w["calls"])   # pre-S2 run
    write(lambda v: v["comments"]["9"].append(_verdict(TASK, 102)))
    second = sweep()
    assert any(o.get("status") == "S2_LOT_VERDICT_UPDATED" for o in second)
    w = read()
    (summary,) = [s2.parse_lot(c) for c in w["comments"]["77"]]
    assert (summary["completeness"], summary["missing"]) == ("COMPLETO", [])      # R3-03
    assert (w["posts"], w["patches"], len(w["comments"]["77"])) == (1, 1, 1)
    third = sweep()                                                             # stable
    assert any(o.get("status") == "S2_LOT_VERDICT_ALREADY_PUBLISHED" for o in third)
    assert (read()["posts"], read()["patches"]) == (1, 1)


def test_r3_04_unaccredited_universe_is_partial_real_reader(tmp_path, monkeypatch):
    """The artifact listing of a run of the task cannot be read (real reader,
    HTTP 404 from the synthetic gh): PARCIAL even with every known verdict."""
    a101 = _uncharged(101)
    sweep, read, _ = _real_reader_world(
        tmp_path, monkeypatch, runs=[_uncharged(102), a101],
        artifacts={101: [s2.ARTIFACT, s2.RECEIPT_ARTIFACT]},
        comments={9: [_verdict(TASK, 101)]}, fail=["actions/runs/102/artifacts?per_page=100"])
    sweep()
    (summary,) = [s2.parse_lot(c) for c in read()["comments"]["77"]]
    assert (summary["completeness"], summary["missing"]) == ("PARCIAL", ["UNIVERSE_UNRESOLVED"])


@pytest.mark.parametrize("case", ["listing-short", "in-progress", "no-provenance", "jobs-unreadable"])
def test_r3_04_universe_not_accredited_cases(case):
    items = [_uncharged(101)]
    gh = FakeGitHub(runs=items, artifacts={101: _projection(run_id=101)},
                    receipts={101: _receipt_for(_projection(run_id=101))})
    api = gh.api
    if case == "listing-short":            # 100 newest runs do not reach back to S2's start
        def api(route, base=gh.api):
            value = base(route)
            return dict(value, total_count=500) if route.endswith("runs?per_page=100") else value
    elif case == "in-progress":
        gh.runs.append(dict(_run_item(run_id=102), status="in_progress", conclusion=None))
    elif case == "no-provenance":
        gh.producer_ok = False
    else:
        gh.artifacts.pop(101)               # receipt only: S1 step must be read

        def api(route, base=gh.api):
            if route.endswith("/jobs?per_page=100"):
                return {"jobs": []}
            return base(route)
    history = api("actions/workflows/worker-native.yml/runs?per_page=100")
    runs, accredited = s2.verdict_universe(api, s2.REPO, TASK, history)
    assert accredited is False
    if case in ("listing-short", "in-progress"):
        assert runs == [101]


def test_r3_05_a_previous_complete_is_never_confirmed_silently(tmp_path, gh_world):
    meta = tmp_path / "pilot/runs/req-9/claude_meta" / (TASK + ".json")
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"exam_convention": "LF_S2_V2"}))
    verdicts = [_verdict(TASK, 11)]
    old = s2.lot_data(_lot_item(outcome="FORMATO", expected=(11,)),
                      s2.attempt_verdicts(verdicts, TASK))
    assert old["completeness"] == "COMPLETO"
    stored = {"id": 900, "body": s2.render_lot(old), "user": {"login": s2.TRUSTED}}

    def item(universe, accredited=True):
        return dict(_lot_item(outcome="FORMATO", expected=()), universe_complete=False,
                    resolve_expected=lambda: (universe, accredited))
    # A new uncharged run of the task appears: the COMPLETO is reopened (PATCH to PARCIAL).
    gh = FakeGitHub(comments={9: list(verdicts), 77: [dict(stored)]})
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [item([11, 12])],
                                  lambda i: 77)
    assert (out[0]["status"], out[0]["completeness"]) == ("S2_LOT_VERDICT_UPDATED", "PARCIAL")
    assert s2.parse_lot(gh.comments[77][0])["missing"] == ["12"] and gh.posts == []
    # The accredited universe drops a run the COMPLETO had: CONFLICT, nothing written.
    gh = FakeGitHub(comments={9: list(verdicts), 77: [dict(stored)]})
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [item([12])],
                                  lambda i: 77)
    assert out[0]["status"] == "S2_LOT_VERDICT_CONFLICT" and gh.patches == gh.posts == []
    # The universe cannot be accredited this sweep: the COMPLETO is neither confirmed nor rewritten.
    gh = FakeGitHub(comments={9: list(verdicts), 77: [dict(stored)]})
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9",
                                  [item([11], accredited=False)], lambda i: 77)
    assert out[0]["status"] == "S2_LOT_VERDICT_UNIVERSE_UNRESOLVED"
    assert gh.patches == gh.posts == [] and gh.comments[77][0]["body"] == stored["body"]
    # Same accredited universe: ALREADY_PUBLISHED (recomputed, not reused).
    gh = FakeGitHub(comments={9: list(verdicts), 77: [dict(stored)]})
    out = s2.publish_lot_verdicts(gh.run, gh.api, s2.REPO, tmp_path, "req-9", [item([11])],
                                  lambda i: 77)
    assert out[0]["status"] == "S2_LOT_VERDICT_ALREADY_PUBLISHED"


def test_r3_06_successor_counts_only_its_own_runs(tmp_path, monkeypatch):
    import chain_lots as cl
    gh, sweep, reads = _blocked_world(
        tmp_path, monkeypatch, reason=cl.BLOCK_CODE,
        recoveries={"L1": {"successor_task": SUCCESSOR}},
        ledgers={TASK: [1, 2, 3], SUCCESSOR: [9]}, tasks=[TASK, SUCCESSOR],
        runs={TASK: [1, 2, 3, 4], SUCCESSOR: [9, 10]})      # 4 and 10: uncharged
    gh.comments[9] = [_verdict(TASK, r) for r in (1, 2, 3, 4)] + [_verdict(SUCCESSOR, 9)]
    sweep()
    by_task = {d["task"]: d for d in _lots(gh)}
    assert by_task[TASK]["expected_run_ids"] == [1, 2, 3, 4]
    assert by_task[TASK]["completeness"] == "COMPLETO"
    assert by_task[SUCCESSOR]["expected_run_ids"] == [9, 10]
    assert (by_task[SUCCESSOR]["completeness"], by_task[SUCCESSOR]["missing"]) == ("PARCIAL", ["10"])
    assert [v["run_id"] for v in by_task[SUCCESSOR]["verdicts"]] == [9]


# R3-07: the attempt ledger and its historical consumers are byte-identical to
# the base (c91e2305); only the S2 summary universe changed.
LEDGER_PINNED = {
    # CHG-1211 (E0, PR 6a, aprobado por el owner el 24/12/2026): el repo se lee de
    # pilot/config/route_identity.py, con el mismo valor; nada más cambia
    # (test_chg1211_identity_zone5a).
    "pilot/orchestrator/chain_contract.py": "4a439acbdb9587f00457cb3a2dae7190f512f2d92d8d78f48ce37567f6577bf9",
    # CHG-1209 (E0, PR 5b, aprobado por el owner el 24/12/2026): el repo y el bot se
    # leen de pilot/config/route_identity.py, con los mismos valores; nada más cambia
    # (test_chg1209_identity_zone4b).
    "pilot/worker_v08/native_feedback_delivery.py": "490f2ed2b4db1c3dad519adbf47e107f8df8a9928542738ef4f194dce4abdf38",
}
FAILED_LOTS_SHA256 = "e0d39a368c40c12b84de9c797e0bb20ac5583d4ae9a02fef7900a6fb102195ae"


def test_r3_07_attempt_ledger_and_consumers_unchanged():
    import inspect
    import chain_lots as cl
    for path, digest in LEDGER_PINNED.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path
    source = inspect.getsource(cl.failed_lots).encode()
    assert hashlib.sha256(source).hexdigest() == FAILED_LOTS_SHA256
    assert "failed_lots(" not in inspect.getsource(cl._s2_universe)       # never called
    assert "failed_lots(" not in inspect.getsource(s2.verdict_universe)


# --- R3.1: evidence that exists but is not accreditable is not absence (B6.2a.1) --

S1_STEP = s2.PRODUCER_STEPS[0]
BOTH = [s2.ARTIFACT, s2.RECEIPT_ARTIFACT]


def _row(name, run_id, *, expired=False, owner=None):
    return {"name": name, "expired": expired, "workflow_run": {"id": owner or run_id}}


UNUSABLE_102 = {
    "expired": [_row(s2.ARTIFACT, 102, expired=True), _row(s2.RECEIPT_ARTIFACT, 102, expired=True)],
    "duplicated": [_row(s2.ARTIFACT, 102), _row(s2.ARTIFACT, 102),
                   _row(s2.RECEIPT_ARTIFACT, 102), _row(s2.RECEIPT_ARTIFACT, 102)],
    "foreign-run": [_row(s2.ARTIFACT, 102, owner=999), _row(s2.RECEIPT_ARTIFACT, 102, owner=999)],
}


def _summary(read):
    (summary,) = [s2.parse_lot(c) for c in read()["comments"]["77"]]
    return summary


@pytest.mark.parametrize("case", sorted(UNUSABLE_102))
def test_r3_1_01_unusable_evidence_without_alternative_is_unresolved(tmp_path, monkeypatch, case):
    """GPT's counterexample: 101 valid with its verdict; 102 has artifacts but
    they are expired, duplicated or another run's. Before R3.1 the universe
    was [101], accredited -> COMPLETO. Now PARCIAL / UNIVERSE_UNRESOLVED."""
    sweep, read, _ = _real_reader_world(
        tmp_path, monkeypatch, runs=[_uncharged(102), _uncharged(101)],
        artifacts={101: BOTH, 102: UNUSABLE_102[case]}, comments={9: [_verdict(TASK, 101)]})
    sweep()
    summary = _summary(read)
    assert summary["completeness"] == "PARCIAL"
    assert summary["missing"] == ["UNIVERSE_UNRESOLVED"]


def test_r3_1_02_run_without_artifacts_by_design_is_out(tmp_path, monkeypatch):
    """A preflight / earlier refusal leaves no artifact under either name:
    legitimately OUT, no false block, the summary can be COMPLETO."""
    sweep, read, _ = _real_reader_world(
        tmp_path, monkeypatch, runs=[_uncharged(102), _uncharged(101)],
        artifacts={101: BOTH, 102: [{"name": "native-visible-feedback-and-cost", "expired": False,
                                     "workflow_run": {"id": 102}}]},
        comments={9: [_verdict(TASK, 101)]})
    sweep()
    summary = _summary(read)
    assert (summary["expected_run_ids"], summary["completeness"]) == ([101], "COMPLETO")


@pytest.mark.parametrize("projection", ["expired", "absent"])
def test_r3_1_03_reconciled_receipt_is_valid_alternative_evidence(tmp_path, monkeypatch, projection):
    """The projection of 102 is expired (or was never uploaded) but its S1
    receipt is valid and the reconciliation is accredited -> 102 is IN: PARCIAL
    while its verdict is missing, COMPLETO once it is published."""
    rows = [_row(s2.RECEIPT_ARTIFACT, 102)] + (
        [_row(s2.ARTIFACT, 102, expired=True)] if projection == "expired" else [])
    sweep, read, write = _real_reader_world(
        tmp_path, monkeypatch, runs=[_uncharged(102), _uncharged(101)],
        artifacts={101: BOTH, 102: rows}, comments={9: [_verdict(TASK, 101)]})
    sweep()
    summary = _summary(read)
    assert (summary["expected_run_ids"], summary["completeness"], summary["missing"]) == (
        [101, 102], "PARCIAL", ["102"])
    write(lambda v: v["comments"]["9"].append(_verdict(TASK, 102)))
    sweep()
    assert _summary(read)["completeness"] == "COMPLETO"
    assert (read()["posts"], read()["patches"]) == (1, 1)


@pytest.mark.parametrize("projection", ["absent", "expired"])
def test_r3_1_04_receipt_contradicted_by_the_job_listing_is_unresolved(tmp_path, monkeypatch,
                                                                      projection):
    """Former L770 case. native-exam-control is uploaded only when the S1
    reconciliation succeeded (worker-native.yml), so a valid receipt with a job
    listing whose S1 step did not succeed is contradictory evidence: UNRESOLVED,
    never OUT."""
    rows = [_row(s2.RECEIPT_ARTIFACT, 102)] + (
        [_row(s2.ARTIFACT, 102, expired=True)] if projection == "expired" else [])
    sweep, read, _ = _real_reader_world(
        tmp_path, monkeypatch, runs=[_uncharged(102), _uncharged(101)],
        artifacts={101: BOTH, 102: rows}, comments={9: [_verdict(TASK, 101)]},
        step_failures={102: [S1_STEP]})
    sweep()
    summary = _summary(read)
    assert (summary["completeness"], summary["missing"]) == ("PARCIAL", ["UNIVERSE_UNRESOLVED"])


# R3.1: the ratified M2/T22 recovery reader is untouched.
ARTIFACTS_SHA256 = "08c841fe4610ad66cc79f56b688febec77a08d95b77c345fbbeb854d61d7d5f5"


@pytest.mark.parametrize("rows", [
    [], BOTH, [s2.ARTIFACT], [s2.RECEIPT_ARTIFACT], *UNUSABLE_102.values(),
    [_row(s2.ARTIFACT, 102), _row(s2.RECEIPT_ARTIFACT, 102, expired=True)],
], ids=lambda r: "-".join((x if isinstance(x, str) else x["name"][7:11]) for x in r) or "none")
def test_r3_1_05_artifacts_reader_of_m2_t22_unchanged(rows):
    import inspect
    source = inspect.getsource(s2._artifacts).encode()
    assert hashlib.sha256(source).hexdigest() == ARTIFACTS_SHA256

    def api(route):
        return {"artifacts": [r if isinstance(r, dict) else _row(r, 102) for r in rows]}
    valid = {name for name, state in s2._artifact_inventory(api, 102).items() if state == s2.VALID}
    assert valid == set(s2._artifacts(api, 102))      # same validity rule, nothing hidden
