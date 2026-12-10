"""CHG-0922: a later lot that implements again the same rule of the same
area replaces an earlier NO_DERIVABLE registry entry too, under CHG-0883's
conditions plus one: the later lot wrote again every file the earlier entry
registers. ATTESTED entries keep CHG-0883 exactly.

Hermetic: the temporary git history and synthetic registries of
test_t7_registry_supersede (no network, no gh, no database), and a fake
GitHub for the notifier.
- marked: NO_DERIVABLE + citation + same area + ancestor + all its files
  rewritten; T7 then picks the later entry instead of stopping;
- not marked (T7 still REUTILIZACION_INDETERMINADA): a file not rewritten,
  no citation, other area, a later NO_DERIVABLE entry, malformed files;
- a registry PR that only adds marks is attributed to the successor's
  request; when nothing can take it, its failed CI goes to a route alert.
"""
from __future__ import annotations

import base64
import copy
import json

import pytest

from pilot import request_failure_notify as notify
from pilot.orchestrator.implemented_registry import mark_superseded
from pilot.orchestrator.reuse_assessment import ReuseBlocked, assess, index, registry_entry
from pilot.orchestrator.test_t7_registry_supersede import (  # noqa: F401  (fixture)
    OBLIGATION, RULE, U, V, _correction, _entry, _registry, _reuse_report, history)


def _pair(root, older, newer, v, u_new, *, older_files=None, newer_files=None):
    """An earlier NO_DERIVABLE entry and the later ATTESTED one (live hashes)."""
    first = _entry("req-1", older, older_files if older_files is not None else [u_new])
    first.update(status="NO_DERIVABLE", reasons=["INTEGRATED_FILES_MISSING"])
    second = _entry("req-2", newer, newer_files if newer_files is not None else [v, u_new])
    return [first, second]


def test_no_derivable_entry_rewritten_in_full_is_replaced(history):
    root, older, v, u_new = history
    newer = _correction(root, older, _reuse_report(older))
    entries = _pair(root, older, newer, v, u_new)
    untouched = copy.deepcopy(entries[1])
    mark_superseded(root, entries)
    assert entries[0]["superseded_by"] == [{"merge_sha": newer, "rule_code": RULE}]
    assert entries[0]["status"] == "NO_DERIVABLE"            # only the mark is added
    assert entries[1] == untouched
    assert mark_superseded(root, copy.deepcopy(entries)) == entries   # idempotent
    out = assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)
    assert out["obligations"][0]["evidence"]["merge_sha"] == newer
    assert registry_entry(_registry(entries), OBLIGATION)["merge_sha"] == newer


@pytest.mark.parametrize("case", ["FILE_NOT_REWRITTEN", "NO_CITATION", "OTHER_AREA",
                                  "LATER_NO_DERIVABLE", "NO_FILES", "MALFORMED_FILES"])
def test_no_derivable_entry_without_every_condition_still_blocks(history, case):
    root, older, v, u_new = history
    newer = _correction(root, older, None if case == "NO_CITATION" else _reuse_report(older))
    if case == "FILE_NOT_REWRITTEN":
        entries = _pair(root, older, newer, v, u_new, older_files=[v, u_new], newer_files=[u_new])
    else:
        entries = _pair(root, older, newer, v, u_new)
    if case == "OTHER_AREA":
        entries[0]["area"] = "BACKEND"
    if case == "LATER_NO_DERIVABLE":
        entries[1]["status"] = "NO_DERIVABLE"
    if case == "NO_FILES":
        entries[0]["files"] = []
    if case == "MALFORMED_FILES":
        entries[0]["files"] = [u_new, u_new]
    before = copy.deepcopy(entries)
    assert mark_superseded(root, entries) == before
    if case in ("FILE_NOT_REWRITTEN", "NO_CITATION"):
        with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
            assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)
        assert registry_entry(_registry(entries), OBLIGATION) is None


def test_attested_entries_keep_chg0883_without_the_file_condition(history):
    root, older, v, u_new = history
    newer = _correction(root, older, _reuse_report(older))
    entries = _pair(root, older, newer, v, u_new, older_files=[v, u_new], newer_files=[u_new])
    entries[0].update(status="ATTESTED", reasons=[])
    mark_superseded(root, entries)
    assert entries[0]["superseded_by"] == [{"merge_sha": newer, "rule_code": RULE}]


class _RegistryApi:
    def __init__(self, blobs):
        self.blobs = blobs

    def api(self, method, path):
        ref = path.rsplit("?ref=", 1)[1]
        raw = json.dumps({"entries": self.blobs[ref]}).encode()
        return {"content": base64.b64encode(raw).decode()}


