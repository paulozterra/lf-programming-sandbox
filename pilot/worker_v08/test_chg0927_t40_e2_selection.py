"""CHG-0927: a PR that retires an exam (E2) does not rehearse the task whose
exam it deletes; only the complete E2 shape is excluded. Synthetic repository,
tasks and files only (rule 4): nothing here is an exam."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pilot.worker_v08 import exam_rehearsal as er

TASK, REQUEST = "req1frontend5", "req-1"
ORACLE = f"pilot/holdouts/{TASK}.oracle.json.age"
REFERENCE = f"pilot/holdouts/{TASK}.reference.json.age"
META = f"pilot/runs/{REQUEST}/claude_meta/{TASK}.json"
REGISTRATION = f"pilot/worker_v08/native_tasks/{TASK}.json"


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


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    for rel in (ORACLE, REFERENCE, META):
        _write(tmp_path, rel, "synthetic\n")
    _write(tmp_path, REGISTRATION, '{"holdout_sha256":"' + "a" * 64 + '"}\n')
    return tmp_path, _commit(tmp_path, "registered task with its exam")


def _delete(repo: Path, *rels: str) -> None:
    for rel in rels:
        (repo / rel).unlink()


def test_the_complete_e2_shape_is_not_rehearsed(repo):
    root, base = repo
    _delete(root, ORACLE, REFERENCE, META)
    _commit(root, "[E2] retiro")
    assert er.exam_withdrawn(root, base, TASK) is True
    assert er.changed_tasks(root, base) == []


@pytest.mark.parametrize("kept", [REFERENCE, META, ORACLE])
def test_deleting_the_oracle_but_keeping_the_reference_or_the_metadata_is_still_rehearsed(repo, kept):
    root, base = repo
    _delete(root, *[p for p in (ORACLE, REFERENCE, META) if p != kept])
    _commit(root, "partial retire")
    assert er.exam_withdrawn(root, base, TASK) is False
    assert er.changed_tasks(root, base) == [TASK]


def test_a_retire_that_also_touches_the_registration_is_still_rehearsed(repo):
    root, base = repo
    _delete(root, ORACLE, REFERENCE, META)
    _write(root, REGISTRATION, '{"holdout_sha256":"' + "b" * 64 + '"}\n')
    _commit(root, "retire and re-register")
    assert er.changed_tasks(root, base) == [TASK]


def test_a_registration_without_its_exam_is_still_rehearsed(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    base = _commit(tmp_path, "empty")
    _write(tmp_path, REGISTRATION, "{}\n")
    _commit(tmp_path, "registration only")
    assert er.changed_tasks(tmp_path, base) == [TASK]       # fails later: HOLDOUT_CIPHERTEXT_MISSING


def test_a_new_or_changed_exam_is_rehearsed_as_today(repo):
    root, base = repo
    _write(root, ORACLE, "synthetic 2\n")
    _commit(root, "new exam")
    assert er.changed_tasks(root, base) == [TASK]


def test_an_exam_absent_at_the_base_is_not_a_retire(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, REGISTRATION, "{}\n")
    base = _commit(tmp_path, "registered, no exam")
    _write(tmp_path, REGISTRATION, '{"x":1}\n')
    _commit(tmp_path, "registration changed")
    assert er.exam_withdrawn(tmp_path, base, TASK) is False
    assert er.changed_tasks(tmp_path, base) == [TASK]


def test_an_unregistered_task_is_never_selected_as_before(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    for rel in (ORACLE, REFERENCE, META):
        _write(tmp_path, rel, "synthetic\n")
    base = _commit(tmp_path, "exam without registration")
    _delete(tmp_path, ORACLE, REFERENCE, META)
    _commit(tmp_path, "[E2] retiro")
    assert er.changed_tasks(tmp_path, base) == []
