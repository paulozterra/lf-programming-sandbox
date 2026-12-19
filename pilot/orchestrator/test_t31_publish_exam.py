import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publish_exam as pe  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BIG = "x = 1\n" + "# filler line to exceed one Worker argument\n" * 200 + "print('HOLDOUT_PASS')\n"


def test_chunks_respect_worker_argument_limit():
    parts = pe.chunks(BIG)
    assert len(parts) > 1 and "".join(parts) == BIG
    assert all(len(p.encode()) <= 4096 for p in parts)


def test_worker_loader_accepts_built_oracle():
    raw = pe.build_oracle(BIG, name="holdout", family="f", version="v1",
                          timeout=60, max_output=8000)
    pe.worker_load(raw, ROOT)


def test_worker_loader_rejects_single_oversized_argument():
    # The exact defect of req186frontend3 v1: whole script in one argument.
    raw = json.dumps({"commands": [{"argv": [*pe.EXEC_PREFIX, BIG],
                      "max_output_bytes": 8000, "name": "holdout",
                      "timeout_seconds": 60}], "family": "f",
                      "schema_version": 1, "version": "v1"}).encode()
    with pytest.raises(pe.ExamBlocked, match="EXAM_WORKER_LOADER_REJECTED"):
        pe.worker_load(raw, ROOT)


def test_worker_loader_rejects_probable_secret_in_oracle_chunk():
    # Benign synthetic assignment, deliberately long enough to trip the
    # vendor's secret scanner; no real credential is used.
    raw = pe.build_oracle('password=abcdefghijklmnop\\nfail("EXAM_A")\\n',
                          name="holdout", family="f", version="v1",
                          timeout=30, max_output=8000)
    with pytest.raises(pe.ExamBlocked, match="EXAM_WORKER_LOADER_REJECTED"):
        pe.worker_load(raw, ROOT)


def _case(tmp_path):
    work = tmp_path / "work"
    (work / "src").mkdir(parents=True)
    (work / "src/value.txt").write_text("0")
    import subprocess
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
    script = ("import sys\n"
              "v=open('src/value.txt').read().strip()\n"
              "sys.exit(0 if v=='42' else 1)\n")
    raw = pe.build_oracle(script, name="holdout", family="f", version="v1",
                          timeout=30, max_output=8000)
    ref = tmp_path / "ref/src"
    ref.mkdir(parents=True)
    (ref / "value.txt").write_text("42")
    return work, raw, tmp_path / "ref"


def test_reference_passes_and_mutants_must_fail(tmp_path):
    work, raw, ref = _case(tmp_path)
    muts = tmp_path / "mut"
    (muts / "off_by_one/src").mkdir(parents=True)
    (muts / "off_by_one/src/value.txt").write_text("41")
    result = pe.exercise(raw, work, ref, sorted(muts.iterdir()), sys.executable)
    assert result == {"reference": True, "off_by_one": False}
    assert (work / "src/value.txt").read_text() == "0"  # worktree untouched


def test_oracle_runs_without_untracked_local_state(tmp_path):
    # The req186frontend3 v3 defect: the exam relied on local node_modules,
    # which the Worker's clean command workspace does not have.
    work, _, ref = _case(tmp_path)
    (work / "node_modules").mkdir()
    (work / "node_modules/dep.txt").write_text("installed locally only")
    script = ("import os,sys\n"
              "sys.exit(0 if os.path.exists('node_modules/dep.txt') else 1)\n")
    raw = pe.build_oracle(script, name="holdout", family="f", version="v1",
                          timeout=30, max_output=8000)
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_DOES_NOT_PASS"):
        pe.exercise(raw, work, ref, [], sys.executable)


def test_surviving_mutant_blocks(tmp_path):
    work, raw, ref = _case(tmp_path)
    muts = tmp_path / "mut"
    (muts / "same/src").mkdir(parents=True)
    (muts / "same/src/value.txt").write_text("42")
    with pytest.raises(pe.ExamBlocked, match="EXAM_MUTANTS_SURVIVE:same"):
        pe.exercise(raw, work, ref, sorted(muts.iterdir()), sys.executable)


def test_failing_reference_blocks(tmp_path):
    work, raw, _ = _case(tmp_path)
    bad = tmp_path / "bad/src"
    bad.mkdir(parents=True)
    (bad / "value.txt").write_text("7")
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_DOES_NOT_PASS"):
        pe.exercise(raw, work, tmp_path / "bad", [], sys.executable)


@pytest.mark.skipif(shutil.which("age") is None or shutil.which("age-keygen") is None,
                    reason="age not installed")
def test_encrypt_roundtrip(tmp_path):
    import subprocess
    key = tmp_path / "key.txt"
    subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
    pub = subprocess.run(["age-keygen", "-y", str(key)], check=True,
                         capture_output=True, text=True).stdout
    (tmp_path / "recipient.txt").write_text(pub)
    out = tmp_path / "x.age"
    pe.encrypt_roundtrip(b"{}\n", tmp_path / "recipient.txt", key, out)
    assert out.is_file()


def test_exam_preflight_rejects_missing_fail_codes_and_asserts():
    with pytest.raises(pe.ExamBlocked, match="EXAM_TRACE_NO_FAIL_CODES"):
        pe.lint_script("print('untraceable')\n")
    pe.lint_script('fail("EXAM_A")\n')
    with pytest.raises(pe.ExamBlocked, match="EXAM_LINT_ASSERT"):
        pe.lint_script('fail("EXAM_A")\nassert True\n')
    # Assertions nested in a function are still exam assertions.
    with pytest.raises(pe.ExamBlocked, match="EXAM_LINT_ASSERT"):
        pe.lint_script('def exam():\n    assert True\nfail("EXAM_A")\n')


def test_exam_timeout_uses_worker_validator_without_duplicate_limit():
    pe.lint_timeout(300)
    with pytest.raises(pe.ExamBlocked, match="EXAM_LINT_TIMEOUT"):
        pe.lint_timeout(901)
    with pytest.raises(pe.ExamBlocked, match="EXAM_LINT_TIMEOUT"):
        pe.lint_timeout(0)


def _scope_case(tmp_path, monkeypatch):
    storage = tmp_path / "pilot/runs"
    folder = storage / "req-9"
    folder.mkdir(parents=True)
    (folder / "lots.json").write_text(json.dumps({
        "lots": [{"id": "SOL-001", "write_paths": ["src/value.txt"]},
                 {"id": "SOL-002", "write_paths": ["src/other.txt"]}],
    }))
    (folder / "chain_plan.json").write_text(json.dumps({
        "bindings": [{"lot_id": "SOL-001", "task_name": "req9frontend1"}],
    }))
    monkeypatch.setattr(pe, "storage_path", lambda kind, root=None: storage)
    ref = tmp_path / "reference"
    ref.mkdir()
    mutants = tmp_path / "mutants"
    mutants.mkdir()
    case = mutants / "changed"
    case.mkdir()
    (ref / "src").mkdir()
    (case / "src").mkdir()
    (ref / "src/value.txt").write_text("reference")
    (case / "src/value.txt").write_text("mutant")
    return ref, case


