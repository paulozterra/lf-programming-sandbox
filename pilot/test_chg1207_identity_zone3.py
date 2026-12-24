"""CHG-1207 (E0, PR 4): intake, notices and closure (with UX, audit and the
deploy package) read the route's identity from pilot/config/route_identity.py,
with the same values and the same bytes.

Each replaced constant is compared with the literal it had before; the bot
filters touched still reject any other author; every ``head=`` query still
asks GitHub for the same bytes; the merge subject still matches the same
commits and nothing else; every guard touched (issue intake, the failure
notifier, the stage watchdog, the T7 generated-content check and T7's
baseline capture) still rejects another repository, a fork and another owner;
and every workflow script of the zone still starts from a clean clone.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import importlib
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
for _entry in (str(ROOT), str(ROOT / "pilot"), str(ROOT / "pilot" / "orchestrator")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

OLD_REPO = "paulozterra/lf-programming-sandbox"
OLD_BOT = "github-actions[bot]"
OLD_TRAIN_BOT = "sandbox-train[bot]"
OLD_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"

ZONE3 = (
    "pilot/analysis_report_notification.py",
    "pilot/audit/audit_lifecycle.py",
    "pilot/audit/auditor_job.py",
    "pilot/closure_policy.py",
    "pilot/deploy/generate_package.py",
    "pilot/orchestrator/closed_request_drafts.py",
    "pilot/orchestrator/decision_packet.py",
    "pilot/orchestrator/ficha_gaps_notice.py",
    "pilot/orchestrator/intervention_report.py",
    "pilot/orchestrator/issue_intake.py",
    "pilot/orchestrator/lifecycle_test_support.py",
    "pilot/orchestrator/pg37_publish.py",
    "pilot/orchestrator/request_finalize.py",
    "pilot/orchestrator/request_lifecycle.py",
    "pilot/orchestrator/request_memory.py",
    "pilot/orchestrator/route_tool_defect.py",
    "pilot/orchestrator/t7_entry.py",
    "pilot/orchestrator/visible_contract_notice.py",
    "pilot/request_failure_notify.py",
    "pilot/t7_generated_ci.py",
    "pilot/ux/ux_issue.py",
    "pilot/ux/ux_notice.py",
    "pilot/ux/ux_request.py",
    "pilot/ux/ux_review_request.py",
    "pilot/ux/ux_watchdog.py",
)
# The kinds this PR replaces. Guards stay guards (now against ROUTE_REPO) and
# the environment's repository is read as before: both are still counted.
REPLACED_KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "bot",
                  "project_ref", "split")
# The guards left in the zone and the value each compares the environment to.
GUARDS = {
    "pilot/orchestrator/intervention_report.py": "REPO",            # pg06_baseline's (zone 6)
    "pilot/orchestrator/issue_intake.py": "REPO",
    "pilot/orchestrator/pg37_publish.py": "chain_lots.REPO",         # zone 6
    "pilot/orchestrator/t7_entry.py": "route_identity.ROUTE_REPO",
    "pilot/request_failure_notify.py": "REPO",
    "pilot/t7_generated_ci.py": "route_identity.ROUTE_REPO",
}
OTHER_REPOS = ("someone/lf-programming-sandbox",      # a fork
               "paulozterra/saly-main",                # another repository of the owner
               "Paulozterra/lf-programming-sandbox",   # case
               "paulozterra/lf-programming-sandbox ",  # trailing space
               "paulozterra/lf-programming-sandbox-fork", "")
OTHER_LOGINS = ("github-actions", "Github-Actions[bot]", "github-actions[bot] ",
                "sandbox-train[bot]", "dependabot[bot]", "paulozterra", "someone")


def load(rel: str):
    """The module as its workflow runs it (script directory and root on sys.path)."""
    if rel == "pilot/analysis_report_notification.py":   # a relative import: package only
        return importlib.import_module("pilot.analysis_report_notification")
    path = ROOT / rel
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    name = "z3_" + rel.replace("/", "_").removesuffix(".py")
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

def test_zone3_has_no_identity_literal_left():
    kinds = inventory()["kinds"]
    for kind in REPLACED_KINDS:
        left = sorted(p for p in kinds[kind] if p in ZONE3)
        assert left == [], (kind, left)
    assert sorted(p for p in kinds["repo_env_guard"] if p in ZONE3) == sorted(GUARDS)


@pytest.mark.parametrize("rel", sorted(GUARDS))
def test_each_guard_compares_with_a_fixed_value(rel):
    src = (ROOT / rel).read_text("utf-8")
    found = [line for line in src.splitlines() if "GITHUB_REPOSITORY" in line
             and re.search(r"!=|==|\bnot in\b", line)]
    assert found, rel
    joined = re.sub(r"\s+", "", src)
    assert re.sub(r"\s+", "", GUARDS[rel]) in joined


def test_inventory_totals_after_zone3():
    """CHG-1206's totals minus this PR's uses (before -> after); later E0 PRs
    only remove uses, so the totals never go back above these."""
    totals = {k: v["uses"] for k, v in inventory()["totals"].items()}
    assert totals["repo"] <= 27 - 7
    assert totals["head_filter"] <= 8 - 8
    assert totals["bot"] <= 84 - 40
    assert totals["merge_subject"] <= 17 - 8
    # Untouched: guards, the environment's repository, checks, project_ref,
    # labels and branch prefixes (frozen in E0).
    assert totals["repo_env_guard"] <= 28 and totals["repo_env_other"] <= 32
    assert totals["project_ref"] <= 9 and totals["required_check"] <= 31
    assert totals["label"] <= 271 and totals["branch_prefix"] <= 312


# ---- each replaced constant equals its old literal ------------------------

@pytest.mark.parametrize("rel", ("pilot/orchestrator/issue_intake.py",
                                 "pilot/orchestrator/route_tool_defect.py",
                                 "pilot/request_failure_notify.py"))
def test_repo_constant_is_the_same(rel):
    assert load(rel).REPO == OLD_REPO


@pytest.mark.parametrize("rel", ("pilot/audit/audit_lifecycle.py", "pilot/audit/auditor_job.py",
                                 "pilot/deploy/generate_package.py",
                                 "pilot/orchestrator/decision_packet.py",
                                 "pilot/orchestrator/issue_intake.py",
                                 "pilot/orchestrator/request_finalize.py",
                                 "pilot/orchestrator/request_memory.py",
                                 "pilot/ux/ux_issue.py", "pilot/ux/ux_notice.py",
                                 "pilot/ux/ux_review_request.py", "pilot/ux/ux_watchdog.py"))
def test_bot_constant_is_the_same(rel):
    assert load(rel).BOT == OLD_BOT


def test_bot_login_sets_and_email_are_the_same():
    assert load("pilot/request_failure_notify.py").BOT_LOGINS == (
        OLD_BOT, "app/github-actions", "github-actions")
    assert load("pilot/orchestrator/closed_request_drafts.py").BOT_LOGINS == frozenset(
        {OLD_BOT, "app/github-actions", "github-actions"})
    assert load("pilot/orchestrator/pg37_publish.py").BOT_LOGINS == (
        "app/github-actions", OLD_BOT, "github-actions")
    assert load("pilot/orchestrator/intervention_report.py").BOT_EMAIL == OLD_EMAIL


def test_bot_git_identity_is_the_same_bytes():
    """The commits the bots write keep the same author name and e-mail."""
    for rel, name in (("pilot/orchestrator/issue_intake.py", 'f"user.name={BOT}"'),
                      ("pilot/audit/auditor_job.py", 'f"user.name={BOT}"')):
        src = (ROOT / rel).read_text("utf-8")
        assert name in src
        assert 'f"user.email=41898282+{BOT}@users.noreply.github.com"' in src
        module = load(rel)
        assert f"user.name={module.BOT}" == "user.name=" + OLD_BOT
        assert f"user.email=41898282+{module.BOT}@users.noreply.github.com" == "user.email=" + OLD_EMAIL


@pytest.mark.parametrize("env", (None, OLD_REPO, "someone/lf-programming-sandbox"))
def test_generate_package_repository_default_is_the_same(env, monkeypatch):
    """Reads the environment first, as before; without it, the route."""
    if env is None:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_REPOSITORY", env)
    spec = importlib.util.spec_from_file_location("z3_gp_env", ROOT / "pilot/deploy/generate_package.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.REPO == (env or OLD_REPO)


def test_ux_issue_repository_fallback_is_the_same():
    src = (ROOT / "pilot/ux/ux_issue.py").read_text("utf-8")
    assert 'os.environ.get("GITHUB_REPOSITORY") or route_identity.ROUTE_REPO' in src
    assert load("pilot/ux/ux_issue.py").route_identity.ROUTE_REPO == OLD_REPO


# ---- the merge subject: same subjects, nothing else ------------------------

SUBJECTS = ("Merge PR #1 via sandbox-train", "Merge PR #1616 via sandbox-train",
            "Merge PR #0 via sandbox-train", "Merge PR #01 via sandbox-train",
            "Merge PR #12 via sandbox-train ", "Merge PR #12 via sandbox-train\n",
            "merge PR #12 via sandbox-train", "Merge PR #12 via sandbox-trains",
            "Merge PR # via sandbox-train", "Merge pull request #12 from x/y",
            "Merge c89e635fb07ffa803c2dbeaa8326f2fcf1e83481 into 5e797cf95af8")


def test_generate_package_merge_pattern_is_the_same():
    old = re.compile(r"Merge PR #([1-9][0-9]*) via sandbox-train\Z")
    new = load("pilot/deploy/generate_package.py").MERGE
    assert new.pattern == old.pattern and new.flags == old.flags
    for subject in SUBJECTS:
        a, b = old.fullmatch(subject), new.fullmatch(subject)
        assert (a and a.group(1)) == (b and b.group(1)), subject


def test_intervention_report_merge_matches_are_the_same():
    ir = load("pilot/orchestrator/intervention_report.py")
    pattern = ir.route_identity.MERGE_SUBJECT_PATTERN
    for subject in SUBJECTS:
        old_group = re.fullmatch(r"Merge PR #([1-9][0-9]*) via sandbox-train", subject)
        old_plain = re.fullmatch(r"Merge PR #[1-9][0-9]* via sandbox-train", subject)
        new = re.fullmatch(pattern, subject)
        assert bool(old_plain) == bool(new) == bool(old_group), subject
        assert (old_group and old_group.group(1)) == (new and new.group(1)), subject
    src = (ROOT / "pilot/orchestrator/intervention_report.py").read_text("utf-8")
    assert src.count("re.fullmatch(route_identity.MERGE_SUBJECT_PATTERN") == 4


@pytest.mark.parametrize("number", (1, 77, 1616, 0, -3, "12", True, None))
def test_request_lifecycle_merge_subject_is_the_same_for_any_value(number):
    """request_lifecycle formats the subject with the template exactly as its
    f-string did, whatever the value (a typed check stays where it was)."""
    life = load("pilot/orchestrator/request_lifecycle.py")
    assert (life.route_identity.MERGE_SUBJECT_TEMPLATE.format(number=number)
            == f"Merge PR #{number} via sandbox-train")
    src = (ROOT / "pilot/orchestrator/request_lifecycle.py").read_text("utf-8")
    assert src.count("[route_identity.MERGE_SUBJECT_TEMPLATE.format(number=number)]") == 2


def test_lifecycle_test_support_subject_is_the_same():
    src = (ROOT / "pilot/orchestrator/lifecycle_test_support.py").read_text("utf-8")
    assert "route_identity.merge_subject(77)" in src
    assert load("pilot/orchestrator/lifecycle_test_support.py").route_identity.merge_subject(77) == (
        "Merge PR #77 via sandbox-train")


# ---- bot filters: only the bot is trusted -----------------------------------

def test_intervention_report_actor_is_the_same():
    ir = load("pilot/orchestrator/intervention_report.py")
    assert ir.actor(OLD_EMAIL, "anyone") == "BOT"
    assert ir.actor("x@example.invalid", OLD_BOT) == "BOT"
    assert ir.actor("x@example.invalid", OLD_TRAIN_BOT) == "BOT"
    for login in OTHER_LOGINS:
        if login in (OLD_BOT, OLD_TRAIN_BOT):
            continue
        assert ir.actor("x@example.invalid", login) != "BOT", login


class Pages:
    """A read-only fake GitHub: GET pages from a table, records every path."""
    def __init__(self, table=None):
        self.table, self.paths = table or {}, []

    def api(self, method, path, data=None):
        assert method == "GET", (method, path)
        self.paths.append(path)
        return self.table.get(path, [])

    call = request = api

    def pages(self, path, *rest, **kw):
        self.paths.append(path)
        return self.table.get(path, [])


def comments(login: str, body: str) -> list:
    return [{"user": {"login": login}, "body": body}]


def test_analysis_report_notification_counts_only_the_bot_comment():
    arn = load("pilot/analysis_report_notification.py")
    src = (ROOT / "pilot/analysis_report_notification.py").read_text("utf-8")
    fn = next(n for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.FunctionDef) and "LF_ANALYSIS_REPORT_MERGE" in ast.unparse(n))
    assert "route_identity.ACTIONS_BOT" in ast.unparse(fn)
    assert arn.route_identity.ACTIONS_BOT == OLD_BOT


def test_route_tool_defect_reads_only_the_bot_feedback(monkeypatch):
    """feedback_for takes exactly one bot comment; anyone else's is not counted."""
    rtd = load("pilot/orchestrator/route_tool_defect.py")
    marker = "<!-- LF_NATIVE_VISIBLE_FEEDBACK:req1x:" + "a" * 40 + ":"
    seen = {}

    def stop(code):
        raise RuntimeError(code)

    monkeypatch.setattr(rtd, "deny", stop)
    for login in (*OTHER_LOGINS, OLD_BOT):
        monkeypatch.setattr(rtd, "api_list", lambda path, login=login: comments(login, marker + " x -->"))
        try:
            rtd.feedback_for(1, "req1x", "a" * 40)
            seen[login] = "PASSED_UNIQUENESS"
        except RuntimeError as exc:
            seen[login] = "PASSED_UNIQUENESS" if str(exc) != "FEEDBACK_NOT_UNIQUE" else str(exc)
        except Exception:                 # past the check, parsing the synthetic body
            seen[login] = "PASSED_UNIQUENESS"
    assert seen.pop(OLD_BOT) == "PASSED_UNIQUENESS"
    assert set(seen.values()) == {"FEEDBACK_NOT_UNIQUE"}, seen


