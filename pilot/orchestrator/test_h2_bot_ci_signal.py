"""CHG-0810 (H2): a red CI of a bot PR tied to a request gives one visible
signal per (PR, HEAD) and state, offline."""
from __future__ import annotations

from pathlib import Path

import pytest

from pilot import request_failure_notify as notify
from pilot.orchestrator.bot_main_update import BOT_EMAIL
from pilot.orchestrator.test_t20_bot_ci_retry import API, BOT, REPO, SHA, ci

ROOT = Path(__file__).resolve().parents[2]
MAIN = "d" * 40


class StateAPI(API):
    """T20 spent for HEAD SHA of PR #901 (native registration, updatable)."""

    def __init__(self, *, behind=2, email=BOT_EMAIL, ledger=(), main=MAIN, broken=False):
        super().__init__()
        self.behind, self.email, self.main, self.broken = behind, email, main, broken
        self.ledger = [{"user": {"login": BOT},
                        "body": f"<!-- LF_T20_MAIN_UPDATE:901:{old}:{tried}:1 -->"}
                       for old, tried in ledger]
        self.labels = []

    def api(self, method, path, body=None):
        if method == "GET" and path == "/commits/main":
            if self.broken:
                raise ValueError("boom")
            return {"sha": self.main}
        if method == "GET" and path == f"/compare/{self.main}...{SHA}":
            return {"behind_by": self.behind, "commits": [
                {"commit": {"author": {"email": self.email}, "committer": {"email": BOT_EMAIL}}}]}
        if method == "POST" and path == "/issues/901/labels":
            self.labels.append(body)
            return {}
        return super().api(method, path, body)

    def pages(self, path):
        rows = super().pages(path)
        return rows + self.ledger if path == "/issues/901/comments" else rows


SECOND = ci(201, event="workflow_dispatch")


def test_t20_spent_but_main_update_pending_is_in_recovery_without_label():
    api = StateAPI()
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_NOTIFIED"
    assert api.labels == [] and len(api.comments) == 1
    assert "PEDIDO_CI_BOT_EN_RECUPERACION" in api.comments[0]["body"]
    assert "CI_RETRY_EXHAUSTED" in api.comments[0]["body"]          # rule 8: kept
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_ALREADY_NOTIFIED"
    assert len(api.comments) == 1


@pytest.mark.parametrize("world,reason", [
    (dict(behind=0), "MAIN_SIN_CAMBIOS"),
    (dict(email="someone@example.com"), "COMMITS_NO_BOT"),
    (dict(ledger=[("1" * 40, MAIN)]), "MAIN_YA_PROBADO"),
    (dict(ledger=[("1" * 40, "2" * 40), ("3" * 40, "4" * 40), ("5" * 40, "6" * 40)]),
     "ACTUALIZACIONES_AGOTADAS"),
])
def test_nothing_automatic_left_is_stuck_with_label_once(world, reason):
    api = StateAPI(**world)
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_STUCK_NOTIFIED"
    assert api.labels == [{"labels": ["lf-request-blocked"]}]
    body = api.comments[0]["body"]
    assert "PEDIDO_CI_BOT_TRABADO" in body and reason in body
    assert f"<!-- LF_BOT_CI_STUCK:901:{SHA} -->" in body
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_ALREADY_NOTIFIED"
    assert len(api.comments) == 1 and len(api.labels) == 1


def test_recovery_that_later_becomes_stuck_adds_one_stuck_notice():
    api = StateAPI()
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_NOTIFIED"
    # The update was tried with this main and the HEAD did not change.
    api.ledger.append({"user": {"login": BOT},
                       "body": f"<!-- LF_T20_MAIN_UPDATE:901:{SHA}:{MAIN}:201 -->"})
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_STUCK_NOTIFIED"
    assert len(api.comments) == 2 and len(api.labels) == 1
    assert "MAIN_YA_PROBADO" in api.comments[1]["body"]
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_ALREADY_NOTIFIED"


def test_doubt_keeps_the_historical_notice_without_label():
    api = StateAPI(broken=True)
    assert notify.notify_t20_retry_exhaustion(api, SECOND) == "T20_RETRY_EXHAUSTION_NOTIFIED"
    assert api.labels == []
    assert "no determinado" in api.comments[0]["body"]


def test_family_that_is_never_updated_is_stuck_after_t20():
    assert notify.main_update_blocked(StateAPI(), 901, SHA, "lf/generated-t7/" + "a" * 12, []) \
        == "FAMILIA_SIN_ACTUALIZACION"
    assert notify.main_update_blocked(StateAPI(), 901, SHA, "lf/exam/req901backend1", []) \
        == "FAMILIA_SIN_ACTUALIZACION"


