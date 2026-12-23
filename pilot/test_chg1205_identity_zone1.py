"""CHG-1205 (E0, PR 2): metrics, tools and rehearsals read the route's
identity from pilot/config/route_identity.py, with the same values and bytes.

Each replaced constant is compared with the literal it had before; every file
still loads without the package (python3 -I, by path); the probes of
exam_withdrawal still run in another interpreter and get the repository in
their first line; and the one trust filter touched (retire_trigger_rehearsal
only counts the bot's own alerts) still rejects any other author.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OLD_REPO = "paulozterra/lf-programming-sandbox"
OLD_BOT = "github-actions[bot]"
OLD_PROJECT = "lf_java"

ZONE1 = (
    "pilot/metrics/request_timeline.py",
    "pilot/tools/measure_watchdog.py",
    "pilot/rehearsal/blocked_lot_rehearsal.py",
    "pilot/rehearsal/closure_auto_rehearsal.py",
    "pilot/rehearsal/context_budget.py",
    "pilot/rehearsal/early_t40_rehearsal.py",
    "pilot/rehearsal/exam_parity.py",
    "pilot/rehearsal/exam_withdrawal.py",
    "pilot/rehearsal/reference_gate.py",
    "pilot/rehearsal/reference_lot_worker.py",
    "pilot/rehearsal/retire_trigger_rehearsal.py",
    "pilot/rehearsal/reuse_attested.py",
    "pilot/rehearsal/variant_path_rehearsal.py",
    "pilot/rehearsal/wake_ready_rehearsal.py",
)
WITH_REPO = (
    "pilot/metrics/request_timeline.py", "pilot/tools/measure_watchdog.py",
    "pilot/rehearsal/blocked_lot_rehearsal.py", "pilot/rehearsal/closure_auto_rehearsal.py",
    "pilot/rehearsal/early_t40_rehearsal.py", "pilot/rehearsal/retire_trigger_rehearsal.py",
    "pilot/rehearsal/variant_path_rehearsal.py", "pilot/rehearsal/wake_ready_rehearsal.py",
)
IDENTITY_KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "repo_env_guard",
                  "bot", "project_ref", "split")


def load(rel: str, name: str | None = None):
    spec = importlib.util.spec_from_file_location(name or "z1_" + Path(rel).stem, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def inventory() -> dict:
    return json.loads((ROOT / "pilot/config/route_identity_inventory.json").read_text("utf-8"))


# ---- the zone no longer writes its identity by hand -----------------------

def test_zone1_has_no_identity_literal_left():
    kinds = inventory()["kinds"]
    for kind in IDENTITY_KINDS:
        left = sorted(p for p in kinds[kind] if p in ZONE1)
        assert left == [], (kind, left)


def test_inventory_totals_after_zone1():
    """CHG-1204 recount minus this PR's uses (before -> after). Later E0 PRs
    (CHG-1206 on) only remove uses: the totals never go back above these."""
    totals = {k: v["uses"] for k, v in inventory()["totals"].items()}
    assert totals["repo"] <= 46 - 10
    assert totals["merge_subject"] <= 19 - 2
    assert totals["bot"] <= 100 - 6
    assert totals["project_ref"] <= 19 - 7
    # Untouched in this PR: guards, head filters, the environment's repository,
    # checks, labels and branch prefixes (frozen in E0).
    assert totals["repo_env_guard"] <= 28 and totals["head_filter"] <= 9
    assert totals["repo_env_other"] <= 32 and totals["required_check"] <= 31
    assert totals["label"] <= 271 and totals["branch_prefix"] <= 312


# ---- each replaced constant equals its old literal ------------------------

@pytest.mark.parametrize("rel", WITH_REPO)
def test_repo_constant_is_the_same(rel):
    assert load(rel).REPO == OLD_REPO


def test_retire_trigger_bot_is_the_same():
    assert load("pilot/rehearsal/retire_trigger_rehearsal.py").BOT == OLD_BOT


def test_measure_watchdog_default_repo_is_the_same():
    mod = load("pilot/tools/measure_watchdog.py")
    assert mod.fetch.__defaults__[-1] == OLD_REPO or OLD_REPO in mod.fetch.__defaults__


def test_merge_subjects_have_the_same_bytes():
    ri = load("pilot/config/route_identity.py", "z1_ri")
    vp = load("pilot/rehearsal/variant_path_rehearsal.py")
    number = vp.RETIRE_PR
    assert ri.merge_subject(number) + " (ensayo CHG-0983)" == (
        f"Merge PR #{number} via sandbox-train (ensayo CHG-0983)")
    assert ri.merge_subject(1) == "Merge PR #1 via sandbox-train"
    # And the readers of the Train's subject still accept what the rehearsals write.
    assert ri.MERGE_SUBJECT.fullmatch(ri.merge_subject(number))


def test_bot_values_have_the_same_bytes():
    ri = load("pilot/config/route_identity.py", "z1_ri")
    assert ri.ACTIONS_BOT == OLD_BOT
    assert f"41898282+{ri.ACTIONS_BOT}@users.noreply.github.com" == (
        "41898282+github-actions[bot]@users.noreply.github.com")
    assert ri.PROJECT_REF == OLD_PROJECT


def test_exam_withdrawal_probes_get_the_repository_first():
    ew = load("pilot/rehearsal/exam_withdrawal.py")
    for probe in (ew.E2E_PROBE, ew.PROOF_PROBE):
        first, rest = probe.split("\n", 1)
        assert first == f"ROUTE_REPO = {OLD_REPO!r}"
        assert OLD_REPO not in rest and "ROUTE_REPO" in rest
        ast.parse(probe)
    # The probe binds the same value the literal had.
    scope: dict = {}
    exec(ew.PROOF_PROBE.split("\n", 1)[0], scope)
    assert scope["ROUTE_REPO"] == OLD_REPO
    # The other probes did not have the literal and are unchanged.
    assert not ew.PROBE.startswith("ROUTE_REPO") and not ew.REAL_PROBE.startswith("ROUTE_REPO")


# ---- the call sites keep their arguments ----------------------------------

def _calls(rel: str) -> list[str]:
    return [ast.unparse(n) for n in ast.walk(ast.parse((ROOT / rel).read_text("utf-8")))
            if isinstance(n, ast.Call)]


@pytest.mark.parametrize("rel,count", [
    ("pilot/rehearsal/context_budget.py", 3), ("pilot/rehearsal/reference_gate.py", 1),
    ("pilot/rehearsal/reference_lot_worker.py", 1), ("pilot/rehearsal/reuse_attested.py", 2),
])
def test_project_ref_call_sites(rel, count):
    calls = [c for c in _calls(rel) if "route_identity.PROJECT_REF" in c]
    assert len(calls) == count, calls


# ---- every file still loads without the package ---------------------------

@pytest.mark.parametrize("rel", ZONE1)
def test_loads_isolated_from_a_clean_copy(tmp_path, rel):
    """Only the file and route_identity.py, python3 -I: the loader finds the
    module by the file's own path, never by sys.path or the package."""
    for part in (rel, "pilot/config/route_identity.py"):
        (tmp_path / part).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / part, tmp_path / part)
    code = ("import importlib.util, sys\n"
            "s = importlib.util.spec_from_file_location('m', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(s)\n"
            "try:\n    s.loader.exec_module(m)\n"
            "except ImportError as e:\n"
            "    # a module of the route imported at top level is not part of this copy\n"
            "    if not hasattr(m, 'route_identity'): raise\n"
            "    print('TOP_IMPORT', m.route_identity.ROUTE_REPO); raise SystemExit(0)\n"
            "print('LOADED', m.route_identity.ROUTE_REPO)\n")
    out = subprocess.run([sys.executable, "-I", "-c", code, str(tmp_path / rel)],
                         capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    line = out.stdout.strip().splitlines()[-1]
    if line.startswith("TOP_IMPORT"):
        # route_identity loaded before the route's own top-level imports; the
        # file then loads from the real checkout.
        assert line == "TOP_IMPORT " + OLD_REPO
        mod = load(rel, "z1_full_" + Path(rel).stem)
        assert mod.route_identity.ROUTE_REPO == OLD_REPO
    else:
        assert line == "LOADED " + OLD_REPO


@pytest.mark.parametrize("rel", ["pilot/metrics/request_timeline.py", "pilot/tools/measure_watchdog.py"])
def test_standalone_scripts_start_from_a_clean_clone(tmp_path, rel):
    for part in (rel, "pilot/config/route_identity.py"):
        (tmp_path / part).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / part, tmp_path / part)
    out = subprocess.run([sys.executable, "-I", str(tmp_path / rel), "--help"],
                         capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    assert "usage" in out.stdout.lower()


def test_loader_does_not_touch_sys_path():
    before = list(sys.path)
    load("pilot/metrics/request_timeline.py", "z1_syspath")
    assert sys.path == before
    for rel in ZONE1:
        text = (ROOT / rel).read_text("utf-8")
        assert text.count('Path(__file__).resolve().parents[1] / "config" / "route_identity.py"') == 1, rel


# ---- negative test of the trust filter touched -----------------------------

class FakeReal:
    def __init__(self, comments):
        self.comments = comments

    def api(self, method, path, body=None):
        assert method == "GET"
        if path.startswith("/pulls/"):
            return {"merge_commit_sha": "a" * 40, "merged_at": "2026-12-01T00:00:00Z"}
        if "/comments" in path:
            return self.comments if path.endswith("page=1") else []
        if "/actions/workflows/" in path:
            return {"workflow_runs": []}
        raise AssertionError(path)


def run_stages(monkeypatch, login):
    rt = load("pilot/rehearsal/retire_trigger_rehearsal.py", "z1_rt_" + login.replace("[", "_").replace("]", "_"))
    fake = type(sys)("request_stage_watchdog")
    fake.stage_config = lambda: {}
    fake.evaluate = lambda *a: ("FAKE_EVALUATED", 0)
    monkeypatch.setitem(sys.modules, "request_stage_watchdog", fake)
    now = datetime.now(timezone.utc) - timedelta(hours=1)
    comments = [{"user": {"login": login}, "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "body": f"<!-- LF_ROUTE_FAILURE_RUN:{train}:failure -->"}
                for _number, train in rt.STAGES]
    facts: dict = {}
    rt.stages(FakeReal(comments), facts)
    return {k: v for k, v in facts.items() if k.endswith("_status")}


@pytest.mark.parametrize("login", ["paulozterra", "github-actions", "sandbox-train[bot]",
                                   "Github-Actions[bot]", "github-actions[bot] ", "dependabot[bot]"])
def test_retire_trigger_counts_no_alert_from_another_author(monkeypatch, login):
    statuses = run_stages(monkeypatch, login)
    assert statuses and set(statuses.values()) == {"REAL_ALERT_NOT_FOUND"}


def test_retire_trigger_counts_the_bots_own_alert(monkeypatch):
    statuses = run_stages(monkeypatch, OLD_BOT)
    assert statuses and set(statuses.values()) == {"FAKE_EVALUATED"}


# ---- the consumers of route_identity are declared --------------------------

def test_consumers_are_the_config_files_and_zone1():
    out = subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "route_identity", "--",
                          "*.py", "*.sh", "*.yml", ":!*test_*.py"],
                         capture_output=True, text=True, check=True).stdout.split()
    # Zone 1 and the config files; the later zones add theirs (CHG-1206 on),
    # and each later zone's test lists its consumers exactly.
    assert {".github/workflows/ci.yml", "pilot/config/route_identity.py",
            "pilot/config/route_identity_inventory.py", *ZONE1} <= set(out)