def test_ux_request_selects_only_the_bot_issue():
    src = (ROOT / "pilot/ux/ux_request.py").read_text("utf-8")
    assert 'x.get("user", {}).get("login") == route_identity.ACTIONS_BOT' in src
    assert load("pilot/ux/ux_request.py").route_identity.ACTIONS_BOT == OLD_BOT


# ---- head= queries: the same bytes, the same branches -----------------------

def test_failure_notifier_head_queries_are_the_same_bytes():
    rfn = load("pilot/request_failure_notify.py")
    branch = "lf/generated-t7/0123456789ab-req-1"
    api = Pages()
    rfn.verified_pg37_issue(api, {"path": ".github/workflows/pg37-evidence.yml",
                                  "display_title": "CP3.7 " + branch})
    assert api.paths[0] == f"/pulls?state=all&head=paulozterra:{branch}&per_page=100"
    api = Pages()
    registry = "lf/implemented-registry/0123456789ab"
    rfn.notify_registry_unattributed(api, {"path": ".github/workflows/ci.yml", "conclusion": "failure",
                                           "head_branch": registry, "head_sha": "a" * 40, "id": 9})
    assert api.paths[0] == f"/pulls?state=all&head=paulozterra:{registry}&per_page=100"
    api = Pages()
    rfn.notify_t20_retry_exhaustion(api, {"path": ".github/workflows/ci.yml", "event": "workflow_dispatch",
                                          "status": "completed", "conclusion": "failure", "id": 9,
                                          "head_sha": "a" * 40, "head_branch": "lf/request/req-1"})
    assert api.paths[0] == "/pulls?state=open&head=paulozterra:lf/request/req-1&per_page=100"


