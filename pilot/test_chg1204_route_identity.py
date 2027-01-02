"""CHG-1204 (E0, PR 1): the route's identity in one module, and its inventory.

PR 1 changes no behaviour: nothing reads pilot/config/route_identity.py yet.
These tests prove that each constant equals the literal the route uses today,
that the guard rejects any other repository, and that the inventory of
today's uses is exact: a new literal outside the module (or the justified
exceptions) fails, f-strings and split literals included.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "pilot/config"
if str(CONFIG) not in sys.path:
    sys.path.insert(0, str(CONFIG))

import route_identity as ri  # noqa: E402

# CHG-1213: the zone constants are read from the modules themselves.
for _entry in (str(ROOT), str(ROOT / "pilot"), str(ROOT / "pilot" / "orchestrator")):
    if _entry not in sys.path:
        sys.path.append(_entry)
import route_identity_inventory as inv  # noqa: E402


def module_constant(path: str, name: str):
    """A module-level literal assignment, read without importing the module."""
    tree = ast.parse((ROOT / path).read_text("utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{path}: {name} not found")


# ---- the inventory -------------------------------------------------------

def test_inventory_is_exact():
    """The committed inventory is the scan of today's tree, byte for byte."""
    current = inv.scan(ROOT)
    recorded = json.loads(inv.INVENTORY.read_text("utf-8"))
    assert inv.differences(current, recorded) == [], (
        "ROUTE_IDENTITY_INVENTORY_MISMATCH: usa pilot/config/route_identity.py, o regenera "
        "el inventario (route_identity_inventory.py --write) si quitaste usos")
    assert inv.render(current) == inv.INVENTORY.read_text("utf-8")


# The recount reported in CHG-1204 (main 6235b5ca, same rules). Each later E0
# PR removes uses and pins its own totals; none may ever grow past these.
CHG1204_RECOUNT = {"repo": (43, 46), "head_filter": (3, 9), "merge_subject": (13, 19),
                   "repo_env_guard": (20, 28), "project_ref": (14, 19),
                   "branch_prefix": (65, 312), "split": (0, 0)}


def test_inventory_never_grows_past_the_chg1204_recount():
    totals = json.loads(inv.INVENTORY.read_text("utf-8"))["totals"]
    for kind, (files, uses) in CHG1204_RECOUNT.items():
        assert totals[kind]["files"] <= files and totals[kind]["uses"] <= uses, kind
    assert totals["split"] == {"files": 0, "uses": 0}


CHECKS = inv._checks_pattern(ROOT)


@pytest.mark.parametrize("source,kind", [
    ('REPO = "paulozterra/lf-programming-sandbox"\n', "repo"),
    ('x = f"repos/paulozterra/lf-programming-sandbox/pulls/{n}"\n', "repo"),
    ('q = f"pulls?state=open&head=paulozterra:{branch}"\n', "head_filter"),
    ('name = f"{OWNER}/lf-programming-sandbox"\n', "name"),
    ('who = f"paulozterra/{NAME}"\n', "owner"),
    ('t = f"Merge PR #{number} via sandbox-train"\n', "merge_subject"),
    ('if os.environ.get("GITHUB_REPOSITORY") != REPO:\n    pass\n', "repo_env_guard"),
    ('b = "github-actions[bot]"\n', "bot"),
    ('c = ("estándares (catálogo y checks)",)\n', "required_check"),
    ('p = "lf_java"\n', "project_ref"),
    ('l = "examiner-working"\n', "label"),
    ('b = f"lf/native-proposal/{task}"\n', "branch_prefix"),
])
def test_a_new_literal_is_seen(source, kind):
    assert inv.scan_text("pilot/x.py", source, CHECKS)[kind] >= 1


def test_split_literals_are_seen():
    """A literal split into pieces, or an f-string whose constant parts join
    into the repository, is found although no single piece has it."""
    for source in ('r = "paulo" + "zterra/lf-programming-sandbox"\n',
                   'r = "paulozterra/" + "lf-programming" + "-sandbox"\n',
                   'r = f"paulo{""}zterra/x"\n'):
        assert inv.scan_text("pilot/x.py", source, CHECKS)["split"] == 1, source
    assert inv.split_literals('r = "a" + f"b{x}"\n') == []


