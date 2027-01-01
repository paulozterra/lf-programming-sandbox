"""CHG-1206 (E0, PR 3): the examiner and the programmer read the route's
identity from pilot/config/route_identity.py, with the same values and bytes.

Each replaced constant is compared with the literal it had before; every file
still loads by path without the package (python3 -I); the guard and the
``head=`` filter touched still reject another repository, a fork and another
owner; every bot filter touched still rejects any other author; and the two
environment scripts of the routines still start from a clean clone
(programmer_env.sh keeps its URLs, the bootstrap pointer, checked here
against ROUTE_REPO).
"""
from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OLD_REPO = "paulozterra/lf-programming-sandbox"
OLD_BOT = "github-actions[bot]"
OLD_PROJECT = "lf_java"

ZONE2 = (
    "pilot/exam_issue_lifecycle.py",
    "pilot/exam_policy.py",
    "pilot/orchestrator/exam_reference_gate.py",
    "pilot/orchestrator/exam_t40_failure.py",
    "pilot/orchestrator/examiner_claim.py",
    "pilot/orchestrator/examiner_queue.py",
    "pilot/orchestrator/programmer_claim.py",
    "pilot/orchestrator/programmer_label.py",
    "pilot/orchestrator/programmer_queue.py",
    "pilot/orchestrator/programmer_watchdog.py",
    "pilot/orchestrator/publish_exam.py",
    "pilot/orchestrator/t40_infra_rerun.py",
)
WITH_REPO = ("exam_t40_failure", "examiner_claim", "examiner_queue", "programmer_claim",
             "programmer_queue", "t40_infra_rerun")
WITH_BOT = ("exam_t40_failure", "examiner_claim", "examiner_queue", "programmer_label",
            "programmer_queue", "programmer_watchdog")
# The kinds this PR replaces. The guard of exam_t40_failure stays a guard (it
# compares GITHUB_REPOSITORY with REPO, now ROUTE_REPO): it is still counted.
REPLACED_KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "bot",
                  "project_ref", "split")
OTHER_REPOS = ("someone/lf-programming-sandbox",      # a fork
               "paulozterra/saly-main",                # another repository of the owner
               "Paulozterra/lf-programming-sandbox",   # case
               "paulozterra/lf-programming-sandbox ",  # trailing space
               "paulozterra/lf-programming-sandbox-fork", "")
OTHER_LOGINS = ("github-actions", "Github-Actions[bot]", "github-actions[bot] ",
                "sandbox-train[bot]", "dependabot[bot]", "paulozterra", "someone")


def orch(name: str):
    return importlib.import_module("pilot.orchestrator." + name)


def inventory() -> dict:
    return json.loads((ROOT / "pilot/config/route_identity_inventory.json").read_text("utf-8"))


# ---- the zone no longer writes its identity by hand -----------------------

def test_zone2_has_no_identity_literal_left():
    kinds = inventory()["kinds"]
    for kind in REPLACED_KINDS:
        left = sorted(p for p in kinds[kind] if p in ZONE2)
        assert left == [], (kind, left)
    # The one guard left in the zone compares with the module's fixed value.
    assert sorted(p for p in kinds["repo_env_guard"] if p in ZONE2) == [
        "pilot/orchestrator/exam_t40_failure.py"]
    src = (ROOT / "pilot/orchestrator/exam_t40_failure.py").read_text("utf-8")
    assert 'os.environ.get("GITHUB_REPOSITORY") != REPO:' in src


def test_inventory_totals_after_zone2():
    """CHG-1205's totals minus this PR's uses (before -> after); later E0 PRs
    only remove uses, so the totals never go back above these."""
    totals = {k: v["uses"] for k, v in inventory()["totals"].items()}
    assert totals["repo"] <= 36 - 9            # 7 .py + the 2 URLs of programmer_env.sh
    assert totals["head_filter"] <= 9 - 1
    assert totals["bot"] <= 94 - 10
    assert totals["project_ref"] <= 12 - 3
    # Untouched: guards, the environment's repository, merge subjects, checks,
    # labels and branch prefixes (frozen in E0).
    assert totals["repo_env_guard"] <= 28 and totals["repo_env_other"] <= 32
    assert totals["merge_subject"] <= 17 and totals["required_check"] <= 31
    assert totals["label"] <= 271 and totals["branch_prefix"] <= 312


