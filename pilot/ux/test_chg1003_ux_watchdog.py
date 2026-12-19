"""CHG-1003: the UX routine's silence alert, against a fake GitHub API."""
from __future__ import annotations

import datetime as dt

from pilot.ux import ux_request, ux_watchdog

NOW = dt.datetime(2026, 12, 17, 12, 0, tzinfo=dt.timezone.utc)
BOT = {"login": "github-actions[bot]"}


def _issue(number, hours, labels=(), fixture="sbx_saly_login", user=BOT, requests=("req-2010",)):
    created = (NOW - dt.timedelta(hours=hours)).isoformat().replace("+00:00", "Z")
    return {"number": number, "title": "UX_REQUEST: " + fixture, "user": user, "created_at": created,
            "labels": [{"name": "ux-request"}] + [{"name": n} for n in labels],
            "body": "\n".join(f"- Pedido: `{r}`" for r in requests) + "\n- Ficha: `" + fixture + "`"}


class FakeGitHub:
    def __init__(self, issues, heads=(), request_state="open"):
        self.issues, self.heads, self.request_state = issues, heads, request_state
        self.comments: dict[int, list] = {}

    def __call__(self, args, payload=None):
        path = args[-1]
        if args[:2] == ["-X", "POST"]:
            number = int(path.split("/")[-2])
            self.comments.setdefault(number, []).append({"body": payload["body"], "user": BOT})
            return {}
        if "issues?state=open" in path:
            return [self.issues]
        if "pulls?state=open" in path:
            return [[{"head": {"ref": h, "repo": {"full_name": "o/r"}}} for h in self.heads]]
        if "/comments?" in path:
            return [self.comments.get(int(path.split("/")[-2]), [])]
        return {"number": int(path.rsplit("/", 1)[-1]), "state": self.request_state}


def test_a_silent_request_is_alerted_once_on_both_issues():
    gh = FakeGitHub([_issue(3001, 7)])
    assert ux_watchdog.sweep("o/r", NOW, gh) == ["3001:UX_RUTINA_SIN_RESPUESTA"]
    assert ux_watchdog.sweep("o/r", NOW, gh) == ["3001:UX_RUTINA_SIN_RESPUESTA"]
    assert sorted(gh.comments) == [2010, 3001]
    assert all(len(rows) == 1 for rows in gh.comments.values())
    assert "UX_RUTINA_SIN_RESPUESTA" in gh.comments[2010][0]["body"]


def test_an_answer_or_a_recent_request_is_not_an_alert():
    cases = [_issue(3002, 2), _issue(3003, 9, labels=("ux-working",)), _issue(3004, 9, labels=("ux-blocked",)),
             _issue(3005, 9, fixture="sbx_b2b_login"), _issue(3006, 9, user={"login": "someone"})]
    gh = FakeGitHub(cases, heads=("lf/ux/sbx_b2b_login",))
    assert ux_watchdog.sweep("o/r", NOW, gh) == [f"{n}:UX_WATCHDOG_OK" for n in range(3002, 3007)]
    assert gh.comments == {}


def test_a_closed_request_issue_gets_nothing_and_no_queue_is_quiet():
    gh = FakeGitHub([_issue(3007, 8)], request_state="closed")
    ux_watchdog.sweep("o/r", NOW, gh)
    assert sorted(gh.comments) == [3007]
    assert ux_watchdog.sweep("o/r", NOW, FakeGitHub([])) == ["UX_WATCHDOG_NONE"]


def test_the_threshold_is_the_configured_one():
    assert ux_request.config()["routine_silence_alert_hours"] == 6
    cfg = ux_request.config()
    assert ux_watchdog.silent(_issue(3008, 5.9), set(), NOW, cfg) is None
    assert ux_watchdog.silent(_issue(3008, 6.1), set(), NOW, cfg) == "sbx_saly_login"


class Counting(FakeGitHub):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.reads: list[str] = []

    def __call__(self, args, payload=None):
        if args[:2] != ["-X", "POST"]:
            self.reads.append(args[-1])
        return super().__call__(args, payload)


def test_chg1012_a_sealed_alert_is_one_comment_page_per_run():
    gh = Counting([_issue(3009, 7, requests=("req-2010", "req-2011"))])
    ux_watchdog.sweep("o/r", NOW, gh)
    assert sorted(gh.comments) == [2010, 2011, 3009]
    first = list(gh.reads)
    gh.reads.clear()
    assert ux_watchdog.sweep("o/r", NOW, gh) == ["3009:UX_RUTINA_SIN_RESPUESTA"]
    # Issue lists (ux-request and, since CHG-1072, ux-review), open PRs and the UX
    # issue's own comments: no request is read again.
    assert len(gh.reads) == 4 and len(first) == 8
    assert all(len(rows) == 1 for rows in gh.comments.values())
    assert "_COVERED:3009:2010,2011" in gh.comments[3009][0]["body"]


def test_chg1012_a_request_named_after_the_alert_still_gets_it():
    issue = _issue(3010, 7)
    gh = FakeGitHub([issue])
    ux_watchdog.sweep("o/r", NOW, gh)
    issue["body"] += "\n- Pedido: `req-2012`"
    ux_watchdog.sweep("o/r", NOW, gh)
    assert sorted(gh.comments) == [2010, 2012, 3010]
    assert all(len(rows) == 1 for rows in gh.comments.values())


def test_chg1012_no_candidate_no_pr_listing():
    gh = Counting([_issue(3011, 2), _issue(3012, 9, labels=("ux-working",))])
    ux_watchdog.sweep("o/r", NOW, gh)
    assert not any("pulls?state=open" in r for r in gh.reads)


def test_chg1012_main_prints_api_calls(monkeypatch, capsys):
    gh = FakeGitHub([_issue(3013, 7)])
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(ux_watchdog, "_gh", gh)
    assert ux_watchdog.main(["--sweep"]) == 0
    assert "API_CALLS:UX_WATCHDOG:" in capsys.readouterr().out
