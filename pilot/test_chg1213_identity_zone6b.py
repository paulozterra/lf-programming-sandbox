"""CHG-1213 (E0, PR 6b): CP3.5 (the verified integration of a native run),
Policy C (auto_integrate), the Train handoff and the PG-06 receipts read the
route's identity from pilot/config/route_identity.py, with the same values and
the same bytes.

Each replaced constant is compared with the literal it had before. Three
expressions are not the same text as before and are shown to accept exactly
the same strings: the two merge-subject checks that now use the module's
pattern (the same pattern with a capture group nobody reads) and the UX
author check, whose bot alternative is now ``re.escape(BOT)``. Every
repository guard of the zone still rejects a fork, another repository of the
same owner, other spellings, an empty value and a missing one, while the
route's own value passes.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ORCH = ROOT / "pilot" / "orchestrator"
for _entry in (str(ROOT), str(ORCH), str(ROOT / "pilot")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from pilot.config import route_identity  # noqa: E402

import auto_integrate  # noqa: E402
import native_verified_integration as nvi  # noqa: E402
import train_handoff  # noqa: E402
from pilot.orchestrator import pg06_baseline  # noqa: E402

OLD_REPO = "paulozterra/lf-programming-sandbox"
OLD_OWNER = "paulozterra"
OLD_BOT = "github-actions[bot]"
OLD_REQUIRED = (
    "backend (Maven verify)",
    "frontend (lint, tipos, build)",
    "estándares (catálogo y checks)",
    "infra local (docker compose)",
    "Worker pilot (offline budget, policy, vendor integrity)",
    "native push policy (offline only)",
)
OLD_MERGE = r"Merge PR #[1-9][0-9]* via sandbox-train"
OLD_MERGE_GROUP = r"Merge PR #([1-9][0-9]*) via sandbox-train"
OLD_UX_AUTHOR = r"[A-Za-z0-9-]{1,39}|github-actions\[bot\]"

ZONE6B = (
    "pilot/auto_integrate.py",
    "pilot/orchestrator/native_verified_integration.py",
    "pilot/orchestrator/pg06_baseline.py",
    "pilot/train_handoff.py",
)
REPLACED_KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "split",
                  "bot", "bot_alias", "required_check")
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
HEAD = "b" * 40


def inventory() -> dict:
    return json.loads((ROOT / "pilot/config/route_identity_inventory.json").read_text("utf-8"))


def repo_field(value):
    return {} if value is MISSING else {"full_name": value}


def code(exc) -> str:
    return str(exc.value)


# -- the module and the inventory -------------------------------------------------

@pytest.mark.parametrize("rel", ZONE6B)
def test_zone_has_no_identity_literal_left(rel):
    kinds = inventory()["kinds"]
    for kind in REPLACED_KINDS:
        assert rel not in kinds[kind], (kind, rel)


def test_only_the_final_pr_keeps_repo_merge_and_owner_literals():
    """After 6b, outside the module, the repository literal is gone; the merge
    subject remains only in pilot/sandbox_train.py, in the final PR that the
    owner merges by hand."""
    kinds = inventory()["kinds"]
    assert kinds["repo"] == {}
    # CHG-1215 (E0, final B): the Train writes the module's subject too.
    assert kinds["merge_subject"] == {}
    # CHG-1214: the Train reads its required checks from the module too.
    assert set(kinds["required_check"]) == {".github/workflows/ci.yml"}


@pytest.mark.parametrize("rel", ZONE6B)
def test_zone_file_starts_from_a_clean_copy(rel, tmp_path):
    """Each file loads route_identity by its path: the loader runs from a copy
    of the tree with no package installed (python -I, no PYTHONPATH)."""
    probe = ("import importlib.util,sys;from pathlib import Path;"
             f"p=Path({str(ROOT / rel)!r});"
             "src=p.read_text();"
             "i=src.index('_RI = importlib.util.spec_from_file_location(');"
             "j=src.index('_RI.loader.exec_module(route_identity)')+len('_RI.loader.exec_module(route_identity)');"
             "ns={'__file__':str(p),'importlib':importlib,'Path':Path};"
             "exec(src[i:j],ns);print(ns['route_identity'].ROUTE_REPO)")
    out = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True,
                         cwd=tmp_path, env={"PATH": os.environ.get("PATH", "")}, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == OLD_REPO


# -- each replaced constant, against its literal ----------------------------------

def test_constants_equal_their_literals():
    assert auto_integrate.REPOSITORY == OLD_REPO
    assert auto_integrate.BOT == OLD_BOT
    assert auto_integrate.REQUIRED == OLD_REQUIRED          # same order, same tuple
    assert type(auto_integrate.REQUIRED) is tuple
    assert auto_integrate.STANDARDS_CHECK == "estándares (catálogo y checks)"
    assert nvi.REPOSITORY == OLD_REPO
    assert train_handoff.REPO == OLD_REPO
    assert pg06_baseline.REPO == OLD_REPO                   # imported from train_handoff
    for command in ("time-service-lint", "time-service-build"):
        assert pg06_baseline.COMMANDS[command][1] == "backend (Maven verify)"
    assert route_identity.OWNER_LOGIN == OLD_OWNER


def test_cp35_approver_reads_the_module():
    """Second approval of the owner (24/12/2026): the login that approves the
    CHGs of CP3.5 is route_identity.OWNER_LOGIN; changes.py keeps the only
    owner literal, for the final PR."""
    text = (ORCH / "native_verified_integration.py").read_text("utf-8")
    assert '"requested_by": "agent:gpt", "approved_by": route_identity.OWNER_LOGIN,' in text
    assert set(inventory()["kinds"]["owner"]) == {"standards/tools/changes.py"}


def _chg_bytes(module, *args):
    return (json.dumps(module.chg_payload(*args), ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _old_nvi():
    """native_verified_integration.py as it is on main before CHG-1213."""
    import importlib.util
    done = subprocess.run(["git", "-C", str(ROOT), "show",
                           "fa33f735500d4d0f1a9669e319ae78346c3cd4f2:pilot/orchestrator/native_verified_integration.py"],
                          capture_output=True, text=True, timeout=60)
    if done.returncode:
        pytest.skip("main before CHG-1213 is not in this clone")
    path = ORCH / "_chg1213_old_nvi.py"
    try:
        path.write_text(done.stdout, "utf-8")
        spec = importlib.util.spec_from_file_location("chg1213_old_nvi", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        path.unlink(missing_ok=True)
    return module


CP35_CASES = [
    (58, "candidate", 999, "c" * 64, ["db/migration/V001__test.sql"], None),
    (2401, "req1571frontend4", 51258652810, "d" * 64, ["frontend/src/app/saly-adelantos/page.tsx"],
     {"generator": "api-client", "paths": ["frontend/src/api/schema.d.ts"]}),
    (2999, "req9backend1", 1, "0" * 64, ["b.java", "a.java"], {"generator": None, "paths": []}),
]


@pytest.mark.parametrize("case", CP35_CASES, ids=lambda c: c[1])
def test_cp35_chg_same_bytes_as_main(case):
    assert _chg_bytes(nvi, *case) == _chg_bytes(_old_nvi(), *case)


def test_cp35_chgs_on_main_are_rebuilt_byte_for_byte():
    """Every CP3.5 CHG stored on main, rebuilt from its own fields with this
    code, gives the same bytes (the pr_url is filled after the PR exists)."""
    seen = 0
    for path in sorted((ROOT / "standards/changes").glob("CHG-*.json")):
        stored = json.loads(path.read_text("utf-8"))
        title = stored.get("title", "")
        if not title.startswith("CP3.5: integración verificada nativa "):
            continue
        m = re.fullmatch(r"CP3\.5: integración verificada nativa (\S+) \(run ([0-9]+)\)", title)
        sha = re.search(r"SHA-256 ([0-9a-f]{64})", stored["reason"])
        if not (m and sha and "derived" in stored
                and stored["trigger"]["reference"] == "CP3.5 autorizado por Paulo; PR draft automático de PASS nativo"):
            continue        # older CHG layouts, written by earlier code
        derived = {"generator": stored["derived"]["generator"], "paths": stored["derived"]["paths"]}
        ident = stored["change_id"]
        worker = [p for p in stored["affected"]["paths"]
                  if p not in derived["paths"] and p not in (f"standards/changes/{ident}.json", "standards/CAMBIOS.md")]
        rebuilt = nvi.chg_payload(int(ident[4:]), m.group(1), int(m.group(2)), sha.group(1), worker, derived)
        rebuilt["evidence"] = stored["evidence"]
        if rebuilt != stored:
            continue        # written before a later field change of CP3.5
        assert (json.dumps(rebuilt, ensure_ascii=False, indent=2) + "\n").encode("utf-8") == path.read_bytes(), path
        seen += 1
    assert seen >= 39       # 39 of the 42 on main (fa33f735); the other 3 predate "derived"


def test_validate_checks_default_is_the_same_list():
    import inspect
    default = inspect.signature(auto_integrate.validate_checks).parameters["required"].default
    assert default == OLD_REQUIRED


def _subjects() -> list[str]:
    done = subprocess.run(["git", "-C", str(ROOT), "log", "--format=%s", "-n", "3000"],
                          capture_output=True, text=True, timeout=60)
    real = done.stdout.splitlines() if done.returncode == 0 else []
    edge = ["Merge PR #1 via sandbox-train", "Merge PR #1571 via sandbox-train",
            "Merge PR #0 via sandbox-train", "Merge PR #01 via sandbox-train",
            "Merge PR #12 via sandbox-train ", " Merge PR #12 via sandbox-train",
            "Merge PR #12 via sandbox-train\n", "Merge PR # via sandbox-train",
            "Merge PR #12 via sandbox-trainX", "Merge PR #12 via train",
            "Merge pull request #12 from x/y", "merge PR #12 via sandbox-train", ""]
    return real + edge


def test_merge_pattern_accepts_exactly_the_same_subjects():
    """The module's pattern differs from the old literal of auto_integrate and
    of train_handoff only by a capture group; both callers use the match as a
    yes or no. Same answer for every subject of main's history and the edges."""
    assert route_identity.MERGE_SUBJECT_PATTERN == OLD_MERGE_GROUP     # pg06's old literal
    subjects = _subjects()
    assert sum(bool(re.fullmatch(OLD_MERGE, s)) for s in subjects) > 100   # real merges seen
    for subject in subjects:
        old = re.fullmatch(OLD_MERGE, subject) is not None
        assert (re.fullmatch(route_identity.MERGE_SUBJECT_PATTERN, subject) is not None) is old, subject
        assert (route_identity.MERGE_SUBJECT.match(subject) is not None) is old, subject