def test_exam_reference_and_mutant_scope_checked_before_build(tmp_path, monkeypatch):
    ref, mutant = _scope_case(tmp_path, monkeypatch)
    pe.lint_overlay_scope(tmp_path, "req-9", "req9frontend1", ref, [mutant])
    (ref / "src/other.txt").write_text("outside lot")
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_OUT_OF_SCOPE"):
        pe.lint_overlay_scope(tmp_path, "req-9", "req9frontend1", ref, [mutant])
    (ref / "src/other.txt").unlink()
    (mutant / "src/other.txt").write_text("outside lot")
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_OUT_OF_SCOPE"):
        pe.lint_overlay_scope(tmp_path, "req-9", "req9frontend1", ref, [mutant])
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_OUT_OF_SCOPE"):
        pe.lint_overlay_scope(tmp_path, "req-9", "wrongtask", ref, [mutant])


def test_main_worker_loader_precedes_reference_and_mutant_compilation(
        tmp_path, monkeypatch, capsys):
    work = tmp_path / "scratch"
    work.mkdir()
    script = tmp_path / "check.py"
    script.write_text('fail("EXAM_A")\n')
    ref = tmp_path / "reference"
    ref.mkdir()
    mutants = tmp_path / "mutants"
    mutants.mkdir()
    trace = tmp_path / "trace.json"
    trace.write_text('{"EXAM_A": "env:build"}')
    calls = []
    def reject_at_loader(raw, root):
        calls.append("worker_load")
        raise pe.ExamBlocked("EXAM_WORKER_LOADER_REJECTED:fixture")
    from pilot.orchestrator.lifecycle_test_support import fake_api
    monkeypatch.setattr(pe, "lifecycle_api", fake_api({}))
    monkeypatch.setattr("pilot.orchestrator.request_lifecycle.request_for_task", lambda *a, **k: "req-9")
    monkeypatch.setattr(pe, "worker_load", reject_at_loader)
    monkeypatch.setattr(pe, "exercise",
                        lambda *args: pytest.fail("exercise must not run"))
    monkeypatch.setattr(sys, "argv", [
        "publish_exam.py", "--task", "req9frontend1", "--request", "req-9",
        "--script", str(script), "--family", "f", "--version", "v1",
        "--worktree", str(work), "--reference", str(ref),
        "--mutants", str(mutants), "--trace", str(trace),
        "--derived-from", "test",
    ])
    assert pe.main() == 1
    assert calls == ["worker_load"]
    assert "EXAM_WORKER_LOADER_REJECTED" in capsys.readouterr().out


def test_reference_must_pass_the_lots_visible_commands(tmp_path, monkeypatch):
    import subprocess as _sp
    work = tmp_path / "work"
    work.mkdir()
    _sp.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "base.txt").write_text("base")
    _sp.run(["git", "add", "."], cwd=work, check=True)
    ref = tmp_path / "ref"
    (ref / "src").mkdir(parents=True)
    (ref / "src/ok.txt").write_text("ok")
    folder = tmp_path / "runs/req-1/templates"
    folder.mkdir(parents=True)
    check = ("import pathlib,sys; sys.exit(0 if pathlib.Path('src/ok.txt').exists() else 1)")
    folder.joinpath("t1.task.json").write_text(json.dumps({"task_spec": {"acceptance_commands": [
        {"name": "visible-ok", "argv": ["lf-python", "-c", check], "timeout_seconds": 30}]}}))
    monkeypatch.setattr(pe, "storage_path", lambda key, root: tmp_path / "runs")
    pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_FAILS_VISIBLE:visible-ok"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, empty, sys.executable)


def test_preflight_adds_the_standards_command_of_backend_lots(tmp_path, monkeypatch):
    folder = tmp_path / "req-1"
    folder.mkdir()
    (folder / "chain_plan.json").write_text(json.dumps({"bindings": [
        {"task_name": "t1", "lot_id": "L1"}, {"task_name": "t2", "lot_id": "L2"}]}))
    (folder / "lots.json").write_text(json.dumps({"lots": [
        {"id": "L1", "area": "BACKEND"}, {"id": "L2", "area": "FRONTEND"}]}))
    names = [c["name"] for c in pe.standards_commands(folder, "t1", [])]
    assert names == ["std-be-05-spotless-check"]
    assert pe.standards_commands(folder, "t2", []) == []
    assert pe.standards_commands(folder, "unknown", []) == []
    already = pe.standards_commands(folder, "t1", [])
    assert pe.standards_commands(folder, "t1", already) == []


# --- visible_preflight vs `mvn spring-boot:start` (CHG-0741) ----------------
# The JVM forked by spring-boot:start inherits stdout/stderr and outlives the
# command (exit 0 in ~7 s). A pipe-capturing runner waits for EOF until the
# command timeout. These analogues use a Python background child instead.
START_BG = ("import os,subprocess,sys; p=subprocess.Popen([sys.executable,'-c',"
            "'import time; time.sleep(60)']); "
            "open(os.environ['LF_T31_PIDFILE'],'w').write(str(p.pid)); sys.exit(0)")
STOP_BG = ("import os,signal; os.kill(int(open(os.environ['LF_T31_PIDFILE']).read()),"
           "signal.SIGTERM)")


def _preflight_case(tmp_path, monkeypatch, commands):
    import subprocess as _sp
    work = tmp_path / "work"
    work.mkdir()
    _sp.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "base.txt").write_text("base")
    _sp.run(["git", "add", "."], cwd=work, check=True)
    ref = tmp_path / "ref"
    (ref / "src").mkdir(parents=True)
    (ref / "src/ok.txt").write_text("ok")
    folder = tmp_path / "runs/req-1/templates"
    folder.mkdir(parents=True)
    pidfile = tmp_path / "bg.pid"
    # CHG-1026: a visible command gets the Worker's environment, never the
    # session's, so the pid file path travels in the argv, not in a variable.
    for cmd in commands:
        cmd["argv"] = [arg.replace("os.environ['LF_T31_PIDFILE']", repr(str(pidfile)))
                       for arg in cmd["argv"]]
    folder.joinpath("t1.task.json").write_text(json.dumps(
        {"task_spec": {"acceptance_commands": commands}}))
    monkeypatch.setattr(pe, "storage_path", lambda key, root: tmp_path / "runs")
    return work, ref, pidfile


def _gone(pid):
    import os
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return Path(f"/proc/{pid}/stat").read_text().split(") ")[-1][:1] == "Z"


