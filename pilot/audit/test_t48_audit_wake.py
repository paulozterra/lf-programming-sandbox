"""CHG-0860: the CP3.6 sweep wakes T48 for a closed request without an
audit-request issue; one dispatch per main, never a duplicate of T9's.

Offline: a typed double replaces rt.gh and the lifecycle reader.
"""
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
rt = importlib.import_module("request_trigger")

HEAD = "b" * 40
TITLE = f"T48 audit request sweep {HEAD}"
NOT_FINALIZED = "AUDIT_REQUEST_NOT_FINALIZED"


class FakeGitHub:
    """Records every write; fails on any call it does not know."""

    def __init__(self, issues=(), runs=(), runs_payload=None):
        self.issues = list(issues)
        self.runs = list(runs)
        self.runs_payload = runs_payload
        self.writes = []

    def __call__(self, *args, data=None):
        endpoint = args[0].removeprefix("repos/o/r/")
        if data is not None:
            self.writes.append((endpoint, data))
            if endpoint == "actions/workflows/audit-request.yml/dispatches":
                return ""
            pytest.fail("unexpected GitHub side effect " + endpoint)
        if endpoint.startswith("issues?labels=audit-request&state=all"):
            return json.dumps(self.issues)
        if endpoint.startswith("actions/workflows/audit-request.yml/runs?event=workflow_dispatch"):
            payload = self.runs_payload if self.runs_payload is not None else {
                "workflow_runs": [{"display_title": t} for t in self.runs]}
            return json.dumps(payload)
        pytest.fail("unexpected GitHub read " + endpoint)


@pytest.fixture
def route(tmp_path, monkeypatch):
    states, calls = {}, []

    def require(request, _api, *, root):
        calls.append(request)
        if states[request] is True:
            return None
        raise rt.RequestStateError(states[request])

    def plans():
        lots = {"lots": [{"id": "A"}]}
        return [(req, lots, {}, {"A": {"merge_sha": "a" * 40}}) for req in states]

    config = {"audit": {"enabled": True, "trigger": "REQUEST_CLOSED", "since_commit": None}}
    monkeypatch.setattr(rt, "require_finalized_audit", require)
    monkeypatch.setitem(sys.modules, "chain_lots", SimpleNamespace(
        plans=plans, check_main=lambda: HEAD, first_parent_merges=lambda *_a, **_k: [],
        completed_lots=lambda _lots, bindings, _history: bindings))
    monkeypatch.setattr(rt.bi, "closing_merge", lambda shas, _root: shas[0])
    monkeypatch.setattr(rt, "storage_path", lambda _kind, req, root=None: tmp_path / "pilot/runs" / req)
    monkeypatch.setattr(rt, "load", lambda *_: config)

    def wake(fake):
        monkeypatch.setattr(rt, "gh", fake)
        return rt.wake("lf", "o/r", root=tmp_path)

    return SimpleNamespace(states=states, calls=calls, config=config, wake=wake, root=tmp_path)


def issue(request):
    return {"number": 900, "state": "closed", "body": f"<!-- audit-request:{request} -->\n..."}


def test_closed_request_without_issue_dispatches_one_t48_sweep(route):
    route.states.update({"req-1095": True})
    fake = FakeGitHub(runs=[f"T48 audit request sweep {'c' * 40}"])  # another main
    assert route.wake(fake) == {"status": "T48_WAKE_DISPATCHED", "requests": ["req-1095"]}
    assert fake.writes == [("actions/workflows/audit-request.yml/dispatches",
                            {"ref": "main", "inputs": {"project": "lf"}})]


def test_a_sweep_already_dispatched_for_this_main_is_not_repeated(route):
    # T9's dispatch after the close, or an earlier CP3.6 sweep on this main.
    route.states.update({"req-1095": True})
    fake = FakeGitHub(runs=[TITLE])
    assert route.wake(fake) == {"status": "T48_WAKE_ALREADY_DISPATCHED", "requests": ["req-1095"]}
    assert fake.writes == []