@pytest.mark.parametrize("number", [1, 7, 1571, 99999])
def test_handoff_subject_unchanged(number):
    assert route_identity.merge_subject(number) == f"Merge PR #{number} via sandbox-train"


def test_ux_author_pattern_accepts_exactly_the_same_logins():
    new = r"[A-Za-z0-9-]{1,39}|" + re.escape(auto_integrate.BOT)
    logins = [OLD_BOT, "github-actions", "app/github-actions", "github-actions[bot]x",
              "github-actionsXbot]", "github-actions[bot", "sandbox-train[bot]", "paulozterra",
              "someone-else", "a" * 39, "a" * 40, "", "-", "x y", "github_actions[bot]",
              "GITHUB-ACTIONS[BOT]", "github-actions[bot]\n", "dependabot[bot]"]
    for login in logins:
        assert (re.fullmatch(new, login) is None) == (re.fullmatch(OLD_UX_AUTHOR, login) is None), login
    source = (ROOT / "pilot/auto_integrate.py").read_text("utf-8")
    assert 're.fullmatch(r"[A-Za-z0-9-]{1,39}|" + re.escape(BOT), str(author))' in source


# -- every repository guard: other values rejected, the route passes --------------

REGISTRY = ["pilot/registry/implemented.json"]


def _pr(base=OLD_REPO, head=OLD_REPO):
    """A bot PR of the implemented registry that eligible_pr accepts whole."""
    return {"state": "open", "number": 9, "user": {"login": OLD_BOT}, "changed_files": 1,
            "base": {"ref": "main", "repo": repo_field(base)},
            "head": {"ref": "lf/implemented-registry/0123456789ab", "repo": repo_field(head),
                     "sha": HEAD}}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
