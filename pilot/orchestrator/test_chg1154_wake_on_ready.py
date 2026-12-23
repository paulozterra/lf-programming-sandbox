"""CHG-1154: the programmer is woken as soon as its lot is ready on main.

One ``lf-lot-ready`` notice per lot and attempt, whatever the minutes: the
last ``labeled`` event of the label against the time the lot became ready on
main (its registration's Train merge, or the end of its last failed Worker
run). Until CHG-1154 a lot whose registration commit was more than 30
minutes old was left to the hourly run, as req1571frontend4 on 22/12/2026.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from pilot.orchestrator import programmer_wake as pw
from pilot.orchestrator.test_chg1031_programmer_routine import T0, Fake, _tree

ROOT = Path(__file__).resolve().parents[2]
LABEL = "lf-lot-ready"
TASK = "req777backend1"
SHA = "a" * 40

# req1571frontend4, 22/12/2026 (Lima = UTC-5), read from GitHub by CHG-1154:
EXAM_MERGED = 1797994047      # 21:47:27  PR #1603 merged
REG_COMMIT = 1797996036       # 22:20:36  registration commit (PR #1607 branch)
REG_MERGED = 1797997190       # 22:39:50  PR #1607 merged by the Train (GitHub merge commit)
CP36 = 1797997850             # 22:50:50  CP3.6 after main's CI (runs 51241401100, 51241434213)
LAST_LABELED = "2026-12-22T06:40:55Z"   # the only earlier lf-lot-ready event on #1571
HOURLY = 1798000260           # 23:31     the programmer's hourly run


def _iso(t: int) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Git(Fake):
    """Fake git: the registration commit, and the Train merge on main's first parents."""

    def __init__(self, *, commit, merged, **kw):
        super().__init__(**kw)
        self.commit, self.merged = commit, merged

    def git(self, *args):
        if args[0] == "log":
            self.git_calls.append(args)
            return f"{self.merged if '--first-parent' in args else self.commit}\n"
        return super().git(*args)


class Issue:
    """The request issue as GitHub keeps it: labels and their events."""

    def __init__(self, events=(), *, labeled=True, fail_remove=0, remove_lies=False):
        self.labels = {LABEL} if labeled else set()
        self.events = [{"event": "labeled", "label": {"name": LABEL}, "created_at": t} for t in events]
        self.fail_remove, self.remove_lies = fail_remove, remove_lies
        self.calls, self.now = [], 0

    def dict(self):
        return {"number": 777, "labels": [{"name": n} for n in sorted(self.labels)]}

    def add(self, number, label):
        self.calls.append(("add", number, label))
        assert label not in self.labels, "adding a present label emits no event"
        self.labels.add(label)
        self.events.append({"event": "labeled", "label": {"name": label}, "created_at": _iso(self.now)})

    def remove(self, number, label):
        self.calls.append(("remove", number, label))
        if self.fail_remove:
            self.fail_remove -= 1
            if not self.remove_lies:
                raise RuntimeError("gh: HTTP 502 removing the label")
            return  # GitHub answered OK but the label stayed
        self.labels.discard(label)
        self.events.append({"event": "unlabeled", "label": {"name": label}, "created_at": _iso(self.now)})

    def read_events(self, number):
        self.calls.append(("events", number))
        return list(self.events)

    def read_labels(self, number):
        self.calls.append(("labels", number))
        return sorted(self.labels)


def wake(root, issue, git, now, runs=None):
    issue.now = now
    return pw.step("req-777", issue.dict(), root=root, now=now, git=git.git,
                   runs_listing=lambda: runs or {"workflow_runs": []},
                   add_label=issue.add, remove_label=issue.remove,
                   label_events=issue.read_events, issue_labels=issue.read_labels)


