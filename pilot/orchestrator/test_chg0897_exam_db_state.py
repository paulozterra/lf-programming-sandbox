"""CHG-0897: the examiner's rehearsal starts every exam case where the
Worker's hidden oracle starts: on the database the visible commands leave
(vendor verified_worker runs the hidden oracle right after the visibles;
native_run and the T40 control reset only before the proposal)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publish_exam as pe  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def admin(monkeypatch):
    """A stand-in disposable PostgreSQL: records maintenance SQL and resets."""
    from pilot.worker_v08 import worker_db_env
    log = []
    monkeypatch.setattr(pe, "_admin_environment", lambda: ("pilot", {"PGDATABASE": "postgres"}))
    monkeypatch.setattr(pe, "_admin_sql", lambda env, statements: log.extend(statements))
    monkeypatch.setattr(worker_db_env, "reset_disposable_database", lambda: log.append("RESET"))
    monkeypatch.setitem(pe.VISIBLE_STATE, "database", None)
    return log


def _preflight_tree(tmp_path, monkeypatch, log):
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "base.txt").write_text("base")
    subprocess.run(["git", "add", "."], cwd=work, check=True)
    ref = tmp_path / "ref"
    (ref / "src").mkdir(parents=True)
    (ref / "src/ok.txt").write_text("ok")
    folder = tmp_path / "runs/req-1/templates"
    folder.mkdir(parents=True)
    folder.joinpath("t1.task.json").write_text(json.dumps({"task_spec": {"acceptance_commands": [
        {"name": "visible-ok", "argv": ["lf-python", "-c", "print('visible')"], "timeout_seconds": 30}]}}))
    monkeypatch.setattr(pe, "storage_path", lambda key, root: tmp_path / "runs")
    monkeypatch.setattr(pe, "_become_subreaper", lambda: False)   # Linux-only prctl
    monkeypatch.setattr(pe, "_visible_command", lambda argv, case, timeout, task=None: log.append("VISIBLE") or 0)
    return work, ref


def test_preflight_keeps_the_database_the_visibles_leave(tmp_path, monkeypatch, admin):
    work, ref = _preflight_tree(tmp_path, monkeypatch, admin)
    pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    state = "pilot" + pe.VISIBLE_STATE_SUFFIX
    # Clean database, the visible commands, then the template of their state.
    assert admin[:2] == ["RESET", "VISIBLE"]
    assert admin[-1] == f'CREATE DATABASE "{state}" TEMPLATE "pilot"'
    assert pe.VISIBLE_STATE["database"] == state


def test_every_case_starts_from_a_copy_of_that_state(admin):
    pe.VISIBLE_STATE["database"] = "pilot" + pe.VISIBLE_STATE_SUFFIX
    pe._reset_case_database()
    assert admin == ['DROP DATABASE IF EXISTS "pilot" WITH (FORCE)',
                     f'CREATE DATABASE "pilot" TEMPLATE "pilot{pe.VISIBLE_STATE_SUFFIX}"']
    assert "RESET" not in admin


def test_without_a_kept_state_the_case_reset_is_the_clean_one(admin):
    pe._reset_case_database()
    assert admin == ["RESET"]


def test_offline_tasks_keep_nothing(tmp_path, monkeypatch, admin):
    monkeypatch.setattr(pe, "_admin_environment", lambda: None)
    work, ref = _preflight_tree(tmp_path, monkeypatch, admin)
    pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    assert pe.VISIBLE_STATE["database"] is None and admin == ["RESET", "VISIBLE"]
    pe._reset_case_database()
    assert admin[-1] == "RESET"


def test_a_failed_snapshot_or_restore_blocks_with_its_own_code(tmp_path, monkeypatch, admin):
    def broken(env, statements):
        raise subprocess.CalledProcessError(1, "psql")
    monkeypatch.setattr(pe, "_admin_sql", broken)
    work, ref = _preflight_tree(tmp_path, monkeypatch, admin)
    with pytest.raises(pe.ExamBlocked, match="^EXAM_DB_STATE_FAILED$"):
        pe.visible_preflight(tmp_path, "req-1", "t1", work, ref, sys.executable)
    pe.VISIBLE_STATE["database"] = "pilot" + pe.VISIBLE_STATE_SUFFIX
    with pytest.raises(pe.ExamBlocked, match="^EXAM_DB_RESET_FAILED$"):
        pe._reset_case_database()


def test_the_kept_state_is_dropped_and_forgotten(admin):
    pe.VISIBLE_STATE["database"] = "pilot" + pe.VISIBLE_STATE_SUFFIX
    pe._drop_visible_state()
    assert admin == [f'DROP DATABASE IF EXISTS "pilot{pe.VISIBLE_STATE_SUFFIX}" WITH (FORCE)']
    assert pe.VISIBLE_STATE["database"] is None


def test_rehearse_always_drops_the_state(monkeypatch, admin):
    """Whatever the exam's verdict, the template does not outlive rehearse()."""
    calls = []
    def stop(*a, **k):
        raise pe.ExamBlocked("STOP_HERE")
    # Everything before the preflight is out of scope here.
    for name in ("lint_script", "lint_timeout", "worker_load", "check_trace", "check_trace_lot",
                 "lint_overlay_scope", "environment_doctor"):
        monkeypatch.setattr(pe, name, lambda *a, **k: None)
    monkeypatch.setattr(pe, "build_oracle", lambda *a, **k: b"{}")
    monkeypatch.setattr(pe, "visible_preflight", lambda *a, **k: (
        pe.VISIBLE_STATE.__setitem__("database", "pilot" + pe.VISIBLE_STATE_SUFFIX), 1.0)[1])
    monkeypatch.setattr(pe, "exercise", stop)
    monkeypatch.setattr(pe, "_drop_visible_state", lambda: calls.append("DROP"))
    class A:
        script = ROOT / "pilot/orchestrator/fixtures/exam_canary/data/exam.py"
        trace = ROOT / "pilot/orchestrator/fixtures/exam_canary/data/trace.json"
        mutants = ROOT / "pilot/orchestrator/fixtures/exam_canary/data/mut"
        timeout, max_output, name, family, version = 60, 8000, "holdout", "data", "t"
        worktree = reference = ROOT
        request, task, python = "req-1", "t1", sys.executable
    with pytest.raises(pe.ExamBlocked, match="STOP_HERE"):
        pe.rehearse(ROOT, A, False)
    assert calls == ["DROP"]


def test_the_data_canary_starts_where_the_worker_starts():
    """The model DATA exam checks the Worker's state and resets what it checks."""
    text = (ROOT / "pilot/orchestrator/fixtures/exam_canary/data/exam.py").read_text("utf-8")
    worker_state = text.index("CANARY_ENV_DB_NOT_WORKER_STATE")
    own_reset = text.index("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public")
    first_migration = text.index('run(["-f", str(MIGRATION)])')
    assert worker_state < own_reset < first_migration
    trace = json.loads((ROOT / "pilot/orchestrator/fixtures/exam_canary/data/trace.json").read_text("utf-8"))
    assert trace["CANARY_ENV_DB_NOT_WORKER_STATE"]["trace"].startswith("env:")   # CHG-0916: derived form