@pytest.mark.parametrize("side", ["base", "head"])
def test_policy_c_pr_rejects_other_repositories(value, side):
    pr = _pr(**{side: value})
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.eligible_pr(pr, REGISTRY)
    assert code(exc) == "PR_UNTRUSTED"


def test_policy_c_pr_passes_the_route():
    assert auto_integrate.eligible_pr(_pr(), REGISTRY) == "implemented-registry"


def _native_run(value=OLD_REPO):
    return {"id": 5, "status": "completed", "conclusion": "success", "repository": repo_field(value),
            "head_branch": "main", "path": auto_integrate.NATIVE_WORKFLOW + "@refs/heads/main",
            "event": "workflow_run", "run_attempt": 1}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_policy_c_native_proof_rejects_other_repositories(value):
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.validate_native_proof(_native_run(value), None, None, 5, "t")
    assert code(exc) == "NATIVE_RUN_NOT_TRUSTED"


def test_policy_c_native_proof_passes_the_route():
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.validate_native_proof(_native_run(), None, None, 5, "t")
    assert code(exc) == "NATIVE_PROOF_MISSING"


def _trigger(repository=OLD_REPO, head_repository=OLD_REPO):
    return {"status": "completed", "conclusion": "success", "run_attempt": 1, "event": "pull_request",
            "repository": repo_field(repository), "head_repository": repo_field(head_repository),
            "path": ".github/workflows/ci.yml@refs/pull/1/merge", "name": "ci"}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
