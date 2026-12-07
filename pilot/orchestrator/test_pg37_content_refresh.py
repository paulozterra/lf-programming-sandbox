"""CHG-0851: a stale H_REPORT draft is refreshed by content, woken by events.

A bot H_REPORT draft anchored to an older main is regenerated on the current
main. Same bytes: the draft is kept (and keeps its label). Different bytes: a
new draft supersedes it; a ready-to-merge label is not carried over. The
CP3.6 sweep wakes the CP3.7 sweep once per main. Network-free.
"""
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from pilot.orchestrator.lifecycle_test_support import fake_api, evidence_fixture

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
stage = importlib.import_module("pg37_publish")

REQUEST = "req-275"
MERGE = "a" * 40
HEAD = "b" * 40
OLD = {"number": 50, "branch": "lf/evidence/req-275-cccccccccccc", "labeled": True}
NEW_URL = "https://github.com/paulozterra/lf-programming-sandbox/pull/77"


class Calls:
    def __init__(self, comments=""):
        self.items, self.comments = [], comments

    def __call__(self, *args, **_kw):
        self.items.append(args)
        if args[:2] == ("gh", "api"):
            return self.comments
        return ""

    def named(self, *prefix):
        return [c for c in self.items if c[:len(prefix)] == prefix]


def setup(tmp_path, monkeypatch, state="open"):
    folder = tmp_path / "pilot/runs" / REQUEST
    folder.mkdir(parents=True)
    (folder / "analysis.json").write_text("{}")
    lots = {"lots": [{"id": "SOL-001", "write_paths": ["src/main.py"]}]}
    monkeypatch.setattr(stage.chain_lots, "check_main", lambda: HEAD)
    monkeypatch.setattr(stage.chain_lots, "event_kind", lambda *_: "TRAIN")
    monkeypatch.setattr(stage.chain_lots, "first_parent_merges",
                        lambda *_a, **_kw: [(MERGE, {}, {"src/main.py"})])
    monkeypatch.setattr(stage.chain_lots, "plans", lambda: [(REQUEST, lots, {}, {})])
    monkeypatch.setattr(stage.chain_lots, "completed_lots",
                        lambda *_: {"SOL-001": {"merge_sha": MERGE}})
    monkeypatch.setattr(stage.chain_lots, "pending_draft", lambda *_: True)
    monkeypatch.setattr(stage.chain_lots, "api", fake_api({}, issue_state=state, root=tmp_path))
    monkeypatch.setattr(stage, "render", lambda *_: "# H_REPORT real\n")
    monkeypatch.setattr(stage.chain_lots, "worktree", lambda _head, _branch, fn: fn(tmp_path))
    calls = Calls()
    monkeypatch.setattr(stage.chain_lots, "run", calls)
    return folder, calls


def generator(*_args, **_kw):
    return evidence_fixture(REQUEST, "SOL-001", MERGE, ["src/main.py"])


def reconcile(tmp_path, monkeypatch, *, draft, old=OLD):
    """draft: the draft's files, as a function of what a new draft would add."""
    wanted = {}
    original = stage.report_files

    def report_files(*args):
        wanted["files"] = original(*args)
        return wanted["files"]

    monkeypatch.setattr(stage, "report_files", report_files)
    monkeypatch.setattr(stage, "draft_files", lambda *_: draft(wanted["files"]))
    published = []

    def publish(_work, branch, _request, paths, *_):
        published.append((branch, list(paths)))
        return {"draft_pr": NEW_URL}

    result = stage.reconcile(42, root=tmp_path, evidence_generator=generator,
                             publisher=publish, stale={REQUEST: [dict(old)]})
    return result, published


def test_same_content_keeps_the_labeled_draft(tmp_path, monkeypatch):
    _, calls = setup(tmp_path, monkeypatch)
    result, published = reconcile(tmp_path, monkeypatch, draft=lambda files: dict(files))
    assert result == [{"request": REQUEST, "status": "REPORT_DRAFT_CONTENT_CURRENT", "draft_pr": 50}]
    assert published == []
    assert calls.named("gh", "pr", "close") == []
    comment = calls.named("gh", "pr", "comment")
    assert len(comment) == 1 and comment[0][3] == "50"
    assert f"<!-- CP37_CONTENT_CURRENT main={HEAD} -->" in comment[0][-1]
    assert not any("label" in " ".join(c) for c in calls.items)