@pytest.mark.parametrize("where", ["issue", "audit_dir"])
def test_a_request_already_handled_costs_no_lifecycle_read(route, where):
    route.states.update({"req-1005": True})
    issues = []
    if where == "issue":
        issues = [issue("req-1005")]
    else:
        (route.root / "pilot/runs/req-1005/audit").mkdir(parents=True)
    fake = FakeGitHub(issues=issues)
    assert route.wake(fake) == {"status": "T48_WAKE_NOTHING_PENDING"}
    assert route.calls == [] and fake.writes == []


def test_an_open_request_wakes_nothing(route):
    route.states.update({"req-1200": NOT_FINALIZED})
    fake = FakeGitHub()
    assert route.wake(fake) == {"status": "T48_WAKE_NOTHING_PENDING"}
    assert route.calls == ["req-1200"] and fake.writes == []


def test_only_requests_without_issue_are_reported(route):
    route.states.update({"req-1005": True, "req-1095": True, "req-1200": NOT_FINALIZED})
    fake = FakeGitHub(issues=[issue("req-1005")])
    assert route.wake(fake)["requests"] == ["req-1095"]
    assert sorted(route.calls) == ["req-1095", "req-1200"]
    assert len(fake.writes) == 1


def test_disabled_audit_reads_nothing(route):
    route.config["audit"]["enabled"] = False
    route.states.update({"req-1095": True})
    fake = FakeGitHub()
    assert route.wake(fake) == {"status": "T48_WAKE_DISABLED"}
    assert route.calls == [] and fake.writes == []


def test_invalid_runs_listing_blocks_without_dispatch(route, monkeypatch, capsys):
    route.states.update({"req-1095": True})
    fake = FakeGitHub(runs_payload={"unexpected": True})
    monkeypatch.setattr(rt, "gh", fake)
    monkeypatch.setattr(sys, "argv", ["request_trigger", "--project", "lf", "--repository", "o/r", "--wake"])
    assert rt.main() == 1
    assert json.loads(capsys.readouterr().out.strip()) == {
        "status": "T48_WAKE_BLOCKED", "reason": "T48_WAKE_RUNS_INVALID"}
    assert fake.writes == []


@pytest.mark.parametrize("extra", [["--request", "req-1095"], ["--dry-run"]])
def test_wake_refuses_other_modes(monkeypatch, capsys, extra):
    monkeypatch.setattr(rt, "gh", lambda *a, **k: pytest.fail("no GitHub call"))
    monkeypatch.setattr(sys, "argv", ["request_trigger", "--project", "lf", "--repository", "o/r",
                                      "--wake", *extra])
    assert rt.main() == 1
    assert json.loads(capsys.readouterr().out.strip())["reason"] == "T48_WAKE_ARGUMENTS_INVALID"


def test_wake_title_is_the_dispatched_run_name_and_push_trigger_stays():
    workflow = yaml.safe_load((ROOT / ".github/workflows/audit-request.yml").read_text("utf-8"))
    run_name = workflow["run-name"]
    assert run_name.startswith("T48 audit request ${{ ")
    assert "github.event_name == 'workflow_dispatch' && format('sweep {0}', github.sha)" in run_name
    assert rt.WAKE_TITLE.format(head=HEAD) == TITLE
    on = workflow[True]  # YAML 1.1 reads the key `on` as True
    assert on["push"]["paths"] == ["pilot/runs/req-*/**", "pilot/audit/projects/**"]   # rule 8
    assert on["workflow_dispatch"]["inputs"]["project"]["default"] == "lf"


def test_cp36_sweep_wakes_t48_after_cp37():
    chain = yaml.safe_load((ROOT / ".github/workflows/chain-lots.yml").read_text("utf-8"))
    steps = chain["jobs"]["chain"]["steps"]
    names = [s.get("name", "") for s in steps]
    wake = steps[names.index("Wake T48 audit request for closed requests without one")]
    assert names.index(wake["name"]) == names.index(
        "Wake CP3.7 content refresh for stale H_REPORT drafts") + 1
    assert "request_trigger.py --project lf --wake" in wake["run"]
    assert wake["run"].endswith('|| echo "T48_WAKE_SKIPPED"')
    assert "always()" in wake["if"] and "inputs.sweep == true" in wake["if"]
    assert wake["env"]["GH_TOKEN"] == "${{ github.token }}"
