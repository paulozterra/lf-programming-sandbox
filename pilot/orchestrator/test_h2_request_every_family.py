"""CHG-0820: H2 resolves the request of a bot PR for every bot branch family
from its governed source, offline.

Found on 06/12/2026: the T20 exhaustion of #1118 (lf/native-integration/,
watchdog 47601756800) ended in T20_RETRY_ISSUE_UNMAPPED because the notifier
only read pilot/runs/req-N/ filenames, which integration PRs do not change.
The committed chain plans here live in a temporary requests root, never in
the live checkout.
"""
from __future__ import annotations

import base64
import json

import pytest

from pilot import request_failure_notify as notify
from pilot.orchestrator.test_t20_bot_ci_retry import BOT, REPO, SHA, ci, details
from pilot.orchestrator.test_h2_bot_ci_signal import StateAPI

TASK = "req901contract"
LOT = "SOL-C901"
REGISTRY = "pilot/registry/implemented.json"


def plans(tmp_path, monkeypatch, rows):
    """rows: {slug: [(task_name, lot_id), ...]} committed as chain plans."""
    root = tmp_path / "runs"
    for slug, bindings in rows.items():
        (root / slug).mkdir(parents=True)
        (root / slug / "chain_plan.json").write_text(json.dumps({
            "request_id": slug,
            "bindings": [{"task_name": task, "lot_id": lot} for task, lot in bindings]}),
            encoding="utf-8")
    monkeypatch.setattr(notify, "storage_path",
                        lambda kind, *parts, root=None: tmp_path / "runs")


def encoded(entries):
    raw = json.dumps({"schema_version": "x", "entries": entries}).encode()
    return {"content": base64.b64encode(raw).decode()}


OLD_ENTRY = {"request": "req-900", "lot": "SOL-900", "merge_sha": "1" * 40}
NEW_ENTRY = {"request": "req-901", "lot": LOT, "merge_sha": "2" * 40}


class FamilyAPI(StateAPI):
    """T20 already spent on HEAD SHA of bot PR #901 for any branch family."""

    def __init__(self, branch, files, *, head_entries=(OLD_ENTRY, NEW_ENTRY), **kw):
        super().__init__(**kw)
        self.branch, self.files, self.head_entries = branch, files, list(head_entries)

    def api(self, method, path, body=None):
        if method == "GET" and path.startswith("/pulls?state=open&head="):
            assert path.endswith(self.branch + "&per_page=100")
            return [details(branch=self.branch)]
        if method == "GET" and path == f"/actions/workflows/ci.yml/runs?head_sha={SHA}&per_page=100":
            rows = [ci(branch=self.branch), ci(201, event="workflow_dispatch", branch=self.branch)]
            return {"workflow_runs": rows, "total_count": 2}
        if method == "GET" and path == "/pulls/901/files?per_page=100":
            return [{"filename": name} for name in self.files]
        if method == "GET" and path == f"/contents/{REGISTRY}?ref={SHA}":
            return encoded(self.head_entries)
        if method == "GET" and path == f"/contents/{REGISTRY}?ref=main":
            return encoded([OLD_ENTRY])
        return super().api(method, path, body)


def second(branch):
    return ci(201, event="workflow_dispatch", branch=branch)


APP = ["apps/time-service/src/main/java/sbx/Contract.java"]
FAMILIES = [
    ("request", "lf/request/req-901", ["pilot/runs/req-901/request.md"]),
    ("generated-t7", "lf/generated-t7/aabbccddeeff-req-901", ["pilot/runs/req-901/state.json"]),
    ("integration", f"lf/native-integration/{TASK}-run-47601222845", APP),
    ("registration", f"lf/native-registration/{TASK}-aabbccddeeff", APP),
    ("registration envelope", f"lf/native-registration/envelope-{TASK}-aabbccddeeff", APP),
    ("registration pack", f"lf/native-registration/pack-{TASK}-aabbccddeeff", APP),
    ("registration plan", f"lf/native-registration/plan-{TASK}-aabbccddeeff", APP),
    ("registration route-python", f"lf/native-registration/route-python-{TASK}-aabbccddeeff", APP),
    ("exam", f"lf/exam/{TASK}", ["pilot/holdouts/req901contract.enc"]),
    ("exam-retire", f"lf/exam-retire/{TASK}-aabbccddeeff", ["pilot/holdouts/req901contract.enc"]),
    ("implemented-registry", "lf/implemented-registry/aabbccddeeff", [REGISTRY]),
]


@pytest.mark.parametrize("family,branch,files", FAMILIES, ids=[f[0] for f in FAMILIES])
def test_every_bot_family_reaches_its_request_with_the_h2_state(tmp_path, monkeypatch,
                                                                family, branch, files):
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)], "req-900": [("req900data", "SOL-900")]})
    api = FamilyAPI(branch, files)
    result = notify.notify_t20_retry_exhaustion(api, second(branch))
    assert result.startswith("T20_RETRY_EXHAUSTION_"), result
    assert result != "T20_RETRY_EXHAUSTION_ALREADY_NOTIFIED"
    assert len(api.comments) == 1
    body = api.comments[0]["body"]
    assert f"<!-- LF_T20_CI_RETRY_EXHAUSTED:901:{SHA} -->" in body
    assert "PEDIDO_CI_BOT_EN_RECUPERACION" in body or "PEDIDO_CI_BOT_TRABADO" in body
    # The same resolver serves the first-failure notice (CHG-0810).
    first = {"path": ".github/workflows/ci.yml", "conclusion": "failure",
             "head_branch": branch, "head_sha": SHA}

    class Listed(FamilyAPI):
        def api(self, method, path, body=None):
            if path.startswith("/pulls?state=all&head="):
                return [{**details(branch=branch), "user": {"login": BOT}}]
            return super().api(method, path, body)
    assert notify.generated_ci_issue(Listed(branch, files), first) == 901


