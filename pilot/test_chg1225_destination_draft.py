"""CHG-1225 (E2-e): the draft that writes pilot/runs/<request>/destination.json.

No network and no token. ``saly`` is on only in an in-memory copy of the list.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot"))

from pilot.orchestrator import chain_lots  # noqa: E402
from pilot.orchestrator import closed_request_drafts as crd  # noqa: E402
from pilot.orchestrator import destination_draft as dd  # noqa: E402
from pilot.orchestrator import request_destination as rd  # noqa: E402
from pilot.orchestrator import request_lifecycle as rl  # noqa: E402
from pilot.orchestrator import t7_pending_reconcile as r1  # noqa: E402
from test_chg1224_destination_controls import (  # noqa: E402,F401
    LABEL, REPO, event, issue, saly_on, tree)

PRODUCT_SHA = "b" * 40
BRANCH = "lf/chain-destination/req-901-0123456789ab"
VALUE = {"schema_version": "LF_REQUEST_DESTINATION_V1", "destination": "saly",
         "product_repo": "paulozterra/saly-main", "product_base_sha_at_t7": PRODUCT_SHA,
         "labeled_by": "owner", "labeled_at": "2026-12-28T00:00:00Z"}


def github(permission="admin", state="open", sha=PRODUCT_SHA, labels=(LABEL,)):
    calls = []

    def gh(args, payload=None):
        assert payload is None and "-X" not in args
        path = args[-1]
        calls.append(path)
        if "/events" in path:
            return [[event()]]
        if "/collaborators/" in path:
            return {"permission": permission}
        if path == "repos/paulozterra/saly-main/commits/main":
            return {"sha": sha}
        return dict(issue(*labels), state=state)
    gh.calls = calls
    return gh


# ------------------------------------------------------------------ content

def test_the_file_says_destination_base_and_who_labelled(tmp_path, saly_on):
    gh = github()
    root = tree(tmp_path)
    assert dd.value_for("req-901", root=root, gh=gh) == VALUE
    assert len(gh.calls) == 4
    # What it writes is what the gate accepts afterwards.
    (root / "pilot/runs/req-901/destination.json").write_text(json.dumps(VALUE))
    assert rd.admission_code("req-901", issue(LABEL), root=root, events=lambda n: [event()],
                             permission=lambda login: {"permission": "admin"}) is None


@pytest.mark.parametrize("kw, words", [
    ({"permission": "write"}, "NOT_PENDING:DESTINO_ETIQUETA_NO_AUTORIZADA"),
    ({"labels": ()}, "NOT_PENDING:None"), ({"state": "closed"}, "ISSUE_NOT_OPEN"),
    ({"sha": "main"}, "PRODUCT_MAIN_INVALID"), ({"sha": None}, "PRODUCT_MAIN_INVALID")])
def test_everything_is_checked_again_before_writing(tmp_path, saly_on, kw, words):
    with pytest.raises(dd.DestinationDraftError, match=words):
        dd.value_for("req-901", root=tree(tmp_path), gh=github(**kw))


def test_today_saly_is_off_and_nothing_is_written(tmp_path):
    with pytest.raises(dd.DestinationDraftError, match="NOT_PENDING:DESTINO_DESHABILITADO"):
        dd.value_for("req-901", root=tree(tmp_path), gh=github())


@pytest.mark.parametrize("field, value", [
    ("product_repo", "paulozterra/otro"), ("product_base_sha_at_t7", "main"),
    ("labeled_by", "github-actions[bot]"), ("labeled_at", "ayer")])
def test_a_record_with_a_wrong_field_is_incoherent(tmp_path, saly_on, field, value):
    root = tree(tmp_path)
    (root / "pilot/runs/req-901/destination.json").write_text(json.dumps({**VALUE, field: value}))
    assert rd.admission_code("req-901", issue(LABEL), root=root) == rd.INCOHERENT
    assert rd.chain_code("req-901", issue(LABEL), root=root) == rd.INCOHERENT


# ------------------------------------------------------------------ draft

def _writer(monkeypatch, tmp_path, pending=False, remote=""):
    seen = []
    monkeypatch.setattr(chain_lots, "run",
                        lambda *a, **k: "0123456789ab" + "c" * 28 if a[1] == "rev-parse" else remote)
    monkeypatch.setattr(chain_lots, "pending_draft", lambda prefix: pending)
    (tmp_path / "pilot/runs/req-901").mkdir(parents=True)
    monkeypatch.setattr("pilot.config.project_config.storage_path",
                        lambda kind, root: Path(root) / "pilot/runs")
    monkeypatch.setattr(chain_lots, "worktree", lambda base, branch, prepare: prepare(tmp_path))

    def draft(root, branch, request, paths, reason, title):
        seen.append((branch, request, paths, title))
        return {"draft_pr": "url"}
    monkeypatch.setattr(chain_lots, "draft", draft)
    return seen


def test_one_draft_with_only_the_destination_file(monkeypatch, tmp_path):
    seen = _writer(monkeypatch, tmp_path)
    assert dd.write_draft("req-901", VALUE) == {"status": "DESTINATION_DRAFT", "draft_pr": "url"}
    assert seen == [(BRANCH, "req-901", ["pilot/runs/req-901/destination.json"], "DESTINATION req-901 (saly)")]
    assert json.loads((tmp_path / "pilot/runs/req-901/destination.json").read_text()) == VALUE
    with pytest.raises(dd.DestinationDraftError, match="ALREADY_RECORDED"):
        dd.write_draft("req-901", VALUE)


@pytest.mark.parametrize("kw", [{"pending": True}, {"remote": "sha\trefs/heads/x"}])
def test_no_second_draft(monkeypatch, tmp_path, kw):
    seen = _writer(monkeypatch, tmp_path, **kw)
    assert dd.write_draft("req-901", VALUE) == {"status": "DESTINATION_DRAFT_PENDING"} and seen == []


def test_the_step_does_nothing_without_a_list_and_refuses_a_forged_one(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setattr(dd, "write_draft", lambda *a: pytest.fail("write"))
    assert dd.main(["--pending", str(tmp_path / "none.txt")]) == 0
    (tmp_path / "p.txt").write_text("../x\n")
    assert dd.main(["--pending", str(tmp_path / "p.txt")]) == 1
    assert "DESTINATION_DRAFT_REQUEST_INVALID" in capsys.readouterr().out
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/fork")
    with pytest.raises(SystemExit):
        dd.main(["--pending", str(tmp_path / "p.txt")])


# ------------------------------------------------------------------ T7

def test_t7_takes_it_out_of_the_run_without_failing_it(tmp_path, saly_on, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    root = tree(tmp_path)
    listing, blocked, pending = (tmp_path / x for x in ("l.txt", "b.txt", "p.txt"))
    listing.write_text("pilot/runs/req-901/request.md\n")
    assert rd.t7_filter(listing, blocked, pending=pending, root=root, gh=github()) == []
    assert listing.read_text() == "" and pending.read_text() == "req-901\n" and not blocked.exists()
    # Without the file for it, it is never admitted silently.
    listing.write_text("pilot/runs/req-901/request.md\n")
    assert rd.t7_filter(listing, blocked, root=root, gh=github()) == ["req-901 " + rd.INCOHERENT]


def _sweep(root, monkeypatch, runs=(), prs=(), others=()):
    folder = root / "pilot/runs"
    for name in ("req-901", *others):
        (folder / name).mkdir(exist_ok=True)
        (folder / name / "request_meta.json").write_text(json.dumps({"issue": int(name[4:])}))
        if name != "req-901":
            (folder / name / "request.md").write_text("Implementa SBX-DEMO")
    monkeypatch.setattr(r1, "storage_path", lambda *_a, **_k: folder)
    monkeypatch.setattr(r1, "request_state",
                        lambda request, api, **k: (api("issues/" + request[4:]), "OPEN")[1])
    monkeypatch.setattr(r1, "original_request_merge", lambda *a: "a" * 40)
    monkeypatch.setattr(r1, "_t7_history", lambda: list(runs))
    monkeypatch.setattr(r1.chain_lots, "api", lambda path: (
        {"permission": "admin"} if path.startswith("collaborators/")
        else issue(LABEL) if path == "issues/901" else issue(number=int(path[7:]))))
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: (
        [event()] if path == "issues/901/events" else list(prs) if path.startswith("pulls?") else []))


def test_the_sweep_asks_for_the_draft_once_and_never_delays_another_request(tmp_path, saly_on, monkeypatch):
    root = tree(tmp_path)
    _sweep(root, monkeypatch)
    assert r1.select(root=root) == "pilot/runs/req-901/request.md"
    _sweep(root, monkeypatch, prs=[{"number": 5, "head": {"ref": BRANCH}}])
    assert r1.select(root=root) is None
    _sweep(root, monkeypatch, others=("req-902",))
    assert r1.select(root=root) == "pilot/runs/req-902/request.md"


def test_once_recorded_the_run_that_wrote_the_draft_does_not_hold_it(tmp_path, saly_on, monkeypatch):
    root = tree(tmp_path)
    (root / "pilot/runs/req-901/destination.json").write_text(json.dumps(VALUE))
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    env = {"GIT_COMMITTER_DATE": "2026-12-28T12:00:00Z", "GIT_AUTHOR_DATE": "2026-12-28T12:00:00Z",
           "PATH": "/usr/bin:/bin:/usr/local/bin"}
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run(git + args, check=True, env=env)

    def run(at):
        return {"id": 1, "display_title": "T7 req-901", "head_sha": "c" * 40, "created_at": at,
                "status": "completed", "conclusion": "success"}
    _sweep(root, monkeypatch, runs=[run("2026-12-28T11:00:00Z")])
    assert r1.select(root=root) == "pilot/runs/req-901/request.md"
    _sweep(root, monkeypatch, runs=[run("2026-12-28T13:00:00Z")])
    assert r1.select(root=root) is None


def test_the_workflow_writes_the_draft_after_the_gate_and_before_admission_evidence():
    text = (ROOT / ".github/workflows/t7-request.yml").read_text()
    assert text.count("t7-destination-pending.txt") == 3
    assert (text.index("--t7-filter") < text.index("pilot/orchestrator/destination_draft.py")
            < text.index("Stage generated evidence only in a governed Draft PR"))


# ------------------------------------------------------------------ the draft belongs to its request

def test_the_draft_belongs_to_its_request_only():
    assert rl.request_ids_for_pr(BRANCH, ["pilot/runs/req-901/destination.json"]) == {"req-901"}
    with pytest.raises(rl.RequestStateError):
        rl.request_ids_for_pr(BRANCH, ["pilot/runs/req-902/destination.json"])
    assert crd.BRANCH.fullmatch(BRANCH).group(1) == "req-901"


def test_policy_c_never_labels_it():
    from pilot import auto_integrate
    assert not any(BRANCH.startswith(prefix) or re.fullmatch(pattern, BRANCH)
                   for _, prefix, pattern in auto_integrate.BRANCH_RULES)