def test_every_head_query_of_the_zone_uses_the_route_owner():
    """No head= query is left with a literal owner; each builds it from the module."""
    for rel in ("pilot/request_failure_notify.py", "pilot/orchestrator/issue_intake.py"):
        src = (ROOT / rel).read_text("utf-8")
        heads = re.findall(r"head=[^&\"]*", src)
        assert heads and all(h in ("head={route_identity.head_filter(branch)}",
                                   "head={route_identity.ROUTE_OWNER}:lf/request/req-{number}",
                                   "head=")
                             for h in heads), (rel, heads)
    ri = load("pilot/request_failure_notify.py").route_identity
    for branch in ("lf/request/req-1", "lf/generated-t7/0123456789ab", "lf/exam/req1x",
                   "lf/implemented-registry/0123456789ab", "lf/native-registration/req1x"):
        assert ri.head_filter(branch) == "paulozterra:" + branch


@pytest.mark.parametrize("branch", ("", "someone:lf/request/req-1"))
def test_head_filter_never_builds_a_query_for_another_owner(branch):
    """A branch with another owner (or none) never becomes a query; every
    caller in the zone validates its branch first, so this never happens."""
    with pytest.raises(ValueError):
        load("pilot/request_failure_notify.py").route_identity.head_filter(branch)


