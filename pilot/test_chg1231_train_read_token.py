"""CHG-1231: the Train reads with the read-only App token and writes with the owner's.

Offline. A fake GitHub behind urllib records the Authorization header of every
request while the real Train code runs from the draft PR to the merge receipt.
"""
import ast
import base64
import io
import json
import os
import re
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "pilot")]
import sandbox_train as train  # noqa: E402
import sandbox_train_merge as merge  # noqa: E402

REPO = "paulozterra/lf-programming-sandbox"
OWNER, READ = "owner-write-token", "reader-app-token"
HEAD, UPDATED, MAIN, MERGED = "a" * 40, "b" * 40, "d" * 40, "c" * 40


class FakeGitHub:
    """Enough of GitHub for one draft PR that is behind main."""

    def __init__(self, exhausted=None, draft=True):
        self.calls = []            # (method, path, token)
        self.head, self.draft, self.approved = HEAD, draft, False
        self.exhausted = exhausted  # a token whose hourly budget is spent

    def pr(self):
        return {"number": 77, "node_id": "PR_1", "state": "open", "draft": self.draft,
                "title": "t", "user": {"login": "paulozterra"}, "changed_files": 1,
                "base": {"ref": "main", "repo": {"full_name": REPO}},
                "head": {"ref": "feat/x", "sha": self.head, "repo": {"full_name": REPO}},
                "labels": [{"name": "ready-to-merge"}], "mergeable": True}

    def answer(self, method, path, body):
        if path == "/graphql":
            self.draft = False
            return {"data": {"markPullRequestReadyForReview": {
                "pullRequest": {"id": "PR_1", "isDraft": False}}}}
        if (method, path) == ("PUT", "/pulls/77/merge"):
            return {"merged": True, "sha": MERGED}
        if method == "POST":
            self.approved = self.approved or path.endswith("/approve")
            return {}
        assert method == "GET", (method, path)
        if path == "/pulls/77":
            return self.pr()
        if path.startswith("/pulls/77/files"):
            return [{"filename": "README.md", "status": "modified"}]
        if path == "/git/ref/heads/main":
            return {"object": {"sha": MAIN}}
        if path.startswith("/compare/"):
            behind = self.head == HEAD
            return {"behind_by": int(behind), "status": "diverged" if behind else "ahead",
                    "files": [{"filename": "README.md", "status": "modified"}]}
        if path.startswith("/contents/pilot/orchestrator/request_lifecycle_control.json"):
            raw = (ROOT / "pilot/orchestrator/request_lifecycle_control.json").read_bytes()
            return {"type": "file", "encoding": "base64", "size": len(raw),
                    "path": "pilot/orchestrator/request_lifecycle_control.json",
                    "content": base64.b64encode(raw).decode()}
        if path.startswith("/actions/runs?") and "action_required" in path:
            return {"workflow_runs": [] if self.approved else [
                {"id": 5, "head_sha": self.head, "event": "pull_request",
                 "path": ".github/workflows/ci.yml", "head_repository": {"full_name": REPO}}]}
        if "/check-runs?" in path:
            return {"check_runs": [{"id": i, "name": name, "head_sha": self.head,
                                    "app": {"slug": "github-actions"},
                                    # CHG-1234: green only once run 5 is approved
                                    "status": "completed" if self.approved else "queued",
                                    "conclusion": "success" if self.approved else None}
                                   for i, name in enumerate(train.REQUIRED, 1)]}
        if path == "/commits/" + MERGED:
            return {"parents": [{"sha": MAIN}, {"sha": self.head}]}
        raise AssertionError((method, path))

    def urlopen(self, request, timeout=None):
        path = re.sub(r"^https://api\.github\.com(/repos/" + REPO + ")?", "", request.full_url)
        token = request.headers["Authorization"].removeprefix("Bearer ")
        self.calls.append((request.get_method(), path, token))
        if token == self.exhausted:
            raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(
                b'{"message": "API rate limit exceeded for user ID 1."}'))
        body = json.loads(request.data) if request.data else None
        raw = io.BytesIO(json.dumps(self.answer(request.get_method(), path, body)).encode())
        raw.status = 200
        if request.get_method() == "POST" and path != "/graphql":
            raw.status = 204 if path.endswith("/dispatches") else 201
        return raw


def run_train(tmp_path, monkeypatch, read, exhausted=None, draft=True):
    github, pushes = FakeGitHub(exhausted, draft), []
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GH_TOKEN", OWNER)
    monkeypatch.setenv("TRAIN_PR", "77")
    monkeypatch.setenv("TRAIN_RECEIPT", str(tmp_path / "receipt.json"))
    if read is None:
        monkeypatch.delenv("LF_GH_READ_TOKEN", raising=False)
    else:
        monkeypatch.setenv("LF_GH_READ_TOKEN", read)

    def update(branch, head, main, token, repository):
        pushes.append(token)
        github.head = UPDATED if head == HEAD else head
        return github.head
    monkeypatch.setattr(train, "update_branch_locally", update)
    monkeypatch.setattr(train.time, "sleep", lambda seconds: None)
    with patch.object(train.urllib.request, "urlopen", github.urlopen):
        train.main()
    return github, pushes