def test_a_new_file_with_a_literal_fails_the_check(tmp_path):
    """The check compares the scan with the inventory: a file that adds a use
    is reported with its kind, path and count."""
    recorded = json.loads(inv.INVENTORY.read_text("utf-8"))
    current = json.loads(json.dumps(recorded))
    current["kinds"]["repo"]["pilot/new_module.py"] = 1
    assert inv.differences(current, recorded) == ["repo: pilot/new_module.py: inventario 0, ahora 1"]


@pytest.mark.parametrize("path,excluded", [
    ("vendor/programming-agent/src/x.py", True), ("pilot/lf_producers_pinned/a/b.py", True),
    ("pilot/lf_profiles_pinned/a.py", True), ("pilot/holdouts/x.py", True),
    ("evidence/ex5c/build_bundle.py", True), ("pilot/config/route_identity.py", True),
    ("pilot/test_x.py", True), ("pilot/a/tests/b.py", True), ("pilot/runs/req-1/templates/t.task.json", True),
    ("pilot/orchestrator/MODO_CONTINUO.md", True),
    (".lf/worker-context/t/x.py", True), ("analysis/fixtures/f/x.ts", True),
    ("deploy/packages/x.js", True), ("pilot/registry/x.py", True), ("standards/changes/x.py", True),
    ("pilot/orchestrator/chain_lots.py", False), ("pilot/orchestrator/examiner_env.sh", False),
    # CHG-1206: the programmer bootstrap runs alone, before any clone.
    ("pilot/orchestrator/programmer_env.sh", True),
    (".github/workflows/ci.yml", False), ("standards/tools/changes.py", False),
    ("analysis/host/x.py", False),
])
def test_exceptions_are_explicit(path, excluded):
    assert (inv.excluded(path) is not None) is excluded


# ---- write_roots: what a lot or the route's data write is not route code --

def test_write_roots_come_from_the_active_project():
    config = json.loads((ROOT / "pilot/config/projects/sandbox.json").read_text("utf-8"))
    roots = inv.write_roots(ROOT)
    assert roots == ("apps/", "backend/", "contracts/", "db/", "frontend/",
                     "pilot/orchestrator/chain_plans/", "pilot/runs/",
                     "pilot/worker_v08/native_tasks/", "supabase/migrations/")
    # Every declared write root and every area prefix and root lies under one.
    declared = list(config["write_roots"])
    for area in config["areas"].values():
        declared += area["write_prefixes"] + area["project_roots"]
    for prefix in declared:
        assert any((prefix.rstrip("/") + "/").startswith(r) for r in roots), prefix
    # And nothing else: each excluded root is one the configuration declares.
    assert set(roots) <= {p.rstrip("/") + "/" for p in declared}
    recorded = json.loads(inv.INVENTORY.read_text("utf-8"))
    listed = [e["prefix"] for e in recorded["excluded"] if e["reason"] == inv.WRITE_ROOTS_REASON]
    assert listed == list(roots)


def fake_root(tmp_path, files):
    """A data root with the real configuration and the given files."""
    for rel in ("pilot/config/active_project.json", "pilot/config/projects/sandbox.json",
                inv.ri.MAIN_CI_GATE_FILE):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes((ROOT / rel).read_bytes())
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, "utf-8")
    return tmp_path


def check_with(tmp_path, files):
    """The --check result if `files` were added on top of today's tree."""
    root = fake_root(tmp_path, files)
    extra = inv.scan(root, paths=sorted(files))
    recorded = json.loads(inv.INVENTORY.read_text("utf-8"))
    current = json.loads(json.dumps(recorded))
    for kind, per_file in extra["kinds"].items():
        current["kinds"][kind].update(per_file)
    return inv.differences(current, recorded)


# The coordinator's two reproductions on 79f4b2de (bot PRs that must pass).
AUDIT_REPRO = ("pilot/runs/req-1999/audit/evidence/backend_repro.py",
               'REPO = "paulozterra/lf-programming-sandbox"\nBRANCH = "audit-req-1999"\n'
               'print(f"https://github.com/paulozterra/lf-programming-sandbox/tree/{BRANCH}")\n')
PRODUCT_PAGE = ("frontend/src/app/saly-inicio/page.tsx",
                'export default function P() { return <ul className="audit-list" '
                'data-x="ready-to-merge">exam/</ul>; }\n')