def test_real_case_req1571frontend4_is_woken_by_the_sweep_after_its_registration(tmp_path, capsys):
    root = _tree(tmp_path)
    git = Git(commit=REG_COMMIT, merged=REG_MERGED)
    issue = Issue([LAST_LABELED])
    # Before CHG-1154: 31 min after the registration commit, past the 30-minute window.
    assert CP36 - REG_COMMIT > 30 * 60 and CP36 - REG_MERGED < 30 * 60
    out = wake(root, issue, git, CP36)
    assert out[0]["status"] == "PROGRAMMER_WAKE_RELABELED" and out[0]["tasks"] == [TASK]
    assert out[0]["ready_at"] == REG_MERGED            # the Train merge, not the commit
    assert issue.calls == [("events", 777), ("remove", 777, LABEL), ("labels", 777), ("add", 777, LABEL)]
    assert "API_CALLS:CP36_PROGRAMMER:4" in capsys.readouterr().err
    # The programmer starts at 22:51 instead of the hourly run at 23:31: 40 minutes earlier.
    assert (HOURLY - CP36) // 60 == 40
    assert (CP36 - EXAM_MERGED) // 60 == 63


def test_the_ready_time_is_the_integration_on_main_never_the_commit(tmp_path):
    root = _tree(tmp_path)
    lot = {"task": TASK, "registered": REG_COMMIT}
    assert pw.available(root, Git(commit=REG_COMMIT, merged=REG_MERGED).git, lot) == REG_MERGED
    # A label put between the commit and the merge does not announce the lot.
    issue = Issue([_iso(REG_COMMIT + 60)])
    assert wake(root, issue, Git(commit=REG_COMMIT, merged=REG_MERGED), CP36)[0]["status"] == \
        "PROGRAMMER_WAKE_RELABELED"
    # git cannot say (no first-parent row): the registration commit, as before.
    no_history = Git(commit=REG_COMMIT, merged="")
    assert pw.available(root, no_history.git, lot) == REG_COMMIT


def test_a_lot_already_announced_is_not_announced_again(tmp_path, capsys):
    issue = Issue([LAST_LABELED, _iso(REG_MERGED + 120)])
    out = wake(_tree(tmp_path), issue, Git(commit=REG_COMMIT, merged=REG_MERGED), CP36)
    assert out[0]["status"] == "PROGRAMMER_WAKE_ALREADY_SIGNALED"
    assert issue.calls == [("events", 777)]
    assert "API_CALLS:CP36_PROGRAMMER:1" in capsys.readouterr().err


def test_two_sweeps_in_a_row_give_one_notice(tmp_path):
    root, git, issue = _tree(tmp_path), Git(commit=REG_COMMIT, merged=REG_MERGED), Issue([LAST_LABELED])
    first = wake(root, issue, git, CP36)
    second = wake(root, issue, git, CP36 + 330)        # the sweep that followed (51241434213)
    later = wake(root, issue, git, CP36 + 3 * 3600)    # hours later, still unpushed: no repeat
    assert [r[0]["status"] for r in (first, second, later)] == [
        "PROGRAMMER_WAKE_RELABELED", "PROGRAMMER_WAKE_ALREADY_SIGNALED", "PROGRAMMER_WAKE_ALREADY_SIGNALED"]
    assert [c for c in issue.calls if c[0] == "add"] == [("add", 777, LABEL)]


@pytest.mark.parametrize("lies", [False, True])
def test_a_failed_removal_never_adds_and_the_next_sweep_retries(tmp_path, lies):
    root, git = _tree(tmp_path), Git(commit=REG_COMMIT, merged=REG_MERGED)
    issue = Issue([LAST_LABELED], fail_remove=1, remove_lies=lies)
    out = wake(root, issue, git, CP36)
    assert out[0]["status"] == "PROGRAMMER_WAKE_RELABEL_PENDING"
    assert ("remove_error" in out[0]) is not lies
    assert not any(c[0] == "add" for c in issue.calls) and LABEL in issue.labels
    retry = wake(root, issue, git, CP36 + 600)
    assert retry[0]["status"] == "PROGRAMMER_WAKE_RELABELED"
    assert [c for c in issue.calls if c[0] == "add"] == [("add", 777, LABEL)]


def test_a_removal_error_with_the_label_gone_still_adds_it(tmp_path):
    class Gone(Issue):
        def remove(self, number, label):
            super().remove(number, label)
            raise RuntimeError("gh: timeout after the label went")
    issue = Gone([LAST_LABELED])
    out = wake(_tree(tmp_path), issue, Git(commit=REG_COMMIT, merged=REG_MERGED), CP36)
    assert out[0]["status"] == "PROGRAMMER_WAKE_RELABELED" and LABEL in issue.labels