def test_same_content_comments_once_per_main(tmp_path, monkeypatch):
    _, calls = setup(tmp_path, monkeypatch)
    calls.comments = f"x\n<!-- CP37_CONTENT_CURRENT main={HEAD} -->\n"
    reconcile(tmp_path, monkeypatch, draft=lambda files: dict(files))
    assert calls.named("gh", "pr", "comment") == []


def test_changed_content_replaces_and_drops_the_label(tmp_path, monkeypatch):
    _, calls = setup(tmp_path, monkeypatch)
    changed = lambda files: {k: v + b"old" for k, v in files.items()}
    result, published = reconcile(tmp_path, monkeypatch, draft=changed)
    assert result[0]["status"] == "EVIDENCE_DRAFT_CREATED"
    assert result[0]["superseded"] == [50]
    assert published[0][0] == f"lf/evidence/{REQUEST}-{HEAD[:12]}"
    close = calls.named("gh", "pr", "close")
    assert len(close) == 1 and close[0][3] == "50" and "--delete-branch" in close[0]
    assert NEW_URL in close[0][-1] and "tenía `ready-to-merge`" in close[0][-1]
    note = calls.named("gh", "pr", "comment")
    assert len(note) == 1 and note[0][3] == NEW_URL
    assert "#50" in note[0][-1] and "nace sin etiqueta" in note[0][-1]
    assert not any("--add-label" in c for c in calls.items)


def test_changed_content_unlabeled_draft_has_no_review_warning(tmp_path, monkeypatch):
    _, calls = setup(tmp_path, monkeypatch)
    result, _ = reconcile(tmp_path, monkeypatch, draft=lambda files: {},
                          old=dict(OLD, labeled=False))
    assert result[0]["superseded"] == [50]
    assert "ready-to-merge" not in calls.named("gh", "pr", "close")[0][-1]
    assert "sin etiqueta" not in calls.named("gh", "pr", "comment")[0][-1]