@pytest.mark.parametrize("path,text", [AUDIT_REPRO, PRODUCT_PAGE,
    ("apps/time-service/src/main/java/x/Repo.java.sh", "echo paulozterra/lf-programming-sandbox\n"),
    ("contracts/x.js", "'lf/exam/x' + 'github-actions[bot]'\n"),
    ("pilot/worker_v08/native_tasks/x.py", "R = 'paulozterra/lf-programming-sandbox'\n"),
    ("pilot/orchestrator/chain_plans/x.py", "R = 'paulozterra/lf-programming-sandbox'\n"),
])
def test_bot_written_roots_never_trip_the_check(tmp_path, path, text):
    assert check_with(tmp_path, {path: text}) == []


@pytest.mark.parametrize("path,text,kind", [
    ("pilot/orchestrator/new_step.py", 'REPO = "paulozterra/lf-programming-sandbox"\n', "repo"),
    ("pilot/orchestrator/new_step.py", 'x = f"https://api/pulls?head=paulozterra:{b}"\n', "head_filter"),
    ("pilot/orchestrator/new_step.py", 'LABEL = "audit-request"\n', "label"),
    (".github/workflows/new.yml", "if: github.repository == 'paulozterra/lf-programming-sandbox'\n", "repo"),
    (".github/workflows/new.yml", "if: github.actor == 'github-actions[bot]'\n", "bot"),
])
def test_route_code_still_trips_the_check(tmp_path, path, text, kind):
    diffs = check_with(tmp_path, {path: text})
    assert diffs and diffs[0].startswith(f"{kind}: {path}: inventario 0, ahora ")


def test_unreadable_project_config_fails_closed(tmp_path):
    empty = tmp_path / "sin-config"
    (empty / "pilot/config").mkdir(parents=True)
    with pytest.raises(inv.project_config.ProjectConfigError):
        inv.write_roots(empty)


# Each bot PR family writes only where Policy C allows it; a code-like file at
# any of those paths is excluded (the families' allowlists, CHG-1204).
FAMILY_PATHS = {
    "registration": ["pilot/worker_v08/native_tasks/t.json", ".lf/worker-context/t/receipt.json",
                     ".lf/worker-context/t/referencias/pantalla.json", "pilot/runs/req-1/x.json"],
    "integration": ["apps/time-service/src/main/java/a/B.java", "frontend/src/app/p/page.tsx",
                    "contracts/openapi.yaml", "db/x.sql", "supabase/migrations/x.sql",
                    "apps/time-service/src/main/resources/db/migration/V9__x.sql"],
    "exam": ["pilot/holdouts/t.oracle.json.age", "pilot/runs/req-1/claude_meta/t.json"],
    "exam-retire": ["pilot/holdouts/t.reference.json.age", "pilot/runs/req-1/claude_meta/t.json"],
    "generated-t7": ["pilot/runs/req-1/analysis.json", "pilot/runs/req-1/templates/t.task.json"],
    "implemented-registry": ["pilot/registry/implemented.json"],
    "request": ["pilot/runs/req-1/request.md", "pilot/runs/req-1/request_meta.json"],
    "evidence": ["pilot/runs/req-1/evidence/t-0123456789ab.json", "standards/changes/CHG-9999.json",
                 "standards/CAMBIOS.md"],
    "chain-complete": ["pilot/runs/req-1/H_REPORT.md", "standards/changes/CHG-9999.json"],
    "deploy-package": ["deploy/packages/req-1-0123456789ab.json", "standards/CAMBIOS.md"],
    "audit": ["pilot/runs/req-1/audit/report.md", "pilot/runs/req-1/audit/evidence/repro.py",
              "pilot/runs/req-1/audit/evidence/repro.mjs"],
    "ux": ["analysis/fixtures/f/visual_spec.json", "analysis/fixtures/f/visual_tests.json",
           "analysis/fixtures/f/mockups/a.png", "analysis/fixtures/f/mockups/index.json"],
}


EXACT_FILES = {"standards/CAMBIOS.md"}