def test_attempt_two_is_announced_after_the_failed_run_that_published_its_verdict(tmp_path):
    root = _tree(tmp_path)
    pushed, ended = T0 + 1800, T0 + 3000
    git = Git(commit=T0, merged=T0 + 600, heads={"lf/native-proposal/" + TASK: (SHA, pushed)})
    title = f"lf-native-auto-lf/native-proposal/{TASK}-{SHA}"
    failed = {"workflow_runs": [{"status": "completed", "conclusion": "failure", "id": 10,
                                 "display_title": title, "updated_at": _iso(ended)}]}
    running = {"workflow_runs": [{"status": "in_progress", "id": 10, "display_title": title}]}
    issue = Issue([_iso(T0 + 700)])                    # attempt 1 was announced after the merge
    assert wake(root, issue, git, ended - 60, running)[0]["status"] == "PROGRAMMER_WAKE_NOTHING_READY"
    # Far past any window (the old 30 minutes), it is still announced once.
    out = wake(root, issue, git, ended + 2 * 3600, failed)
    assert out[0]["status"] == "PROGRAMMER_WAKE_RELABELED" and out[0]["ready_at"] == ended
    assert wake(root, issue, git, ended + 2 * 3600 + 600, failed)[0]["status"] == \
        "PROGRAMMER_WAKE_ALREADY_SIGNALED"


def test_the_worker_publishes_feedback_and_verdict_before_its_run_ends():
    """The ready time of attempts 2 and 3 is the run's end: the visible
    feedback, the format fix and the S2 verdict are steps of that run."""
    text = (ROOT / ".github/workflows/worker-native.yml").read_text("utf-8")
    steps = ["- name: Publish schema-checked visible native feedback to original request issue (T22)",
             "- name: Publish format fix of a failed format check to the request issue (CHG-0964)",
             "- name: Publish S2 verdict to original request issue (S2, also uncharged runs)"]
    assert all(step in text for step in steps)


def test_a_second_lot_of_the_request_is_announced_too(tmp_path):
    """The label was put for an earlier lot; a lot registered later needs its own event."""
    issue = Issue([_iso(T0 - 3600)])
    out = wake(_tree(tmp_path), issue, Git(commit=T0, merged=T0 + 900), T0 + 5 * 3600)
    assert out[0]["status"] == "PROGRAMMER_WAKE_RELABELED"


def test_without_the_label_it_is_added_with_no_events_read(tmp_path, capsys):
    issue = Issue(labeled=False)
    out = wake(_tree(tmp_path), issue, Git(commit=REG_COMMIT, merged=REG_MERGED), CP36)
    assert out[0]["status"] == "PROGRAMMER_WAKE_LABELED" and issue.calls == [("add", 777, LABEL)]
    assert "API_CALLS:CP36_PROGRAMMER:1" in capsys.readouterr().err


def test_without_the_event_reads_a_present_label_fails_closed(tmp_path):
    with pytest.raises(ValueError, match="PROGRAMMER_WAKE_EVENTS_UNAVAILABLE"):
        pw.step("req-777", Issue().dict(), root=_tree(tmp_path), now=CP36,
                git=Git(commit=REG_COMMIT, merged=REG_MERGED).git,
                runs_listing=lambda: {"workflow_runs": []}, add_label=None, remove_label=None)


def test_other_labels_events_do_not_count():
    events = [{"event": "labeled", "label": {"name": "lf-programmer-claude"}, "created_at": _iso(CP36)},
              {"event": "unlabeled", "label": {"name": LABEL}, "created_at": _iso(CP36)},
              {"event": "labeled", "label": {"name": LABEL}, "created_at": LAST_LABELED}]
    assert pw.last_labeled(events) == int(dt.datetime(2026, 12, 22, 6, 40, 55, tzinfo=dt.timezone.utc).timestamp())
    assert pw.last_labeled([]) is None


def test_chain_lots_wires_live_event_and_label_reads():
    text = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    wake = text.split("def programmer_wake_step")[1].split("\ndef ")[0]
    assert 'label_events=lambda number: api_list(f"issues/{int(number)}/events")' in wake
    assert 'lifecycle_api(f"issues/{int(number)}")' in wake
    assert "require_open(request, lifecycle_api, root=ROOT)" in wake
    assert "FRESH_MINUTES" not in (ROOT / "pilot/orchestrator/programmer_wake.py").read_text("utf-8").split(
        "Until CHG-1154")[1].split('"""')[1]