def test_extra_file_in_the_draft_is_a_content_change(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    extra = lambda files: dict(files, **{"pilot/runs/req-275/evidence/SOL-009-x.json": b"{}"})
    result, published = reconcile(tmp_path, monkeypatch, draft=extra)
    assert result[0]["status"] == "EVIDENCE_DRAFT_CREATED" and len(published) == 1


def test_closed_request_touches_nothing(tmp_path, monkeypatch):
    _, calls = setup(tmp_path, monkeypatch, state="closed")
    result, published = reconcile(tmp_path, monkeypatch, draft=lambda files: {})
    assert result == [{"request": REQUEST, "status": "REQUEST_CLOSED"}]
    assert published == [] and calls.named("gh", "pr") == []


def test_without_stale_drafts_a_pending_draft_is_kept_as_before(tmp_path, monkeypatch):
    _, calls = setup(tmp_path, monkeypatch)
    result = stage.reconcile(42, root=tmp_path, evidence_generator=generator,
                             publisher=lambda *_: pytest.fail("published"))
    assert result == [{"request": REQUEST, "status": "REPORT_DRAFT_ALREADY_PRESENT"}]
    assert calls.named("gh", "pr") == []


def listing(*rows):
    return json.dumps([{"number": n, "headRefName": ref, "author": {"login": login},
                        "labels": [{"name": x} for x in labels]}
                       for n, ref, login, labels in rows])


def test_evidence_drafts_split_stale_bot_drafts_from_kept_ones(monkeypatch):
    rows = listing((50, "lf/evidence/req-275-cccccccccccc", "app/github-actions", ["ready-to-merge"]),
                   (51, f"lf/evidence/req-275-{HEAD[:12]}", "app/github-actions", []),
                   (52, "lf/evidence/req-275-dddddddddddd", "paulozterra", []),
                   (53, "lf/evidence/req-2750-cccccccccccc", "app/github-actions", []))
    monkeypatch.setattr(stage.chain_lots, "run", lambda *_a, **_kw: rows)
    stale, kept = stage.evidence_drafts(REQUEST, HEAD)
    assert stale == [{"number": 50, "branch": "lf/evidence/req-275-cccccccccccc", "labeled": True}]
    assert kept == [f"lf/evidence/req-275-{HEAD[:12]}", "lf/evidence/req-275-dddddddddddd"]


@pytest.mark.parametrize("kept,called", [([], True), (["lf/evidence/req-275-dddd"], False)])
def test_sweep_passes_stale_drafts_to_reconcile_only_when_nothing_is_kept(
        tmp_path, monkeypatch, kept, called):
    setup(tmp_path, monkeypatch)
    monkeypatch.setattr(stage, "request_state", lambda *a, **kw: "OPEN")
    monkeypatch.setattr(stage, "evidence_drafts", lambda *_: ([dict(OLD)], kept))
    row = {"id": 12345, "status": "completed", "conclusion": "success",
           "path": ".github/workflows/sandbox-train.yml",
           "repository": {"full_name": stage.chain_lots.REPO}}
    monkeypatch.setattr(stage.chain_lots, "api",
                        lambda _path: {"workflow_runs": [row], "total_count": 1})
    seen = []
    monkeypatch.setattr(stage, "reconcile", lambda run_id, *, root, stale=None:
                        seen.append((run_id, stale)) or [{"status": "X"}])
    result = stage.sweep(root=tmp_path)
    if called:
        assert seen == [(12345, {REQUEST: [OLD]})] and result == [{"status": "X"}]
    else:
        assert seen == [] and result == [{"status": "R1_CP37_NO_MISSING_EVIDENCE"}]


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def test_draft_files_reads_only_the_request_files_the_draft_changes(tmp_path, monkeypatch):
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(tmp_path, "init", "-q", "-b", "main", str(work))
    git(work, "config", "user.email", "t@example.invalid")
    git(work, "config", "user.name", "t")
    git(work, "config", "core.autocrlf", "false")
    folder = work / "pilot/runs" / REQUEST
    folder.mkdir(parents=True)
    (folder / "analysis.json").write_bytes(b"{}\n")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "base")
    git(work, "remote", "add", "origin", str(origin))
    git(work, "push", "-q", "origin", "main")
    git(work, "switch", "-qc", OLD["branch"])
    (folder / "evidence").mkdir()
    (folder / "evidence" / "SOL-001-aaaaaaaaaaaa.json").write_bytes(b'{"a":1}\n')
    (folder / "H_REPORT.md").write_bytes(b"# H\r\nraw\n")
    (work / "CAMBIOS.md").write_bytes(b"not report content\n")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "draft")
    git(work, "push", "-q", "origin", OLD["branch"])
    git(work, "switch", "-q", "main")
    git(work, "branch", "-qD", OLD["branch"])
    (work / "other.txt").write_bytes(b"main moved\n")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "main moved")
    monkeypatch.setattr(stage, "storage_path", lambda _key, *, root: Path(root) / "pilot/runs")
    assert stage.draft_files(work, OLD["branch"], REQUEST) == {
        "pilot/runs/req-275/H_REPORT.md": b"# H\r\nraw\n",
        "pilot/runs/req-275/evidence/SOL-001-aaaaaaaaaaaa.json": b'{"a":1}\n'}


def wake_world(monkeypatch, rows, runs=(), states=None):
    calls = []

    def run(*args, **_kw):
        calls.append(args)
        if args[:3] == ("gh", "pr", "list"):
            return json.dumps(rows)
        if args[:2] == ("gh", "api"):
            return json.dumps({"workflow_runs": list(runs)})
        return ""

    monkeypatch.setattr(stage.chain_lots, "check_main", lambda: HEAD)
    monkeypatch.setattr(stage.chain_lots, "run", run)
    monkeypatch.setattr(stage, "request_state",
                        lambda request, *a, **kw: (states or {}).get(request, "OPEN"))
    return calls


def bot(ref, login="app/github-actions"):
    return {"number": 1, "headRefName": ref, "author": {"login": login}}


def dispatches(calls):
    return [c for c in calls if c[:3] == ("gh", "workflow", "run")]