@pytest.mark.parametrize("family", sorted(FAMILY_PATHS))
def test_every_bot_family_path_is_outside_the_scan(family):
    roots = inv.write_roots(ROOT)
    for path in FAMILY_PATHS[family]:
        assert inv.excluded(path, roots) is not None, (family, path)
        if path in EXACT_FILES:
            continue  # Policy C allows only this exact name; .md is data.
        stem = path.rsplit(".", 1)[0]
        for ext in (".py", ".sh", ".yml", ".mjs", ".ts", ".tsx"):
            assert inv.excluded(stem + ext, roots) is not None, (family, stem + ext)


# ---- each constant equals today's literal --------------------------------

def test_repository_owner_and_name():
    assert ri.ROUTE_REPO == "paulozterra/lf-programming-sandbox"
    assert (ri.ROUTE_OWNER, ri.ROUTE_NAME, ri.OWNER_LOGIN) == ("paulozterra", "lf-programming-sandbox", "paulozterra")
    # CHG-1211: chain_lots.REPO reads the module now (test_chg1211_identity_zone5a
    # compares it). CHG-1213: so do auto_integrate.REPOSITORY,
    # native_verified_integration.REPOSITORY and train_handoff.REPO
    # (test_chg1213_identity_zone6b compares them with this same literal).
    import auto_integrate
    import native_verified_integration
    import train_handoff
    for module, name in ((auto_integrate, "REPOSITORY"), (native_verified_integration, "REPOSITORY"),
                         (train_handoff, "REPO")):
        assert getattr(module, name) == ri.ROUTE_REPO == "paulozterra/lf-programming-sandbox", name


def test_bots_and_ready_label():
    # CHG-1213: auto_integrate.BOT reads the module (test_chg1213_identity_zone6b).
    import auto_integrate
    assert auto_integrate.BOT == ri.ACTIONS_BOT == "github-actions[bot]"
    assert module_constant("pilot/auto_integrate.py", "READY_LABEL") == ri.LABEL_READY == "ready-to-merge"
    assert ri.TRAIN_BOT == "sandbox-train[bot]"


def test_merge_subject_is_the_trains_own():
    """The exact subject sandbox_train writes, and the readers' patterns."""
    source = (ROOT / "pilot/sandbox_train.py").read_text("utf-8")
    # CHG-1215 (E0, final B): the Train writes the module's subject.
    assert '"commit_title": route_identity.merge_subject(number)}' in source
    assert ri.merge_subject(1605) == "Merge PR #1605 via sandbox-train"
    # CHG-1207: generate_package now reads the module's compiled pattern.
    for path, name in (("pilot/orchestrator/implemented_registry.py", "MERGE"),
                       ("pilot/deploy/generate_package.py", "MERGE")):
        text = (ROOT / path).read_text("utf-8")
        assert (f'{name} = re.compile(r"{ri.MERGE_SUBJECT_PATTERN}\\Z")' in text
                or f"{name} = route_identity.MERGE_SUBJECT" in text), path
    assert ri.MERGE_SUBJECT.fullmatch("Merge PR #7 via sandbox-train").group(1) == "7"
    for bad in ("Merge PR #0 via sandbox-train", "Merge PR #7 via sandbox-train\n", "Merge PR #7"):
        assert ri.MERGE_SUBJECT.fullmatch(bad) is None
    with pytest.raises(ValueError):
        ri.merge_subject(0)


def test_required_checks_copies_as_they_are():
    """The PR checks: sandbox_train.REQUIRED and auto_integrate.REQUIRED are
    identical and equal the module's list (and main's branch rule, read on
    23/12/2026). train_main_ci_gate_v1.json is a different, longer list (main's
    own CI): CHG-1204 reports it and does not choose; this test keeps both
    as they are so any change shows."""
    # CHG-1214: sandbox_train.REQUIRED is the module's list itself now, and the
    # module is inside the Train's lock (test_sandbox_train_policy).
    import importlib.util
    spec = importlib.util.spec_from_file_location("chg1204_sandbox_train", ROOT / "pilot/sandbox_train.py")
    train = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(train)
    assert train.REQUIRED == ri.REQUIRED_PR_CHECKS
    # CHG-1213: auto_integrate.REQUIRED is the module's list itself now.
    import auto_integrate
    assert auto_integrate.REQUIRED == ri.REQUIRED_PR_CHECKS
    jobs = json.loads((ROOT / ri.MAIN_CI_GATE_FILE).read_text("utf-8"))["required_jobs"]
    assert set(ri.REQUIRED_PR_CHECKS) < set(jobs) and len(jobs) == 12
    assert [j for j in jobs if j not in ri.REQUIRED_PR_CHECKS] == [
        "T7 registry reconstructed from exact historical Train merges",
        "T5 Playwright Chromium local app (visible only)",
        "estándares (modo sombra)",
        "LF pinned producer integrity and offline suites (no Supabase)",
        "CP3.2 intake simulated A9 and PG-01 fixture (offline)",
        "CP3.3 pinned PG02-PG05 and real disposable SQL selector",
    ]


