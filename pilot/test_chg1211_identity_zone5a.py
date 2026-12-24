"""CHG-1211 (E0, PR 6a): CP3.6 (the chain sweep, the chain contract, the
blocked lot, the retire trigger, the bot's main update, the T46 replay, the
generated conflict recovery and the T20 retry) reads the route's identity from
pilot/config/route_identity.py, with the same values and the same bytes.

Each replaced constant is compared with the literal it had before. The bot's
other spellings (ACTIONS_BOT_ALIASES) are read only by the ten listings that
already accepted the three spellings; every check that trusted
``github-actions[bot]`` alone still rejects the aliases. Every repository guard
touched (the source workflow, the manual integration, the new plan, the
terminal draft, the merge attestation, the retire trigger and the blocked-lot
notice) still rejects a fork, another repository of the same owner, other
spellings, an empty value and a missing one, while the route's own value
passes.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ORCH = ROOT / "pilot" / "orchestrator"
for _entry in (str(ROOT), str(ORCH), str(ROOT / "pilot")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from pilot.config import route_identity  # noqa: E402

import blocked_lot  # noqa: E402
import chain_contract  # noqa: E402
import chain_lots  # noqa: E402
import rehearsal_retire_trigger as retire  # noqa: E402
from pilot.orchestrator import (bot_ci_retry, bot_main_update, closed_request_drafts,  # noqa: E402
                                conflict_integration_replay, generated_conflict_recovery,
                                pg37_publish)
from pilot import request_failure_notify  # noqa: E402

OLD_REPO = "paulozterra/lf-programming-sandbox"
OLD_OWNER = "paulozterra"
OLD_BOT = "github-actions[bot]"
OLD_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
OLD_ALIASES = ("app/github-actions", "github-actions")
OLD_THREE = {OLD_BOT, *OLD_ALIASES}
OLD_WORKER = "Worker pilot (offline budget, policy, vendor integrity)"
OLD_FRONTEND = "frontend (lint, tipos, build)"

ZONE5A = (
    "pilot/orchestrator/blocked_lot.py",
    "pilot/orchestrator/bot_ci_retry.py",
    "pilot/orchestrator/bot_main_update.py",
    "pilot/orchestrator/chain_contract.py",
    "pilot/orchestrator/chain_lots.py",
    "pilot/orchestrator/conflict_integration_replay.py",
    "pilot/orchestrator/generated_conflict_recovery.py",
    "pilot/orchestrator/rehearsal_retire_trigger.py",
)
# Files of earlier zones whose alias literals moved to ACTIONS_BOT_ALIASES.
ALIAS_ONLY = (
    "pilot/orchestrator/closed_request_drafts.py",
    "pilot/orchestrator/pg37_publish.py",
    "pilot/request_failure_notify.py",
)
# Every file that reads ACTIONS_BOT_ALIASES, and how many times.
ALIAS_READERS = {
    "pilot/orchestrator/bot_ci_retry.py": 1,
    "pilot/orchestrator/chain_lots.py": 1,
    "pilot/orchestrator/closed_request_drafts.py": 1,
    "pilot/orchestrator/conflict_integration_replay.py": 1,
    "pilot/orchestrator/generated_conflict_recovery.py": 1,
    "pilot/orchestrator/pg37_publish.py": 2,
    "pilot/request_failure_notify.py": 1,
}
REPLACED_KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "split")
OTHER_REPOS = ("someone/lf-programming-sandbox",      # a fork
               "paulozterra/saly-main",                # another repository of the owner
               "Paulozterra/lf-programming-sandbox",   # case
               "paulozterra/lf-programming-sandbox ",  # trailing space
               " paulozterra/lf-programming-sandbox",  # leading space
               "paulozterra/lf-programming-sandbox-fork",
               "paulozterra/lf-programming-sandbox/x",
               "")                                     # empty
MISSING = object()
SHA = "a" * 40


def inventory() -> dict:
    return json.loads((ROOT / "pilot/config/route_identity_inventory.json").read_text("utf-8"))


# -- the module and the inventory -------------------------------------------------

def test_aliases_are_kept_apart_from_the_bot():
    assert route_identity.ACTIONS_BOT_ALIASES == OLD_ALIASES
    assert route_identity.ACTIONS_BOT == OLD_BOT
    assert route_identity.ACTIONS_BOT not in route_identity.ACTIONS_BOT_ALIASES
    assert not set(route_identity.ACTIONS_BOT_ALIASES) & set(route_identity.BOTS)


@pytest.mark.parametrize("rel", ZONE5A + ALIAS_ONLY)
def test_zone_has_no_identity_literal_left(rel):
    kinds = inventory()["kinds"]
    for kind in REPLACED_KINDS + ("required_check",):
        assert rel not in kinds[kind], (kind, rel)
    # bot_ci_retry keeps the two spellings in its CHG-0809 comment; chain_lots
    # one bot name in its CHG-0739 comment: prose, not a check.
    allowed_alias = {"pilot/orchestrator/bot_ci_retry.py": 1}
    allowed_bot = {"pilot/orchestrator/chain_lots.py": 1, "pilot/orchestrator/bot_ci_retry.py": 1}
    assert kinds["bot_alias"].get(rel, 0) == allowed_alias.get(rel, 0), rel
    assert kinds["bot"].get(rel, 0) == allowed_bot.get(rel, 0), rel


def test_inventory_counts_quoted_aliases():
    import pilot.config.route_identity_inventory as inv
    checks = re.compile("x^")
    assert inv.scan_text("pilot/x.py", 'L = ("app/github-actions", "github-actions")\n',
                         checks)["bot_alias"] == 2
    # Prose and the bot's own name are not aliases.
    assert inv.scan_text("pilot/x.py", '# app/github-actions\nB = "github-actions[bot]"\n',
                         checks)["bot_alias"] == 0


def test_alias_is_read_only_beside_the_bot():
    """Each read of ACTIONS_BOT_ALIASES is unpacked or indexed into the same
    collection as the bot itself: never a check that trusts an alias alone."""
    found = {}
    for path in sorted((ROOT / "pilot").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if path.name.startswith("test_") or rel.startswith(("pilot/lf_producers_pinned/",
                                                             "pilot/lf_profiles_pinned/")):
            continue
        text = path.read_text("utf-8")
        if "ACTIONS_BOT_ALIASES" not in text or rel in ("pilot/config/route_identity.py",
                                                         "pilot/config/route_identity_inventory.py"):
            continue
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Tuple, ast.Set, ast.List)):
                continue
            reads = [e for e in node.elts if "ACTIONS_BOT_ALIASES" in ast.unparse(e)]
            if not reads:
                continue
            found[rel] = found.get(rel, 0) + len(reads)
            others = [ast.unparse(e) for e in node.elts if e not in reads]
            assert any(o in ("route_identity.ACTIONS_BOT", "BOT") for o in others), (rel, ast.unparse(node))
        assert text.count("ACTIONS_BOT_ALIASES") == found.get(rel), rel
    assert found == ALIAS_READERS


# -- each replaced constant, against its literal ----------------------------------

def test_constants_equal_their_literals():
    assert chain_lots.REPO == OLD_REPO
    assert chain_lots.MERGE_MESSAGE.pattern == r"Merge PR #([1-9][0-9]*) via sandbox-train"
    assert set(chain_lots.BOT_LOGINS) == OLD_THREE and len(chain_lots.BOT_LOGINS) == 3
    assert blocked_lot.REPO == OLD_REPO and blocked_lot.BOT == OLD_BOT
    assert retire.REPO == OLD_REPO
    assert bot_main_update.BOT_EMAIL == OLD_EMAIL
    assert conflict_integration_replay.BOT == OLD_THREE
    assert generated_conflict_recovery.SAFE_BOT == OLD_THREE
    assert generated_conflict_recovery.WORKER_CHECK == OLD_WORKER
    assert generated_conflict_recovery.FRONTEND_CHECK == OLD_FRONTEND
    assert bot_ci_retry.BOT_LOGINS == frozenset(OLD_THREE)
    assert closed_request_drafts.BOT_LOGINS == frozenset(OLD_THREE)
    # Same order as before, where a tuple was written.
    assert pg37_publish.BOT_LOGINS == ("app/github-actions", OLD_BOT, "github-actions")
    assert request_failure_notify.BOT_LOGINS == (OLD_BOT, "app/github-actions", "github-actions")


@pytest.mark.parametrize("number", [1, 7, 1571, 99999])
def test_merge_message_and_subject_unchanged(number):
    old = f"Merge PR #{number} via sandbox-train"
    assert route_identity.merge_subject(number) == old
    found = chain_lots.MERGE_MESSAGE.fullmatch(old)
    assert found and found.group(1) == str(number)
    for other in (old + " ", "Merge PR #0 via sandbox-train", f"Merge PR #{number} via train",
                  f"Merge pull request #{number}"):
        assert chain_lots.MERGE_MESSAGE.fullmatch(other) is None


def test_generated_change_approver_unchanged():
    assert route_identity.OWNER_LOGIN == OLD_OWNER
    source = (ORCH / "chain_lots.py").read_text("utf-8")
    assert '"approved_by": route_identity.OWNER_LOGIN' in source


@pytest.mark.parametrize("rel", ZONE5A)
def test_zone_file_starts_from_a_clean_copy(rel, tmp_path):
    """Each file loads route_identity by its path: it imports from a copy of
    the tree with no package installed (python -I, no PYTHONPATH)."""
    probe = ("import importlib.util,sys;from pathlib import Path;"
             f"p=Path({str(ROOT / rel)!r});"
             "spec=importlib.util.spec_from_file_location('probe',p);"
             "src=p.read_text();"
             "i=src.index('_RI = importlib.util.spec_from_file_location(');"
             "j=src.index('_RI.loader.exec_module(route_identity)')+len('_RI.loader.exec_module(route_identity)');"
             "ns={'__file__':str(p),'importlib':importlib,'Path':Path};"
             "exec(src[i:j],ns);print(ns['route_identity'].ROUTE_REPO)")
    out = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True,
                         cwd=tmp_path, env={"PATH": os.environ.get("PATH", "")}, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == OLD_REPO


# -- the bot alone still means the bot -----------------------------------------------

class FakeApi:
    def __init__(self, comments, issue=None):
        self.comments, self.posts = comments, []
        self.issue = issue or {"state": "open"}

    def api(self, method, path, body=None):
        if method == "POST":
            self.posts.append((path, body))
            return {}
        return self.issue

    def pages(self, path):
        return self.comments


@pytest.mark.parametrize("login", OLD_ALIASES + ("sandbox-train[bot]", "someone", ""))
def test_blocked_lot_notice_trusts_the_bot_alone(login):
    found = {"request": "req-9", "task": "t9frontend1", "code": "X", "lot_id": "L", "reason_code": "R"}
    kind = blocked_lot.KINDS[0]
    mark = blocked_lot.marker(kind, found["task"], SHA)
    other = FakeApi([{"user": {"login": login}, "body": mark}])
    assert blocked_lot.notify(other, kind, found, SHA) == "LOT_BLOCKED_NOTICE_PUBLISHED"
    bot = FakeApi([{"user": {"login": OLD_BOT}, "body": mark}])
    assert blocked_lot.notify(bot, kind, found, SHA) == "LOT_BLOCKED_NOTICE_ALREADY_PUBLISHED"


@pytest.mark.parametrize("login", OLD_ALIASES + ("sandbox-train[bot]", "someone"))
def test_retire_trigger_notice_trusts_the_bot_alone(login, monkeypatch):
    from pilot.orchestrator import request_lifecycle
    monkeypatch.setattr(request_lifecycle, "request_state", lambda request, get: request_lifecycle.OPEN)
    monkeypatch.setattr(retire, "_pulls", lambda api: [])
    monkeypatch.setattr(retire, "sweep_sees_failure", lambda api, task, run: {"still": True})
    task = "t9frontend1"
    body = f"<!-- LF_EXAM_NOTICE:{task}:{retire.LOOP_STOPPED} -->"
    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert retire.resolution(FakeApi([{"user": {"login": login}, "body": body}]),
                             task, "req-9", {}, since) is None
    assert retire.resolution(FakeApi([{"user": {"login": OLD_BOT}, "body": body}]),
                             task, "req-9", {}, since) == "LOOP_STOPPED_NOTIFIED"


@pytest.mark.parametrize("login", OLD_ALIASES + ("sandbox-train[bot]", "someone"))
def test_task_pack_notice_trusts_the_bot_alone(login, monkeypatch):
    marker = "<!-- LF_TASK_PACK_HASH_MISMATCH:t9backend1 -->"
    issue = {"number": 9, "state": "open", "labels": [{"name": "lf-request"}]}
    calls = []
    monkeypatch.setattr(chain_lots, "api", lambda path: issue)
    monkeypatch.setattr(chain_lots, "require_open", lambda *a, **k: None)
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: calls.append(a) or "")
    for who, published in ((login, True), (OLD_BOT, False)):
        calls.clear()
        monkeypatch.setattr(chain_lots, "api_list",
                            lambda path, who=who: [{"user": {"login": who}, "body": marker}])
        chain_lots.comment_task_pack_mismatch("req-9", "t9backend1")
        assert bool(calls) is published, who
        if published:
            assert calls[0][:5] == ("gh", "issue", "comment", "9", "--repo")
            assert calls[0][5] == OLD_REPO


@pytest.mark.parametrize("email", [OLD_EMAIL, "41898282+app/github-actions@users.noreply.github.com",
                                   "41898282+github-actions@users.noreply.github.com",
                                   OLD_EMAIL + " x", "someone@example.com", ""])
def test_request_metadata_provenance_trusts_the_bot_email_alone(email, monkeypatch, tmp_path):
    folder = tmp_path / "pilot" / "runs" / "req-9"
    folder.mkdir(parents=True)
    (folder / "request_meta.json").write_text(json.dumps({"issue": 9, "author": "x"}))
    monkeypatch.setattr(chain_lots, "ROOT", tmp_path)
    monkeypatch.setattr(chain_lots, "storage_path", lambda key, root: tmp_path / "pilot" / "runs")
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: email + "\n")
    assert chain_lots.route_request_metadata("req-9") is (email == OLD_EMAIL)


@pytest.mark.parametrize("login", OLD_ALIASES + ("sandbox-train[bot]", "someone"))
def test_listings_that_accepted_three_spellings_still_do(login):
    """The three-spelling listings accept the aliases exactly as before; a
    fourth spelling stays out."""
    for listing in (chain_lots.BOT_LOGINS, conflict_integration_replay.BOT,
                    generated_conflict_recovery.SAFE_BOT, bot_ci_retry.BOT_LOGINS,
                    closed_request_drafts.BOT_LOGINS, pg37_publish.BOT_LOGINS,
                    request_failure_notify.BOT_LOGINS):
        assert (login in listing) is (login in OLD_ALIASES)
        assert OLD_BOT in listing and "dependabot[bot]" not in listing


# -- repository guards: fork, other repository, empty, missing ----------------------

def _repo(value):
    return {} if value is MISSING else {"full_name": value}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
@pytest.mark.parametrize("side", ["base", "head"])
def test_merge_attestation_rejects_other_repositories(value, side):
    pr = {"merged": True, "merge_commit_sha": SHA,
          "base": {"ref": "main", "repo": {"full_name": OLD_REPO}},
          "head": {"ref": "", "repo": {"full_name": OLD_REPO}}}
    pr[side]["repo"] = _repo(value)
    with pytest.raises(chain_contract.ChainBlocked, match="CP36_PR_NOT_MERGED_ON_MAIN"):
        chain_contract.attest_merge(SHA, pr, {}, {}, set())


def test_merge_attestation_passes_the_route():
    pr = {"merged": True, "merge_commit_sha": SHA,
          "base": {"ref": "main", "repo": {"full_name": OLD_REPO}},
          "head": {"ref": "", "repo": {"full_name": OLD_REPO}}}
    with pytest.raises(chain_contract.ChainBlocked, match="CP36_NOT_NATIVE_INTEGRATION"):
        chain_contract.attest_merge(SHA, pr, {}, {}, set())


def _manual_pr(base, head):
    return {"number": 5, "merged": True, "merge_commit_sha": SHA,
            "base": {"ref": "main", "repo": base},
            "head": {"ref": "lf/native-integration/t9backend1-run-1", "repo": head}}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
@pytest.mark.parametrize("side", ["base", "head"])
def test_manual_integration_rejects_other_repositories(value, side, monkeypatch):
    route = {"full_name": OLD_REPO}
    pr = _manual_pr(_repo(value) if side == "base" else route, _repo(value) if side == "head" else route)
    monkeypatch.setattr(chain_lots, "api", lambda path: pr)
    with pytest.raises(chain_contract.ChainBlocked, match="CP36_MANUAL_INTEGRATION_PR_UNTRUSTED"):
        chain_lots.validated_manual_integration(5, SHA)


def test_manual_integration_passes_the_route(monkeypatch):
    route = {"full_name": OLD_REPO}
    monkeypatch.setattr(chain_lots, "api", lambda path: _manual_pr(route, route))
    # The next check needs the commit on main: it is not here, so it stops there.
    with pytest.raises(chain_contract.ChainBlocked, match="CP36_MANUAL_INTEGRATION_NOT_ANCESTOR"):
        chain_lots.validated_manual_integration(5, SHA)


def _event(repo):
    return {"id": 3, "status": "completed", "run_attempt": 1, "path": chain_lots.TRAIN,
            "conclusion": "success", "event": "pull_request", "repository": repo}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_source_workflow_rejects_other_repositories(value, monkeypatch):
    monkeypatch.setattr(chain_lots, "api", lambda path: _event(_repo(value)))
    with pytest.raises(chain_contract.ChainBlocked, match="CP36_SOURCE_WORKFLOW_UNTRUSTED"):
        chain_lots.event_kind(3, SHA)


def test_source_workflow_passes_the_route(monkeypatch):
    monkeypatch.setattr(chain_lots, "api", lambda path: _event({"full_name": OLD_REPO}))
    assert chain_lots.event_kind(3, SHA) == "TRAIN"


def _plan_pr(repo):
    return {"merged": True, "merge_commit_sha": SHA,
            "base": {"ref": "main"}, "head": {"ref": "lf/generated-t7/" + "b" * 12, "repo": repo}}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_new_plan_rejects_other_repositories(value, monkeypatch):
    monkeypatch.setattr(chain_lots, "api", lambda path: _plan_pr(_repo(value)))
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: pytest.fail("read past the guard"))
    with pytest.raises(chain_contract.ChainBlocked, match="CP36_EXAM_PLAN_PROVENANCE_INVALID"):
        chain_lots.verify_new_plan("req-9", 4, SHA)


def test_new_plan_passes_the_route(monkeypatch):
    seen = []
    monkeypatch.setattr(chain_lots, "api", lambda path: _plan_pr({"full_name": OLD_REPO}))
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: seen.append(a) or "")
    with pytest.raises(chain_contract.ChainBlocked, match="CP36_EXAM_PLAN_PROVENANCE_INVALID"):
        chain_lots.verify_new_plan("req-9", 4, SHA)
    assert seen and seen[0][:3] == ("git", "diff", "--name-only")   # it got past the guard


def _script(rel, args, repo, tmp_path):
    """Run a zone script the way its workflow does, with a gh that refuses."""
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    (stub / "gh").write_text("#!/bin/sh\necho GH_STUB_CALLED >&2\nexit 1\n")
    (stub / "gh").chmod(0o755)
    env = {"PATH": f"{stub}:{os.environ.get('PATH', '')}", "GH_TOKEN": "dummy",
           "HOME": str(tmp_path)}
    if repo is not MISSING:
        env["GITHUB_REPOSITORY"] = repo
    return subprocess.run([sys.executable, str(ROOT / rel), *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


TERMINAL = ["--terminal-request", "req-9", "--terminal-result",
            sorted(chain_lots.DECIDED)[0], "--base-sha", SHA]


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_terminal_draft_rejects_other_repositories(value, tmp_path):
    out = _script("pilot/orchestrator/chain_lots.py", TERMINAL, value, tmp_path)
    assert out.returncode == 1
    assert "CP36_TERMINAL_CONTEXT_INVALID" in out.stderr
    assert "GH_STUB_CALLED" not in out.stderr


def test_terminal_draft_passes_the_route(tmp_path):
    out = _script("pilot/orchestrator/chain_lots.py", TERMINAL, OLD_REPO, tmp_path)
    assert "CP36_TERMINAL_CONTEXT_INVALID" not in out.stderr


def _retire_run(repo, head):
    return {"path": retire.REHEARSAL_PATH, "repository": repo, "head_repository": head,
            "event": "pull_request", "status": "completed", "head_sha": SHA, "id": 7,
            "conclusion": "failure", "head_branch": "x"}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
@pytest.mark.parametrize("side", ["repository", "head_repository"])
def test_retire_trigger_run_rejects_other_repositories(value, side):
    route = {"full_name": OLD_REPO}
    run = _retire_run(route, route)
    run[side] = _repo(value)
    with pytest.raises(retire.TriggerRefused, match="RETIRE_TRIGGER_RUN_UNTRUSTED"):
        retire.failed_registration(run)


def test_retire_trigger_run_passes_the_route():
    route = {"full_name": OLD_REPO}
    with pytest.raises(retire.TriggerRefused, match="RETIRE_TRIGGER_NOT_A_REGISTRATION"):
        retire.failed_registration(_retire_run(route, route))


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_retire_trigger_script_rejects_other_repositories(value, tmp_path):
    out = _script("pilot/orchestrator/rehearsal_retire_trigger.py", ["--run-id", "7"], value, tmp_path)
    assert out.returncode == 1
    assert "RETIRE_TRIGGER_REPOSITORY_INVALID" in out.stderr


def test_retire_trigger_script_passes_the_route(monkeypatch, capsys):
    class Refusing:
        def __init__(self, token):
            pass

        def api(self, method, path, body=None):
            raise retire.TriggerRefused("REACHED_GITHUB")
    monkeypatch.setenv("GITHUB_REPOSITORY", OLD_REPO)
    monkeypatch.setattr(request_failure_notify, "Github", Refusing)
    monkeypatch.setitem(sys.modules, "request_failure_notify", request_failure_notify)
    assert retire.main(["--run-id", "7"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "REACHED_GITHUB"


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING, OLD_REPO))
def test_blocked_lot_notice_repository_guard(value, monkeypatch, tmp_path, capsys):
    found = {"request": "req-9", "task": "t9frontend1", "code": "REQUEST_LOT_BLOCKED",
             "lot_id": "L"}
    monkeypatch.setattr(blocked_lot, "blocked_lot", lambda task, root: found)
    monkeypatch.setattr(blocked_lot, "notify", lambda api, kind, found, sha: "NOTICE_REACHED")

    class Quiet:
        def __init__(self, token):
            pass
    monkeypatch.setattr(request_failure_notify, "Github", Quiet)
    monkeypatch.setitem(sys.modules, "request_failure_notify", request_failure_notify)
    if value is MISSING:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_REPOSITORY", value)
    assert blocked_lot.main(["--control", str(tmp_path), "--task", "t9frontend1",
                             "--sha", SHA, "--notify", blocked_lot.KINDS[0]]) == 1
    notice = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["notice"]
    expected = ("NOTICE_REACHED" if value == OLD_REPO
                else "LOT_BLOCKED_NOTICE_FAILED:BlockedLotError")
    assert notice == expected


# -- the exceptions: workflows cannot read the module --------------------------------

def test_workflow_bot_literals_equal_the_module():
    """The `if:` conditions of the workflows name the bot by its literal (a
    workflow cannot import Python): each one is still the module's value."""
    names = set()
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for found in re.findall(r"[\w./-]*github-actions(?:\[bot\])?[\w-]*|sandbox-train\[bot\]",
                                path.read_text("utf-8")):
            if "[bot]" in found:
                names.add(found)
    assert names and names <= set(route_identity.BOTS), names


def test_ci_job_names_equal_the_two_check_lists():
    import yaml
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    names = {job.get("name", key) for key, job in jobs.items()}
    gate = json.loads((ROOT / route_identity.MAIN_CI_GATE_FILE).read_text("utf-8"))["required_jobs"]
    assert set(route_identity.REQUIRED_PR_CHECKS) <= set(gate) <= names
    assert len(route_identity.REQUIRED_PR_CHECKS) == 6 and len(gate) == 12