def test_wake_dispatches_the_content_refresh_once_per_main(monkeypatch):
    calls = wake_world(monkeypatch, [bot("lf/evidence/req-1095-4ae8bb265738")])
    assert stage.wake() == {"status": "CP37_WAKE_DISPATCHED", "requests": ["req-1095"]}
    assert dispatches(calls) == [("gh", "workflow", "run", "pg37-evidence.yml", "--repo",
                                  stage.chain_lots.REPO, "--ref", "main", "-f", "sweep=true")]
    done = [{"display_title": f"CP3.7 sweep {HEAD}"}]
    calls = wake_world(monkeypatch, [bot("lf/evidence/req-1095-4ae8bb265738")], runs=done)
    assert stage.wake()["status"] == "CP37_WAKE_ALREADY_DISPATCHED"
    assert dispatches(calls) == []


@pytest.mark.parametrize("rows,states", [
    ([bot(f"lf/evidence/req-1095-{HEAD[:12]}")], None),
    ([bot("lf/evidence/req-1095-4ae8bb265738", login="paulozterra")], None),
    ([bot("lf/evidence/req-1095-4ae8bb265738")], {"req-1095": "CLOSED"}),
    ([bot("lf/chain-complete/req-1095-4ae8bb265738")], None),
    ([], None)])
def test_wake_does_nothing_without_a_stale_bot_draft_of_an_open_request(monkeypatch, rows, states):
    calls = wake_world(monkeypatch, rows, states=states)
    assert stage.wake() == {"status": "CP37_WAKE_NOTHING_STALE"}
    assert dispatches(calls) == []


def test_workflows_wire_the_wake_and_keep_the_schedule_and_source_run():
    pg37 = yaml.safe_load((ROOT / ".github/workflows/pg37-evidence.yml").read_text("utf-8"))
    events = pg37.get("on", pg37.get(True))
    assert events["schedule"] and "workflow_run" in events
    inputs = events["workflow_dispatch"]["inputs"]
    assert inputs["sweep"]["type"] == "boolean" and inputs["sweep"]["default"] is False
    assert "source_run_id" in inputs
    assert "format('sweep {0}', github.sha)" in pg37["run-name"]
    step = next(s for s in pg37["jobs"]["evidence"]["steps"]
                if "pg37_publish.py --sweep" in str(s.get("run", "")))
    assert "inputs.sweep" in step["env"]["CP37_SWEEP"]
    assert '"$CP37_SWEEP" = "true"' in step["run"]
    assert '--source-run-id "$SOURCE_RUN_ID"' in step["run"]
    chain = yaml.safe_load((ROOT / ".github/workflows/chain-lots.yml").read_text("utf-8"))
    steps = chain["jobs"]["chain"]["steps"]
    names = [s.get("name", "") for s in steps]
    wake = steps[names.index("Wake CP3.7 content refresh for stale H_REPORT drafts")]
    policy = names.index("Wake policy C after every trusted-main CP3.6 sweep")
    assert names.index(wake["name"]) == policy + 1
    assert "pg37_publish.py --wake" in wake["run"]
    assert "always()" in wake["if"] and "inputs.sweep == true" in wake["if"]
    assert chain["permissions"]["actions"] == "write"


@pytest.mark.parametrize("completed,current", [({}, False), ({"SOL-001": {"merge_sha": MERGE}}, True)])
def test_sweep_retires_stale_drafts_by_base_when_nothing_is_regenerated(
        tmp_path, monkeypatch, completed, current):
    setup(tmp_path, monkeypatch)
    monkeypatch.setattr(stage, "request_state", lambda *a, **kw: "OPEN")
    monkeypatch.setattr(stage, "evidence_drafts", lambda *_: ([dict(OLD)], []))
    monkeypatch.setattr(stage.chain_lots, "completed_lots", lambda *_: completed)
    monkeypatch.setattr(stage, "report_progress", lambda *_: (None, {}, [], current))
    closed = []
    monkeypatch.setattr(stage.chain_lots, "close_stale_drafts",
                        lambda *args: closed.append(args) or [50])
    monkeypatch.setattr(stage, "reconcile", lambda *a, **kw: pytest.fail("regenerated"))
    assert stage.sweep(root=tmp_path) == [{"status": "R1_CP37_NO_MISSING_EVIDENCE"}]
    assert closed == [(f"lf/evidence/{REQUEST}-", HEAD[:12], REQUEST)]