def test_programmer_env_is_an_explained_exception():
    sys.path.insert(0, str(ROOT / "pilot/config"))
    import route_identity_inventory as inv
    reason = inv.excluded("pilot/orchestrator/programmer_env.sh")
    assert reason and "antes de clonar" in reason
    # Only that script: the examiner's is code of the route, scanned as always.
    assert inv.excluded("pilot/orchestrator/examiner_env.sh") is None


# ---- each replaced constant equals its old literal ------------------------

@pytest.mark.parametrize("name", WITH_REPO)
def test_repo_constant_is_the_same(name):
    assert orch(name).REPO == OLD_REPO


@pytest.mark.parametrize("name", WITH_BOT)
def test_bot_constant_is_the_same(name):
    assert orch(name).BOT == OLD_BOT


def test_project_ref_defaults_are_the_same(monkeypatch):
    gate = orch("exam_reference_gate")
    assert inspect.signature(gate.simulated_registration).parameters["project"].default is None  # CHG-1148: the active project's
    pe = orch("publish_exam")
    seen = {}

    def capture(self, args=None, namespace=None):
        seen["parser"] = self
        raise SystemExit(99)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", capture)
    with pytest.raises(SystemExit):
        pe.main()
    assert seen["parser"].get_default("project_ref") == OLD_PROJECT
    src = (ROOT / "pilot/orchestrator/publish_exam.py").read_text("utf-8")
    assert 'project=getattr(a, "project_ref", None) or project_ref())' in src   # CHG-1148
    assert pe.project_ref() == OLD_PROJECT


def test_publish_exam_reads_the_same_api_path(monkeypatch):
    pe = orch("publish_exam")
    calls = []

    class Done:
        stdout = '{"ok": true}'

    def run(argv, **kw):
        calls.append(argv)
        return Done()

    monkeypatch.setattr(pe.subprocess, "run", run)
    assert pe.lifecycle_api("issues/1") == {"ok": True}
    assert calls == [["gh", "api", "repos/" + OLD_REPO + "/issues/1"]]


# ---- guard and head= filter: another repository is still refused -----------

def test_exam_t40_guard_refuses_other_repositories(monkeypatch, capsys):
    ef = orch("exam_t40_failure")

    class NoApi:
        def __init__(self):
            raise AssertionError("the guard let a foreign repository through")

    monkeypatch.setattr(ef, "GhApi", NoApi)
    for repo in OTHER_REPOS:
        monkeypatch.setenv("GITHUB_REPOSITORY", repo)
        assert ef.main(["--run-id", "1"]) == 1
        assert json.loads(capsys.readouterr().out)["status"] == "EXAM_T40_REPOSITORY_INVALID"
    monkeypatch.delenv("GITHUB_REPOSITORY")
    assert ef.main(["--run-id", "1"]) == 1
    capsys.readouterr()

    class Reached(Exception):
        pass

    class Api:
        def __init__(self):
            raise Reached()

    monkeypatch.setattr(ef, "GhApi", Api)
    monkeypatch.setenv("GITHUB_REPOSITORY", OLD_REPO)
    with pytest.raises(Reached):
        ef.main(["--run-id", "1"])


def _pr(full_name, ref="exam/req1x", sha="a" * 40):
    return {"number": 7, "head": {"ref": ref, "sha": sha, "repo": {"full_name": full_name}}}


def test_exam_pr_head_filter_same_bytes_and_forks_refused():
    ef = orch("exam_t40_failure")
    asked = []

    class Api:
        def __init__(self, rows):
            self.rows = rows

        def get(self, path):
            asked.append(path)
            return self.rows

    assert ef.exam_pr(Api([_pr(OLD_REPO)]), "req1x", "a" * 40)["number"] == 7
    # The same bytes as the literal it replaces.
    assert asked == ["pulls?state=open&head=paulozterra:exam/req1x&per_page=10"]
    for other in OTHER_REPOS:
        with pytest.raises(ef.Refused, match="EXAM_T40_PR_NOT_OPEN"):
            ef.exam_pr(Api([_pr(other)]), "req1x", "a" * 40)
    with pytest.raises(ef.Refused, match="EXAM_T40_PR_NOT_OPEN"):
        ef.exam_pr(Api([_pr(OLD_REPO, ref="exam/req1y")]), "req1x", "a" * 40)