@pytest.mark.parametrize("side", ["repository", "head_repository"])
def test_policy_c_trigger_rejects_other_repositories(value, side):
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.verify_trigger(_trigger(**{side: value}))
    assert code(exc) == "TRIGGER_NOT_TRUSTED"


def test_policy_c_trigger_passes_the_route():
    assert auto_integrate.verify_trigger(_trigger()) == ".github/workflows/ci.yml"


@pytest.mark.parametrize("value", OTHER_REPOS + (None,))
def test_policy_c_client_rejects_other_repositories(value):
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.GitHub("token", repository=value)
    assert code(exc) == "REPOSITORY_OR_TOKEN_INVALID"


def test_policy_c_client_passes_the_route():
    assert auto_integrate.GitHub("token").repository == OLD_REPO
    assert auto_integrate.GitHub("token", repository=OLD_REPO).repository == OLD_REPO


class RunsApi:
    def __init__(self, runs):
        self.runs = runs

    def request(self, method, path, data=None, **_):
        assert method == "GET"
        return {"workflow_runs": self.runs}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_policy_c_label_train_runs_ignore_other_repositories(value):
    run = {"created_at": "2026-12-24T10:00:00Z", "head_branch": "x", "conclusion": "success",
           "head_repository": repo_field(value)}
    assert auto_integrate._label_train_runs(RunsApi([run]), "x", "2026-12-24T09:00:00Z") == []


def test_policy_c_label_train_runs_keep_the_route():
    run = {"created_at": "2026-12-24T10:00:00Z", "head_branch": "x", "conclusion": "success",
           "head_repository": {"full_name": OLD_REPO}}
    assert auto_integrate._label_train_runs(RunsApi([run]), "x", "2026-12-24T09:00:00Z") == [run]


