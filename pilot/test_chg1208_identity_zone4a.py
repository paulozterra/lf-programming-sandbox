"""CHG-1208 (E0, PR 5a): the registration zone (atoms, reuse, the implemented
registry, CP3.4 registration, the context measure and the selector) reads the
route's identity from pilot/config/route_identity.py, with the same values and
the same bytes.

Each replaced constant is compared with the literal it had before; the merge
subject still matches the same commits and nothing else; the one guard of the
zone (the Next.js pin of register_task_context) still rejects another
repository, a fork, an empty value and a missing one; prepare_selector.sh, a
shell script that cannot load the module, keeps its two literals and they must
equal the module; and every file of the zone still starts from a clean clone.
"""
from __future__ import annotations

import fnmatch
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
for _entry in (str(ROOT), str(ROOT / "pilot" / "orchestrator"), str(ROOT / "pilot" / "worker_v08")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from pilot.config import route_identity  # noqa: E402

OLD_REPO = "paulozterra/lf-programming-sandbox"
MAIN_2D2AB745 = "2d2ab745a8e594dcfd7095b6456de1cd4af3b958"   # #1625, the base of this PR
OLD_PROJECT = "lf_java"
OLD_MERGE = re.compile(r"Merge PR #([1-9][0-9]*) via sandbox-train\Z")
OLD_TRAIN_MERGE = re.compile(r"Merge PR #[1-9][0-9]* via sandbox-train\Z")

ZONE4A = (
    "pilot/orchestrator/atomize.py",
    "pilot/orchestrator/context_fit.py",
    "pilot/orchestrator/implemented_registry.py",
    "pilot/orchestrator/native_lot_registration.py",
    "pilot/orchestrator/package_to_lots.py",
    "pilot/orchestrator/reuse_assessment.py",
    "pilot/orchestrator/selector_db.py",
    "pilot/worker_v08/lf_rule_context.py",
    "pilot/worker_v08/register_task_context.py",
)
# A shell script: it cannot load the Python module, so its literals stay
# (owner's yes, 24/12/2026) and test_prepare_selector_values_equal_the_module
# ties them to the module.
SHELL_EXCEPTION = "pilot/orchestrator/prepare_selector.sh"
REPLACED_KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "bot",
                  "project_ref", "split")
OTHER_REPOS = ("someone/lf-programming-sandbox",      # a fork
               "paulozterra/saly-main",                # another repository of the owner
               "Paulozterra/lf-programming-sandbox",   # case
               "paulozterra/lf-programming-sandbox ",  # trailing space
               "paulozterra/lf-programming-sandbox-fork", "")
SUBJECTS = ("Merge PR #1 via sandbox-train", "Merge PR #1625 via sandbox-train",
            "Merge PR #0 via sandbox-train", "Merge PR #01 via sandbox-train",
            "Merge PR #12 via sandbox-train\n", "Merge PR #12 via sandbox-train ",
            "Merge pull request #12 from x/y", "Merge PR #12 via sandbox-train-x",
            "merge PR #12 via sandbox-train", "Merge PR #-1 via sandbox-train", "")