def _run(repo=OLD_REPO, head=OLD_REPO):
    return {"id": 5, "run_attempt": 1, "path": ".github/workflows/exam-rehearsal.yml",
            "repository": {"full_name": repo}, "head_repository": {"full_name": head},
            "event": "pull_request", "status": "completed", "conclusion": "failure",
            "head_sha": "b" * 40, "head_branch": "exam/req1x"}


def test_failed_exam_run_refuses_forks_and_other_repositories():
    ef = orch("exam_t40_failure")
    assert ef.failed_exam_run(_run()) == "req1x"
    for other in OTHER_REPOS:
        for run in (_run(repo=other), _run(head=other)):
            with pytest.raises(ef.Refused, match="EXAM_T40_RUN_UNTRUSTED"):
                ef.failed_exam_run(run)


def test_t40_infra_rerun_refuses_forks_and_other_repositories():
    tr = orch("t40_infra_rerun")
    assert tr.rehearsal_run(_run()) is True
    for other in OTHER_REPOS:
        assert tr.rehearsal_run(_run(repo=other)) is False
        assert tr.rehearsal_run(_run(head=other)) is False


# ---- bot filters: any other author is still refused -----------------------

def test_t40_infra_rerun_counts_only_the_bot_notice():
    tr = orch("t40_infra_rerun")
    marker = f"<!-- {tr.MARKER}:req1x:5 -->"
    assert tr.already_announced([{"user": {"login": OLD_BOT}, "body": marker}], "req1x", 5)
    for login in OTHER_LOGINS:
        assert not tr.already_announced([{"user": {"login": login}, "body": marker}], "req1x", 5)


def _exam_issue(login, task="req1x", slug="req-1"):
    return {"number": 3, "state": "open", "user": {"login": login},
            "title": f"EXAM_REQUEST: {task}", "labels": [{"name": "exam-request"}],
            "body": f"- Pedido: `{slug}`\n- Task ID: `{task}`\n"}


def test_exam_policy_trusts_only_the_bot_issue():
    from pilot import exam_policy as ep
    paths = ["pilot/holdouts/req1x.oracle.json.age", "pilot/runs/req-1/claude_meta/req1x.json"]

    class Api:
        def __init__(self, issues):
            self.issues = issues
            self.asked = []

        def request(self, method, path):
            self.asked.append(path)
            return {"permission": "read"}

        def pages(self, path, _):
            return self.issues

    # The examiner's account (a person with write access) publishes the exam;
    # only the bot's own exam-request issue is trusted.
    api = Api([_exam_issue(OLD_BOT)])
    api.request = lambda method, path: {"permission": "write"}
    assert ep.verify_issue(api, "lf/exam/req1x", paths, "paulozterra") == 3
    for login in OTHER_LOGINS:
        other = Api([_exam_issue(login)])
        other.request = lambda method, path: {"permission": "write"}
        with pytest.raises(ep.ExamBlocked, match="EXAM_REQUEST_UNVERIFIED"):
            ep.verify_issue(other, "lf/exam/req1x", paths, "paulozterra")
    # An author without write access, or one that only looks like the bot, is
    # refused (the bot's own login fails the author pattern, as before).
    for author in ("github-actions", "someone"):
        api = Api([_exam_issue(OLD_BOT)])
        with pytest.raises(ep.ExamBlocked, match="EXAM_AUTHOR_UNTRUSTED"):
            ep.verify_issue(api, "lf/exam/req1x", paths, author)
        assert api.asked == [f"/collaborators/{author}/permission"]
    with pytest.raises(ep.ExamBlocked, match="EXAM_AUTHOR_UNTRUSTED"):
        ep.verify_issue(Api([_exam_issue(OLD_BOT)]), "lf/exam/req1x", paths, OLD_BOT)


def test_exam_issue_lifecycle_trusts_only_the_bot_issue():
    from pilot import exam_issue_lifecycle as el

    class Api:
        def __init__(self, issues):
            self.issues = issues

        def call(self, method, path):
            return self.issues

    assert el.issue_for(Api([_exam_issue(OLD_BOT)]), "req1x", "req-1")["number"] == 3
    for login in OTHER_LOGINS:
        assert el.issue_for(Api([_exam_issue(login)]), "req1x", "req-1") is None