class PullApi:
    def __init__(self, pr):
        self.pr = pr

    def request(self, method, path, data=None, **_):
        return self.pr


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_policy_c_human_label_rejects_a_fork(value):
    pr = _pr(head=value)
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.evaluate_human_labeled(PullApi(pr), 9)
    assert code(exc) == "HUMAN_PR_FORK_NOT_ALLOWED"


def test_policy_c_human_label_passes_the_route():
    pr = dict(_pr(), labels=[])
    try:
        auto_integrate.evaluate_human_labeled(PullApi(pr), 9)
    except auto_integrate.PolicyBlocked as exc:
        assert str(exc) != "HUMAN_PR_FORK_NOT_ALLOWED"


class SweepApi:
    def __init__(self, pulls):
        self.pulls = pulls

    def pages(self, path, _):
        return self.pulls


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_policy_c_sweep_lists_no_pr_of_another_repository(value, monkeypatch):
    seen = []
    monkeypatch.setattr(auto_integrate, "evaluate_one", lambda api, number: seen.append(number) or "X")
    monkeypatch.setattr(auto_integrate, "human_labeled_candidate", lambda row: False)
    row = {"number": 9, "user": {"login": OLD_BOT},
           "head": {"ref": "lf/implemented-registry/0123456789ab", "repo": repo_field(value)}}
    auto_integrate.run(SweepApi([row]), None, scheduled=True)
    assert seen == []


def test_policy_c_sweep_lists_the_route(monkeypatch):
    seen = []
    monkeypatch.setattr(auto_integrate, "evaluate_one", lambda api, number: seen.append(number) or "X")
    monkeypatch.setattr(auto_integrate, "human_labeled_candidate", lambda row: False)
    row = {"number": 9, "user": {"login": OLD_BOT},
           "head": {"ref": "lf/implemented-registry/0123456789ab", "repo": {"full_name": OLD_REPO}}}
    auto_integrate.run(SweepApi([row]), None, scheduled=True)
    assert seen == [9]


def _env(monkeypatch, value):
    if value is MISSING:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_REPOSITORY", value)


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_policy_c_entrypoint_rejects_other_repositories(value, monkeypatch):
    _env(monkeypatch, value)
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.main()
    assert code(exc) == "REPOSITORY_INVALID"


def test_policy_c_entrypoint_passes_the_route(monkeypatch):
    _env(monkeypatch, OLD_REPO)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    with pytest.raises(auto_integrate.PolicyBlocked) as exc:
        auto_integrate.main()
    assert code(exc) == "EVENT_PATH_MISSING"


# -- CP3.5: the verified integration of a native run --------------------------------

def _nvi_run(value=OLD_REPO):
    return {"id": 5, "conclusion": "success", "status": "completed", "run_attempt": 1,
            "event": "workflow_run", "head_branch": "main", "repository": repo_field(value),
            "path": nvi.WORKFLOW + "@refs/heads/main"}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_cp35_run_rejects_other_repositories(value):
    with pytest.raises(nvi.IntegrationBlocked) as exc:
        nvi.verify_run(_nvi_run(value), {"jobs": []}, 5)
    assert code(exc) == "CP35_NATIVE_RUN_UNTRUSTED"


def test_cp35_run_passes_the_route():
    with pytest.raises(nvi.IntegrationBlocked) as exc:
        nvi.verify_run(_nvi_run(), {"jobs": []}, 5)
    assert code(exc) != "CP35_NATIVE_RUN_UNTRUSTED"


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_cp35_lifecycle_reader_rejects_other_repositories(value, monkeypatch):
    _env(monkeypatch, value)
    monkeypatch.setattr(nvi, "github_issue_api", lambda path: pytest.fail("read without the route"))
    with pytest.raises(nvi.RequestStateError) as exc:
        nvi.lifecycle_api("issues/1")
    assert exc.value.cause == "GITHUB_AUTH"