def load(rel: str):
    name = "z4a_" + rel.replace("/", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def inventory() -> dict:
    return json.loads((ROOT / "pilot/config/route_identity_inventory.json").read_text("utf-8"))


# ---- the zone no longer writes its identity by hand -----------------------

def test_zone4a_has_no_identity_literal_left():
    kinds = inventory()["kinds"]
    for kind in REPLACED_KINDS:
        left = sorted(p for p in kinds[kind] if p in ZONE4A)
        assert left == [], (kind, left)
    # The zone had no repository guard on the environment, and gets none.
    assert sorted(p for p in kinds["repo_env_guard"] if p in ZONE4A) == []
    assert sorted(p for p in kinds["repo_env_other"] if p in ZONE4A) == []
    assert kinds["project_ref"].get(SHELL_EXCEPTION) == 2


def test_inventory_totals_after_zone4a():
    """CHG-1207's totals minus this PR's uses (before -> after)."""
    totals = {k: v["uses"] for k, v in inventory()["totals"].items()}
    assert totals["repo"] <= 20 - 4
    assert totals["merge_subject"] <= 9 - 2
    assert totals["project_ref"] <= 9 - 6
    assert totals["repo_env_guard"] <= 28 and totals["repo_env_other"] <= 32


# ---- same values -----------------------------------------------------------

def test_module_values_are_the_old_literals():
    assert route_identity.ROUTE_REPO == OLD_REPO
    assert route_identity.PROJECT_REF == OLD_PROJECT
    assert route_identity.MERGE_SUBJECT.pattern == OLD_MERGE.pattern


@pytest.mark.parametrize("rel", ("pilot/orchestrator/atomize.py",
                                 "pilot/orchestrator/implemented_registry.py"))
def test_repo_constant_is_the_same(rel):
    assert load(rel).REPO == OLD_REPO


def test_implemented_registry_merge_is_the_same():
    merge = load("pilot/orchestrator/implemented_registry.py").MERGE
    assert merge.pattern == OLD_MERGE.pattern
    for subject in SUBJECTS:
        new, old = merge.fullmatch(subject), OLD_MERGE.fullmatch(subject)
        assert bool(new) == bool(old), subject
        if old:
            assert new.group(1) == old.group(1)


def test_reuse_assessment_merge_is_the_same_yes_no():
    """reuse_assessment only asks fullmatch yes/no (lines that use
    TRAIN_MERGE); the capture group of the module pattern changes nothing."""
    module = load("pilot/orchestrator/reuse_assessment.py")
    for subject in SUBJECTS:
        assert bool(module.TRAIN_MERGE.fullmatch(subject)) == bool(OLD_TRAIN_MERGE.fullmatch(subject))
    uses = re.findall(r"TRAIN_MERGE\.(\w+)", (ROOT / "pilot/orchestrator/reuse_assessment.py").read_text("utf-8"))
    assert uses and set(uses) == {"fullmatch"}
    source = (ROOT / "pilot/orchestrator/reuse_assessment.py").read_text("utf-8")
    assert not re.search(r"TRAIN_MERGE\.fullmatch\([^)]*\)\.group", source)


def test_atomize_binds_the_same_project_and_repository():
    source = (ROOT / "pilot/orchestrator/atomize.py").read_text("utf-8")
    # CHG-1144: the name comes from the active project's rules; the sandbox's
    # rules still carry the same one.
    assert '"project_ref": rules["profile_resolution"]["project_ref"],' in source
    assert load("pilot/orchestrator/atomize.py")._rules()["profile_resolution"]["project_ref"] == OLD_PROJECT
    assert '"repo_full_name": REPO,' in source
    # Every atomized_inputs.json sealed on main 2d2ab745 (CHG-0972: request
    # data is read pinned to a commit, never from the live tree).
    from pilot import pinned_repo
    sealed = [p for p in pinned_repo.files("pilot/runs/", sha=MAIN_2D2AB745)
              if p.endswith("/atomized_inputs.json")]
    assert sealed
    for path in sealed:
        doc = pinned_repo.read_json(path, sha=MAIN_2D2AB745)
        if doc.get("schema_version") == "T1_ATOMIZED_INPUTS_V1":
            assert doc["project_ref"] == route_identity.PROJECT_REF, path
            assert doc["target_binding"]["repo_full_name"] == route_identity.ROUTE_REPO, path


def test_package_to_lots_planning_fixture_is_the_same():
    module = load("pilot/orchestrator/package_to_lots.py")
    source = inspect.getsource(module._planning_fixture)
    assert '"project_ref": route_identity.PROJECT_REF,' in source
    assert '"repo_full_name": route_identity.ROUTE_REPO,' in source
    assert module.route_identity.PROJECT_REF == OLD_PROJECT
    assert module.route_identity.ROUTE_REPO == OLD_REPO


def test_context_fit_default_project_is_the_same():
    module = load("pilot/orchestrator/context_fit.py")
    # CHG-1144: no name given means the active project's; the sandbox's is the same.
    assert inspect.signature(module.measure).parameters["project"].default is None
    from pilot.config import project_config
    assert project_config.project_ref() == OLD_PROJECT


def test_native_lot_registration_default_project_is_the_same():
    source = (ROOT / "pilot/orchestrator/native_lot_registration.py").read_text("utf-8")
    assert source.count('holdout.get("project_ref", route_identity.PROJECT_REF)') == 1
    assert load("pilot/orchestrator/native_lot_registration.py").route_identity.PROJECT_REF == OLD_PROJECT


def test_selector_db_writes_the_same_sql_bytes(monkeypatch):
    """The real seed_t1_patterns with the database call captured: every
    INSERT has the exact bytes the literal 'lf_java' gave."""
    module = load("pilot/orchestrator/selector_db.py")
    sent = []
    monkeypatch.setenv("ATOMIZE_T1_SELECTOR", "YES")
    monkeypatch.setattr(module, "dsn_checked", lambda: "postgresql://local")
    monkeypatch.setattr(module, "run_psql", lambda dsn, sql: sent.append(sql))
    module.seed_t1_patterns()
    rules = json.loads((ROOT / "pilot/orchestrator/atomize_rules_v1.json").read_text("utf-8"))
    assert sent == [("INSERT INTO public.lf_project_area_pattern_exp(project_ref,area,path_prefix) "
                     "VALUES ('lf_java','" + area + "','" + prefix + "') ON CONFLICT DO NOTHING")
                    for area, prefix in sorted(rules["project_patterns"].items())]
    assert sent


def test_lf_rule_context_reads_the_same_bindings():
    module = load("pilot/worker_v08/lf_rule_context.py")
    for area in ("BACKEND", "DATA", "CONTRATO", "INFRA"):
        bindings = json.loads((ROOT / "pilot/lf_profiles_pinned/stack_skills_exp/"
                               "project_stack_binding_fixtures.json").read_text("utf-8"))
        role = "BACKEND" if area in ("INFRA", "CONTRATO") else area
        rows = [x for x in bindings["rows"] if x.get("project_ref") == OLD_PROJECT and x.get("area") == role]
        try:
            got = module.assigned_codes(area)
        except module.RuleContextBlocked:
            assert rows == []
            continue
        assert got == [x["skill_code"] for x in sorted(rows, key=lambda x: x["priority"])]


def test_prepare_selector_values_equal_the_module():
    source = (ROOT / SHELL_EXCEPTION).read_text("utf-8")
    values = re.findall(r"VALUES \('([^']*)','BACKEND'", source)
    assert len(values) == 2
    assert set(values) == {route_identity.PROJECT_REF}


# ---- the Next.js pin guard -------------------------------------------------

def _pin_root(tmp_path: Path, mutate) -> Path:
    root = tmp_path / "root"
    (root / "pilot").mkdir(parents=True)
    pin = json.loads((ROOT / "pilot/nextjs_source_pin.json").read_text("utf-8"))
    mutate(pin)
    (root / "pilot/nextjs_source_pin.json").write_text(json.dumps(pin), "utf-8")
    shutil.copytree(ROOT / "standards/skills/nextjs", root / "standards/skills/nextjs")
    return root


@pytest.mark.parametrize("value", (*OTHER_REPOS, None, "missing"))
def test_nextjs_pin_guard_refuses_other_repositories(value, tmp_path, monkeypatch):
    rtc = load("pilot/worker_v08/register_task_context.py")

    def mutate(pin):
        if value == "missing":
            pin.pop("source_repository")
        else:
            pin["source_repository"] = value
    monkeypatch.setattr(rtc, "ROOT", _pin_root(tmp_path, mutate))
    _pin, sources = rtc.read_pins()
    with pytest.raises(rtc.ContextBlocked, match=r"REGISTER_CONTEXT_BLOCK:NEXTJS_PIN_INVALID\Z"):
        rtc.build_material(sources, route_identity.PROJECT_REF, "FRONTEND")


def test_nextjs_pin_guard_lets_the_route_through(tmp_path, monkeypatch):
    rtc = load("pilot/worker_v08/register_task_context.py")
    _pin, sources = rtc.read_pins()
    expected = rtc.build_material(sources, OLD_PROJECT, "FRONTEND")
    monkeypatch.setattr(rtc, "ROOT", _pin_root(tmp_path, lambda pin: None))
    assert rtc.build_material(sources, route_identity.PROJECT_REF, "FRONTEND") == expected


def test_nextjs_pin_guard_compares_with_the_fixed_value():
    source = re.sub(r"\s+", "", (ROOT / "pilot/worker_v08/register_task_context.py").read_text("utf-8"))
    assert 'nextpin.get("source_repository")!=route_identity.ROUTE_REPO' in source
    assert "GITHUB_REPOSITORY" not in source


# ---- loading and clean clone -------------------------------------------------

@pytest.mark.parametrize("rel", ZONE4A)
def test_loads_route_identity_by_path_without_sys_path(rel):
    source = (ROOT / rel).read_text("utf-8")
    depth = len(Path(rel).parts) - 2
    assert ('Path(__file__).resolve().parents[%d] / "config" / "route_identity.py"' % depth) in source
    assert "from pilot.config import route_identity" not in source
    assert "import route_identity" not in source.replace("importlib", "")


def test_zone_starts_from_a_clean_clone(tmp_path):
    """The CI runs implemented_registry through pilot.workflow_entrypoint,
    f5-package.yml and prepare_selector.sh run package_to_lots and selector_db
    with python3 -m; the rest are imported by the route's scripts."""
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(clone)], check=True)
    for path in (*ZONE4A, "pilot/config/route_identity.py"):
        shutil.copy2(ROOT / path, clone / path)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    failed = {}
    smoke = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "--smoke",
                            "pilot/orchestrator/implemented_registry.py"],
                           cwd=clone, capture_output=True, text=True, timeout=120, env=env)
    if smoke.returncode != 0:
        failed["implemented_registry"] = smoke.stderr[-800:]
    for rel in ZONE4A:
        # As a script runs it: its own folder first on sys.path.
        code = ("import importlib.util,os,sys;sys.path.insert(0,os.path.dirname(os.path.abspath(sys.argv[1])));"
                "s=importlib.util.spec_from_file_location('m',sys.argv[1]);"
                "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
                "print(m.route_identity.ROUTE_REPO, m.route_identity.PROJECT_REF)")
        done = subprocess.run([sys.executable, "-c", code, rel], cwd=clone, capture_output=True,
                              text=True, timeout=120, env=env)
        if done.returncode != 0 or done.stdout.split() != [OLD_REPO, OLD_PROJECT]:
            failed[rel] = (done.stdout + done.stderr)[-800:]
    for module in ("pilot.orchestrator.selector_db", "pilot.orchestrator.package_to_lots"):
        done = subprocess.run([sys.executable, "-c", "import " + module], cwd=clone,
                              capture_output=True, text=True, timeout=120, env=env)
        if done.returncode != 0:
            failed[module] = done.stderr[-800:]
    assert failed == {}


def test_consumers_are_the_config_files_and_zones_1_to_4a():
    zones = []
    for name, attr in (("test_chg1205_identity_zone1.py", "ZONE1"),
                       ("test_chg1206_identity_zone2.py", "ZONE2"),
                       ("test_chg1207_identity_zone3.py", "ZONE3")):
        spec = importlib.util.spec_from_file_location("z4a_" + name[:-3], ROOT / "pilot" / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        zones += list(getattr(module, attr))
    out = subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "route_identity", "--",
                          "*.py", "*.sh", "*.yml", ":!*test_*.py"],
                         capture_output=True, text=True, check=True).stdout.split()
    expected = {".github/workflows/ci.yml", "pilot/config/route_identity.py",
                "pilot/config/route_identity_inventory.py", *zones, *ZONE4A}
    # CHG-1209 (zone 4b) adds its own consumers; its test checks the exact set.
    assert {p for p in expected if not fnmatch.fnmatch(p, "*test_*.py")} <= set(out)
