"""CHG-1227: a request blocked twice by the destination gate is still resumed.

No network and no token. ``saly`` is on only in an in-memory copy of the list.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot"))

from pilot.orchestrator import request_destination as rd  # noqa: E402
from pilot.orchestrator import t7_pending_reconcile as r1  # noqa: E402
from test_chg1219_request_destination import FakeGitHub, _failed_run, _notice, _sweep  # noqa: E402
from test_chg1224_destination_controls import (  # noqa: E402,F401
    LABEL, REPO, event, issue, saly_on, tree)

BLOCKED = ("lf-request-blocked",)
SELECTED = "requests/req-901/request.md"


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    slept = []
    monkeypatch.setattr(rd.time, "sleep", slept.append)
    return slept


def again(notice, at):
    return dict(notice, body=notice["body"] + f"\n<!-- LF_DESTINATION_BLOCK_AGAIN:{at} -->")


def blocked_file(tmp_path, code):
    path = tmp_path / "blocked.txt"
    path.write_text(f"req-901 {code}\n")
    return path


class Failing(FakeGitHub):
    """Fails the first ``times`` calls whose method and path match."""
    def __init__(self, times, method, words, *, after=False):
        super().__init__({901: issue()})
        self.times, self.method, self.words, self.after = times, method, words, after

    def __call__(self, args, payload=None):
        method = args[1] if args[0] == "-X" else "GET"
        hit = self.times and method == self.method and self.words in args[-1]
        if hit:
            self.times -= 1
            if self.after:                       # done in GitHub, the answer was lost
                super().__call__(args, payload)
            raise RuntimeError("DESTINATION_GATE_GITHUB_FAILED")
        return super().__call__(args, payload)


# ------------------------------------------------------------------ case 1

@pytest.mark.parametrize("code", [rd.UNREAD, rd.UNKNOWN])
def test_two_blocked_runs_are_both_forgiven(tmp_path, monkeypatch, code):
    runs = [_failed_run("2026-12-29T10:00:00Z"), dict(_failed_run("2026-12-29T11:00:00Z"), id=101)]
    first = _notice("2026-12-29T10:01:00Z", code)
    comments = [first]
    _sweep(tmp_path, monkeypatch, BLOCKED, runs, comments)
    assert r1.select(root=tmp_path) is None              # before: held for good
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: (
        [again(first, "2026-12-29T11:01:00Z")] if path.endswith("/comments") else []))
    assert r1.select(root=tmp_path) == SELECTED


def test_a_later_failure_of_another_kind_still_holds(tmp_path, monkeypatch):
    runs = [_failed_run("2026-12-29T10:00:00Z"), dict(_failed_run("2026-12-29T12:00:00Z"), id=101)]
    notice = again(_notice("2026-12-29T10:01:00Z"), "2026-12-29T11:01:00Z")
    _sweep(tmp_path, monkeypatch, BLOCKED, runs, [notice])
    assert r1.select(root=tmp_path) is None


@pytest.mark.parametrize("at", ["9999-99-99", "zzzz-12-29T11:01:00Z", "2026-12-29T11:01:00ZZ"])
def test_an_odd_time_is_ignored(at):
    notice = _notice("2026-12-29T10:01:00Z")
    assert rd.released_after([again(notice, at)], "req-901") == "2026-12-29T10:01:00Z"


def test_only_the_routes_own_notice_of_that_request_counts():
    notice = again(_notice("2026-12-29T10:01:00Z"), "2026-12-29T11:01:00Z")
    assert rd.released_after([notice], "req-901") == "2026-12-29T11:01:00Z"
    assert rd.released_after([notice], "req-902") == ""
    assert rd.released_after([dict(notice, user={"login": "paulozterra"})], "req-901") == ""


def test_the_second_block_refreshes_the_same_notice(tmp_path, capsys):
    gh, path = FakeGitHub({901: issue()}), blocked_file(tmp_path, rd.UNREAD)
    assert rd.t7_notice(path, gh=gh) == 0
    first = gh.comments["901"][0]["body"]
    assert first == rd.body("req-901", rd.UNREAD) and rd.AGAIN.search(first) is None
    for _ in range(2):
        assert rd.t7_notice(path, gh=gh) == 0
    only, = gh.comments["901"]
    assert only["body"].startswith(first) and len(rd.AGAIN.findall(only["body"])) == 1
    assert rd.STAMP.fullmatch(rd.AGAIN.search(only["body"]).group(1))
    assert "DESTINATION_NOTICE_REFRESHED:DESTINO_AUTOR_NO_COMPROBADO" in capsys.readouterr().out


def test_only_the_routes_own_notice_is_refreshed(tmp_path):
    bot, sign = "github-actions[bot]", rd.body("req-901", rd.UNREAD)
    rows = [(1, "paulozterra", sign), (2, bot, rd.body("req-901", rd.UNKNOWN)),
            (3, bot, rd.body("req-902", rd.UNREAD)), (4, bot, sign), (5, bot, "otro aviso de la ruta"),
            (6, "someone", "> " + sign), (7, "claude[bot]", sign)]
    gh = FakeGitHub({901: issue()}, {"901": [
        {"id": n, "user": {"login": login}, "body": text} for n, login, text in rows]})
    assert rd.t7_notice(blocked_file(tmp_path, rd.UNREAD), gh=gh) == 0
    assert [p[0].rsplit("/", 1)[1] for p in gh.posts] == ["4", "labels"]
    after = {c["id"]: c["body"] for c in gh.comments["901"]}
    assert len(after) == len(rows) and rd.AGAIN.search(after.pop(4))
    assert after == {n: text for n, _, text in rows if n != 4}     # the others, untouched


# ------------------------------------------------------------------ case 2

@pytest.mark.parametrize("where", ["/events", "/permission"])
@pytest.mark.parametrize("times, blocked", [(2, []), (3, ["req-901 DESTINO_AUTOR_NO_COMPROBADO"])])
def test_the_authors_reads_are_tried_three_times(tmp_path, saly_on, waits, where, times, blocked):
    root, left = tree(tmp_path, destination="saly"), [times]
    listing = tmp_path / "list.txt"
    listing.write_text("pilot/runs/req-901/request.md\n")

    def gh(args, payload=None):
        if where in args[-1] and left[0]:
            left[0] -= 1
            raise RuntimeError("DESTINATION_GATE_GITHUB_FAILED")
        if "/events" in args[-1]:
            return [[event()]]
        return {"permission": "admin"} if "/permission" in args[-1] else issue(LABEL)
    assert rd.t7_filter(listing, tmp_path / "b.txt", root=root, gh=gh) == blocked
    assert waits == [2, 5]


@pytest.mark.parametrize("method, words", [("GET", "/issues/901"), ("GET", "/comments"),
                                           ("POST", "/comments"), ("POST", "/labels")])
def test_the_notice_gets_through_two_failures(tmp_path, waits, method, words):
    gh = Failing(2, method, words)
    assert rd.t7_notice(blocked_file(tmp_path, rd.UNREAD), gh=gh) == 0
    assert len(gh.comments["901"]) == 1 and gh.posts[-1][0].endswith("/labels")
    assert gh.comments["901"][0]["body"] == rd.body("req-901", rd.UNREAD)   # happened once
    assert waits == [2, 5]


@pytest.mark.parametrize("method, words", [("PATCH", "/comments/"), ("POST", "/labels")])
def test_a_refresh_gets_through_two_failures_and_writes_once(tmp_path, capsys, method, words):
    gh, path = Failing(0, method, words), blocked_file(tmp_path, rd.UNREAD)
    assert rd.t7_notice(path, gh=gh) == 0
    gh.times, gh.posts = 2, []
    assert rd.t7_notice(path, gh=gh) == 0
    assert [p[0].rsplit("/", 1)[1] for p in gh.posts] == [str(gh.comments["901"][0]["id"]), "labels"]
    assert rd.AGAIN.search(gh.comments["901"][0]["body"])
    assert "DESTINATION_NOTICE_REFRESHED" in capsys.readouterr().out


def test_a_comment_whose_answer_was_lost_is_not_posted_twice(tmp_path):
    gh = Failing(1, "POST", "/comments", after=True)
    assert rd.t7_notice(blocked_file(tmp_path, rd.UNREAD), gh=gh) == 0
    only, = gh.comments["901"]
    assert only["body"] == rd.body("req-901", rd.UNREAD)


def test_three_failures_are_reported(tmp_path, capsys, waits):
    gh = Failing(3, "POST", "/comments")
    assert rd.t7_notice(blocked_file(tmp_path, rd.UNREAD), gh=gh) == 1
    assert "DESTINATION_NOTICE_FAILED:RuntimeError" in capsys.readouterr().out
    assert waits == [2, 5]


def test_without_a_destination_label_there_is_one_read_and_no_wait(tmp_path, waits, capsys):
    listing = tmp_path / "list.txt"
    listing.write_text("pilot/runs/req-901/request.md\n")
    assert rd.t7_filter(listing, tmp_path / "b.txt", root=tmp_path, gh=FakeGitHub({901: issue()})) == []
    assert waits == [] and "API_CALLS:T7_DESTINATION:1" in capsys.readouterr().out