def test_cp35_lifecycle_reader_passes_the_route(monkeypatch):
    _env(monkeypatch, OLD_REPO)
    monkeypatch.setattr(nvi, "github_issue_api", lambda path: {"read": path})
    assert nvi.lifecycle_api("issues/1") == {"read": "issues/1"}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_cp35_entrypoint_rejects_other_repositories(value, monkeypatch):
    _env(monkeypatch, value)
    monkeypatch.setattr(sys, "argv", ["native_verified_integration.py", "--run-id", "5"])
    monkeypatch.setattr(nvi, "get_verified_patch", lambda run_id: pytest.fail("read without the route"))
    with pytest.raises(nvi.IntegrationBlocked) as exc:
        nvi.main()
    assert code(exc) == "CP35_RUN_ID_OR_REPOSITORY_INVALID"


def test_cp35_entrypoint_passes_the_route(monkeypatch):
    _env(monkeypatch, OLD_REPO)
    monkeypatch.setattr(sys, "argv", ["native_verified_integration.py", "--run-id", "5"])
    seen = []

    def stop(run_id):
        seen.append(run_id)
        raise nvi.IntegrationBlocked("CP35_STOP_AFTER_GUARD")

    monkeypatch.setattr(nvi, "get_verified_patch", stop)
    try:
        nvi.main()
    except nvi.IntegrationBlocked as exc:
        assert str(exc) == "CP35_STOP_AFTER_GUARD"
    assert seen == [5]


# -- the Train handoff -------------------------------------------------------------

def _merged(base=OLD_REPO, head=OLD_REPO):
    pr = {"number": 9, "merged": True, "merge_commit_sha": SHA,
          "base": {"ref": "main", "repo": repo_field(base)},
          "head": {"ref": "lf/x", "repo": repo_field(head), "sha": HEAD}}
    commit = {"sha": SHA, "parents": [{"sha": "c" * 40}, {"sha": HEAD}],
              "commit": {"message": "Merge PR #9 via sandbox-train\n\nbody"}}
    return pr, commit


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
@pytest.mark.parametrize("side", ["base", "head"])
def test_handoff_merge_rejects_other_repositories(value, side):
    pr, commit = _merged(**{side: value})
    with pytest.raises(train_handoff.HandoffBlocked) as exc:
        train_handoff.verify_merge(pr, commit, 9, SHA, first_parent=False)
    assert code(exc) == "HANDOFF_MERGE_UNTRUSTED"


def test_handoff_merge_passes_the_route_and_needs_the_train_subject():
    pr, commit = _merged()
    assert train_handoff.verify_merge(pr, commit, 9, SHA, first_parent=False) == "lf/x"
    for subject in ("Merge PR #8 via sandbox-train", "Merge PR #9 via sandbox-train ",
                    "Merge pull request #9 from x"):
        other = dict(commit, commit={"message": subject})
        with pytest.raises(train_handoff.HandoffBlocked) as exc:
            train_handoff.verify_merge(pr, other, 9, SHA, first_parent=False)
        assert code(exc) == "HANDOFF_MERGE_NOT_TRAIN"


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_handoff_entrypoint_rejects_other_repositories(value, monkeypatch):
    _env(monkeypatch, value)
    monkeypatch.setattr(sys, "argv", ["train_handoff.py", "--pr", "9", "--merge-sha", SHA,
                                      "--train-run-id", "1"])
    monkeypatch.setattr(train_handoff, "dispatch", lambda *a: pytest.fail("dispatched"))
    with pytest.raises(train_handoff.HandoffBlocked) as exc:
        train_handoff.main()
    assert code(exc) == "HANDOFF_REPOSITORY_INVALID"