def is_write(call):
    return call[0] != "GET"


def test_full_merge_reads_with_the_app_and_writes_with_the_owner(tmp_path, monkeypatch, capsys):
    github, pushes = run_train(tmp_path, monkeypatch, READ)
    reads = [c for c in github.calls if not is_write(c)]
    writes = [c for c in github.calls if is_write(c)]
    assert len(reads) > 10 and {c[2] for c in reads} == {READ}
    assert {c[2] for c in writes} == {OWNER} and set(pushes) == {OWNER}
    # Every kind of write of this flow really happened.
    assert [c[:2] for c in writes] == [
        ("POST", "/graphql"), ("POST", "/actions/workflows/ci.yml/dispatches"),
        ("POST", "/actions/runs/5/approve"), ("PUT", "/pulls/77/merge")]
    assert json.loads((tmp_path / "receipt.json").read_text())["merge_sha"] == MERGED
    out = capsys.readouterr().out
    assert '"source": "reader_app"' in out and READ not in out and OWNER not in out


@pytest.mark.parametrize("read", [None, ""])
def test_without_the_app_token_the_train_works_as_before(tmp_path, monkeypatch, capsys, read):
    with_app, _ = run_train(tmp_path, monkeypatch, READ)
    without, pushes = run_train(tmp_path, monkeypatch, read)
    assert {c[2] for c in without.calls} == {OWNER} and set(pushes) == {OWNER}
    # Same requests in the same order: only the token of the reads changes.
    assert [c[:2] for c in without.calls] == [c[:2] for c in with_app.calls]
    assert '"source": "gh_token_fallback"' in capsys.readouterr().out


def test_an_owner_account_without_budget_no_longer_stops_the_reads(tmp_path, monkeypatch):
    """The failure of 29/12/2026: HTTP 403 on GET /pulls/N/files."""
    with pytest.raises(train.TrainError, match="HTTP 403 GET /pulls/77"):
        run_train(tmp_path, monkeypatch, None, exhausted=OWNER)
    with pytest.raises(train.TrainError, match="HTTP 403 POST") as stopped:
        run_train(tmp_path, monkeypatch, READ, exhausted=OWNER, draft=False)  # a write still stops
    assert "rate limit exceeded" in str(stopped.value)


def test_an_exhausted_app_budget_stops_the_train_and_never_uses_the_owner(tmp_path, monkeypatch):
    with pytest.raises(train.TrainError, match="HTTP 403 GET /pulls/77"):
        run_train(tmp_path, monkeypatch, READ, exhausted=READ)


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_only_get_takes_the_app_token(monkeypatch, method):
    seen = []

    def urlopen(request, timeout=None):
        seen.append(request.headers["Authorization"])
        raw = io.BytesIO(b"{}")
        raw.status = 200
        return raw
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GH_TOKEN", OWNER)
    monkeypatch.setenv("LF_GH_READ_TOKEN", READ)
    with patch.object(train.urllib.request, "urlopen", urlopen):
        train.api(method, "/x", None if method == "GET" else {})
    assert seen == ["Bearer " + (READ if method == "GET" else OWNER)]


def test_the_registry_guard_reader_uses_the_app_token(monkeypatch):
    import subprocess
    from pilot import auto_integrate
    seen = []
    monkeypatch.setenv("GH_TOKEN", OWNER)
    monkeypatch.setenv("LF_GH_READ_TOKEN", READ)
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: MAIN + "\n")
    monkeypatch.setattr(train, "main_sha", lambda: MAIN)
    monkeypatch.setattr(auto_integrate, "pr_files", lambda api, n: seen.append(api.token) or [])
    monkeypatch.setattr(auto_integrate, "eligible_pr", lambda *a, **k: "implemented-registry")
    monkeypatch.setattr(auto_integrate, "verify_generated_content",
                        lambda api, *a: seen.append(api.token))
    train.guard_registry_merge({"number": 1, "head": {"ref": "lf/implemented-registry/abc"}})
    assert seen == [READ, READ]


def test_the_owner_token_is_named_only_where_the_train_writes():
    """A new use of GH_TOKEN in the Train must be a write, listed here."""
    tree, users = ast.parse((ROOT / "pilot/sandbox_train.py").read_text(encoding="utf-8")), []
    for function in tree.body:
        for node in ast.walk(function):
            if isinstance(node, ast.Constant) and node.value == "GH_TOKEN":
                users.append(function.name)
    assert sorted(users) == ["_api_once", "graphql", "read_token", "run"]


def test_scripts_of_the_pr_receive_neither_token(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", OWNER)
    monkeypatch.setenv("LF_GH_READ_TOKEN", READ)
    assert not {OWNER, READ} & set(merge.no_token_env().values())