def test_examiner_queue_reads_only_the_bot_requests():
    eq = orch("examiner_queue")
    good = {"number": 4, "state": "open", "user": {"login": OLD_BOT},
            "labels": [{"name": "exam-request"}], "title": "EXAM_REQUEST: req1x",
            "body": ("<!-- LF_EXAM_REQUEST_TASK:req1x -->\n- Task ID: `req1x`\n- Pedido: `req-1`\n"
                     "- Lote: `SOL-1`\n- Rutas de escritura: `[\"apps/x.py\"]`\n- REQ: `[\"REQ-X\"]`\n")}
    parsed = eq.parse_request(good)
    assert parsed is not None and parsed["task"] == "req1x"
    for login in OTHER_LOGINS:
        assert eq.parse_request(dict(good, user={"login": login})) is None


def test_examiner_claim_bot_and_trusted_rows():
    ec = orch("examiner_claim")
    assert ec._bot({"user": {"login": OLD_BOT}})
    for login in OTHER_LOGINS:
        assert not ec._bot({"user": {"login": login}})
    # The bot is never a trusted person, whatever association GitHub reports.
    for assoc in ("OWNER", "MEMBER", "COLLABORATOR"):
        assert not ec._trusted({"user": {"login": OLD_BOT}, "author_association": assoc})


def test_programmer_label_never_takes_the_bot_as_owner():
    pl = orch("programmer_label")
    pa = orch("programmer_assignment")

    def events(actor):
        return [{"event": "labeled", "label": {"name": pa.OWNER_LABEL}, "actor": {"login": actor},
                 "created_at": "2026-12-23T10:00:00Z"}]

    admin = lambda path: {"permission": "admin"}  # noqa: E731
    assert pl.owner_event(admin, lambda p: events("paulozterra"), 1, "claude") == {
        "actor": "paulozterra", "at": "2026-12-23T10:00:00Z"}
    assert pl.owner_event(admin, lambda p: events(OLD_BOT), 1, "claude") is None


# ---- every file still loads without the package ---------------------------

@pytest.mark.parametrize("rel", ZONE2)
def test_loads_route_identity_by_path_without_sys_path(rel):
    src = (ROOT / rel).read_text("utf-8")
    depth = rel.count("/") - 1
    assert (f'Path(__file__).resolve().parents[{depth}] / "config" / "route_identity.py"'
            in src)
    assert "sys.path" not in src.split("_RI.loader.exec_module(route_identity)")[0].split(
        "spec_from_file_location")[1]


@pytest.mark.parametrize("rel", ("pilot/orchestrator/examiner_claim.py",
                                 "pilot/orchestrator/examiner_queue.py",
                                 "pilot/orchestrator/programmer_queue.py",
                                 "pilot/orchestrator/programmer_claim.py"))
