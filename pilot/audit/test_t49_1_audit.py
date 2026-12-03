"""T49.1 audit: only CLOSED_FINALIZED is eligible, including forced requests."""
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest

from pilot.orchestrator.lifecycle_test_support import content, CONTROL, main_response, fake_api

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
rt = importlib.import_module("request_trigger")


def proof(root, complete):
    folder = root / "pilot/runs/req-275"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "lots.json").write_text(json.dumps({"lots": [{"id": "SOL-001"}]}))
    if complete:
        (folder / "H_REPORT.md").write_text("# merged report")
        ledger = root / "pilot/registry/implemented.json"
        ledger.parent.mkdir(parents=True)
        ledger.write_text(json.dumps({"entries": [{"request": "req-275",
             "lot": "SOL-001", "merge_sha": "a"*40, "status": "ATTESTED"}]}))


@pytest.mark.parametrize("state,complete,eligible", [
    ("open", False, False), ("closed", False, False), ("closed", True, True),
])
def test_audit_state_matrix(tmp_path, state, complete, eligible):
    proof(tmp_path, complete)
    assert rt._finalized_request("req-275", "o/r", tmp_path,
          api=fake_api({}, issue_state=state, root=tmp_path)) is eligible


def test_audit_unreadable_state_blocks(tmp_path):
    proof(tmp_path, True)
    with pytest.raises(ValueError, match="REQUEST_STATE_UNRESOLVED"):
        rt._finalized_request("req-275", "o/r", tmp_path,
            api=lambda _: (_ for _ in ()).throw(OSError("offline")))


@pytest.mark.parametrize("state,complete,expected", [
    ("open", True, 0), ("closed", False, 0),
    ("closed", True, 1),
])
def test_forced_audit_creates_only_finalized_issue(tmp_path, monkeypatch,
                                                   state, complete, expected):
    proof(tmp_path, complete)
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    monkeypatch.setattr(rt, "load", lambda *_: {"audit": {
        "enabled": True, "trigger": "REQUEST_CLOSED",
        "sample_n": 1, "mode": "SHADOW", "auditor": "CLAUDE_ROUTINE",
        "skill": {"repository": "o/r", "commit": "a"*40, "path": "skills/a"}}})
    monkeypatch.setitem(sys.modules, "chain_lots", SimpleNamespace(plans=lambda: []))
    monkeypatch.setattr(rt.bi, "completed_from_history", lambda *_: (
        {"lots": [{"id": "SOL-001"}]}, {"SOL-001": {"merge_sha": "a"*40}}))
    monkeypatch.setattr(rt.bi, "build", lambda *_: {
        "base_commit": "a"*40, "evidence_destination": "pilot/runs/req-275/audit"})
    (tmp_path / "pilot/runs/req-275/analysis.json").write_text("{}")
    created = []
    def gh(*args, data=None):
        endpoint = args[0]
        if endpoint.endswith(f'/contents/{CONTROL}?ref=main'):
            return json.dumps(content({}))
        if endpoint.endswith("/issues/275"):
            return json.dumps({"number": 275, "state": state})
        if "issues?labels=" in endpoint:
            return json.dumps([])
        if endpoint.endswith("/issues") and data is not None:
            created.append(data)
            return json.dumps({"number": 999})
        if data is None:
            return json.dumps(main_response(endpoint.removeprefix("repos/o/r/"), tmp_path))
        pytest.fail("unexpected GitHub side effect " + endpoint)
    monkeypatch.setattr(rt, "gh", gh)
    monkeypatch.setattr(sys, "argv", ["request_trigger", "--project", "lf",
                                    "--repository", "o/r", "--request", "req-275"])
    assert rt.main() == 0
    assert len(created) == expected


