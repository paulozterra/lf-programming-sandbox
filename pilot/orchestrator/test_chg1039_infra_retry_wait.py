"""CHG-1039: the programmer wake and watchdog do not fight T21's relaunch.

While the single pre-admission relaunch of the lot's last proposal is pending
(queued or running) or still possible, the lot is not ready: no lf-lot-ready,
no watchdog notice, no new proposal asked. Same attempt, same claim."""
from pathlib import Path

from pilot.orchestrator import native_infra_retry as t21
from pilot.orchestrator import programmer_watchdog as wd
from pilot.orchestrator.test_chg1030_programmer_watchdog import Fake, T0, H, _tree, _iso, _sweep
from pilot.orchestrator.test_chg1031_programmer_routine import Labels, _wake
from pilot.orchestrator.test_t21_native_infra_retry import job_failing

ROOT = Path(__file__).resolve().parents[2]
TASK = "req777backend1"
SHA = "a" * 40
PUSH = T0 + 600
END = T0 + 1200
AUTO = f"lf-native-auto-lf/native-proposal/{TASK}-{SHA}"
RETRY = f"lf-native-infra-retry-{TASK}-{SHA}"


def run(id=10, title=AUTO, event="workflow_run", status="completed", conclusion="failure", at=END):
    return {"id": id, "display_title": title, "event": event, "status": status,
            "conclusion": conclusion, "updated_at": _iso(at)}


class Jobs:
    def __init__(self, step="Checkout trusted main control code"):
        self.step, self.reads = step, []

    def __call__(self, run_id):
        self.reads.append(run_id)
        return {"total_count": 1, "jobs": [job_failing(self.step)]}


def wake(tmp_path, runs, now, jobs, labels=None, issue_labels=()):
    fake = Fake(heads={"lf/native-proposal/" + TASK: (SHA, PUSH)})
    labels = labels or Labels()
    from pilot.orchestrator import programmer_wake as pw
    out = pw.step("req-777", {"number": 777, "labels": [{"name": n} for n in issue_labels]},
                  root=_tree(tmp_path, claude=True), now=now, git=fake.git,
                  runs_listing=lambda: {"workflow_runs": runs}, add_label=labels.add,
                  remove_label=labels.remove, jobs=jobs)
    return out, labels


def test_real_case_no_label_while_the_relaunch_is_possible(tmp_path, capsys):
    # As on 18/12 at 20:03: the automatic run failed at step 3 (network) and
    # the sweep would put lf-lot-ready. Now: not ready, one cached jobs read.
    jobs = Jobs()
    out, labels = wake(tmp_path, [run()], END + 120, jobs, issue_labels=["lf-lot-ready"])
    assert out == [{"request": "req-777", "status": "PROGRAMMER_WAKE_NOTHING_READY"}]
    assert labels.calls == [] and jobs.reads == [10]
    assert "API_CALLS:CP36_PROGRAMMER:2" in capsys.readouterr().err   # listing + jobs


def test_no_label_while_the_relaunch_is_queued_or_running(tmp_path):
    for status in ("queued", "in_progress"):
        jobs = Jobs()
        runs = [run(), run(11, RETRY, "workflow_dispatch", status=status, conclusion=None)]
        out, labels = wake(tmp_path / status, runs, END + 600, jobs)
        assert out[0]["status"] == "PROGRAMMER_WAKE_NOTHING_READY" and labels.calls == []
        assert jobs.reads == []   # a run in flight: no jobs read


def test_relaunch_failed_again_is_ready_as_always(tmp_path):
    jobs = Jobs()
    runs = [run(), run(11, RETRY, "workflow_dispatch", at=END + 900)]
    out, labels = wake(tmp_path, runs, END + 1000, jobs)
    assert out[0]["status"] == "PROGRAMMER_WAKE_LABELED" and labels.calls == [("add", 777, "lf-lot-ready")]
    assert jobs.reads == []


def test_failure_after_admission_is_ready_as_before(tmp_path):
    jobs = Jobs("Execute original run_verified_worker using native proposal (single attempt)")
    out, labels = wake(tmp_path, [run()], END + 120, jobs)
    assert out[0]["status"] == "PROGRAMMER_WAKE_LABELED" and jobs.reads == [10]