def test_registry_pr_with_only_new_marks_names_the_successor_request(monkeypatch):
    older = {**_entry("req-1", "1" * 40, []), "status": "NO_DERIVABLE"}
    newer = _entry("req-1226", "2" * 40, [])
    marked = {**older, "superseded_by": [{"merge_sha": "2" * 40, "rule_code": RULE}]}
    api = _RegistryApi({"main": [older, newer], "f" * 40: [marked, newer]})
    monkeypatch.setattr(notify, "_plan_lots", lambda slug: {"SOL-001"})
    assert notify.registry_request(api, "f" * 40) == 1226
    # A mark whose successor is not in the registry names nobody.
    api.blobs["f" * 40] = [{**older, "superseded_by": [{"merge_sha": "9" * 40,
                                                        "rule_code": RULE}]}, newer]
    assert notify.registry_request(api, "f" * 40) is None
    # A mark already on main attributes nothing new (unchanged registry).
    api.blobs = {"main": [marked, newer], "f" * 40: [marked, newer]}
    assert notify.registry_request(api, "f" * 40) is None


class _AlertApi:
    BRANCH = "lf/implemented-registry/" + "a" * 12
    SHA = "b" * 40

    def __init__(self, alert=None, comments=None):
        self.alert, self.comments, self.posts = alert, comments or [], []

    def api(self, method, path, body=None):
        if method == "GET" and path.startswith("/pulls?state=all&head=paulozterra:" + self.BRANCH):
            return [{"number": 77, "user": {"login": "github-actions[bot]"},
                     "head": {"ref": self.BRANCH, "sha": self.SHA,
                              "repo": {"full_name": notify.REPO}}}]
        if method == "POST":
            self.posts.append((path, body))
            return {"number": 500} if path == "/issues" else {}
        raise AssertionError((method, path))

    def pages(self, path):
        if path == "/issues?state=open":
            return [self.alert] if self.alert else []
        return self.comments


def _run(**over):
    return {"id": 4242, "path": ".github/workflows/ci.yml", "conclusion": "failure",
            "head_branch": _AlertApi.BRANCH, "head_sha": _AlertApi.SHA, **over}


def test_unattributed_registry_ci_failure_goes_to_one_route_alert():
    api = _AlertApi()
    assert notify.notify_registry_unattributed(api, _run()) == "RUTA_REGISTRY_ALERT_NOTIFIED"
    assert [p for p, _ in api.posts] == ["/issues", "/issues/500/comments"]
    body = api.posts[1][1]["body"]
    assert "<!-- LF_REGISTRY_CI_UNATTRIBUTED:4242 -->" in body and "REGISTRO_SIN_PEDIDO" in body
    assert "PR #77" in body
    # The existing alert issue is reused, once per run.
    alert = {"number": 600, "title": notify.REGISTRY_ALERT_TITLE}
    api = _AlertApi(alert=alert)
    assert notify.notify_registry_unattributed(api, _run()) == "RUTA_REGISTRY_ALERT_NOTIFIED"
    assert [p for p, _ in api.posts] == ["/issues/600/comments"]
    api = _AlertApi(alert=alert, comments=[{"body": "<!-- LF_REGISTRY_CI_UNATTRIBUTED:4242 -->"}])
    assert (notify.notify_registry_unattributed(api, _run())
            == "RUTA_REGISTRY_ALERT_ALREADY_NOTIFIED")
    assert api.posts == []


@pytest.mark.parametrize("over", [
    {"head_branch": "lf/generated-t7/" + "a" * 12},
    {"conclusion": "success"},
    {"path": ".github/workflows/chain-lots.yml"},
    {"head_sha": "c" * 40},                      # not the bot PR's head
])
def test_route_alert_is_only_for_a_failed_bot_registry_pr(over):
    api = _AlertApi()
    assert notify.notify_registry_unattributed(api, _run(**over)) == "RUTA_NOT_REGISTRY_PR"
    assert api.posts == []


@pytest.mark.parametrize("outcome", ["RUTA_NO_ISSUE_ASSOCIATION", "RUTA_ISSUE_NOT_OPEN"])
def test_check_run_falls_back_to_the_route_alert(monkeypatch, outcome):
    monkeypatch.setattr(notify, "notify_t20_retry_exhaustion", lambda api, run: "T20_NOT_RETRY_EXHAUSTION")
    monkeypatch.setattr(notify, "emit", lambda api, run, jobs: outcome)
    monkeypatch.setattr(notify, "notify_registry_unattributed",
                        lambda api, run: "RUTA_REGISTRY_ALERT_NOTIFIED")

    class Api:
        def api(self, method, path):
            if "/actions/workflows/ci.yml/runs" in path:
                return {"total_count": 1, "workflow_runs": [{
                    "id": 4242, "head_branch": _AlertApi.BRANCH, "head_sha": _AlertApi.SHA,
                    "event": "pull_request", "status": "completed", "conclusion": "failure",
                    "path": ".github/workflows/ci.yml", "created_at": "2026-12-10T00:00:00Z"}]}
            return {"jobs": []}

    run = {**_run(), "name": "ci", "status": "completed"}
    assert notify.check_run(Api(), run) == "RUTA_REGISTRY_ALERT_NOTIFIED"
