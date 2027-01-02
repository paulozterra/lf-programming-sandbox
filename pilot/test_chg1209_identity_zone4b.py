"""CHG-1209 (E0, PR 5b): the Worker and the programmer's precheck (with the S2
signal, the visible feedback, the format fix, attempt admission, the push
notice, the manual pilot, T40, the infrastructure retry and the T23 repair)
read the route's identity from pilot/config/route_identity.py, with the same
values and the same bytes.

Each replaced constant is compared with the literal it had before; every bot
filter touched still rejects any other author; and each of the six guards of
the zone (precheck admission, S2 publication, feedback publication, the format
fix, attempt admission and the pilot manifest) still rejects a fork, another
repository of the same owner, other spellings, an empty value and a missing
one, run the way its workflow runs it, while the route's own value passes.
The repository read from the environment and never compared
(native_format_history, native_format_activation) is left as it was.
"""
from __future__ import annotations

import fnmatch
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "pilot" / "worker_v08"
for _entry in (str(ROOT), str(WORKER), str(ROOT / "pilot" / "orchestrator"),
               str(ROOT / "vendor" / "programming-agent" / "src")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from pilot.config import route_identity  # noqa: E402

OLD_REPO = "paulozterra/lf-programming-sandbox"
OLD_BOT = "github-actions[bot]"
OLD_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
OLD_PROJECT = "lf_java"

ZONE4B = (
    "pilot/orchestrator/feedback_scope.py",
    "pilot/orchestrator/native_infra_retry.py",
    "pilot/orchestrator/native_route_recovery.py",
    "pilot/worker_v08/exam_rehearsal.py",
    "pilot/worker_v08/native_feedback_delivery.py",
    "pilot/worker_v08/native_format_fix.py",
    "pilot/worker_v08/native_format_history.py",
    "pilot/worker_v08/native_precheck.py",
    "pilot/worker_v08/native_push_failure_notify.py",
    "pilot/worker_v08/native_run_history.py",
    "pilot/worker_v08/native_s2_signal.py",
    "pilot/worker_v08/run_live_pilot.py",
)
# Read from the environment and never compared: not touched in E0.
UNTOUCHED_ENV = ("pilot/worker_v08/native_format_activation.py",
                 "pilot/worker_v08/native_format_history.py")
REPLACED_KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "bot",
                  "project_ref", "split")
OTHER_REPOS = ("someone/lf-programming-sandbox",      # a fork
               "paulozterra/saly-main",                # another repository of the owner
               "Paulozterra/lf-programming-sandbox",   # case
               "paulozterra/lf-programming-sandbox ",  # trailing space
               " paulozterra/lf-programming-sandbox",  # leading space
               "paulozterra/lf-programming-sandbox-fork",
               "paulozterra/lf-programming-sandbox/x",
               "")                                     # empty
OTHER_LOGINS = ("github-actions", "Github-Actions[bot]", "github-actions[bot] ",
                "sandbox-train[bot]", "dependabot[bot]", "paulozterra", "someone", "")
MISSING = None