def test_preflight_does_not_wait_for_a_background_child_holding_stdout(tmp_path, monkeypatch):
    import time
    work, ref, pidfile = _preflight_case(tmp_path, monkeypatch, [
        {"name": "backend-start-openapi", "argv": ["lf-python", "-c", START_BG], "timeout_seconds": 30},
        {"name": "backend-stop-openapi", "argv": ["lf-python", "-c", STOP_BG], "timeout_seconds": 30}])
    started = time.monotonic()
    seconds = pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert time.monotonic() - started < 8          # was: the full 30 s timeout, then blocked
    assert 0 < seconds < 8                          # S2 measurement kept
    assert _gone(int(pidfile.read_text()))


def test_preflight_failure_before_stop_leaves_no_background_child(tmp_path, monkeypatch):
    work, ref, pidfile = _preflight_case(tmp_path, monkeypatch, [
        {"name": "backend-start-openapi", "argv": ["lf-python", "-c", START_BG], "timeout_seconds": 30},
        {"name": "backend-contract", "argv": ["lf-python", "-c", "raise SystemExit(3)"],
         "timeout_seconds": 30},
        {"name": "backend-stop-openapi", "argv": ["lf-python", "-c", STOP_BG], "timeout_seconds": 30}])
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_FAILS_VISIBLE:backend-contract$"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert _gone(int(pidfile.read_text()))           # the "JVM" is not left alive


def test_preflight_real_timeout_blocks_and_kills_the_group(tmp_path, monkeypatch):
    import time
    hang = ("import os,subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c',"
            "'import time; time.sleep(60)']); "
            "open(os.environ['LF_T31_PIDFILE'],'w').write(str(p.pid)); time.sleep(60)")
    work, ref, pidfile = _preflight_case(tmp_path, monkeypatch, [
        {"name": "visible-hangs", "argv": ["lf-python", "-c", hang], "timeout_seconds": 2}])
    started = time.monotonic()
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_FAILS_VISIBLE:visible-hangs$"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert time.monotonic() - started < 15
    assert _gone(int(pidfile.read_text()))


def test_preflight_start_failure_blocks(tmp_path, monkeypatch):
    work, ref, _ = _preflight_case(tmp_path, monkeypatch, [
        {"name": "visible-missing", "argv": ["/nonexistent/lf-tool"], "timeout_seconds": 5}])
    with pytest.raises(pe.ExamBlocked, match="EXAM_REFERENCE_FAILS_VISIBLE:visible-missing$"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)


def test_chg0742_visible_preflight_starts_on_a_clean_database(tmp_path, monkeypatch):
    """The Worker runs the visible commands on a freshly reset database; the
    preflight resets once before them, and a failed reset blocks with its own
    code before any command runs."""
    import subprocess as _sp
    from pilot.worker_v08 import worker_db_env
    work = tmp_path / "work"
    work.mkdir()
    _sp.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "base.txt").write_text("base")
    _sp.run(["git", "add", "."], cwd=work, check=True)
    ref = tmp_path / "ref"
    (ref / "src").mkdir(parents=True)
    (ref / "src/ok.txt").write_text("ok")
    folder = tmp_path / "runs/req-1/templates"
    folder.mkdir(parents=True)
    log = tmp_path / "order.log"
    check = (f"import pathlib; p = pathlib.Path({str(log)!r}); "
             "p.write_text(p.read_text() + 'command\\n' if p.exists() else 'command\\n')")
    folder.joinpath("t1.task.json").write_text(json.dumps({"task_spec": {"acceptance_commands": [
        {"name": "visible-ok", "argv": ["lf-python", "-c", check], "timeout_seconds": 30}]}}))
    monkeypatch.setattr(pe, "storage_path", lambda key, root: tmp_path / "runs")

    def reset():
        log.write_text((log.read_text() if log.exists() else "") + "reset\n")
    monkeypatch.setattr(worker_db_env, "reset_disposable_database", reset)
    pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert log.read_text().split() == ["reset", "command"]

    log.unlink()

    def broken():
        raise ValueError("WORKER_DB_RESET_FAILED")
    monkeypatch.setattr(worker_db_env, "reset_disposable_database", broken)
    with pytest.raises(pe.ExamBlocked, match="^EXAM_DB_RESET_FAILED$"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert not log.exists()


# --- Commands workspace is a disposable git repository, like the Worker -----
# The vendor's worker_workspace.copy_candidate_for_commands copies the files
# and commits them as "worker baseline"; `contract_validate.py --check-client`
# (frontend-typed-client-diff) runs `git diff --exit-code` against it.
REGEN_AND_DIFF = ("import pathlib,subprocess,sys; "
                  "pathlib.Path('gen.txt').write_text(pathlib.Path('src/ok.txt').read_text().upper()); "
                  "sys.exit(subprocess.run(['git','diff','--exit-code','--quiet','--','gen.txt']).returncode)")


def _git_out(case, *args):
    import subprocess as _sp
    return _sp.run(["git", *args], cwd=case, capture_output=True, text=True, check=True).stdout.strip()


def test_commands_workspace_has_a_single_worker_baseline_commit(tmp_path):
    candidate = tmp_path / "candidate"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src/ok.txt").write_text("ok")
    (candidate / "z.txt").write_text("z")
    case = pe.worker_order_copy(candidate, tmp_path / "commands")
    assert _git_out(case, "rev-list", "--count", "HEAD") == "1"
    assert _git_out(case, "log", "-1", "--format=%s") == "worker baseline"
    assert _git_out(case, "rev-parse", "--abbrev-ref", "HEAD") == "worker"
    assert _git_out(case, "status", "--porcelain", "--untracked-files=all") == ""
    assert _git_out(case, "ls-files").split("\n") == ["src/ok.txt", "z.txt"]
    assert not (tmp_path / "commands-empty-git-template").exists()


@pytest.mark.parametrize("generated, ok", [("OK", True), ("stale", False)])
def test_visible_git_diff_against_the_worker_baseline(tmp_path, monkeypatch, generated, ok):
    work, ref, _ = _preflight_case(tmp_path, monkeypatch, [
        {"name": "frontend-typed-client-diff", "argv": ["lf-python", "-c", REGEN_AND_DIFF],
         "timeout_seconds": 30}])
    (ref / "gen.txt").write_text(generated)          # committed generated output
    if ok:
        assert pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable) > 0
    else:
        with pytest.raises(pe.ExamBlocked,
                           match="^EXAM_REFERENCE_FAILS_VISIBLE:frontend-typed-client-diff$"):
            pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)