# ---- guards: another repository is still refused ---------------------------

def _run_main(module, argv, monkeypatch, env):
    monkeypatch.setattr(sys, "argv", ["prog", *argv])
    if env is None:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_REPOSITORY", env)
    try:
        module.main()
    except BaseException as exc:          # noqa: BLE001 - the code is the outcome
        return str(exc)
    return "RETURNED"


@pytest.mark.parametrize("env", (*OTHER_REPOS, None))
def test_issue_intake_guard_refuses_other_repositories(env, monkeypatch):
    ii = load("pilot/orchestrator/issue_intake.py")
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    assert _run_main(ii, ["--sweep"], monkeypatch, env) == "PEDIDO_REPOSITORIO_INVALIDO"


def test_issue_intake_guard_lets_the_route_through(monkeypatch):
    ii = load("pilot/orchestrator/issue_intake.py")
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    assert _run_main(ii, ["--sweep"], monkeypatch, OLD_REPO) != "PEDIDO_REPOSITORIO_INVALIDO"


@pytest.mark.parametrize("env", (*OTHER_REPOS, None))
def test_failure_notifier_guard_refuses_other_repositories(env, monkeypatch):
    rfn = load("pilot/request_failure_notify.py")
    assert _run_main(rfn, ["--simulate"], monkeypatch, env) == "RUTA_NOTIFIER_REPOSITORY_INVALID"