def load(rel: str):
    path = ROOT / rel
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    name = "z4b_" + rel.replace("/", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def inventory() -> dict:
    return json.loads((ROOT / "pilot/config/route_identity_inventory.json").read_text("utf-8"))


# ---- the zone no longer writes its identity by hand -----------------------

def test_zone4b_has_no_identity_literal_left():
    kinds = inventory()["kinds"]
    for kind in REPLACED_KINDS:
        left = sorted(p for p in kinds[kind] if p in ZONE4B)
        assert left == [], (kind, left)


def test_untouched_environment_reads_are_kept():
    """The repository read from the environment without a comparison stays as
    on main (owner: not in E0)."""
    kinds = inventory()["kinds"]
    for rel in UNTOUCHED_ENV:
        assert kinds["repo_env_other"].get(rel) == 1, rel
    assert 'history._api(os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"], route)' in (
        ROOT / "pilot/worker_v08/native_format_activation.py").read_text("utf-8")
    assert 'repo, token = os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"]' in (
        ROOT / "pilot/worker_v08/native_format_history.py").read_text("utf-8")
    assert 'admit_attempt(repository=os.environ["GITHUB_REPOSITORY"],' in (
        ROOT / "pilot/worker_v08/native_run_history.py").read_text("utf-8")


def test_inventory_totals_after_zone4b():
    """CHG-1208's totals minus this PR's uses (before -> after)."""
    totals = {k: v["uses"] for k, v in inventory()["totals"].items()}
    assert totals["repo"] <= 16 - 8
    assert totals["bot"] <= 44 - 10
    assert totals["project_ref"] <= 3 - 1
    assert totals["repo_env_guard"] <= 28 and totals["repo_env_other"] <= 32


# ---- same values -----------------------------------------------------------

def test_module_values_are_the_old_literals():
    assert route_identity.ROUTE_REPO == OLD_REPO
    assert route_identity.ACTIONS_BOT == OLD_BOT
    assert route_identity.PROJECT_REF == OLD_PROJECT


@pytest.mark.parametrize("rel", ("pilot/worker_v08/native_precheck.py",
                                 "pilot/worker_v08/native_s2_signal.py",
                                 "pilot/worker_v08/native_feedback_delivery.py",
                                 "pilot/worker_v08/native_format_fix.py",
                                 "pilot/worker_v08/native_push_failure_notify.py"))
def test_repo_constant_is_the_same(rel):
    assert load(rel).REPO == OLD_REPO


def test_bot_constants_are_the_same():
    assert load("pilot/worker_v08/native_s2_signal.py").TRUSTED == OLD_BOT
    assert load("pilot/orchestrator/feedback_scope.py").BOT == OLD_BOT
    # The push notice compares the commit author's e-mail: the same bytes.
    assert load("pilot/worker_v08/native_push_failure_notify.py").BOT == OLD_EMAIL


@pytest.mark.parametrize("rel,count", (("pilot/worker_v08/native_precheck.py", 1),
                                       ("pilot/worker_v08/native_feedback_delivery.py", 1),
                                       ("pilot/worker_v08/native_format_fix.py", 1),
                                       ("pilot/worker_v08/native_format_history.py", 1),
                                       ("pilot/worker_v08/native_push_failure_notify.py", 1),
                                       ("pilot/orchestrator/native_route_recovery.py", 2)))
def test_each_bot_comparison_reads_the_module(rel, count):
    source = (ROOT / rel).read_text("utf-8")
    assert source.count('.get("login") == route_identity.ACTIONS_BOT') == count
    assert load(rel).route_identity.ACTIONS_BOT == OLD_BOT


def test_s2_trusted_comment_filter_is_the_same():
    s2 = load("pilot/worker_v08/native_s2_signal.py")
    assert s2._trusted({"user": {"login": OLD_BOT}, "body": "x", "id": 7}) is True
    for login in OTHER_LOGINS:
        assert s2._trusted({"user": {"login": login}, "body": "x", "id": 7}) is False, login
    assert not s2._trusted({"body": "x", "id": 7})


def test_feedback_scope_counts_only_the_bot(monkeypatch):
    source = (ROOT / "pilot/orchestrator/feedback_scope.py").read_text("utf-8")
    assert '.get("login") == BOT]' in source
    assert load("pilot/orchestrator/feedback_scope.py").BOT == OLD_BOT


def test_exam_rehearsal_default_project_is_the_same():
    source = (ROOT / "pilot/worker_v08/exam_rehearsal.py").read_text("utf-8")
    assert source.count('isinstance(meta.get("project_ref"), str) else project_ref()') == 1   # CHG-1148
    assert load("pilot/worker_v08/exam_rehearsal.py").project_ref() == OLD_PROJECT


def test_infra_retry_default_repository_is_the_same(monkeypatch):
    module = load("pilot/orchestrator/native_infra_retry.py")
    seen = {}
    import argparse
    real = argparse.ArgumentParser.parse_args

    def capture(self, args=None, namespace=None):
        value = real(self, args, namespace)
        seen["repo"] = value.repo
        raise SystemExit(0)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", capture)
    with pytest.raises(SystemExit):
        module.rehearse(["--dry-run", "--task", "t1"])
    assert seen["repo"] == OLD_REPO


# ---- the six guards ----------------------------------------------------------

def _run(script: str, args: list[str], repo, tmp_path: Path) -> subprocess.CompletedProcess:
    # A stand-in gh first on PATH: a script that passes its guard stops at its
    # first read, without the network.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "gh").write_text("#!/bin/sh\necho GH_STUB_REACHED >&2\nexit 3\n", "utf-8")
    (bin_dir / "gh").chmod(0o755)
    env = {"PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""), "HOME": str(tmp_path),
           "GH_TOKEN": "not-a-token", "GITHUB_RUN_ID": "5"}
    if repo is not MISSING:
        env["GITHUB_REPOSITORY"] = repo
    return subprocess.run([sys.executable, str(WORKER / script), *args], cwd=WORKER,
                          capture_output=True, text=True, timeout=120, env=env)


GUARDS = {
    "native_precheck.py": (lambda d: ["admit", "--control", str(d), "--task", "t1", "--run-id", "5"],
                           "NATIVE_PRECHECK_REPOSITORY_INVALID"),
    "native_s2_signal.py": (lambda d: ["publish", "--control", str(d), "--public", str(d), "--task", "t1",
                                       "--run-id", "5", "--sha", "a" * 40],
                            "S2_NO_PUBLICO:PUBLISH_ENVIRONMENT"),
    "native_feedback_delivery.py": (lambda d: ["--control", str(d), "--task", "t1", "--sha", "x",
                                               "--attempt", "1", "--run-id", "5",
                                               "--feedback", str(d / "f.json"), "--outcome", "failure"],
                                    "FEEDBACK_NO_PUBLICO:MAIN_1"),
    "native_format_fix.py": (lambda d: ["publish", "--control", str(d), "--task", "t1", "--sha", "x",
                                        "--attempt", "1", "--run-id", "5", "--report", str(d / "r.json")],
                             "FORMAT_FIX_CONTEXT_INVALID"),
}


@pytest.mark.parametrize("repo", (*OTHER_REPOS, MISSING))
@pytest.mark.parametrize("script", sorted(GUARDS))
def test_environment_guard_refuses_other_repositories(script, repo, tmp_path):
    args, code = GUARDS[script]
    done = _run(script, args(tmp_path), repo, tmp_path)
    assert code in (done.stdout + done.stderr), (script, repo, done.stdout[-300:], done.stderr[-300:])
    assert done.returncode != 0 or script == "native_format_fix.py" and done.returncode == 1


@pytest.mark.parametrize("script", sorted(GUARDS))
def test_environment_guard_lets_the_route_through(script, tmp_path):
    args, code = GUARDS[script]
    done = _run(script, args(tmp_path), OLD_REPO, tmp_path)
    assert code not in (done.stdout + done.stderr), (script, done.stdout[-300:], done.stderr[-300:])


@pytest.mark.parametrize("repo", (*OTHER_REPOS, None))
def test_attempt_admission_refuses_other_repositories(repo, monkeypatch, tmp_path):
    history = load("pilot/worker_v08/native_run_history.py")
    monkeypatch.setattr(history, "_api", lambda *a, **k: pytest.fail("no read for another repository"))
    with pytest.raises(ValueError, match=r"NATIVE_ADMISSION_INPUT_INVALID\Z"):
        history.admit_attempt(repository=repo, token="t", task="t1", attempt=1, run_id=5,
                              run_attempt=1, sha="a" * 40, output=tmp_path / "o.json")


def test_attempt_admission_lets_the_route_through(monkeypatch, tmp_path):
    history = load("pilot/worker_v08/native_run_history.py")

    class Reached(Exception):
        pass

    def api(repository, token, route):
        assert repository == OLD_REPO
        raise Reached
    monkeypatch.setattr(history, "_api", api)
    with pytest.raises(Reached):
        history.admit_attempt(repository=OLD_REPO, token="t", task="t1", attempt=1, run_id=5,
                              run_attempt=1, sha="a" * 40, output=tmp_path / "o.json")


def _pilot_until_manifest(monkeypatch, tmp_path, source_repo):
    pilot = load("pilot/worker_v08/run_live_pilot.py")
    real = json.loads((WORKER / "manifest.json").read_text("utf-8"))
    config = dict(real)
    if source_repo == "missing":
        config.pop("source_repo")
    else:
        config["source_repo"] = source_repo
    private = tmp_path / "private"
    private.mkdir()
    monkeypatch.setattr(pilot, "REPO", tmp_path / "checkout")
    (tmp_path / "checkout").mkdir()

    class Clean:
        stdout = ""
    monkeypatch.setattr(pilot.subprocess, "run", lambda *a, **k: Clean())
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.setitem(sys.modules, "verify_vendor", type(sys)("verify_vendor"))
    sys.modules["verify_vendor"].verify = lambda path: None
    monkeypatch.setattr(pilot, "verify_adapter_snapshot", lambda: None)
    monkeypatch.setattr(pilot, "read", lambda path: config)
    monkeypatch.setattr(pilot, "selected_policy", lambda: None)

    class Selected(Exception):
        pass
    monkeypatch.setitem(sys.modules, "task_selector", type(sys)("task_selector"))
    sys.modules["task_selector"].select = lambda *a, **k: {"task_id": "t1"}
    # Past the manifest check: the next step reads the selected task's material.
    monkeypatch.setattr(pilot, "PIN_WORKER", config.get("worker_commit"))
    monkeypatch.setattr(pilot, "PIN_ADAPTER", config.get("cost_adapter_source_commit"))
    return pilot, private, Selected


@pytest.mark.parametrize("value", (*OTHER_REPOS, None, "missing"))
def test_pilot_manifest_guard_refuses_other_repositories(value, monkeypatch, tmp_path):
    pilot, private, _ = _pilot_until_manifest(monkeypatch, tmp_path, value)
    with pytest.raises(pilot.PilotBlocked, match=r"PILOT_MANIFEST_SOURCE_DRIFT\Z"):
        pilot.validate_common(private)


def test_pilot_manifest_guard_lets_the_route_through(monkeypatch, tmp_path):
    pilot, private, _ = _pilot_until_manifest(monkeypatch, tmp_path, OLD_REPO)
    try:
        pilot.validate_common(private)
    except pilot.PilotBlocked as blocked:
        assert str(blocked) != "PILOT_MANIFEST_SOURCE_DRIFT"
    except Exception:
        pass   # a later step of the selected task: the manifest check passed


@pytest.mark.parametrize("rel,guard", (
        ("pilot/worker_v08/native_precheck.py", 'os.environ.get("GITHUB_REPOSITORY") != REPO'),
        ("pilot/worker_v08/native_s2_signal.py", 'os.environ.get("GITHUB_REPOSITORY") != REPO'),
        ("pilot/worker_v08/native_feedback_delivery.py", 'os.environ.get("GITHUB_REPOSITORY") != REPO'),
        ("pilot/worker_v08/native_format_fix.py", 'os.environ.get("GITHUB_REPOSITORY") != REPO'),
        ("pilot/worker_v08/native_run_history.py", "repository != route_identity.ROUTE_REPO"),
        ("pilot/worker_v08/run_live_pilot.py", 'config.get("source_repo") != route_identity.ROUTE_REPO')))
def test_each_guard_compares_with_a_fixed_value(rel, guard):
    assert guard in (ROOT / rel).read_text("utf-8")


# ---- loading and clean clone -------------------------------------------------

@pytest.mark.parametrize("rel", ZONE4B)
def test_loads_route_identity_by_path_without_sys_path(rel):
    source = (ROOT / rel).read_text("utf-8")
    depth = len(Path(rel).parts) - 2
    assert ('Path(__file__).resolve().parents[%d] / "config" / "route_identity.py"' % depth) in source
    assert "from pilot.config import route_identity" not in source
    assert "import route_identity" not in source.replace("importlib", "")


WORKFLOW_SCRIPTS = (   # run with pilot.workflow_entrypoint or python3 <path> by their workflows
    "pilot/worker_v08/native_precheck.py", "pilot/worker_v08/native_s2_signal.py",
    "pilot/worker_v08/native_feedback_delivery.py", "pilot/worker_v08/native_format_fix.py",
    "pilot/worker_v08/native_format_history.py", "pilot/worker_v08/native_push_failure_notify.py",
    "pilot/worker_v08/native_run_history.py", "pilot/worker_v08/exam_rehearsal.py",
    "pilot/orchestrator/native_infra_retry.py",
)


def test_zone_starts_from_a_clean_clone(tmp_path):
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(clone)], check=True)
    for path in (*ZONE4B, "pilot/config/route_identity.py"):
        shutil.copy2(ROOT / path, clone / path)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    failed = {}
    for rel in WORKFLOW_SCRIPTS:
        done = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "--smoke", rel],
                              cwd=clone, capture_output=True, text=True, timeout=120, env=env)
        if done.returncode != 0:
            failed["smoke:" + rel] = done.stderr[-800:]
    for rel in ZONE4B:
        code = ("import importlib.util,os,sys;sys.path.insert(0,os.path.dirname(os.path.abspath(sys.argv[1])));"
                "sys.path.insert(0,os.getcwd());sys.path.insert(0,os.path.join(os.getcwd(),'vendor/programming-agent/src'));"
                "s=importlib.util.spec_from_file_location('m',sys.argv[1]);"
                "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
                "print(m.route_identity.ROUTE_REPO, m.route_identity.ACTIONS_BOT)")
        done = subprocess.run([sys.executable, "-c", code, rel], cwd=clone, capture_output=True,
                              text=True, timeout=120, env=env)
        if done.returncode != 0 or done.stdout.split() != [OLD_REPO, OLD_BOT]:
            failed[rel] = (done.stdout + done.stderr)[-800:]
    assert failed == {}