def test_after_the_grace_the_lot_is_ready_again(tmp_path):
    # T21 never relaunched (for example, the proposal check refused): after
    # the grace the lot is ready as before and the wake/watchdog act.
    jobs = Jobs()
    out, labels = wake(tmp_path, [run()], END + t21.RETRY_GRACE_SECONDS, jobs)
    assert out[0]["status"] == "PROGRAMMER_WAKE_LABELED" and jobs.reads == []


def test_without_jobs_reader_nothing_changes(tmp_path):
    out, labels = wake(tmp_path, [run()], END + 120, None)
    assert out[0]["status"] == "PROGRAMMER_WAKE_LABELED"


def test_retry_pending_rules():
    jobs = Jobs()
    rows = [run()]
    assert t21.retry_pending(TASK, rows[0], rows, now=END + 60, ended=END, read_jobs=jobs)
    # Another task's title, a success, a manual run: never.
    assert not t21.retry_pending("other", rows[0], rows, now=END + 60, ended=END, read_jobs=jobs)
    assert not t21.retry_pending(TASK, run(conclusion="success"), rows, now=END + 60, ended=END,
                                 read_jobs=jobs)
    manual = run(title=f"lf-native-{TASK}-a1-{SHA}", event="workflow_dispatch")
    assert not t21.retry_pending(TASK, manual, [manual], now=END + 60, ended=END, read_jobs=jobs)
    # The ledger: an infra retry for the SHA (any state) means not possible.
    done = rows + [run(11, RETRY, "workflow_dispatch")]
    assert not t21.retry_pending(TASK, rows[0], done, now=END + 60, ended=END, read_jobs=jobs)
    # A later run for the same SHA supersedes.
    later = rows + [run(12, f"lf-native-pending-retry-{TASK}-{SHA}", "workflow_dispatch")]
    assert not t21.retry_pending(TASK, rows[0], later, now=END + 60, ended=END, read_jobs=jobs)
    # Unreadable jobs: not possible (the lot is ready, as before).
    assert not t21.retry_pending(TASK, rows[0], rows, now=END + 60, ended=END,
                                 read_jobs=lambda _: {"jobs": []})


def test_watchdog_never_notifies_inside_the_grace():
    # The grace is not longer than the first watchdog threshold: no notice
    # of the watchdog can fall inside it, so it needs no jobs read.
    assert t21.RETRY_GRACE_SECONDS <= wd.LOT_HOURS * 3600 <= wd.ROUTINE_HOURS * 3600
    lot = {"task": TASK, "registered": T0, "programmer": "claude", "request": "req-777"}
    for age in range(0, t21.RETRY_GRACE_SECONDS, 300):
        assert wd.due(lot, END, END + age) == []


def test_watchdog_sweep_inside_the_grace_is_ok_and_posts_nothing(tmp_path):
    # Registered 3 hours ago, pushed, and the run failed 10 minutes ago.
    end = T0 + 3 * H
    fake = Fake(heads={"lf/native-proposal/" + TASK: (SHA, end - 600)}, runs=[run(at=end)])
    out = _sweep(_tree(tmp_path, claude=True), fake, end + 600)
    assert out == [f"{TASK}:WATCHDOG_PROGRAMMER_OK"] and fake.posts == []
    assert not any("/jobs" in path for path in fake.reads)


def test_chain_lots_passes_the_cached_jobs_read():
    text = (ROOT / "pilot/orchestrator/chain_lots.py").read_text()
    wake = text.split("def programmer_wake_step")[1][:1400]
    assert 'jobs=lambda run_id: api(f"actions/runs/{int(run_id)}/jobs?per_page=100")' in wake
    # The same path T21 reads, so the sweep's budget cache serves it.
    assert 'f"actions/runs/{original[\'id\']}/jobs?per_page=100"' in (
        ROOT / "pilot/orchestrator/native_infra_retry.py").read_text()


def test_continuous_mode_tells_the_programmer_not_to_resend():
    text = (ROOT / "pilot/orchestrator/MODO_CONTINUO.md").read_text()
    assert "Fallo antes de la admisión (CHG-1038, CHG-1039)" in text
    assert "es el mismo intento y el mismo reclamo" in text