def test_branch_prefixes_cover_the_route_families():
    from pilot.closure_policy import FAMILIES
    families = [p for _, p, _ in module_constant_rules()] + [p for _, p, _ in FAMILIES]
    assert set(families) <= set(ri.BRANCH_PREFIXES)
    assert module_constant("pilot/native_registration_family.py", "PREFIX") in ri.BRANCH_PREFIXES
    assert module_constant("pilot/orchestrator/programmer_label.py", "BRANCH_PREFIX") in ri.BRANCH_PREFIXES
    assert len(set(ri.BRANCH_PREFIXES)) == len(ri.BRANCH_PREFIXES)


def module_constant_rules():
    """auto_integrate.BRANCH_RULES without its *CLOSURE_FAMILIES tail."""
    tree = ast.parse((ROOT / "pilot/auto_integrate.py").read_text("utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "BRANCH_RULES":
            return [ast.literal_eval(e) for e in node.value.elts if not isinstance(e, ast.Starred)]
    raise AssertionError("BRANCH_RULES not found")


def test_labels_are_the_route_label_set():
    """The repository's own labels (GitHub's defaults aside), read on 23/12/2026."""
    assert sorted(ri.LABELS) == sorted([
        "audit-request", "exam-request", "exam-retry", "examiner-blocked", "examiner-working",
        "ficha-incompleta", "lf-lot-ready", "lf-programmer-claude", "lf-request",
        "lf-request-blocked", "lf-request-decision", "lf-request-duplicate", "ready-to-merge",
        "ux-blocked", "ux-request", "ux-review", "ux-working"])
    assert len(set(ri.LABELS)) == len(ri.LABELS)


def test_project_ref():
    assert ri.PROJECT_REF == "lf_java"
    # CHG-1208: package_to_lots now reads it from the module (same value,
    # test_chg1208_identity_zone4a); prepare_selector.sh keeps the literal.
    assert '"project_ref": route_identity.PROJECT_REF' in (ROOT / "pilot/orchestrator/package_to_lots.py").read_text("utf-8")
    assert "VALUES ('lf_java','BACKEND'" in (ROOT / "pilot/orchestrator/prepare_selector.sh").read_text("utf-8")


def test_head_filter():
    assert ri.head_filter("lf/request/req-1571") == "paulozterra:lf/request/req-1571"
    source = (ROOT / "pilot/orchestrator/issue_intake.py").read_text("utf-8")
    # CHG-1207: issue_intake builds the same query with head_filter.
    assert "head={route_identity.head_filter(branch)}" in source
    for bad in ("", "a:b", None):
        with pytest.raises(ValueError):
            ri.head_filter(bad)


# ---- the guard stays strict ----------------------------------------------

@pytest.mark.parametrize("value", [
    "paulozterra/lf-programming-sandbox-fork", "someone/lf-programming-sandbox",
    "Paulozterra/lf-programming-sandbox", "paulozterra/lf-programming-sandbox ",
    "paulozterra/saly-main", "", None, ["paulozterra/lf-programming-sandbox"],
])
def test_any_other_repository_is_rejected(value):
    assert ri.is_route_repository(value) is False


def test_the_route_repository_is_accepted():
    assert ri.is_route_repository("paulozterra/lf-programming-sandbox") is True


def test_module_loads_without_the_package(tmp_path):
    """Scripts that run without the package (sys.path on pilot/config) load it,
    from a copy of the file alone, in isolated mode."""
    (tmp_path / "route_identity.py").write_bytes((CONFIG / "route_identity.py").read_bytes())
    out = subprocess.run([sys.executable, "-I", "-c",
                          "import sys; sys.path.insert(0, sys.argv[1]); import route_identity as r; print(r.ROUTE_REPO)",
                          str(tmp_path)], capture_output=True, text=True, check=True, cwd=tmp_path)
    assert out.stdout.strip() == "paulozterra/lf-programming-sandbox"
    tree = ast.parse((CONFIG / "route_identity.py").read_text("utf-8"))
    imports = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imports |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imports <= {"__future__", "re"}


def test_ci_only_runs_the_inventory_check():
    """ci.yml uses route_identity only to run the inventory check and its tests
    (the consumers of each zone are pinned by that zone's own test)."""
    ci = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    lines = [line for line in ci.splitlines() if "route_identity" in line]
    assert len(lines) == 3 and all(
        "route_identity_inventory.py --check" in line or "test_chg1204_route_identity.py" in line
        or "pilot/config/route_identity.py (inventario exacto)" in line for line in lines)


# --- CHG-1221 (E2-a, owner 28/12/2026): the destination draft's branch prefix
# and the Train lock over the list of destinations. Since
# CHG-1225 (E2-e) destination_draft.py writes lf/chain-destination/.
PREFIX = "lf/chain-destination/"
BEFORE = (
    "lf/native-registration/", "lf/native-integration/", "lf/native-proposal/",
    "lf/native-precheck/", "lf/exam/", "lf/exam-retire/", "lf/generated-t7/",
    "lf/implemented-registry/", "lf/request/", "lf/ux/", "lf/evidence/",
    "lf/chain-complete/", "lf/chain-blocked/", "lf/chain-terminal/",
    "lf/deploy-package/", "lf/chain-programmer/", "exam/", "audit-",
)


def test_chg1221_prefix_appended_without_touching_the_others():
    assert ri.BRANCH_PREFIXES == (*BEFORE, PREFIX, "lf/chain-lot/")      # CHG-1332: the last one
    assert len(set(ri.BRANCH_PREFIXES)) == len(ri.BRANCH_PREFIXES)


def test_chg1221_prefix_does_not_overlap_an_existing_family():
    for other in BEFORE:
        assert not PREFIX.startswith(other) and not other.startswith(PREFIX)


def test_chg1221_only_the_destination_draft_uses_the_prefix():
    """CHG-1225 (E2-e): the draft's writer, the three patterns and their tests."""
    out = subprocess.run(["git", "grep", "-l", "-F", "chain-destination", "--", "pilot", ".github"],
                         cwd=ROOT, capture_output=True, text=True, check=False).stdout.split()
    assert set(out) <= {"pilot/config/route_identity.py", "pilot/test_chg1204_route_identity.py",
                        "pilot/orchestrator/request_destination.py", "pilot/orchestrator/destination_draft.py",
                        "pilot/orchestrator/closed_request_drafts.py", "pilot/orchestrator/request_lifecycle.py",
                        "pilot/orchestrator/intervention_report.py", "pilot/test_chg1225_destination_draft.py",
                        "pilot/worker_v08/test_s2_r1.py", ".github/workflows/t7-request.yml"}


def test_chg1225_the_three_generated_draft_patterns_accept_it():
    """CHG-1225 (E2-e): the draft belongs to its request, like chain-programmer."""
    for rel in ("pilot/orchestrator/closed_request_drafts.py",
                "pilot/orchestrator/request_lifecycle.py",
                "pilot/orchestrator/intervention_report.py"):
        assert "chain-programmer|chain-destination|evidence" in (ROOT / rel).read_text("utf-8"), rel


def test_chg1221_lock_paths_exact_and_in_order():
    source = (ROOT / "pilot/sandbox_train_merge.py").read_text("utf-8")
    body = source[source.index("def check_tooling_unchanged"):source.index("def prepare_merge")]
    paths = re.findall(r'"((?:standards|:\(glob\)pilot|pilot)/[^"]*)"', body)
    assert paths == ["standards/tools/", ":(glob)pilot/sandbox_train*.py",
                     "pilot/config/route_identity.py",
                     "pilot/config/destinations.json", "pilot/config/destinations.py"]


def test_chg1221_inventory_still_ok():
    out = subprocess.run([sys.executable, "pilot/config/route_identity_inventory.py", "--check"],
                         cwd=ROOT, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stdout + out.stderr