def test_handoff_entrypoint_passes_the_route(monkeypatch, capsys):
    _env(monkeypatch, OLD_REPO)
    monkeypatch.setattr(sys, "argv", ["train_handoff.py", "--pr", "9", "--merge-sha", SHA,
                                      "--train-run-id", "1"])
    monkeypatch.setattr(train_handoff, "Github", lambda token: object())
    monkeypatch.setattr(train_handoff, "dispatch", lambda api, pr, sha, run, mapping: {"ok": pr})
    train_handoff.main()
    assert json.loads(capsys.readouterr().out) == {"ok": 9}


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_handoff_base_alert_needs_the_route(value, monkeypatch):
    _env(monkeypatch, value)
    monkeypatch.setenv("GITHUB_RUN_ID", "77")
    monkeypatch.setitem(sys.modules, "request_failure_notify", None)   # an import would fail
    assert train_handoff.alert_exact_base_block(ValueError("BASE_NO_VERDE:x"), 9, SHA) is None


def test_handoff_base_alert_passes_the_route(monkeypatch, capsys):
    _env(monkeypatch, OLD_REPO)
    monkeypatch.setenv("GITHUB_RUN_ID", "77")
    sent = []
    fake = type(sys)("request_failure_notify")
    fake.Github = lambda token: "api"
    fake.emit = lambda api, run, jobs: sent.append(run) or "SENT"
    monkeypatch.setitem(sys.modules, "request_failure_notify", fake)
    url = f"https://github.com/{OLD_REPO}/actions/runs/5"
    train_handoff.alert_exact_base_block(ValueError("BASE_NO_VERDE:" + url), 9, SHA)
    assert "HANDOFF_BASE_ALERT:SENT" in capsys.readouterr().out
    assert sent[0]["repository"] == {"full_name": OLD_REPO}
    assert sent[0]["main_ci_url"] == url


# -- PG-06: receipts only on the route's main ----------------------------------------

def _capture_env(monkeypatch, tmp_path, value, workflow_repo=OLD_REPO):
    command = "time-service-lint"
    job, _check, _step, relative, argv = pg06_baseline.COMMANDS[command]
    _env(monkeypatch, value)
    for key, val in {"GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "push",
                     "GITHUB_JOB": job, "GITHUB_WORKSPACE": str(tmp_path), "GITHUB_SHA": SHA,
                     "GITHUB_WORKFLOW_SHA": SHA, "RUNNER_TEMP": str(tmp_path / "tmp"),
                     "GITHUB_WORKFLOW_REF": workflow_repo + "/.github/workflows/ci.yml@refs/heads/main"
                     }.items():
        monkeypatch.setenv(key, val)
    (tmp_path / relative).mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path / relative)
    ran, snapshots, gits = [], [], []
    monkeypatch.setattr(pg06_baseline, "run_once", lambda a, **k: ran.append(a) or 0)
    monkeypatch.setattr(pg06_baseline, "snapshot", lambda root: snapshots.append(root) or (SHA, "t" * 40, True))

    def git(*args):
        gits.append(args)
        raise OSError("STOP_AFTER_GUARD")

    monkeypatch.setattr(pg06_baseline, "git", git)
    return command, argv, ran, snapshots, gits


@pytest.mark.parametrize("value", OTHER_REPOS + (MISSING,))
def test_pg06_receipt_needs_the_route_repository(value, monkeypatch, tmp_path):
    command, argv, ran, snapshots, gits = _capture_env(monkeypatch, tmp_path, value)
    assert pg06_baseline.capture(command, argv) == 0
    assert ran == [argv] and snapshots == [] and gits == []     # ordinary CI, no receipt


@pytest.mark.parametrize("value", OTHER_REPOS)
def test_pg06_receipt_needs_the_route_workflow_ref(value, monkeypatch, tmp_path):
    command, argv, ran, snapshots, gits = _capture_env(monkeypatch, tmp_path, OLD_REPO, workflow_repo=value)
    assert pg06_baseline.capture(command, argv) == 0
    assert ran == [argv] and len(snapshots) == 1 and gits == []  # refused before any receipt field


def test_pg06_receipt_passes_the_route(monkeypatch, tmp_path):
    command, argv, ran, snapshots, gits = _capture_env(monkeypatch, tmp_path, OLD_REPO)
    assert pg06_baseline.capture(command, argv) == 0
    assert len(snapshots) == 1 and len(gits) == 1                # reached the receipt fields