def test_routine_scripts_start_from_a_clean_clone(rel, tmp_path):
    """The routines run these as scripts on a fresh clone of main."""
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(clone)], check=True)
    # The working tree of this PR, over the clone's HEAD.
    for path in (*ZONE2, "pilot/config/route_identity.py"):
        shutil.copy2(ROOT / path, clone / path)
    done = subprocess.run([sys.executable, "-I", rel, "--help"], cwd=clone,
                          capture_output=True, text=True, timeout=120,
                          env={"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)})
    assert done.returncode == 0, done.stderr[-2000:]
    assert "usage:" in done.stdout


# ---- the routines' environment scripts -------------------------------------

def test_programmer_env_urls_are_the_route_repository():
    ri = orch("programmer_claim").route_identity
    src = (ROOT / "pilot/orchestrator/programmer_env.sh").read_text("utf-8")
    assert f'repo_url="https://github.com/{ri.ROUTE_REPO}"' in src
    assert f'raw_url="https://raw.githubusercontent.com/{ri.ROUTE_REPO}/main/pilot/orchestrator"' in src
    doc = (ROOT / "pilot/orchestrator/PROGRAMADOR_AUTOMATICO.md").read_text("utf-8")
    urls = set(re.findall(r"https://raw\.githubusercontent\.com/([^/\s]+/[^/\s]+)/", doc))
    assert urls == {ri.ROUTE_REPO}


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def test_programmer_env_check_and_clone_from_a_clean_copy(tmp_path):
    """From this checkout: ``check`` starts, and ``clone`` builds the routine's
    clone of main from a local stand-in of the repository (its URL rewritten
    only through git's own insteadOf, in an isolated git configuration)."""
    home = tmp_path / "home"
    home.mkdir()
    # No GitHub login in a test: gh answers as an unauthenticated session would.
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "gh").write_text("#!/bin/sh\nexit 1\n")
    (fake / "gh").chmod(0o755)
    gitconfig = tmp_path / "gitconfig"
    env = {"PATH": f"{fake}:{os.environ.get('PATH', '')}", "HOME": str(home),
           "GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1"}
    # The repository's stand-in: a bare copy whose main is this checkout's main
    # as GitHub has it (origin/main), plus this PR's working tree.
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, env=env)
    # A push leaves git maintenance running in the background on the receiving
    # side. Its short-lived files under objects/ (lock, temporary commit-graph)
    # break a clone by local path that starts meanwhile, so it is off here.
    subprocess.run(["git", "-C", str(origin), "config", "maintenance.auto", "false"], check=True, env=env)
    base = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    subprocess.run(["git", "-C", str(ROOT), "push", "-q", str(origin), f"{base}:refs/heads/main"],
                   check=True, env=env)
    subprocess.run(["git", "config", "--file", str(gitconfig),
                    f"url.{origin}.insteadOf", f"https://github.com/{OLD_REPO}"], check=True)
    script = ROOT / "pilot/orchestrator/programmer_env.sh"
    clean = {k: v for k, v in env.items()}
    done = subprocess.run(["bash", str(script), "check"], env=clean, capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "PROGRAMMER_ENV_NO_SECRET"
    dest = tmp_path / "work"
    done = subprocess.run(["bash", str(script), "clone", str(dest)], env=clean, capture_output=True,
                          text=True, timeout=300)
    # Ready, or provisional identity without a gh login: never a clone failure.
    assert "PROGRAMMER_ENV_NOT_READY" not in done.stderr, done.stderr
    assert (dest / ".git").is_dir(), f"rc={done.returncode}: {done.stderr}"
    assert not (dest / "pilot/holdouts").exists()
    assert (dest / "pilot/config/route_identity.py").is_file()
    assert "PROGRAMMER_IDENTITY_PROVISIONAL:owner" in done.stdout, done.stdout


def test_examiner_env_check_starts_from_a_clean_clone(tmp_path):
    """--check never changes anything; from a clean clone it starts and gives
    one of its typed answers (here the container may lack the Worker's tools)."""
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(clone)], check=True)
    done = subprocess.run(["bash", "pilot/orchestrator/examiner_env.sh", "--check"], cwd=clone,
                          env={"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path),
                               "LF_EXAMINER_ENV_FILE": str(tmp_path / "env"),
                               "LF_EXAMINER_BIN_DIR": str(tmp_path / "bin")},
                          capture_output=True, text=True, timeout=180)
    assert done.returncode in (0, 1, 3), done.stderr
    assert re.match(r"EXAMINER_ENV_(READY|NOT_READY:|PARTIAL:)", done.stdout.strip()), done.stdout
    assert not (tmp_path / "env").exists()


# ---- the consumers of route_identity are declared --------------------------

def test_consumers_are_the_config_files_zone1_and_zone2():
    spec = importlib.util.spec_from_file_location("z1_test", ROOT / "pilot/test_chg1205_identity_zone1.py")
    z1 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(z1)
    out = subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "route_identity", "--",
                          "*.py", "*.sh", "*.yml", ":!*test_*.py"],
                         capture_output=True, text=True, check=True).stdout.split()
    # CHG-1207: later zones add consumers; this one's files are all among them
    # (test_chg1207_identity_zone3 checks the exact set).
    assert {".github/workflows/ci.yml", "pilot/config/route_identity.py",
            "pilot/config/route_identity_inventory.py", *z1.ZONE1, *ZONE2} <= set(out)