def test_watchdog_waits_for_the_source_run_to_complete_bounded():
    states = iter(["queued", "in_progress", "completed"])

    class Runs:
        def api(self, method, path, body=None):
            return {"id": 7, "status": next(states), "conclusion": "failure"}
    now = [0.0]
    sleeps = []
    run = notify.await_source_completion(Runs(), 7, sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)),
                                         clock=lambda: now[0])
    assert run["status"] == "completed" and sleeps == [10, 10]

    class Never:
        def api(self, method, path, body=None):
            return {"id": 7, "status": "in_progress"}
    now[0] = 0.0
    run = notify.await_source_completion(Never(), 7, wait=30, sleep=lambda s: now.__setitem__(0, now[0] + s),
                                         clock=lambda: now[0])
    assert run["status"] == "in_progress"          # bounded: then notified as before


@pytest.mark.parametrize("branch,files,task_map,expected", [
    ("lf/exam/req901backend1", [], {"req901backend1": {"req-901"}}, 901),
    ("lf/exam-retire/req901backend1-" + "a" * 12, [], {"req901backend1": {"req-901"}}, 901),
    ("lf/implemented-registry/" + "a" * 12, ["pilot/runs/req-901/implemented.json"], {}, 901),
    ("lf/implemented-registry/" + "a" * 12, ["pilot/orchestrator/registry.json"], {}, None),
    ("lf/exam/req901backend1", [], {"req901backend1": {"req-901", "req-902"}}, None),
])
def test_every_bot_family_maps_its_failed_ci_to_the_request(monkeypatch, branch, files,
                                                           task_map, expected):
    monkeypatch.setattr(notify, "request_for_task", lambda task: task_map.get(task, set()))

    class Api:
        def api(self, method, path, body=None):
            if path.startswith("/pulls?state=all&head="):
                return [{"number": 55, "user": {"login": BOT},
                         "head": {"ref": branch, "sha": SHA, "repo": {"full_name": REPO}}}]
            if path == "/pulls/55/files?per_page=100":
                return [{"filename": f} for f in files]
            raise AssertionError(path)
    run = {"path": ".github/workflows/ci.yml", "conclusion": "failure",
           "head_branch": branch, "head_sha": SHA}
    assert notify.generated_ci_issue(Api(), run) == expected


def test_ci_wakes_the_watchdog_only_for_failed_dispatched_runs():
    import yaml
    text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(text)["jobs"]
    wake = jobs["wake-route-watchdog"]
    # Every other job: it runs last, so the source run is complete (or about
    # to be) when the watchdog reads it. Rehearsal: with only the verdict jobs,
    # examiner-canary kept the run open 4 min and main's watchdog read it as
    # RUTA_SOURCE_NOT_FAILED.
    assert sorted(wake["needs"]) == sorted(j for j in jobs if j != "wake-route-watchdog")
    assert "github.event_name == 'workflow_dispatch'" in wake["if"]
    assert "always()" in wake["if"] and "failure" in wake["if"]
    assert wake["permissions"] == {"actions": "write"}
    step = wake["steps"][0]
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "request-failure-watchdog.yml" in step["run"] and "--ref main" in step["run"]
    assert 'source_run_id="$GITHUB_RUN_ID"' in step["run"]
    assert "secrets." not in str(wake)


def test_the_real_client_reaches_the_compare_and_still_refuses_other_dot_paths(monkeypatch):
    """Found by the CHG-0810 rehearsal: Github.api refused every '..' path,
    so main_update_blocked was always UNKNOWN in production."""
    import io
    seen = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False
    monkeypatch.setattr(notify.urllib.request, "urlopen",
                        lambda req, timeout: seen.append(req.full_url) or Response(b'{"behind_by": 1}'))
    client = notify.Github("token", read_token="read")
    assert client.api("GET", f"/compare/{MAIN}...{SHA}") == {"behind_by": 1}
    assert seen == [f"https://api.github.com/repos/{REPO}/compare/{MAIN}...{SHA}"]
    for bad in ("/contents/../secrets", f"/compare/{MAIN}...main", "/compare/a...b",
                f"/compare/{MAIN}...{SHA}/../x", f"/compare/{MAIN}..{SHA}"):
        with pytest.raises(ValueError, match="RUTA_NOTIFIER_INVALID_PATH"):
            client.api("GET", bad)