def test_the_1118_shape_is_now_mapped_and_shows_recovery(tmp_path, monkeypatch):
    """#1118: integration PR, product files only, H1 still able to update."""
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)]})
    branch = f"lf/native-integration/{TASK}-run-47600051175"
    api = FamilyAPI(branch, APP + ["apps/time-service/src/main/resources/db/migration/V2__x.sql"])
    assert notify.notify_t20_retry_exhaustion(api, second(branch)) == "T20_RETRY_EXHAUSTION_NOTIFIED"
    assert "PEDIDO_CI_BOT_EN_RECUPERACION" in api.comments[0]["body"]
    assert api.labels == []


@pytest.mark.parametrize("rows", [
    {},                                                            # task in no plan
    {"req-901": [(TASK, LOT)], "req-902": [(TASK, "SOL-X")]},       # task in two plans
], ids=["unbound-task", "ambiguous-task"])
def test_a_task_without_exactly_one_request_stays_unmapped(tmp_path, monkeypatch, rows):
    plans(tmp_path, monkeypatch, rows)
    branch = f"lf/native-integration/{TASK}-run-1"
    api = FamilyAPI(branch, APP)
    assert notify.notify_t20_retry_exhaustion(api, second(branch)) == "T20_RETRY_ISSUE_UNMAPPED"
    assert api.comments == []


def test_a_numbered_task_maps_like_the_chain_plan_lookup(tmp_path, monkeypatch):
    """req1095contrato2 style: a registered task plus a numeric suffix."""
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)]})
    branch = f"lf/native-integration/{TASK}2-run-1"
    api = FamilyAPI(branch, APP)
    assert notify.notify_t20_retry_exhaustion(api, second(branch)).startswith("T20_RETRY_EXHAUSTION_")


def test_governed_and_filename_sources_must_agree(tmp_path, monkeypatch):
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)]})
    branch = f"lf/native-integration/{TASK}-run-1"
    api = FamilyAPI(branch, APP + ["pilot/runs/req-902/state.json"])
    assert notify.notify_t20_retry_exhaustion(api, second(branch)) == "T20_RETRY_ISSUE_UNMAPPED"
    assert api.comments == []


def test_filename_mapping_is_kept_when_the_branch_has_no_governed_answer(tmp_path, monkeypatch):
    """Rule 8: what CHG-0810 mapped by filenames still maps."""
    plans(tmp_path, monkeypatch, {})
    branch = f"lf/native-registration/{TASK}-aabbccddeeff"
    api = FamilyAPI(branch, ["pilot/runs/req-901/proposal_requests/x.json"])
    assert notify.notify_t20_retry_exhaustion(api, second(branch)).startswith("T20_RETRY_EXHAUSTION_")


@pytest.mark.parametrize("head_entries", [
    [OLD_ENTRY],                                                          # adds nothing
    [OLD_ENTRY, NEW_ENTRY, {"request": "req-900", "lot": "SOL-900", "merge_sha": "3" * 40}],
    [OLD_ENTRY, {**NEW_ENTRY, "lot": "SOL-NOT-IN-PLAN"}],
    [OLD_ENTRY, {**NEW_ENTRY, "request": "../req-901"}],
], ids=["no-new-entry", "two-requests", "lot-not-in-plan", "bad-slug"])
def test_registry_mapping_fails_closed(tmp_path, monkeypatch, head_entries):
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)], "req-900": [("req900data", "SOL-900")]})
    branch = "lf/implemented-registry/aabbccddeeff"
    api = FamilyAPI(branch, [REGISTRY], head_entries=head_entries)
    assert notify.notify_t20_retry_exhaustion(api, second(branch)) == "T20_RETRY_ISSUE_UNMAPPED"


def test_registry_contents_are_read_only_for_a_registry_only_pr(tmp_path, monkeypatch):
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)]})
    branch = "lf/implemented-registry/aabbccddeeff"
    api = FamilyAPI(branch, [REGISTRY, "pilot/orchestrator/x.py"])
    assert notify.notify_t20_retry_exhaustion(api, second(branch)) == "T20_RETRY_ISSUE_UNMAPPED"
    assert not any("/contents/pilot/registry/" in call[1] for call in api.calls)


def test_unknown_branch_family_is_never_guessed(tmp_path, monkeypatch):
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)]})
    for branch in (f"lf/evidence/{TASK}-aabbccddeeff", f"lf/native-proposal/{TASK}-x",
                   f"lf/native-registration/other-{TASK}-aabbccddeeff"):
        assert notify.bot_branch_request(FamilyAPI(branch, APP), branch, 901, SHA) is None


def test_the_stuck_signal_still_needs_the_family_rules(tmp_path, monkeypatch):
    """A family never updated from main is stuck right after T20 (CHG-0810)."""
    plans(tmp_path, monkeypatch, {"req-901": [(TASK, LOT)]})
    branch = f"lf/exam/{TASK}"
    api = FamilyAPI(branch, ["pilot/holdouts/req901contract.enc"])
    assert notify.notify_t20_retry_exhaustion(api, second(branch)) == "T20_RETRY_EXHAUSTION_STUCK_NOTIFIED"
    assert "FAMILIA_SIN_ACTUALIZACION" in api.comments[0]["body"]
    assert api.labels == [{"labels": ["lf-request-blocked"]}]