def test_failure_notifier_guard_lets_the_route_through(monkeypatch):
    rfn = load("pilot/request_failure_notify.py")
    assert _run_main(rfn, ["--simulate"], monkeypatch, OLD_REPO) == "RUTA_SIMULACION_RUN_ID_REQUIRED"


@pytest.mark.parametrize("env", (*OTHER_REPOS, None, OLD_REPO))
def test_stage_watchdog_guard_uses_the_notifier_repository(env, monkeypatch):
    """request_stage_watchdog compares with request_failure_notify.REPO."""
    sw = load("pilot/request_stage_watchdog.py")
    assert sw.REPO == OLD_REPO

    def stop():
        raise RuntimeError("STAGE_PAST_GUARD")

    monkeypatch.setattr(sw, "stage_config", stop)
    monkeypatch.setattr(sw, "Github", lambda token: object())
    out = _run_main(sw, ["--pr", "1", "--merge-sha", "a" * 40, "--train-run-id", "1"], monkeypatch, env)
    assert out == ("STAGE_PAST_GUARD" if env == OLD_REPO else "STAGE_REPOSITORY_INVALID")


@pytest.mark.parametrize("env", (*OTHER_REPOS, None, OLD_REPO))
def test_t7_generated_ci_guard_refuses_other_repositories(env, monkeypatch, capsys):
    gc = load("pilot/t7_generated_ci.py")

    class Same:
        stdout = "a" * 40 + "\n"

    monkeypatch.setattr(gc.subprocess, "run", lambda *a, **k: Same())

    def stop(token):
        raise ValueError("PAST_GUARD")

    monkeypatch.setattr(gc, "GitHub", stop)
    monkeypatch.setattr(sys, "argv", ["prog", "--branch", "lf/generated-t7/0123456789ab", "--sha", "a" * 40])
    if env is None:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_REPOSITORY", env)
    assert gc.main() == 2
    err = capsys.readouterr().err
    assert err.strip() == ("GENERATED_CONTENT_DRIFT:PAST_GUARD" if env == OLD_REPO
                           else "GENERATED_CONTENT_DRIFT:GENERATED_CONTENT_DRIFT")