def test_audit_second_live_check_prevents_issue(tmp_path, monkeypatch):
    proof(tmp_path, True)
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    monkeypatch.setattr(rt, "load", lambda *_: {"audit": {
        "enabled": True, "trigger": "REQUEST_CLOSED", "sample_n": 1}})
    monkeypatch.setitem(sys.modules, "chain_lots", SimpleNamespace(plans=lambda: []))
    monkeypatch.setattr(rt.bi, "completed_from_history", lambda *_: (
        {"lots": [{"id": "SOL-001"}]}, {"SOL-001": {"merge_sha": "a"*40}}))
    monkeypatch.setattr(rt.bi, "build", lambda *_: {
        "base_commit": "a"*40, "evidence_destination": "pilot/runs/req-275/audit"})
    (tmp_path / "pilot/runs/req-275/analysis.json").write_text("{}")
    states = iter(["closed", "open"])
    def gh(endpoint, data=None):
        if endpoint.endswith(f'/contents/{CONTROL}?ref=main'):
            return json.dumps(content({}))
        if endpoint.endswith("/issues/275"):
            return json.dumps({"number": 275, "state": next(states)})
        if "issues?labels=" in endpoint:
            return "[]"
        if data is None:
            return json.dumps(main_response(endpoint.removeprefix("repos/o/r/"), tmp_path))
        pytest.fail("created audit after issue reopened")
    monkeypatch.setattr(rt, "gh", gh)
    monkeypatch.setattr(sys, "argv", ["request_trigger", "--project", "lf",
                       "--repository", "o/r", "--request", "req-275"])
    assert rt.main() == 0

# D22 R1 — use real temporary Git history, not a live repository or audit.
@pytest.fixture
def historical_route(tmp_path):
    import base64
    from pilot.audit.test_t46_audit_stage import _historical_case
    from pilot.orchestrator.lifecycle_test_support import fake_api
    root, report_file, report, data, _skill, git = _historical_case(tmp_path)
    data["schema_version"] = "LF_DEEP_AUDIT_INPUT_V2"
    (report_file.parent / "audit_input_v2.json").write_text(json.dumps(data))
    (report_file.parent.parent / "H_REPORT.md").write_text("# finalized")
    git("add", "pilot/runs/req-9/H_REPORT.md")
    git("commit", "-qm", "finalized")
    git("update-ref", "refs/remotes/origin/main", git("rev-parse", "HEAD"))
    prefix = "pilot/runs/req-9/audit/"
    issue = {"number": 901, "state": "open", "user": {"login": "github-actions[bot]"},
             "labels": [{"name": "audit-request"}], "title": "[AUDIT][lf] req-9",
             "body": "<!-- audit-request:req-9 -->\n```json\n" + json.dumps(data) + "\n```"}
    # Local synthetic blob ids for the typed API double; no remote calls.
    blobs = {"a"*40: data, "b"*40: report, "c"*40: {"ok": True}}
    files = [{"filename": prefix + name, "status": "added", "sha": sha}
             for name, sha in (("audit_input_v2.json", "a"*40), ("report.json", "b"*40),
                               ("capture.json", "c"*40))]
    pr = {"number": 902, "state": "open", "merged": False, "draft": False,
          "user": {"login": "github-actions[bot]"}, "title": "[AUDIT][lf] req-9",
          "body": "Auditoría automática del pedido `req-9` (issue #901). Auditor: Claude.",
          "head": {"ref": "audit-req-9", "sha": "d"*40, "repo": {"full_name": "o/r"}},
          "base": {"ref": "main", "repo": {"full_name": "o/r"}},
          "changed_files": len(files)}
    state = {"issue": "closed"}
    modes = {}
    entries = {}
    runs = [{"id": 1, "head_sha": "d"*40, "status": "completed", "conclusion": "success"}]

    def api(path):
        if path == "issues/901":
            return issue
        if path == "pulls/902":
            return pr
        if path == "pulls/902/files?per_page=100&page=1":
            return files
        if path == "git/trees/" + "d"*40 + "?recursive=1":
            return {"truncated": False, "tree": [
                {"path": f["filename"], "sha": f["sha"], "type": "blob",
                 "mode": modes.get(f["filename"], "100644")} for f in files]}
        if path.startswith("git/blobs/"):
            sha = path.rsplit("/", 1)[1]
            raw = json.dumps(blobs[sha]).encode()
            return {"sha": sha, "size": len(raw), "encoding": "base64",
                    "content": base64.b64encode(raw).decode()}
        if path.startswith("actions/workflows/audit-stage.yml/runs?"):
            return {"total_count": len(runs), "workflow_runs": runs}
        if path == "git/ref/heads/main":
            return main_response(path, root, revision=git("rev-parse", "refs/remotes/origin/main"))
        return fake_api(entries, issue_state=state["issue"], root=root)(path)

    return SimpleNamespace(root=root, report_file=report_file, data=data, issue=issue,
                           pr=pr, files=files, blobs=blobs, state=state, entries=entries,
                           runs=runs, modes=modes, api=api)


