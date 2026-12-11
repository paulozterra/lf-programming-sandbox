"""E2 on a synthetic first-parent history: an exam published before a
dependency's CP3.5 integration is stale; one written after is not."""
import subprocess
from pathlib import Path

import pytest

from pilot.orchestrator import stale_exam as se


def _repo(tmp_path):
    def git(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True,
                              text=True).stdout.strip()
    git("init", "-q", "-b", "main"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    (tmp_path / "pilot/holdouts").mkdir(parents=True)
    (tmp_path / "a.txt").write_text("0"); git("add", "."); git("commit", "-qm", "base")
    return git


def _exam(git, tmp_path, task, n):
    (tmp_path / "pilot/holdouts").mkdir(parents=True, exist_ok=True)
    (tmp_path / f"pilot/holdouts/{task}.oracle.json.age").write_bytes(b"\x00\xffsynthetic-age-" + str(n).encode("ascii"))
    git("add", "."); git("commit", "-qm", f"exam({task}) v{n}")


def _integrate(git, tmp_path, task):
    (tmp_path / "a.txt").write_text(task); git("add", ".")
    git("commit", "-qm", f"Merge PR #1 [CP3.5][CHG-0001] Verified native {task} run 123")


def test_exam_before_dependency_integration_is_stale(tmp_path):
    git = _repo(tmp_path)
    _exam(git, tmp_path, "r1backend2", 1)
    _integrate(git, tmp_path, "r1contrato1")
    assert se.is_stale(tmp_path, "r1backend2", ["r1contrato1"])


def test_exam_written_after_dependencies_is_never_stale(tmp_path):
    git = _repo(tmp_path)
    _integrate(git, tmp_path, "r1contrato1")
    _exam(git, tmp_path, "r1backend2", 2)
    assert not se.is_stale(tmp_path, "r1backend2", ["r1contrato1"])


def test_no_exam_no_dependencies_or_pending_dependency_is_not_stale(tmp_path):
    git = _repo(tmp_path)
    assert not se.is_stale(tmp_path, "r1backend2", ["r1contrato1"])     # no exam
    _exam(git, tmp_path, "r1backend2", 1)
    assert not se.is_stale(tmp_path, "r1backend2", [])                   # root lot
    assert not se.is_stale(tmp_path, "r1backend2", ["r1contrato1"])     # dep not integrated
    assert not se.is_stale(tmp_path, "r1backend2", ["../bad"])


def test_exam_paths_are_exactly_the_three_exam_files():
    assert se.exam_paths("req-1", "r1backend2") == [
        "pilot/holdouts/r1backend2.oracle.json.age",
        "pilot/holdouts/r1backend2.reference.json.age",
        "pilot/runs/req-1/claude_meta/r1backend2.json"]
    with pytest.raises(ValueError):
        se.exam_paths("req-1", "../x")


def _pr(n, ref, sha="a" * 40, merged=None, created="2026-11-25T00:00:00Z"):
    return {"number": n, "head": {"ref": ref, "sha": sha}, "merged_at": merged, "created_at": created}


def test_failed_rehearsal_on_latest_registration_is_detected():
    pulls = [_pr(1, "lf/native-registration/t1-" + "a" * 12, sha="b" * 40, created="1"),
             _pr(2, "lf/native-registration/t1-" + "c" * 12, sha="c" * 40, created="2")]
    checks = {"c" * 40: [{"id": 9, "name": "rehearse", "status": "completed",
                          "conclusion": "failure", "started_at": "x"}]}
    found = se.rehearsal_failure(lambda: pulls, lambda sha: checks.get(sha, []), "t1")
    assert found == {"pr": 2, "head_sha": "c" * 40, "job_id": 9}
    # CHG-0897: the task's own matrix job carries the verdict line.
    checks["c" * 40].append({"id": 7, "name": "rehearse_task (t1)", "status": "completed",
                             "conclusion": "failure", "started_at": "w"})
    checks["c" * 40].append({"id": 8, "name": "rehearse_task (t2)", "status": "completed",
                             "conclusion": "failure", "started_at": "w"})
    found = se.rehearsal_failure(lambda: pulls, lambda sha: checks.get(sha, []), "t1")
    assert found == {"pr": 2, "head_sha": "c" * 40, "job_id": 9, "task_job_id": 7}
    checks["c" * 40] = checks["c" * 40][:1]
    checks["c" * 40][0]["conclusion"] = "success"
    assert se.rehearsal_failure(lambda: pulls, lambda sha: checks.get(sha, []), "t1") is None
    assert se.rehearsal_failure(lambda: [], lambda sha: [], "t1") is None


def test_rehearsal_retires_are_capped(tmp_path):
    git = _repo(tmp_path)
    task, dep = "r1backend2", "r1contrato1"

    def retire():
        # Match Train's merge topology; first-parent deletion must be visible.
        git("checkout", "-qb", "retire")
        git("rm", "-q", f"pilot/holdouts/{task}.oracle.json.age")
        git("commit", "-qm", "retire exam")
        git("checkout", "-q", "main")
        git("merge", "--no-ff", "-qm", "Train retirement", "retire")
        git("branch", "-D", "retire")

    _exam(git, tmp_path, task, 1)
    _integrate(git, tmp_path, dep)
    retire()
    assert se.retire_count(tmp_path, task, [dep]) == 0
    _exam(git, tmp_path, task, 2)
    retire()
    assert se.retire_count(tmp_path, task, [dep]) == 1
    _exam(git, tmp_path, task, 3)
    assert se.retire_count(tmp_path, task, [dep]) == 1 < se.MAX_REHEARSAL_RETIRES
    retire()
    assert se.retire_count(tmp_path, task, [dep]) == 2 >= se.MAX_REHEARSAL_RETIRES
    # With no proof of staleness, all retirements consume the budget.
    assert se.retire_count(tmp_path, task, []) == 3
    assert se.retire_count(tmp_path, "other", []) == 0


def test_retire_budget_rejects_shallow_history(tmp_path):
    git = _repo(tmp_path)
    clone = tmp_path.parent / "shallow"
    subprocess.run(["git", "clone", "--depth=1", tmp_path.as_uri(), str(clone)],
                   check=True, capture_output=True)
    with pytest.raises(ValueError, match="EXAM_RETIRE_HISTORY_INCOMPLETE"):
        se.retire_count(clone, "r1backend2", [])


def test_exam_retired_only_after_a_deletion(tmp_path):
    git = _repo(tmp_path)
    assert not se.exam_retired(tmp_path, "r1backend2")          # never existed
    _exam(git, tmp_path, "r1backend2", 1)
    assert not se.exam_retired(tmp_path, "r1backend2")          # present
    git("rm", "-q", "pilot/holdouts/r1backend2.oracle.json.age"); git("commit", "-qm", "retire")
    assert se.exam_retired(tmp_path, "r1backend2")


@pytest.mark.parametrize("rows, expected", [
    ([], None),
    ([{"number": 42, "state": "open", "head": {"ref": "lf/exam-retire/t1-abc"}}], 42),
    ([{"number": 43, "state": "open", "head": {"ref": "lf/exam-retire/t2-abc"}}], None),
])
def test_pending_retire_pr(rows, expected):
    assert se.pending_retire_pr(lambda: rows, "t1") == expected


def test_pending_retire_closed():
    rows = [{"number": 42, "state": "closed", "head": {"ref": "lf/exam-retire/t1-abc"}}]
    assert se.pending_retire_pr(lambda: [p for p in rows if p["state"] == "open"], "t1") is None
    with pytest.raises(ValueError, match="RETIRE_PR_LIST_INVALID"):
        se.pending_retire_pr(lambda: rows, "t1")


def test_pending_retire_api_error():
    def unavailable():
        raise OSError("API unavailable")
    with pytest.raises(OSError):
        se.pending_retire_pr(unavailable, "t1")


def _signal(monkeypatch, rows):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import chain_lots as cl
    calls = []
    monkeypatch.setattr(cl, "listed_exam_requests", lambda: rows)
    monkeypatch.setattr(cl, "open_exam_pr", lambda task: False)   # CHG-0928: no exam PR open
    monkeypatch.setattr(cl, "run", lambda *a, **k: calls.append(a) or "")
    return cl, calls


def test_retired_exam_signals_retry_once_on_its_open_request(monkeypatch):
    rows = [{"number": 9, "state": "closed", "title": "EXAM_REQUEST: r1backend2", "labels": []},
            {"number": 10, "state": "open", "title": "EXAM_REQUEST: r1backend22", "labels": []},
            {"number": 11, "state": "open", "title": "EXAM_REQUEST: r1backend2",
             "labels": [{"name": "exam-request"}]}]
    cl, calls = _signal(monkeypatch, rows)
    assert cl.signal_exam_retry("r1backend2") == "EXAM_RETRY_SIGNALED"
    assert calls == [("gh", "issue", "edit", "11", "--repo", cl.REPO, "--add-label", "exam-retry")]


@pytest.mark.parametrize("label", ["exam-retry", "examiner-working"])
def test_retry_not_resignaled_while_pending_or_claimed(monkeypatch, label):
    rows = [{"number": 11, "state": "open", "title": "EXAM_REQUEST: r1backend2",
             "labels": [{"name": label}]}]
    cl, calls = _signal(monkeypatch, rows)
    assert cl.signal_exam_retry("r1backend2") == "EXAM_RETRY_ALREADY_SIGNALED" and not calls


def test_retry_signal_is_best_effort(monkeypatch):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import chain_lots as cl
    def boom():
        raise cl.ChainBlocked("EXAM_REQUEST_LIST_UNTRUSTED")
    monkeypatch.setattr(cl, "listed_exam_requests", boom)
    assert cl.signal_exam_retry("r1backend2") == "EXAM_RETRY_SIGNAL_FAILED"


# --- CHG-0897: the loop brake (same cause twice) ------------------------------

def _retire_with(git, tmp_path, task, reason=None):
    """A Train-shaped retirement whose own commit may record its cause."""
    git("checkout", "-qb", "retire")
    git("rm", "-q", f"pilot/holdouts/{task}.oracle.json.age")
    args = ["commit", "-qm", "[E2] retiro de examen desactualizado " + task]
    if reason is not None:
        args += ["-m", se.REASON_TRAILER + reason]
    git(*args)
    git("checkout", "-q", "main")
    git("merge", "--no-ff", "-qm", "Merge PR #9 via sandbox-train", "retire")
    git("branch", "-D", "retire")


HIDDEN = "REHEARSAL_FAIL:HIDDEN_ORACLE_FAILED"


def test_same_cause_twice_stops_the_loop(tmp_path):
    git = _repo(tmp_path)
    task = "r1data1"
    _exam(git, tmp_path, task, 1)
    assert se.retire_decision(tmp_path, task, [], HIDDEN) == "RETIRE"     # first failure
    _retire_with(git, tmp_path, task, HIDDEN)
    _exam(git, tmp_path, task, 2)
    sha = se.rehearsal_retirements(tmp_path, task, [])[0]
    assert se.retirement_reason(tmp_path, sha) == HIDDEN
    # Same cause again: stop instead of a second retirement.
    assert se.retire_decision(tmp_path, task, [], HIDDEN) == se.LOOP_STOPPED
    # Another cause may still retire once more, within the budget.
    other = "REHEARSAL_FAIL:VISIBLE_COMMAND_FAILED visible_failed=data-migration-visible"
    assert se.retire_decision(tmp_path, task, [], other) == "RETIRE"
    _retire_with(git, tmp_path, task, other)
    _exam(git, tmp_path, task, 3)
    assert se.retire_decision(tmp_path, task, [], "REHEARSAL_FAIL:NEW") == se.LOOP_STOPPED  # budget


def test_unrecorded_causes_count_only_against_the_budget(tmp_path):
    """Retirements before CHG-0897 (req-1226: #1236, #1240) have no cause."""
    git = _repo(tmp_path)
    task = "r1data1"
    _exam(git, tmp_path, task, 1)
    _retire_with(git, tmp_path, task)
    _exam(git, tmp_path, task, 2)
    assert se.retirement_reason(tmp_path, se.rehearsal_retirements(tmp_path, task, [])[0]) is None
    assert se.retire_decision(tmp_path, task, [], HIDDEN) == "RETIRE"
    _retire_with(git, tmp_path, task)
    _exam(git, tmp_path, task, 3)
    assert se.retire_decision(tmp_path, task, [], HIDDEN) == se.LOOP_STOPPED
    assert se.retire_count(tmp_path, task, []) == 2


def test_a_malformed_trailer_is_no_cause(tmp_path):
    git = _repo(tmp_path)
    _exam(git, tmp_path, "r1data1", 1)
    _retire_with(git, tmp_path, "r1data1", "anything `else`")
    sha = se.rehearsal_retirements(tmp_path, "r1data1", [])[0]
    assert se.retirement_reason(tmp_path, sha) is None


def test_reason_is_read_from_the_tasks_own_job(monkeypatch):
    """CHG-0897: the aggregate "rehearse" log never has the verdict line."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import chain_lots as cl
    logs = {"actions/jobs/9/logs": b"REHEARSAL_SELECTION_COMPLETE\n",
            "actions/jobs/7/logs": b"2026 r1data1: REHEARSAL_LIFECYCLE_OPEN\n"
                                   b"2026 r1data1: REHEARSAL_FAIL:HIDDEN_ORACLE_FAILED\n"}
    monkeypatch.setattr(cl, "github_api_raw", lambda path: logs[path])
    assert cl.rehearsal_reason("r1data1", {"job_id": 9}) == "REHEARSAL_FAIL"
    assert cl.rehearsal_reason("r1data1", {"job_id": 9, "task_job_id": 7}) == HIDDEN
    assert cl.stale_exam_reason_trailer(HIDDEN) == se.REASON_TRAILER + HIDDEN
    assert cl.stale_exam_reason_trailer("x`y") is None


def _step(monkeypatch, decision, *, failed=True):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import chain_lots as cl
    import stale_exam as flat   # chain_lots imports its siblings flat
    calls = []
    monkeypatch.setattr(flat, "rehearsal_failure",
                        lambda pulls, checks, task: {"pr": 5, "head_sha": "c" * 40, "job_id": 9,
                                                     "task_job_id": 7} if failed else None)
    monkeypatch.setattr(flat, "retire_decision", lambda root, task, deps, reason: decision)
    monkeypatch.setattr(cl, "rehearsal_reason", lambda task, failed: HIDDEN)
    monkeypatch.setattr(cl, "retire_stale_exam", lambda request, task, head, reason=None: (
        calls.append(("retire", reason)) or {"status": "EXAM_STALE_RETIRE_PROPOSED"}))
    monkeypatch.setattr(cl, "exam_notice", lambda request, key, reason, number=None: calls.append(
        ("notice", request, key, reason)))
    return cl, calls


def test_step_retires_with_the_cause(monkeypatch):
    cl, calls = _step(monkeypatch, "RETIRE")
    assert cl.rehearsal_retire_step("req-1", "r1data1", "h" * 40, []) == {
        "status": "EXAM_STALE_RETIRE_PROPOSED"}
    assert calls == [("retire", HIDDEN)]


def test_step_stops_the_loop_with_a_code_and_one_notice(monkeypatch):
    cl, calls = _step(monkeypatch, se.LOOP_STOPPED)
    assert cl.rehearsal_retire_step("req-1", "r1data1", "h" * 40, []) == {
        "status": se.LOOP_STOPPED, "reason": HIDDEN}
    assert calls == [("notice", "req-1", "r1data1", f"{se.LOOP_STOPPED} ({HIDDEN})")]


def test_step_does_nothing_without_a_failure(monkeypatch):
    cl, calls = _step(monkeypatch, "RETIRE", failed=False)
    assert cl.rehearsal_retire_step("req-1", "r1data1", "h" * 40, []) is None and not calls