def test_consumers_are_the_config_files_and_zones_1_to_4b():
    zones = []
    for name, attr in (("test_chg1205_identity_zone1.py", "ZONE1"),
                       ("test_chg1206_identity_zone2.py", "ZONE2"),
                       ("test_chg1207_identity_zone3.py", "ZONE3"),
                       ("test_chg1208_identity_zone4a.py", "ZONE4A"),
                       # CHG-1211 (zone 5a) reads the module too.
                       ("test_chg1211_identity_zone5a.py", "ZONE5A"),
                       # CHG-1213 (zone 6b) reads the module too.
                       ("test_chg1213_identity_zone6b.py", "ZONE6B")):
        spec = importlib.util.spec_from_file_location("z4b_" + name[:-3], ROOT / "pilot" / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        zones += list(getattr(module, attr))
    out = subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "route_identity", "--",
                          "*.py", "*.sh", "*.yml", ":!*test_*.py"],
                         capture_output=True, text=True, check=True).stdout.split()
    expected = {".github/workflows/ci.yml", "pilot/config/route_identity.py",
                "pilot/config/route_identity_inventory.py", *zones, *ZONE4B,
                # CHG-1214 (E0, final A): the Train reads its required checks,
                # and its lock names the module among the protected paths.
                "pilot/sandbox_train.py", "pilot/sandbox_train_merge.py",
                # CHG-1218 (E1-b): the destinations reader loads it by path.
                "pilot/config/destinations.py",
                # CHG-1144: project_ref() reads the sandbox's name from it.
                "pilot/config/project_config.py",
                # CHG-1219 (E1-c): the destination gate loads it by path.
                "pilot/orchestrator/request_destination.py",
                # CHG-1225 (E2-e): the destination draft reads it through that gate.
                "pilot/orchestrator/destination_draft.py",
                "pilot/rehearsal/destination_gate_rehearsal.py",
                # CHG-1220 (E1-d): the duplicate key reads the destination prefix.
                "pilot/request_duplicate.py",
                # CHG-1236: T7's early notice reads the repository, bot and label.
                "pilot/orchestrator/context_fit_notice.py",
                # CHG-1332: the record of a verified lot reads its draft's prefix.
                "pilot/orchestrator/remote_record.py"}
    assert sorted(out) == sorted(p for p in expected if not fnmatch.fnmatch(p, "*test_*.py"))