def test_historical_audit_after_suspension_resume_and_finalization(historical_route):
    from pilot.orchestrator import request_lifecycle as life
    r = historical_route
    def gate():
        life.require_pr_open("audit-req-9", [f["filename"] for f in r.files],
                             r.api, root=r.root, pr=r.pr)
    r.state["issue"] = "open"
    with pytest.raises(life.RequestStateError, match="AUDIT_REQUEST_NOT_FINALIZED"):
        gate()
    for paused in (life.SUSPENDING, life.SUSPENDED):
        r.entries["req-9"] = {"state": paused, "authorization_pr": 77}
        with pytest.raises(life.RequestStateError, match="REQUEST_SUSPENDED"):
            gate()
    r.entries["req-9"] = {"state": "ACTIVE", "authorization_pr": 77}
    with pytest.raises(life.RequestStateError, match="AUDIT_REQUEST_NOT_FINALIZED"):
        gate()
    r.state["issue"] = "closed"
    gate()
    # The exception does not make the original functional request active.
    with pytest.raises(life.RequestStateError, match="REQUEST_CLOSED"):
        life.require_pr_open("lf/request/req-9", ["pilot/runs/req-9/state.json"],
                             r.api, root=r.root)
    # Even a finalized closed issue cannot override an active suspension.
    r.entries["req-9"]["state"] = life.SUSPENDED
    with pytest.raises(life.RequestStateError, match="REQUEST_SUSPENDED"):
        gate()
    r.entries["req-9"]["state"] = "ACTIVE"
    # The live trusted main, not an uncommitted workspace deletion, controls eligibility.
    (r.report_file.parent.parent / "H_REPORT.md").unlink()
    import subprocess
    subprocess.run(["git", "-C", str(r.root), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-am", "remove report"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(r.root), "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    with pytest.raises(life.RequestStateError, match="AUDIT_REQUEST_NOT_FINALIZED"):
        gate()


@pytest.mark.parametrize("fault", ["mixed", "other_request", "rename", "wrong_branch",
                                   "wrong_issue", "wrong_author", "wrong_blob",
                                   "wrong_report", "unverified_authority", "ambiguous_marker", "symlink"])
def test_audit_exception_rejects_ambiguous_provenance_and_scope(historical_route, fault):
    from pilot.orchestrator import request_lifecycle as life
    r = historical_route
    if fault == "mixed":
        r.files.append({"filename": "pilot/runs/req-9/state.json", "status": "added", "sha": "e"*40})
    elif fault == "other_request":
        r.files.append({"filename": "pilot/runs/req-10/audit/capture.json", "status": "added", "sha": "e"*40})
    elif fault == "rename":
        r.files[0]["status"] = "renamed"
        r.files[0]["previous_filename"] = "pilot/runs/req-9/state.json"
    elif fault == "wrong_branch":
        r.pr["head"]["ref"] = "feat/audit"
    elif fault == "wrong_issue":
        r.pr["body"] = r.pr["body"].replace("#901", "#903")
    elif fault == "wrong_author":
        r.issue["user"]["login"] = "someone"
    elif fault == "wrong_blob":
        r.blobs["a"*40] = dict(r.data, base_commit="f"*40)
    elif fault == "symlink":
        r.modes[r.files[2]["filename"]] = "120000"
    elif fault == "wrong_report":
        r.blobs["b"*40] = {"audit_context": {"source_revision": "f"*40, "promotion_authorized": False}}
    elif fault == "unverified_authority":
        r.data["authority_refs"][0]["expected_sha256"] = "f"*64
        r.issue["body"] = "<!-- audit-request:req-9 -->\n```json\n" + json.dumps(r.data) + "\n```"
    else:
        r.issue["body"] = "<!-- audit-request:req-10 -->\n" + r.issue["body"]
    r.pr["changed_files"] = len(r.files)
    with pytest.raises(life.RequestStateError):
        life.require_pr_open(r.pr["head"]["ref"], [f["filename"] for f in r.files],
                             r.api, root=r.root, pr=r.pr)


def test_audit_prepare_rechecks_after_listing_prs(historical_route, monkeypatch):
    import shutil
    from pilot.audit import auditor_job as aj
    from pilot.orchestrator import request_lifecycle as life
    r = historical_route
    shutil.rmtree(r.report_file.parent)
    monkeypatch.setattr(aj, "ROOT", r.root)
    def gh(endpoint, data=None):
        assert data is None
        path = endpoint.removeprefix("repos/o/r/")
        if path.startswith("pulls?"):
            r.state["issue"] = "open"
            return "[]"
        return json.dumps(r.api(path))
    monkeypatch.setattr(aj, "gh", gh)
    with pytest.raises(life.RequestStateError, match="AUDIT_REQUEST_NOT_FINALIZED"):
        aj.prepare(901, "o/r")
    assert not r.report_file.parent.exists()


def test_audit_publish_rechecks_after_local_commit_before_push(historical_route, monkeypatch):
    from pilot.audit import auditor_job as aj
    from pilot.orchestrator import request_lifecycle as life
    r = historical_route
    monkeypatch.setattr(aj, "ROOT", r.root)
    git, run = aj.git, aj.subprocess.run
    def local_git(*args):
        result = git(*args)
        if "commit" in args:
            r.state["issue"] = "open"
        return result
    def no_push(cmd, *args, **kwargs):
        assert "push" not in cmd, "a suspended audit attempted a remote push"
        return run(cmd, *args, **kwargs)
    def gh(endpoint, data=None):
        assert data is None, "a suspended audit attempted a GitHub write"
        return json.dumps(r.api(endpoint.removeprefix("repos/o/r/")))
    monkeypatch.setattr(aj, "git", local_git)
    monkeypatch.setattr(aj.subprocess, "run", no_push)
    monkeypatch.setattr(aj, "gh", gh)
    monkeypatch.setenv("GH_TOKEN", "offline-test")
    with pytest.raises(life.RequestStateError, match="AUDIT_REQUEST_NOT_FINALIZED"):
        aj.publish("req-9", "lf", 901, "o/r", {"rules": 1, "findings": 0, "confirmed": 0})


@pytest.mark.parametrize("late", ["after_checks", "after_label"])
def test_audit_land_never_dispatches_after_state_changes(historical_route, monkeypatch, late):
    from pilot.audit import auditor_job as aj
    from pilot.orchestrator import request_lifecycle as life
    r = historical_route
    monkeypatch.setattr(aj, "ROOT", r.root)
    writes = []
    def gh(*args, data=None):
        if data is not None:
            writes.append(args)
            assert args == ("repos/o/r/issues/902/labels",)
            r.state["issue"] = "open"
            return "{}"
        path = args[0].removeprefix("repos/o/r/")
        if "/check-runs?" in path:
            if late == "after_checks":
                r.state["issue"] = "open"
            return json.dumps({"check_runs": [{"name": str(i), "status": "completed", "conclusion": "success"}
                                              for i in range(5)]})
        return json.dumps(r.api(path))
    monkeypatch.setattr(aj, "gh", gh)
    with pytest.raises(life.RequestStateError, match="AUDIT_REQUEST_NOT_FINALIZED"):
        aj.land(902, "o/r", timeout_s=1)
    assert len(writes) == (1 if late == "after_label" else 0)


def test_train_audit_gate_revalidates_exact_finalized_request(historical_route, monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parent))
    train = importlib.import_module("sandbox_train")
    r = historical_route
    monkeypatch.setattr(train, "__file__", str(r.root / "pilot/sandbox_train.py"))
    def reader(method, path, *args, **kwargs):
        assert method == "GET"
        return r.api(path.lstrip("/"))
    monkeypatch.setattr(train, "api", reader)
    train.guard_request_lifecycle(902, r.pr)
    r.state["issue"] = "open"
    with pytest.raises(train.TrainError, match="AUDIT_REQUEST_NOT_FINALIZED"):
        train.guard_request_lifecycle(902, r.pr)


def test_audit_stage_receipt_must_be_latest_and_exact(historical_route):
    from pilot.audit import audit_lifecycle as al
    from pilot.orchestrator import request_lifecycle as life
    r = historical_route
    al.require_audit_check(r.api, "d"*40)
    r.runs.append({"id": 2, "head_sha": "d"*40, "status": "completed", "conclusion": "failure"})
    r.runs.append({"id": 3, "head_sha": "e"*40, "status": "completed", "conclusion": "success"})
    with pytest.raises(life.RequestStateError, match="AUDIT_STAGE_NOT_GREEN"):
        al.require_audit_check(r.api, "d"*40)
    r.runs.append({"id": 4, "head_sha": "d"*40, "status": "completed", "conclusion": "success"})
    al.require_audit_check(r.api, "d"*40)


# ---- CHG-0783: one unresolvable request never aborts the sweep -------------
UNRESOLVED = "REQUEST_STATE_UNRESOLVED"


class FakeGitHub:
    """Typed double for rt.gh: records every write, fails on unknown calls."""

    def __init__(self, alert_issues=(), comments=(), fail_alert=False):
        self.alert_issues = list(alert_issues)
        self.comments = list(comments)
        self.fail_alert = fail_alert
        self.writes = []

    def __call__(self, *args, data=None):
        endpoint = args[0].removeprefix("repos/o/r/")
        if data is not None:
            self.writes.append((endpoint, data))
            if endpoint == "issues" and data["title"] == rt.ALERT_TITLE:
                self.alert_issues.append({"number": 1200, "title": rt.ALERT_TITLE})
                return json.dumps({"number": 1200})
            if endpoint == "issues":
                return json.dumps({"number": 1100 + len(self.writes)})
            if endpoint.endswith("/comments"):
                self.comments.append({"body": data["body"]})
                return "{}"
            pytest.fail("unexpected GitHub side effect " + endpoint)
        if endpoint.startswith("issues?labels=audit-request"):
            return "[]"
        if endpoint.startswith("issues?state=open"):
            if self.fail_alert:
                raise RuntimeError("AUDIT_TRIGGER_GITHUB_FAILED")
            return json.dumps(self.alert_issues)
        if endpoint.startswith("issues/1200/comments"):
            return json.dumps(self.comments)
        pytest.fail("unexpected GitHub read " + endpoint)


@pytest.fixture
def route(tmp_path, monkeypatch):
    """Requests with a scripted require_finalized_audit outcome.

    True means CLOSED_FINALIZED; a string is the RequestStateError code it
    raises (UNRESOLVED carries a typed cause, as the real reader does)."""
    allowlist = tmp_path / "allowlist.json"
    allowlist.write_text(json.dumps({"allowed_non_issue_requests": ["p4-prioridad"]}))
    monkeypatch.setattr(rt.rl, "ALLOWLIST", allowlist)
    states, calls = {}, []

    def require(request, _api, *, root):
        calls.append(request)
        value = states[request]
        if value is True:
            return None
        raise rt.RequestStateError(value, cause="GITHUB_5XX" if value == UNRESOLVED else None)

    def plans():
        lots = {"lots": [{"id": "A"}]}
        return [(req, lots, {}, {"A": {"merge_sha": "a" * 40}}) for req in states]

    monkeypatch.setattr(rt, "require_finalized_audit", require)
    monkeypatch.setitem(sys.modules, "chain_lots", SimpleNamespace(
        plans=plans, first_parent_merges=lambda *_a, **_k: [],
        completed_lots=lambda _lots, bindings, _history: bindings))
    monkeypatch.setattr(rt.bi, "closing_merge", lambda shas, _root: shas[0])
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    monkeypatch.setattr(rt, "storage_path", lambda _kind, req, root=None: tmp_path / "pilot/runs" / req)
    monkeypatch.setattr(rt, "load", lambda *_: {"audit": {
        "enabled": True, "trigger": "REQUEST_CLOSED", "sample_n": 5, "since_commit": None,
        "mode": "SHADOW", "auditor": "CLAUDE_ROUTINE",
        "skill": {"repository": "o/r", "commit": "a" * 40, "path": "skills/a"}}})
    monkeypatch.setattr(rt.bi, "completed_from_history", lambda req: (
        {"lots": [{"id": "A"}]}, {"A": {"merge_sha": "a" * 40}}))
    monkeypatch.setattr(rt.bi, "build", lambda req, *_: {
        "base_commit": "a" * 40, "evidence_destination": f"pilot/runs/{req}/audit"})

    def run(*extra, fake=None):
        for req in states:
            (tmp_path / "pilot/runs" / req).mkdir(parents=True, exist_ok=True)
            (tmp_path / "pilot/runs" / req / "analysis.json").write_text("{}")
        fake = fake or FakeGitHub()
        monkeypatch.setattr(rt, "gh", fake)
        monkeypatch.setattr(sys, "argv", ["request_trigger", "--project", "lf",
                                          "--repository", "o/r", *extra])
        return rt.main(), fake

    config = {"audit": {"since_commit": None}}
    return SimpleNamespace(states=states, calls=calls, plans=plans, run=run,
                           config=config, allowlist=allowlist)


def _status(out):
    return json.loads(out.strip().splitlines()[-1])


def test_unresolved_request_between_two_valid_is_skipped(route, capsys):
    route.states.update({"req-1": True, "req-2": UNRESOLVED, "req-3": True})
    found, skipped = rt.sweep(route.config, route.plans(), rt.ROOT, repository="o/r")
    assert found == ["req-1", "req-3"]
    assert skipped == [{"request": "req-2", "reason": rt.UNRESOLVED_SKIP,
                        "code": "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"}]
    event = json.loads(capsys.readouterr().err.strip())
    assert event == {"event": "audit_trigger_skip", "request": "req-2",
                     "reason": "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"}
    assert rt.candidates(route.config, route.plans(), rt.ROOT, repository="o/r") == ["req-1", "req-3"]


@pytest.mark.parametrize("code", ["REQUEST_SUSPENDED", "AUDIT_REQUEST_NOT_FINALIZED"])
def test_tolerated_codes_keep_todays_silent_exclusion(route, capsys, code):
    route.states.update({"req-1": True, "req-2": code})
    assert rt.sweep(route.config, route.plans(), rt.ROOT, repository="o/r") == (["req-1"], [])
    exit_code, fake = route.run()
    out = capsys.readouterr().out
    assert exit_code == 0 and "::warning" not in out
    assert _status(out) == {"status": "AUDIT_TRIGGER_DONE", "opened": [{"request": "req-1", "issue": 1101}],
                            "skipped": [], "closed": []}
    assert [w[0] for w in fake.writes] == ["issues"]


def test_every_issue_request_unresolved_still_blocks(route):
    route.states.update({"p4-prioridad": True, "req-1": UNRESOLVED, "req-2": UNRESOLVED})
    with pytest.raises(rt.RequestStateError, match=UNRESOLVED):
        rt.sweep(route.config, route.plans(), rt.ROOT, repository="o/r")


def test_invalid_repository_still_blocks(route):
    route.states.update({"req-1": UNRESOLVED, "req-2": True})
    with pytest.raises(rt.RequestStateError, match=UNRESOLVED):
        rt.sweep(route.config, route.plans(), rt.ROOT, repository="")


def test_non_issue_request_skipped_before_check_without_warning(route, capsys):
    route.states.update({"p4-prioridad": "MUST_NOT_BE_CHECKED", "req-1": True})
    exit_code, fake = route.run()
    out = capsys.readouterr().out
    assert "p4-prioridad" not in route.calls
    assert exit_code == 0 and "::warning" not in out
    assert _status(out)["status"] == "AUDIT_TRIGGER_DONE"
    assert _status(out)["skipped"] == [{"request": "p4-prioridad", "reason": rt.NON_ISSUE_SKIP}]
    assert not any(e.startswith("issues?state=open") for e, _ in fake.writes)
    assert [w[1]["title"] for w in fake.writes] == ["[AUDIT][lf] req-1"]


def test_non_issue_quiet_but_unresolved_issue_request_warns(route, capsys):
    route.states.update({"p4-prioridad": True, "req-1": True, "req-2": UNRESOLVED, "req-3": True})
    exit_code, fake = route.run()
    out = capsys.readouterr().out
    assert exit_code == rt.EXIT_SKIPPED == 3
    warnings = [line for line in out.splitlines() if line.startswith("::warning")]
    assert warnings == ["::warning title=T48 audit trigger::req-2 omitido: "
                        "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"]
    status = _status(out)
    assert status["status"] == "AUDIT_TRIGGER_DONE_WITH_SKIPS"
    assert [o["request"] for o in status["opened"]] == ["req-1", "req-3"]
    assert status["skipped"][:2] == [
        {"request": "p4-prioridad", "reason": rt.NON_ISSUE_SKIP},
        {"request": "req-2", "reason": rt.UNRESOLVED_SKIP,
         "code": "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"}]
    alert = [d for e, d in fake.writes if e == "issues/1200/comments"]
    assert len(alert) == 1 and "LF_T48_ALERT:req-2:REQUEST_STATE_UNRESOLVED:GITHUB_5XX:" in alert[0]["body"]
    assert "p4-prioridad" not in alert[0]["body"]


def test_invalid_allowlist_fails_closed_as_unresolved(route, capsys):
    route.allowlist.write_text("not json")
    route.states.update({"p4-prioridad": True, "req-1": True})
    found, skipped = rt.sweep(route.config, route.plans(), rt.ROOT, repository="o/r")
    assert found == ["req-1"]
    assert skipped == [{"request": "p4-prioridad", "reason": rt.UNRESOLVED_SKIP,
                        "code": "REQUEST_STATE_UNRESOLVED:OTHER"}]


def test_forced_unresolvable_request_still_blocks(route, capsys):
    route.states.update({"req-2": UNRESOLVED})
    exit_code, fake = route.run("--request", "req-2")
    out = capsys.readouterr().out
    assert exit_code == 1 and _status(out) == {"status": "BLOCKED", "reason": UNRESOLVED}
    assert fake.writes == []


def test_forced_non_issue_request_still_blocks_with_real_check(route, monkeypatch, capsys):
    from pilot.orchestrator.request_lifecycle import require_finalized_audit
    monkeypatch.setattr(rt, "require_finalized_audit", require_finalized_audit)
    route.states.update({"p4-prioridad": True})
    exit_code, fake = route.run("--request", "p4-prioridad")
    out = capsys.readouterr().out
    assert exit_code == 1 and _status(out) == {"status": "BLOCKED", "reason": UNRESOLVED}
    assert fake.writes == []


def test_blocked_sweep_errors_and_alerts(route, capsys):
    route.states.update({"req-1": UNRESOLVED, "req-2": UNRESOLVED})
    exit_code, fake = route.run()
    out = capsys.readouterr().out
    assert exit_code == 1 and _status(out) == {"status": "BLOCKED", "reason": UNRESOLVED}
    assert "::error title=T48 audit trigger::barrido bloqueado: REQUEST_STATE_UNRESOLVED" in out
    bodies = [d["body"] for e, d in fake.writes if e == "issues/1200/comments"]
    assert len(bodies) == 1 and "LF_T48_ALERT:BARRIDO:REQUEST_STATE_UNRESOLVED:" in bodies[0]


def test_dry_run_warns_but_never_writes(route, capsys):
    route.states.update({"req-1": True, "req-2": UNRESOLVED})
    exit_code, fake = route.run("--dry-run")
    out = capsys.readouterr().out
    assert exit_code == 3 and "::warning title=T48 audit trigger::req-2" in out
    assert fake.writes == []


def test_alert_failure_turns_the_job_red(route, capsys):
    route.states.update({"req-1": True, "req-2": UNRESOLVED})
    exit_code, _fake = route.run(fake=FakeGitHub(fail_alert=True))
    out = capsys.readouterr().out
    assert exit_code == 1
    assert "::error title=T48 audit trigger::alerta al owner no publicada: AUDIT_TRIGGER_GITHUB_FAILED" in out
    assert _status(out)["status"] == "AUDIT_TRIGGER_DONE_WITH_SKIPS"


def test_alert_creates_issue_once_and_comments_once_per_day(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(rt, "gh", fake)
    entries = [("req-2", "REQUEST_STATE_UNRESOLVED:OTHER")]
    assert len(rt.alert_owner("o/r", entries, today="2026-12-03")) == 1
    assert rt.alert_owner("o/r", entries, today="2026-12-03") == []
    assert len(rt.alert_owner("o/r", entries, today="2026-12-04")) == 1
    assert rt.alert_owner("o/r", [("BARRIDO", "x; rm"), ("bad slug!", "CODE")], today="2026-12-04") == [
        "<!-- LF_T48_ALERT:BARRIDO:UNCLASSIFIED:2026-12-04 -->",
        "<!-- LF_T48_ALERT:UNCLASSIFIED:CODE:2026-12-04 -->"]
    created = [d for e, d in fake.writes if e == "issues"]
    assert created == [{"title": rt.ALERT_TITLE, "body": rt.ALERT_BODY}]


# CHG-0785: the bot publication body passes the unchanged require_audit_pr guard.
PUBLISH_SUMMARY = {"rules": 1, "security": 10, "findings": 0, "confirmed": 0}


@pytest.mark.parametrize("rehearsal", [False, True])
def test_bot_publication_passes_the_unchanged_guard(historical_route, rehearsal):
    from pilot.audit import audit_lifecycle as al
    from pilot.audit import auditor_job as aj
    r = historical_route
    r.state["issue"] = "closed"
    r.pr["body"] = aj.pr_body("req-9", 901, PUBLISH_SUMMARY, rehearsal)
    assert al.require_audit_pr(r.pr, r.api, root=r.root)[0] == "req-9"


@pytest.mark.parametrize("fault", ["other_author", "other_branch", "feature_branch", "other_body", "outside_scope"])
def test_bot_publication_guard_rejects(historical_route, fault):
    from pilot.audit import audit_lifecycle as al
    from pilot.audit import auditor_job as aj
    from pilot.orchestrator import request_lifecycle as life
    r = historical_route
    r.state["issue"] = "closed"
    r.pr["body"] = aj.pr_body("req-9", 901, PUBLISH_SUMMARY, True)
    if fault == "other_author":
        r.pr["user"] = {"login": "paulozterra"}
    elif fault == "other_branch":
        r.pr["head"]["ref"] = "audit-req-10"
    elif fault == "feature_branch":
        r.pr["head"]["ref"] = "feature-x"
    elif fault == "other_body":
        r.pr["body"] = "Auditoría del pedido `req-9` (issue #901). " + aj.REHEARSAL_LINE
    else:
        r.files.append({"filename": "pilot/runs/req-9/state.json", "status": "added", "sha": "e"*40})
        r.pr["changed_files"] = len(r.files)
    with pytest.raises(life.RequestStateError):
        al.require_audit_pr(r.pr, r.api, root=r.root)