def test_git_failure_blocks_with_its_own_code_before_any_case(tmp_path, monkeypatch):
    from programming_agent_runner import worker_workspace as ww

    def broken(destination):
        raise ww.WorkspaceError("cannot initialize disposable Git workspace")
    monkeypatch.setattr(ww, "_initialize_disposable_git", broken)
    marker = tmp_path / "ran"
    work, ref, _ = _preflight_case(tmp_path, monkeypatch, [
        {"name": "visible", "argv": ["lf-python", "-c", f"open({str(marker)!r},'w')"],
         "timeout_seconds": 30}])
    with pytest.raises(pe.ExamBlocked, match="^EXAM_WORKSPACE_GIT_FAILED$"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert not marker.exists()                       # no visible command ran
    ran = []
    monkeypatch.setattr(pe, "run_oracle_v2", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(pe, "run_oracle", lambda *a, **k: ran.append(a))
    mutant = tmp_path / "mut" / "m1"
    mutant.mkdir(parents=True)
    with pytest.raises(pe.ExamBlocked, match="^EXAM_WORKSPACE_GIT_FAILED$"):
        pe.exercise_v2(b"{}", work, ref, [mutant], sys.executable, {})
    with pytest.raises(pe.ExamBlocked, match="^EXAM_WORKSPACE_GIT_FAILED$"):
        pe.exercise(b"{}", work, ref, [mutant], sys.executable)
    assert ran == []                                 # no oracle case ran


# --- CHG-0755: examiner environment, doctor and canary -------------------
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402

ENV_SCRIPT = ROOT / "pilot/orchestrator/examiner_env.sh"
WORKER_YML = ROOT / ".github/workflows/worker-native.yml"
FAKE_TOOLS = {
    # env -i drops variables: a marker file next to the fake says "foreign sitecustomize".
    "lf-python": 'case "$*" in *sitecustomize*) [ -e "$(dirname "$0")/site.loaded" ] && exit 1;; esac; exit 0',
    "java": "echo 'openjdk version \"21.0.5\" 2024-10-15' >&2",
    "javac": "exit 0", "jar": "exit 0",
    "mvn": "echo 'Apache Maven 3.9.11'; echo 'Java version: 21.0.5, vendor: test'",
    "node": "echo v22.11.0", "npm": "echo 10.9.0",
    "psql": "echo 1", "pg_isready": "exit 0",
}


def _fake_bin(tmp_path, omit=()):
    bin_dir = tmp_path / "fake-local-bin"
    bin_dir.mkdir()
    for name, body in FAKE_TOOLS.items():
        if name not in omit:
            (bin_dir / name).write_text("#!/bin/sh\n" + body + "\n")
            (bin_dir / name).chmod(0o755)
    return bin_dir


def _env_check(bin_dir, **extra):
    # CHG-0775: the smoke test reads the session JAVA_HOME and the env file;
    # isolate both from the machine running the tests unless a test sets them.
    env = {k: v for k, v in os.environ.items() if k != "JAVA_HOME"}
    env.update({"LF_EXAMINER_BIN_DIR": str(bin_dir),
                "LF_EXAMINER_FIXED_PATH": f"{bin_dir}:/usr/bin:/bin",
                "LF_EXAMINER_ENV_FILE": str(bin_dir.parent / "no-examiner.env"), **extra})
    return subprocess.run(["bash", str(ENV_SCRIPT), "--check"], env=env,
                          capture_output=True, text=True, timeout=120)


def test_examiner_env_smoke_passes_with_every_worker_binary(tmp_path):
    bin_dir = _fake_bin(tmp_path)
    first, again = _env_check(bin_dir), _env_check(bin_dir)
    assert (first.returncode, first.stdout) == (0, "EXAMINER_ENV_READY\n")
    assert (again.returncode, again.stdout) == (first.returncode, first.stdout)   # repeatable


def test_examiner_env_smoke_names_a_missing_node(tmp_path):
    result = _env_check(_fake_bin(tmp_path, omit=("node",)))
    assert result.returncode == 1
    assert result.stdout.startswith("EXAMINER_ENV_NOT_READY:")
    assert "node" in result.stdout.strip().split(":", 1)[1].split(",")


def test_examiner_env_smoke_rejects_a_foreign_sitecustomize(tmp_path):
    bin_dir = _fake_bin(tmp_path)
    (bin_dir / "site.loaded").write_text("")
    result = _env_check(bin_dir)
    assert (result.returncode, result.stdout) == (1, "EXAMINER_ENV_NOT_READY:sitecustomize\n")


def _fake_jdk(tmp_path, name, version):
    home = tmp_path / name
    (home / "bin").mkdir(parents=True)
    java = home / "bin/java"
    java.write_text(f"#!/bin/sh\necho 'openjdk version \"{version}\" 2025-01-01' >&2\n")
    java.chmod(0o755)
    return home


def test_examiner_env_smoke_rejects_a_session_java_home_that_is_not_java21(tmp_path):
    """CHG-0775: the visible preflight runs with the session JAVA_HOME (mvn prefers
    it over PATH); the ubuntu-24.04 default (Java 17) made backend-package fail."""
    bin_dir = _fake_bin(tmp_path)
    j17, j21 = _fake_jdk(tmp_path, "jdk17", "17.0.19"), _fake_jdk(tmp_path, "jdk21", "21.0.11")
    result = _env_check(bin_dir, JAVA_HOME=str(j17))
    assert (result.returncode, result.stdout) == (1, "EXAMINER_ENV_NOT_READY:session-java-home\n")
    assert _env_check(bin_dir, JAVA_HOME=str(j21)).stdout == "EXAMINER_ENV_READY\n"
    assert _env_check(bin_dir, JAVA_HOME=str(tmp_path / "missing")).stdout.endswith(":session-java-home\n")
    # The env file's JAVA_HOME is what the session uses after `. file`: it wins.
    env_file = tmp_path / "examiner.env"
    env_file.write_text(f"export DB_URL=x\nexport JAVA_HOME={j21}\n")
    ok = _env_check(bin_dir, JAVA_HOME=str(j17), LF_EXAMINER_ENV_FILE=str(env_file))
    assert (ok.returncode, ok.stdout) == (0, "EXAMINER_ENV_READY\n")
    env_file.write_text(f"export JAVA_HOME={j17}\n")
    bad = _env_check(bin_dir, JAVA_HOME=str(j21), LF_EXAMINER_ENV_FILE=str(env_file))
    assert bad.stdout == "EXAMINER_ENV_NOT_READY:session-java-home\n"
    env_file.write_text("export DB_URL=x\n")               # an older file without JAVA_HOME
    assert _env_check(bin_dir, JAVA_HOME=str(j21), LF_EXAMINER_ENV_FILE=str(env_file)).returncode == 0
    assert _env_check(bin_dir, JAVA_HOME=str(j17), LF_EXAMINER_ENV_FILE=str(env_file)).returncode == 1


def test_examiner_env_file_exports_the_linked_java21():
    """CHG-0775: the env file carries DB_* and the JAVA_HOME of the Java 21 it linked."""
    script = ENV_SCRIPT.read_text()
    body = re.search(r'cat > "\$ENV_FILE" <<EOF\n(.*?)\nEOF', script, re.S).group(1)
    assert [line.split("=")[0] for line in body.splitlines() if line.startswith("export")] == [
        "export DB_URL", "export DB_USERNAME", "export DB_PASSWORD", "export JAVA_HOME"]
    assert "export JAVA_HOME=$J21" in body


def _heredoc_xml(text):
    match = re.search(r"<settings xmlns=.*?</settings>", text, re.S)
    return [line.strip() for line in match.group(0).splitlines()]


def test_examiner_env_reproduces_the_worker_job_exactly():
    """Drift guard: what the script prepares is what worker-native.yml prepares."""
    script, worker = ENV_SCRIPT.read_text(), WORKER_YML.read_text()
    assert _heredoc_xml(script) == _heredoc_xml(worker)                       # T57 mirror
    assert "for tool in java javac jar; do" in script and "for tool in java javac jar; do" in worker
    assert "for binary in node npm psql pg_isready; do" in worker
    assert all(f"link {b} " in script or f"for b in psql pg_isready" in script for b in ("node", "npm"))
    assert "sudo ln -sfn \"$maven_source\" /usr/local/bin/mvn" in worker and "link mvn " in script
    assert "install_lf_python.py --output" in worker and "install_lf_python.py\" --output" in script
    imports = re.search(r"lf-python -c 'import ([^']+)'", worker).group(1)
    assert f'RUNTIME_MODULES="{imports}"' in script
    assert "--with-deps --only-shell chromium" in worker and "--with-deps --only-shell chromium" in script
    assert "/tmp/lf-playwright-browsers" in worker and "BROWSERS=/tmp/lf-playwright-browsers" in script
    assert "POSTGRES_USER: pilot" in worker and "postgresql://pilot:pilot@127.0.0.1:5432/pilot" in script
    assert 'isolated_path="/usr/local/bin:/usr/bin:/bin"' in worker
    assert pe.VENDOR_PATH == "/usr/local/bin:/usr/bin:/bin"
    assert 'LF_EXAMINER_FIXED_PATH:-/usr/local/bin:/usr/bin:/bin}' in script


def _doctor_case(tmp_path, monkeypatch, argv0, *, area_tools=(), present=(), db=True, chromium=True):
    commands = [{"name": "visible-1", "argv": [argv0, "-c", "pass"], "timeout_seconds": 60}]
    work, ref, _ = _preflight_case(tmp_path, monkeypatch, commands)
    bin_dir = tmp_path / "vendor-path"
    bin_dir.mkdir()
    for name in present:
        (bin_dir / name).write_text("#!/bin/sh\nexit 0\n")
        (bin_dir / name).chmod(0o755)
    monkeypatch.setattr(pe, "VENDOR_PATH", str(bin_dir))
    monkeypatch.setattr(pe, "_database_ready", lambda: db)
    monkeypatch.setattr(pe, "_pinned_chromium", lambda: chromium)   # CHG-0912
    monkeypatch.setattr(pe, "lot_area", lambda folder, task: "FRONTEND" if area_tools else None)
    return work, ref


def test_doctor_names_a_missing_visible_binary_before_any_case(tmp_path, monkeypatch):
    work, ref = _doctor_case(tmp_path, monkeypatch, "npx", present=("lf-python", "git"))
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_ENV_NOT_READY:npx$"):
        pe.environment_doctor(tmp_path, "req-1", "t1", sys.executable)
    # Through the publication sequence: nothing after the doctor runs.
    ran = []
    monkeypatch.setattr(pe, "visible_preflight", lambda *a: ran.append("preflight"))
    monkeypatch.setattr(pe, "exercise_v2", lambda *a: ran.append("exam"))
    for name in ("check_trace", "check_trace_lot", "lint_overlay_scope", "worker_load", "check_derivation",
                 "check_rule_coverage"):   # rule ledger cut 2: its own tests
        monkeypatch.setattr(pe, name, lambda *a, **k: None)
    monkeypatch.setattr(pe, "exam_signal", lambda *a: {"64": "REQUEST"})
    script, trace = tmp_path / "exam.py", tmp_path / "trace.json"
    script.write_text('fail("RULE_A")\n')
    trace.write_text('{"RULE_A": "request:req-1 x"}')
    (tmp_path / "mut").mkdir()
    from types import SimpleNamespace
    args = SimpleNamespace(task="t1", request="req-1", script=script, trace=trace, family="f",
                           version="v1", name="holdout", timeout=60, max_output=8000,
                           worktree=work, reference=ref, mutants=tmp_path / "mut",
                           python=sys.executable)
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_ENV_NOT_READY:npx$"):
        pe.rehearse(tmp_path, args, True)
    assert ran == []


def test_doctor_checks_area_toolchain_git_runtime_and_database(tmp_path, monkeypatch):
    _doctor_case(tmp_path, monkeypatch, "lf-python", area_tools=True, db=False,
                 present=("lf-python", "node"))
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_ENV_NOT_READY:npm,git,database$"):
        pe.environment_doctor(tmp_path, "req-1", "t1", sys.executable)


def test_doctor_requires_the_worker_runtime_in_the_preflight_interpreter(tmp_path, monkeypatch):
    _doctor_case(tmp_path, monkeypatch, "lf-python", present=("lf-python", "git"))
    bare = tmp_path / "bare-python"
    bare.write_text("#!/bin/sh\nexit 1\n")
    bare.chmod(0o755)
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_ENV_NOT_READY:python-runtime$"):
        pe.environment_doctor(tmp_path, "req-1", "t1", str(bare))


def test_doctor_passes_when_the_worker_environment_is_complete(tmp_path, monkeypatch):
    _doctor_case(tmp_path, monkeypatch, "lf-python", area_tools=True,
                 present=("lf-python", "node", "npm", "git"))
    runtime = tmp_path / "runtime-python"
    runtime.write_text("#!/bin/sh\nexit 0\n")
    runtime.chmod(0o755)
    pe.environment_doctor(tmp_path, "req-1", "t1", str(runtime))


def test_doctor_refuses_a_browser_lot_without_the_pinned_chromium(tmp_path, monkeypatch):
    """CHG-0912: a FRONTEND lot (or any lot running playwright_gate.py) is never
    measured with a Chromium that is not chromium_pin.json's build; other lots
    keep working with whatever Chromium the session has."""
    _doctor_case(tmp_path, monkeypatch, "lf-python", area_tools=True, chromium=False,
                 present=("lf-python", "node", "npm", "git"))
    runtime = tmp_path / "runtime-python"
    runtime.write_text("#!/bin/sh\nexit 0\n")
    runtime.chmod(0o755)
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_ENV_NOT_READY:chromium-pinned-build$"):
        pe.environment_doctor(tmp_path, "req-1", "t1", str(runtime))
    monkeypatch.setattr(pe, "lot_area", lambda folder, task: None)
    pe.environment_doctor(tmp_path, "req-1", "t1", str(runtime))     # no browser: unaffected
    gate = [{"argv": ["python3", pe.BROWSER_GATE, "--cases", "x"]}]
    assert pe.uses_browser(gate, "BACKEND") and pe.uses_browser([], "FRONTEND")
    assert not pe.uses_browser([{"argv": ["mvn", "package"]}], "BACKEND")
    assert not pe.uses_browser([{"argv": ["psql"]}], "DATA")


def test_doctor_declares_the_data_toolchain(tmp_path, monkeypatch):
    """CHG-0793: a DATA lot needs psql even if its visible commands change.
    CHG-0871: and java and mvn, for data-flyway-restart-visible."""
    assert pe.AREA_TOOLS["DATA"] == ("psql", "java", "mvn")
    assert pe.AREA_TOOLS["BACKEND"] == ("java", "mvn") and pe.AREA_TOOLS["FRONTEND"] == ("node", "npm")
    _doctor_case(tmp_path, monkeypatch, "lf-python", present=("lf-python", "git"))
    monkeypatch.setattr(pe, "lot_area", lambda folder, task: "DATA")
    runtime = tmp_path / "runtime-python"
    runtime.write_text("#!/bin/sh\nexit 0\n")
    runtime.chmod(0o755)
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_ENV_NOT_READY:psql,java,mvn$"):
        pe.environment_doctor(tmp_path, "req-1", "t1", str(runtime))
    for tool in ("psql", "java", "mvn"):
        (tmp_path / "vendor-path" / tool).write_text("#!/bin/sh\nexit 0\n")
        (tmp_path / "vendor-path" / tool).chmod(0o755)
    pe.environment_doctor(tmp_path, "req-1", "t1", str(runtime))


def test_visible_commands_get_the_worker_pg_bridge(tmp_path, monkeypatch):
    """CHG-0793 (EKB DATA_VISIBLE_NO_DB_CONN): in the preflight, psql reaches the
    disposable database as in the Worker: PG* derived from the approved DB_*,
    never from ambient PG*. Without DB_* nothing is added."""
    for key in ("DB_URL", "DB_USERNAME", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PGDATABASE", "ambient")
    assert "PGDATABASE" not in pe.visible_env()                  # CHG-1026: never the session's
    monkeypatch.setenv("DB_URL", "jdbc:postgresql://127.0.0.1:5432/pilot")
    monkeypatch.setenv("DB_USERNAME", "pilot")
    monkeypatch.setenv("DB_PASSWORD", "pilot")
    monkeypatch.setenv("PGHOST", "db.example.test")
    env = pe.visible_env()
    assert {k: env[k] for k in ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD")} == {
        "PGHOST": "127.0.0.1", "PGPORT": "5432", "PGDATABASE": "pilot",
        "PGUSER": "pilot", "PGPASSWORD": "pilot"}
    probe = ("import os, sys; sys.exit(0 if (os.environ['PGHOST'], os.environ['PGDATABASE'], "
             "os.environ['PGUSER']) == ('127.0.0.1', 'pilot', 'pilot') else 5)")
    assert pe._visible_command([sys.executable, "-c", probe], tmp_path, 30) == 0
    monkeypatch.setenv("DB_URL", "jdbc:postgresql://db.example.test:5432/pilot")
    env = pe.visible_env()                                       # untrusted: nothing derived
    assert "PGHOST" not in env and "PGDATABASE" not in env       # CHG-1026: nor inherited


def test_outcome_is_only_reason_and_exit_code():
    from types import SimpleNamespace as R
    assert pe._outcome(R(reason="EXIT_NONZERO", returncode=1, stdout="SECRET", stderr="x")) == "EXIT_NONZERO:1"
    assert pe._outcome(R(reason="TIMEOUT", returncode=None)) == "TIMEOUT:none"
    assert pe._outcome(R(reason="leaked text: SECRET", returncode=3)) == "UNKNOWN:3"


# The canary (exam_canary.py) runs end to end in the Worker environment; here,
# offline, its fixtures are checked against the publication rules.
CANARY = ROOT / "pilot/orchestrator/fixtures/exam_canary"


@pytest.mark.parametrize("name", ["backend", "frontend", "data"])
def test_canary_fixtures_follow_the_v2_convention_and_their_lot(name, tmp_path):
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator import exam_canary, exam_convention_v2 as v2
    from pilot.orchestrator import publish_exam as real_pe
    canary = exam_canary.CANARIES[name.upper()]
    lot_paths = exam_canary.lot_paths(canary)
    script = (CANARY / name / "exam.py").read_text()
    # CHG-0916: every canary case declares its derivation (its own contract
    # file or environment probe); the rest of the checks see the flat trace.
    trace, cases = _derivation_module().split_trace(json.loads((CANARY / name / "trace.json").read_text()))
    assert set(cases) == set(trace)
    v2.lint(script)
    pe.lint_script(script)
    assert set(trace) == set(v2.codes(script))
    exam_canary.write_request(tmp_path, canary)
    signal = real_pe.exam_signal(tmp_path, canary["request"], canary["task"], script, trace, ROOT)
    assert any(signal.values())                       # a functional (non-env) obligation exists
    raw = pe.build_oracle(v2.wrap(script, v2.signal_digest(signal)), name="holdout",
                          family=name, version="canary", timeout=600, max_output=8000)
    pe.worker_load(raw, ROOT)
    mutants = sorted(d for d in (CANARY / name / "mut").iterdir() if d.is_dir())
    # CHG-0871: an area may overlay its reference (fixtures/<area>/ref); the
    # reference is main with that overlay, otherwise main unchanged.
    reference = CANARY / name / "ref"
    if not reference.is_dir():
        reference = tmp_path / "ref"
        reference.mkdir()
    real_pe.lint_overlay_scope(tmp_path, canary["request"], canary["task"], reference, mutants)
    # CHG-0916: the canary's derivation passes publish_exam's own check and
    # travels keyed by exit code, one entry per signal entry.
    from types import SimpleNamespace
    derived = real_pe.check_derivation(
        tmp_path, SimpleNamespace(request=canary["request"], task=canary["task"], worktree=ROOT,
                                  reference=reference), script, trace, cases, True)
    assert set(derived) == set(signal)

    def reference_text(rel):
        fixed = reference / rel
        return (fixed if fixed.is_file() else ROOT / rel).read_text()
    for mutant in mutants:                            # each mutant changes its lot file
        for item in (p for p in mutant.rglob("*") if p.is_file()):
            rel = item.relative_to(mutant).as_posix()
            assert rel in lot_paths and item.read_text() != reference_text(rel)
    spec = json.loads(next((tmp_path / "pilot/runs" / canary["request"] / "templates").glob("*.json"))
                      .read_text())["task_spec"]
    names = [c["name"] for c in spec["acceptance_commands"]]
    if name == "data":                                # CHG-0793: psql needs the PG* bridge
        # CHG-0871: the commands of a lot planned today ("V3").
        assert names == ["data-classpath-migrations", "data-migration-visible",
                         "data-rollback-visible", "data-flyway-restart-visible"]
        assert spec["acceptance_commands"][1]["argv"][-1] == lot_paths[0]
        assert spec["acceptance_commands"][3]["argv"][-1] == lot_paths[1]
        return
    assert names[0] == ("backend-package" if name == "backend" else "frontend-install")
    if name == "frontend":
        assert "frontend-typed-client-diff" in names   # git-dependent visible command (CHG-0750)
    else:
        assert "backend-start-openapi" in names        # background JVM in the preflight (CHG-0741)


def test_canary_ci_scope_covers_the_examiner_and_worker_path():
    """CHG-0756: the examiner-canary job runs for exactly these PRs."""
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator.exam_canary import in_scope
    for path in ("pilot/orchestrator/publish_exam.py", "pilot/orchestrator/exam_convention_v2.py",
                 "pilot/orchestrator/examiner_env.sh", "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md",
                 "pilot/worker_v08/worker_db_env.py", "vendor/programming-agent/src/x.py",
                 ".github/workflows/worker-native.yml", "pilot/orchestrator/generate_chain.py",
                 "pilot/orchestrator/contract_validate.py",
                 "pilot/orchestrator/fixtures/exam_canary/backend/exam.py",
                 "pilot/orchestrator/fixtures/exam_canary/data/exam.py",
                 "pilot/orchestrator/infra_validate.py", "pilot/config/projects/sandbox.json",
                 "pilot/orchestrator/dependency_allowlist_v1.json"):
        assert in_scope([path]), path
    for path in ("standards/CAMBIOS.md", "apps/time-service/pom.xml", "pilot/runs/req-1/lots.json",
                 "pilot/orchestrator/examiner_queue.py", ".github/workflows/train.yml"):
        assert not in_scope([path]), path
    job = __import__("yaml").safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["examiner-canary"]
    runs = "\n".join(str(step.get("run") or "") for step in job["steps"])
    assert "bash pilot/orchestrator/examiner_env.sh" in runs and "exam_canary.py --python" in runs
    assert "services" not in job                     # the database comes from examiner_env.sh
    for forbidden in ("ln -sfn", "settings.xml", "playwright install", "pg_isready"):
        assert forbidden not in runs                 # no worker-native.yml step is repeated


def test_data_canary_lot_is_the_existing_migration_and_its_rollback():
    """CHG-0793: req-990003 is a free synthetic id; its lot is migrations_root's
    V1 and the sibling rollback U1, which check_data accepts as they are."""
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator import exam_canary
    from pilot.config.project_config import area_component
    ids = {c["request"] for c in exam_canary.CANARIES.values()}
    assert ids == {"req-990001", "req-990002", "req-990003"}
    paths = exam_canary.lot_paths(exam_canary.CANARIES["DATA"])
    root = area_component("DATA", "maven")["migrations_root"]
    assert paths == [root + "/V1__sbx_b2b_login.sql",
                     root.rsplit("/", 1)[0] + "/rollback/U1__sbx_b2b_login.sql"]
    assert all((ROOT / p).is_file() for p in paths)
    sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
    import infra_validate
    assert infra_validate.check_data(ROOT, paths) is True
    # CHG-0871: rollback-no-history is main's U1 (known debt) against the
    # reference U1 with the Flyway history step.
    killed = {"no-email-check": "CANARY_DATA_CONSTRAINT", "rollback-partial": "CANARY_DATA_ROLLBACK",
              "rollback-no-history": "CANARY_DATA_ROLLBACK_HISTORY"}
    assert sorted(d.name for d in (CANARY / "data/mut").iterdir()) == sorted(killed)
    trace, _ = _derivation_module().split_trace(json.loads((CANARY / "data/trace.json").read_text()))
    assert all(trace[code].startswith("contract:") for code in killed.values())


def test_canary_ci_job_is_smoke_until_the_owner_makes_it_blocking():
    """CHG-0756 (smoke): while in smoke, the canary step cannot fail the job (the Train
    blocks on any failing check) and its failure becomes a visible warning."""
    import yaml
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    steps = jobs["examiner-canary"]["steps"]
    canary = next(s for s in steps if s.get("id") == "canary")
    assert canary["continue-on-error"] is True
    assert "continue-on-error" not in jobs["examiner-canary"]
    verdict = steps[steps.index(canary) + 1]
    assert "always()" in verdict["if"]
    assert verdict["env"]["CANARY_OUTCOME"] == "${{ steps.canary.outcome }}"
    assert "::warning" in verdict["run"] and "CANARY_SMOKE_FAILED" in verdict["run"]


# --- CHG-0775: diagnostic of a failing visible command (canary only) --------

def test_visible_command_diagnostic_is_opt_in(tmp_path, monkeypatch):
    """Without the hook nothing is reported and the exit code is unchanged."""
    assert pe.VISIBLE_DIAGNOSTIC is None
    code = "import sys; print('boom'); sys.exit(3)"
    assert pe._visible_command([sys.executable, "-c", code], tmp_path, 30) == 3
    seen = []
    monkeypatch.setattr(pe, "VISIBLE_DIAGNOSTIC", lambda *a: seen.append(a))
    assert pe._visible_command([sys.executable, "-c", "pass"], tmp_path, 30) == 0
    assert seen == []                                   # success: no diagnostic
    assert pe._visible_command([sys.executable, "-c", code], tmp_path, 30) == 3
    argv, ended, tail = seen[-1]
    assert ended == "EXIT:3" and "boom" in tail and argv[-1] == code
    assert pe._visible_command([sys.executable, "-c", "import time; time.sleep(9)"], tmp_path, 1) is None
    assert seen[-1][1] == "TIMEOUT"
    assert pe._visible_command([str(tmp_path / "missing")], tmp_path, 5) is None
    assert seen[-1][1:] == ("START_FAILED", "")
    monkeypatch.setattr(pe, "VISIBLE_DIAGNOSTIC", lambda *a: 1 / 0)
    assert pe._visible_command([sys.executable, "-c", code], tmp_path, 30) == 3  # hook errors ignored


def test_visible_command_diagnostic_keeps_only_the_tail(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(pe, "VISIBLE_DIAGNOSTIC", lambda *a: seen.append(a))
    code = "import sys; sys.stdout.write('x' * 200000 + '\\nLAST'); sys.exit(1)"
    assert pe._visible_command([sys.executable, "-c", code], tmp_path, 30) == 1
    tail = seen[-1][2]
    assert len(tail) == pe.DIAGNOSTIC_TAIL_BYTES and tail.endswith("LAST")


def test_canary_diagnostic_is_sanitized_and_short(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator import exam_canary
    text = "\n".join(f"line {i}" for i in range(100)) + (
        "\n\x1b[31mERROR\x1b[0m jdbc:postgresql://u:p@db.example.com:5432/x"
        "\ntoken=ghp_abcdefghijklmnopqrstuvwxyz user@example.com\n")
    lines = exam_canary.sanitize_lines(text)
    assert len(lines) == exam_canary.DIAGNOSTIC_LINES and lines[0] == "line 62"
    joined = "\n".join(lines)
    for leaked in ("example.com", "ghp_", "u:p@", "\x1b["):
        assert leaked not in joined
    assert "ERROR" in joined
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    exam_canary.report("BACKEND", {"status": "EXAM_REFERENCE_FAILS_VISIBLE:backend-package"},
                       {"argv": ["mvn", "-B", "package"], "ended": "EXIT:1", "tail": text})
    written = summary.read_text()
    assert "$ mvn -B package" in written and "EXIT:1" in written and "ghp_" not in written
    assert written.count("~~~~") == 2


def test_canary_reports_the_failing_visible_command_without_changing_the_verdict(monkeypatch, capsys):
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator import exam_canary, publish_exam as cpe

    def rehearse(root, args, v2):
        cpe._diagnose(["mvn", "package"], "EXIT:1", None)
        raise cpe.ExamBlocked("EXAM_REFERENCE_FAILS_VISIBLE:backend-package")
    monkeypatch.setattr(cpe, "rehearse", rehearse)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    out = exam_canary.run("BACKEND", ROOT, sys.executable)
    assert out["status"] == "EXAM_REFERENCE_FAILS_VISIBLE:backend-package" and out["ended"] == "EXIT:1"
    assert cpe.VISIBLE_DIAGNOSTIC is None                # restored
    assert "::group::canary BACKEND" in capsys.readouterr().err

    def blocked(root, args, v2):
        cpe._diagnose(["x"], "EXIT:1", None)
        raise cpe.ExamBlocked("EXAM_ENV_NOT_READY:java21")
    monkeypatch.setattr(cpe, "rehearse", blocked)
    out = exam_canary.run("BACKEND", ROOT, sys.executable)
    assert "ended" not in out and capsys.readouterr().err == ""


# --- CHG-0737: opt-in exam timeline for the canary (cleanup diagnostic) -----

def test_visible_command_timeline_is_opt_in(tmp_path, monkeypatch):
    assert pe.CLEANUP_DIAGNOSTIC is None
    assert pe._visible_command([sys.executable, "-c", "pass"], tmp_path, 30) == 0
    seen = []
    monkeypatch.setattr(pe, "CLEANUP_DIAGNOSTIC", seen.append)
    assert pe._visible_command([sys.executable, "-c", "import sys; sys.exit(2)"], tmp_path, 30) == 2
    assert seen[-1]["event"] == "visible" and seen[-1]["ended"] == "EXIT:2"
    assert seen[-1]["tail"] == ""
    code = "import sys; print('Downloading from central'); sys.exit(0)"
    assert pe._visible_command([sys.executable, "-c", code], tmp_path, 30) == 0
    assert "Downloading from central" in seen[-1]["tail"]
    assert seen[-1]["seconds"] >= 0
    assert pe._visible_command([str(tmp_path / "missing")], tmp_path, 5) is None
    assert seen[-1]["ended"] == "START_FAILED"


def test_canary_prints_the_timeline_and_restores_the_hook(monkeypatch, capsys):
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator import exam_canary, publish_exam as cpe
    monkeypatch.setattr(exam_canary, "listening", lambda port: port == 8080)

    def rehearse(root, args, v2):
        cpe._report({"event": "visible", "argv": ["mvn", "-B", "package"], "ended": "EXIT:0",
                     "seconds": 12.5})
        cpe._report({"event": "oracle", "reason": "TIMEOUT", "seconds": 0.5, "timeout": 0.5})
        cpe._report({"event": "cleanup", "outcome": "survivors", "passes": 100, "seconds": 10.2,
                     "alive": [{"pid": 42, "state": "S", "comm": "java"}], "zombies": [7]})
        raise cpe.ExamBlocked("EXAM_CLEANUP_LEAK")
    monkeypatch.setattr(cpe, "rehearse", rehearse)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    out = exam_canary.run("BACKEND", ROOT, sys.executable)
    assert out["status"] == "EXAM_CLEANUP_LEAK"
    assert cpe.CLEANUP_DIAGNOSTIC is None                # restored
    err = capsys.readouterr().err.splitlines()
    assert err[0].startswith("[canary BACKEND +") and "visible EXIT:0 12.5s mvn -B package" in err[0]
    assert "oracle TIMEOUT 0.5s timeout=0.5" in err[1]
    assert ("cleanup survivors passes=100 10.2s alive=42:S:java zombies=1 8080=busy 3000=free"
            in err[2])


def test_canary_shows_the_tail_of_a_slow_visible_command_and_restores_maven_args(monkeypatch):
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator import exam_canary, publish_exam as cpe
    monkeypatch.setattr(exam_canary, "listening", lambda port: False)
    event = {"event": "visible", "argv": ["mvn", "package"], "ended": "EXIT:0", "seconds": 5.0,
             "tail": "10:00:00.000 Downloading from google: https://example.com/x.pom\n"}
    assert "\n" not in exam_canary.timeline_line("BACKEND", 1.0, event)     # fast: no tail
    slow = exam_canary.timeline_line("BACKEND", 1.0, {**event, "seconds": 300.0})
    assert "Downloading from google" in slow and "example.com" not in slow  # sanitized
    monkeypatch.setenv("MAVEN_ARGS", "-Dbase=1")
    seen = []

    def rehearse(root, args, v2):
        seen.append(os.environ["MAVEN_ARGS"])
        raise cpe.ExamBlocked("EXAM_ENV_NOT_READY:java21")
    monkeypatch.setattr(cpe, "rehearse", rehearse)
    exam_canary.run("BACKEND", ROOT, sys.executable)
    assert seen[0].startswith("-Dbase=1 ") and exam_canary.MAVEN_TRACE_ARGS[0] in seen[0]
    assert os.environ["MAVEN_ARGS"] == "-Dbase=1"                          # restored


def _derivation_module():
    worker = str(ROOT / "pilot/worker_v08")
    if worker not in sys.path:
        sys.path.insert(0, worker)
    import exam_derivation
    return exam_derivation
