"""CHG-1030: LOTE_SIN_PROPUESTA and PROGRAMADOR_SIN_RESPUESTA, notices only.

Rule 8: the watchdog only comments; with no lot waiting it makes zero REST
calls, and it never labels, closes or changes the programmer (P2).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import programmer_watchdog as wd

REPO = "o/r"
T0 = 1_766_000_000          # registration time of the lot
H = 3600


def _tree(tmp_path: Path, *, stage="LOTS_PLANNED", implemented=False, claude=False,
          registered=True) -> Path:
    root = tmp_path / "root"
    (root / "pilot/config").mkdir(parents=True)
    for name in (ROOT / "pilot/config").iterdir():
        if name.is_file():
            (root / "pilot/config" / name.name).write_bytes(name.read_bytes())
    folder = root / "pilot/runs/req-777"
    (folder / "proposal_requests").mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps({"stage": stage}))
    (folder / "request_meta.json").write_text(json.dumps({"issue": 777}))
    (folder / "proposal_requests/req777backend1.proposal-request.json").write_text(
        json.dumps({"task_name": "req777backend1", "lot_id": "BE-001"}))
    if registered:
        reg = root / "pilot/worker_v08/native_tasks/req777backend1.json"
        reg.parent.mkdir(parents=True)
        reg.write_text("{}")
    (root / "pilot/registry").mkdir(parents=True)
    (root / "pilot/registry/implemented.json").write_text(json.dumps(
        {"entries": [{"request": "req-777", "lot": "BE-001"}] if implemented else []}))
    if claude:
        value = {"schema_version": pa.SCHEMA, "request_id": "req-777",
                 "tasks": {"req777backend1": {"programmer": "claude", "lot_id": "BE-001",
                                              "since": "2026-12-17T19:00:00Z", "requested_by": "owner",
                                              "source": "OWNER_LABEL:" + pa.OWNER_LABEL}},
                 "history": [{"task": "req777backend1", "from": "gpt", "to": "claude",
                              "at": "2026-12-17T19:00:00Z", "requested_by": "owner",
                              "source": "OWNER_LABEL:" + pa.OWNER_LABEL}]}
        (folder / pa.FILE).write_text(json.dumps(value))
    return root


class Fake:
    def __init__(self, *, heads=None, runs=None, comments=None, open_issues=(777,)):
        self.heads = heads or {}      # ref -> (sha, time)
        self.runs = runs or []
        self.comments = comments or []
        self.open_issues = open_issues
        self.reads = []
        self.posts = []
        self.git_calls = []

    def git(self, *args):
        self.git_calls.append(args)
        if args[0] == "log":
            return f"{T0}\n"
        if args[0] == "ls-remote":
            return "".join(f"{sha}\trefs/heads/{ref}\n" for ref, (sha, _) in self.heads.items()
                           if any(ref == p or (p.endswith("*") and ref.startswith(p[:-1]))
                                  for p in args[3:]))
        if args[0] == "fetch":
            return ""
        if args[0] == "show":
            times = {sha: t for sha, t in self.heads.values()}
            return "".join(f"{sha} {times[sha]}\n" for sha in args[3:])
        raise AssertionError(args)

    def read(self, path):
        self.reads.append(path)
        if path.startswith(f"repos/{REPO}/issues?state=open"):
            return [{"number": n} for n in self.open_issues]
        if "/actions/workflows/worker-native.yml/runs" in path:
            return {"workflow_runs": self.runs}
        if "/comments?since=" in path:
            return self.comments
        raise AssertionError(path)

    def post(self, path, payload):
        self.posts.append((path, payload["body"]))


def _sweep(root, fake, now):
    return wd.sweep(root, now=now, git=fake.git, gh_read=fake.read, gh_post=fake.post, repo=REPO)


def _iso(t):
    import datetime as dt
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Rule 8: zero calls without a waiting lot --------------------------------

def test_fresh_lot_is_zero_calls(tmp_path):
    fake = Fake()
    assert _sweep(_tree(tmp_path), fake, T0 + 10 * 60) == ["WATCHDOG_PROGRAMMER_NONE"]
    assert fake.reads == [] and fake.posts == []


@pytest.mark.parametrize("kwargs", [{"stage": "BLOCKED"}, {"stage": "CHAIN_COMPLETE_CANDIDATE"},
                                    {"implemented": True}, {"registered": False}])
def test_not_a_waiting_lot_is_zero_calls(tmp_path, kwargs):
    fake = Fake()
    assert _sweep(_tree(tmp_path, **kwargs), fake, T0 + 90 * 60) == ["WATCHDOG_PROGRAMMER_NONE"]
    assert fake.reads == [] and fake.posts == []


def test_closed_request_issue_reads_only_the_open_list(tmp_path):
    fake = Fake(open_issues=(1,))
    assert _sweep(_tree(tmp_path), fake, T0 + 90 * 60) == ["WATCHDOG_PROGRAMMER_NONE"]
    assert len(fake.reads) == 1 and fake.posts == []


# --- LOTE_SIN_PROPUESTA ---------------------------------------------------------

def test_one_hour_without_push_comments_once(tmp_path):
    fake = Fake()
    out = _sweep(_tree(tmp_path), fake, T0 + 70 * 60)
    assert out == ["req777backend1:LOTE_SIN_PROPUESTA"]
    path, text = fake.posts[0]
    assert path == f"repos/{REPO}/issues/777/comments"
    assert text.startswith(f"<!-- LOTE_SIN_PROPUESTA:req777backend1:{T0} -->")
    assert "programador: GPT" in text and "lf-programmer-claude" in text
    assert "la ruta no cambia de programador" in text
    # no Worker run listing: nothing was pushed after the lot became ready
    assert not any("worker-native" in r for r in fake.reads)
    assert any(f"/comments?since={_iso(T0)}" in r for r in fake.reads)
    # a second run finds its own marker
    fake2 = Fake(comments=[{"user": {"login": "github-actions[bot]"}, "body": text}])
    assert _sweep(_tree(tmp_path / "b"), fake2, T0 + 80 * 60) == [
        "req777backend1:LOTE_SIN_PROPUESTA_ALREADY_SENT"]
    assert fake2.posts == []


def test_marker_from_someone_else_does_not_count(tmp_path):
    forged = {"user": {"login": "someone"}, "body": wd.marker(wd.LOT_CODE, "req777backend1", T0)}
    fake = Fake(comments=[forged])
    _sweep(_tree(tmp_path), fake, T0 + 70 * 60)
    assert len(fake.posts) == 1


def test_outside_the_window_reads_no_comments(tmp_path):
    fake = Fake()
    out = _sweep(_tree(tmp_path), fake, T0 + 5 * H)
    assert out == ["req777backend1:WATCHDOG_PROGRAMMER_OK"]
    assert not any("/comments" in r for r in fake.reads) and fake.posts == []


def test_push_after_ready_is_ok(tmp_path):
    runs = [{"status": "in_progress", "display_title": "lf-native-auto-lf/native-proposal/req777backend1-" + "a" * 40}]
    fake = Fake(heads={"lf/native-proposal/req777backend1": ("a" * 40, T0 + 600)}, runs=runs)
    assert _sweep(_tree(tmp_path), fake, T0 + 70 * 60) == ["req777backend1:WATCHDOG_PROGRAMMER_OK"]
    assert fake.posts == []


def test_precheck_push_counts_as_a_push(tmp_path):
    fake = Fake(heads={"lf/native-precheck/req777backend1": ("b" * 40, T0 + 600)})
    assert _sweep(_tree(tmp_path), fake, T0 + 70 * 60) == ["req777backend1:WATCHDOG_PROGRAMMER_OK"]


def test_failed_attempt_makes_the_lot_ready_again(tmp_path):
    ended = T0 + 2 * H
    runs = [{"status": "completed", "conclusion": "failure", "updated_at": _iso(ended),
             "display_title": "lf-native-auto-lf/native-proposal/req777backend1-" + "a" * 40}]
    fake = Fake(heads={"lf/native-proposal/req777backend1": ("a" * 40, T0 + H)}, runs=runs)
    out = _sweep(_tree(tmp_path), fake, ended + 70 * 60)
    assert out == ["req777backend1:LOTE_SIN_PROPUESTA"]
    assert fake.posts[0][1].startswith(f"<!-- LOTE_SIN_PROPUESTA:req777backend1:{ended} -->")


def test_passed_attempt_is_never_waiting(tmp_path):
    runs = [{"status": "completed", "conclusion": "success", "updated_at": _iso(T0 + 2 * H),
             "display_title": "lf-native-req777backend1-a1-" + "a" * 40}]
    fake = Fake(heads={"lf/native-proposal/req777backend1": ("a" * 40, T0 + H)}, runs=runs)
    assert _sweep(_tree(tmp_path), fake, T0 + 3 * H + 600) == ["req777backend1:WATCHDOG_PROGRAMMER_OK"]


def test_newer_block_draft_waits_for_the_owner(tmp_path):
    fake = Fake(heads={"lf/chain-blocked/req-777-0123456789ab": ("c" * 40, T0 + 60)})
    assert _sweep(_tree(tmp_path), fake, T0 + 70 * 60) == ["req777backend1:WATCHDOG_PROGRAMMER_OK"]


def test_older_block_draft_does_not_hide_a_successor(tmp_path):
    fake = Fake(heads={"lf/chain-blocked/req-777-0123456789ab": ("c" * 40, T0 - H)})
    assert _sweep(_tree(tmp_path), fake, T0 + 70 * 60) == ["req777backend1:LOTE_SIN_PROPUESTA"]


# --- PROGRAMADOR_SIN_RESPUESTA ---------------------------------------------------

def test_claude_lot_unclaimed_for_two_hours(tmp_path):
    fake = Fake()
    out = _sweep(_tree(tmp_path, claude=True), fake, T0 + 2 * H + 600)
    assert out == ["req777backend1:PROGRAMADOR_SIN_RESPUESTA"]
    text = fake.posts[0][1]
    assert text.startswith(f"<!-- PROGRAMADOR_SIN_RESPUESTA:req777backend1:{T0} -->")
    assert "LF_PROGRAMMER_CLAIM:req777backend1:" in text


def test_claude_lot_first_hour_is_the_lot_notice_with_claude(tmp_path):
    fake = Fake()
    assert _sweep(_tree(tmp_path, claude=True), fake, T0 + 70 * 60) == ["req777backend1:LOTE_SIN_PROPUESTA"]
    assert "programador: Claude" in fake.posts[0][1]


def test_claimed_claude_lot_has_no_routine_notice(tmp_path):
    claim = {"user": {"login": "owner"}, "body": "<!-- LF_PROGRAMMER_CLAIM:req777backend1:1 -->"}
    fake = Fake(comments=[claim])
    assert _sweep(_tree(tmp_path, claude=True), fake, T0 + 2 * H + 600) == [
        "req777backend1:PROGRAMADOR_SIN_RESPUESTA_CLAIMED"]
    assert fake.posts == []


def test_gpt_lot_never_gets_the_routine_notice(tmp_path):
    fake = Fake()
    assert _sweep(_tree(tmp_path), fake, T0 + 2 * H + 600) == ["req777backend1:WATCHDOG_PROGRAMMER_OK"]


# --- Wiring ----------------------------------------------------------------------

def test_scheduled_watchdog_runs_it_without_failing_the_job():
    text = (ROOT / ".github/workflows/request-failure-watchdog.yml").read_text()
    step = text.split("Programmer watchdog, notices only (CHG-1030")[1].split("- name:")[0]
    assert "if: always() && github.event_name != 'workflow_run'" in step
    assert "continue-on-error: true" in step
    assert "pilot/orchestrator/programmer_watchdog.py --sweep" in step
    assert "LF_GH_READ_TOKEN" in step


def test_main_counts_calls_and_dry_run_never_posts(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setattr(wd, "_git", lambda root, *a: "false\n" if a[0] == "rev-parse" else "")
    monkeypatch.setattr(wd, "sweep", lambda root, **k: (k["gh_read"]("x"), k["gh_post"]("p", {"body": "b\n"}),
                                                         ["L"])[2])
    monkeypatch.setattr(wd, "_gh", lambda args, payload=None: [])
    assert wd.main(["--sweep", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "DRY_RUN_WOULD_COMMENT:p:b" in out and out.strip().endswith("API_CALLS:WATCHDOG_PROGRAMMER:1")