@pytest.mark.parametrize("env", (*OTHER_REPOS, None, OLD_REPO))
def test_t7_entry_baseline_capture_only_for_the_route(env, monkeypatch):
    """T7 captures main's CI baseline only in the route's own repository:
    the comparison of process(), evaluated as written."""
    src = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    compare = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Compare)
                   and "GITHUB_REPOSITORY" in ast.unparse(n.left))
    assert ast.unparse(compare) == "os.environ.get('GITHUB_REPOSITORY') == route_identity.ROUTE_REPO"
    if env is None:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_REPOSITORY", env)
    t7 = load("pilot/orchestrator/t7_entry.py")
    value = eval(compile(ast.Expression(compare), "t7_entry", "eval"),
                 {"os": os, "route_identity": t7.route_identity})
    assert value is (env == OLD_REPO)


# ---- every file still loads without the package ---------------------------

@pytest.mark.parametrize("rel", ZONE3)
def test_loads_route_identity_by_path_without_sys_path(rel):
    src = (ROOT / rel).read_text("utf-8")
    depth = rel.count("/") - 1
    assert (f'Path(__file__).resolve().parents[{depth}] / "config" / "route_identity.py"'
            in src)
    assert "sys.path" not in src.split("_RI.loader.exec_module(route_identity)")[0].split(
        "spec_from_file_location")[1]


WORKFLOW_SCRIPTS = (
    "pilot/audit/auditor_job.py", "pilot/deploy/generate_package.py",
    "pilot/orchestrator/closed_request_drafts.py", "pilot/orchestrator/decision_packet.py",
    "pilot/orchestrator/ficha_gaps_notice.py", "pilot/orchestrator/intervention_report.py",
    "pilot/orchestrator/issue_intake.py", "pilot/orchestrator/pg37_publish.py",
    "pilot/orchestrator/request_finalize.py", "pilot/orchestrator/request_lifecycle.py",
    "pilot/orchestrator/t7_entry.py", "pilot/orchestrator/visible_contract_notice.py",
    "pilot/request_failure_notify.py", "pilot/request_stage_watchdog.py",
    "pilot/t7_generated_ci.py", "pilot/ux/ux_notice.py", "pilot/ux/ux_review_request.py",
    "pilot/ux/ux_watchdog.py",
)


def test_workflow_scripts_start_from_a_clean_clone(tmp_path):
    """Each workflow runs these with pilot.workflow_entrypoint on a fresh
    checkout: its smoke mode imports them and runs their module-level code."""
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(clone)], check=True)
    for path in (*ZONE3, "pilot/config/route_identity.py"):
        shutil.copy2(ROOT / path, clone / path)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    failed = {}
    for rel in WORKFLOW_SCRIPTS:
        done = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "--smoke", rel],
                              cwd=clone, capture_output=True, text=True, timeout=120, env=env)
        if done.returncode != 0:
            failed[rel] = done.stderr[-800:]
    assert failed == {}


def test_consumers_are_the_config_files_and_zones_1_to_3():
    zones = []
    for name in ("test_chg1205_identity_zone1.py", "test_chg1206_identity_zone2.py"):
        spec = importlib.util.spec_from_file_location("z_" + name[:-3], ROOT / "pilot" / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        zones += list(getattr(module, "ZONE1", ()) or getattr(module, "ZONE2", ()))
    out = subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "route_identity", "--",
                          "*.py", "*.sh", "*.yml", ":!*test_*.py"],
                         capture_output=True, text=True, check=True).stdout.split()
    # git grep's ":!*test_*.py" also leaves out lifecycle_test_support.py.
    expected = {".github/workflows/ci.yml", "pilot/config/route_identity.py",
                "pilot/config/route_identity_inventory.py", *zones, *ZONE3}
    # CHG-1208: later zones add consumers; this one's files are all among them
    # (test_chg1208_identity_zone4a checks the exact set).
    assert {p for p in expected if not fnmatch.fnmatch(p, "*test_*.py")} <= set(out)
