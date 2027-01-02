"""CHG-1128 (E3 A4): the composed workspace of a product in another repository.

Same content, same SHA; a product with a reserved folder stops; the route's
layer is a closed list without exams or other requests; nothing uses it yet.
Local repositories only: no network, no token.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from pilot.config import project_config as pc  # noqa: E402
from pilot.orchestrator import composite_source as cs  # noqa: E402
from pilot.orchestrator.generate_chain import acceptance  # noqa: E402
from programming_agent_runner import worker_workspace as ww  # noqa: E402
from programming_agent_runner.hashutil import source_snapshot_sha256  # noqa: E402

PROFILE = "pilot/config/projects/saly.json"
ALLOWLIST = "pilot/orchestrator/dependency_allowlists/saly.json"   # CHG-1141
RUNS = pc.load("saly")["storage"]["requests_root"]
LOT = {"project": "saly", "request": "req-990021", "task": "req990021backend1"}
PRODUCT = {"README.md": "producto\n", ".gitignore": "target/\n__pycache__/\n",
           "core/pom.xml": "<project/>\n", "core/src/main/java/A.java": "class A {}\r\n",
           "core/src/main/java/pe/analysis/B.java": "class B {}\n", "tools/run.sh": "#!/bin/sh\n"}
MINE = {f"{RUNS}/req-990021/request.md": "pedido\n",
        f"{RUNS}/req-990021/reuse_assessment.json": "{}\n",
        f"{RUNS}/req-990021/templates/sbx-x.skeleton.json": "{}\n",
        ".lf/worker-context/req990021backend1/profile.md": "perfil\n",
        ".lf/worker-context/req990021backend1/referencias/pantalla.json": "{}\n"}
FOREIGN = {f"{RUNS}/req-990021/chain_plan.json": "{}\n",
           f"{RUNS}/req-990021/templates/req990021backend1.task.json": "{}\n",
           f"{RUNS}/req-990021/audit/request.md": "x\n",
           f"{RUNS}/req-9900210/request.md": "otro\n",
           f"{RUNS}/req-990022/request.md": "otro\n",
           ".lf/worker-context/req990021backend12/profile.md": "otro lote\n",
           ".lf/worker-context/req990021data1/profile.md": "otro lote\n",
           ".lf/worker-context/req990022backend1/profile.md": "otro pedido\n",
           "pilot/holdouts/req990021backend1/exam.age": "cifrado\n",
           "pilot/orchestrator/publish_exam.py": "x\n", "standards/catalog.json": "{}\n",
           "analysis/fixtures/f.json": "{}\n", "vendor/v.py": "x\n", "CLAUDE.md": "x\n"}


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@invalid.local", "-C", str(repo),
                           *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def make(folder: Path, files: dict, *, links: dict | None = None, message: str = "x") -> tuple[Path, str]:
    folder.mkdir(parents=True)
    git(folder, "init", "-q")
    for name, body in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(body if isinstance(body, bytes) else body.encode())
        if name.endswith(".sh"):
            (folder / name).chmod(0o755)
    for name, target in (links or {}).items():
        (folder / name).symlink_to(target)
    git(folder, "add", "-A", "-f")
    git(folder, "commit", "-q", "-m", message)
    return folder, git(folder, "rev-parse", "HEAD")


def route_files(*, foreign: bool = True) -> dict:
    tools = {name: (ROOT / name).read_bytes() for name in (*cs.TOOLS, PROFILE, ALLOWLIST)}
    return {**tools, **MINE, **(FOREIGN if foreign else {})}


@pytest.fixture
def repos(tmp_path):
    product, product_sha = make(tmp_path / "product", PRODUCT)
    route, route_sha = make(tmp_path / "route", route_files())
    return SimpleNamespace(product=product, product_sha=product_sha, route=route, route_sha=route_sha)


def compose(repos, output: Path, **over) -> dict:
    lot = {**LOT, **over}
    return cs.compose(repos.product, repos.product_sha, output, route=repos.route,
                      route_sha=repos.route_sha, **lot)


def files(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(folder).parts}


# ------------------------------------------------------------- the same SHA
def test_same_content_gives_the_same_sha_in_two_directories(repos, tmp_path, monkeypatch):
    one = compose(repos, tmp_path / "one")
    # Another job: another directory, clock zone, umask, identity and commits
    # (other history and messages) that hold the same files.
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "otro")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "1700000000 +0900")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
    old = os.umask(0o077)
    try:
        monkeypatch.delenv("GIT_DIR")
        product, product_sha = make(tmp_path / "x/product", PRODUCT, message="otra historia")
        route, route_sha = make(tmp_path / "x/route", route_files(foreign=False), message="otra")
        monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
        two = cs.compose(product, product_sha, tmp_path / "deep/er/two", route=route,
                         route_sha=route_sha, **LOT)
    finally:
        os.umask(old)
    monkeypatch.delenv("GIT_DIR")
    assert (product_sha, route_sha) != (repos.product_sha, repos.route_sha)
    assert two["composite_sha"] == one["composite_sha"] == git(tmp_path / "one", "rev-parse", "HEAD")
    assert git(tmp_path / "deep/er/two", "rev-parse", "HEAD") == one["composite_sha"]
    assert files(tmp_path / "one") == files(tmp_path / "deep/er/two")
    assert git(tmp_path / "one", "rev-list", "--count", "HEAD") == "1"


@pytest.mark.parametrize("side,name", [("product", "core/pom.xml"), ("route", cs.TOOLS[0]),
                                       ("route", ".lf/worker-context/req990021backend1/profile.md")])
def test_one_changed_byte_changes_the_sha(repos, tmp_path, side, name):
    before = compose(repos, tmp_path / "before")["composite_sha"]
    repo = getattr(repos, side)
    (repo / name).write_bytes((repo / name).read_bytes() + b"\n")
    git(repo, "commit", "-q", "-am", "y")
    setattr(repos, side + "_sha", git(repo, "rev-parse", "HEAD"))
    assert compose(repos, tmp_path / "after")["composite_sha"] != before


def test_reads_commits_never_the_working_tree(repos, tmp_path):
    before = compose(repos, tmp_path / "before")["composite_sha"]
    (repos.product / "core/pom.xml").write_text("sucio")
    (repos.route / cs.TOOLS[0]).write_text("sucio")
    (repos.product / "pilot").mkdir()
    assert compose(repos, tmp_path / "after")["composite_sha"] == before


# ---------------------------------------------------------- reserved folders
@pytest.mark.parametrize("name", ["pilot/x.py", "standards/catalog.json", ".lf/worker-context/a.json",
                                  "analysis/f.json", "Pilot/x.py", ".LF/a", "pilot", "analysis"])
def test_a_product_with_a_reserved_folder_stops(repos, tmp_path, name):
    repos.product, repos.product_sha = make(tmp_path / "bad", {**PRODUCT, name: "x\n"})
    with pytest.raises(cs.CompositeError, match="^COMPOSITE_RESERVED_PATH:" + name.replace(".", "[.]") + "$"):
        compose(repos, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_reserved_name_as_a_link_stops_and_any_link_stops(repos, tmp_path):
    repos.product, repos.product_sha = make(tmp_path / "bad", PRODUCT, links={"standards": "core"})
    with pytest.raises(cs.CompositeError, match="COMPOSITE_RESERVED_PATH:standards"):
        compose(repos, tmp_path / "out")
    repos.product, repos.product_sha = make(tmp_path / "bad2", PRODUCT, links={"enlace": "core"})
    with pytest.raises(cs.CompositeError, match="COMPOSITE_NOT_A_REGULAR_FILE:enlace"):
        compose(repos, tmp_path / "out")


def test_the_reserved_list_is_the_one_the_layer_uses():
    assert cs.RESERVED == ("pilot", "standards", ".lf", "analysis")
    assert {p.split("/", 1)[0] for p in (*cs.TOOLS, cs.CONTEXT_ROOT, RUNS)} <= set(cs.RESERVED)


# ------------------------------------------------------------ the closed list
def test_the_layer_is_exactly_the_closed_list(repos, tmp_path):
    receipt = compose(repos, tmp_path / "out")
    active = "pilot/config/active_project.json"
    assert set(files(tmp_path / "out")) == {*PRODUCT, *cs.TOOLS, PROFILE, ALLOWLIST, *MINE, active}
    assert receipt["layer"] == sorted({*cs.TOOLS, PROFILE, ALLOWLIST, *MINE})
    assert receipt["layer_generated"] == [active]
    assert receipt["product_files"] == len(PRODUCT)
    got = files(tmp_path / "out")
    assert all(got[name] == body.encode() for name, body in {**PRODUCT, **MINE}.items())
    assert os.access(tmp_path / "out/tools/run.sh", os.X_OK)


def test_no_exam_and_no_other_request_or_lot(repos, tmp_path):
    compose(repos, tmp_path / "out")
    got = set(files(tmp_path / "out"))
    assert not got & set(FOREIGN)
    assert not [p for p in got if "holdouts" in p]


def test_the_real_route_gives_only_the_closed_list_for_a_new_request():
    head = git(ROOT, "rev-parse", "HEAD")
    entries, generated = cs.layer_entries(ROOT, head, **LOT)
    assert set(entries) == {*cs.TOOLS, PROFILE, ALLOWLIST}
    assert set(generated) == {"pilot/config/active_project.json"}


@pytest.mark.parametrize("gone", [cs.TOOLS[1], PROFILE, ALLOWLIST])
def test_a_missing_piece_of_the_list_stops(repos, tmp_path, gone):
    git(repos.route, "rm", "-q", gone)
    git(repos.route, "commit", "-q", "-m", "y")
    repos.route_sha = git(repos.route, "rev-parse", "HEAD")
    with pytest.raises(cs.CompositeError, match="COMPOSITE_LAYER_MISSING:" + gone):
        compose(repos, tmp_path / "out")


@pytest.mark.parametrize("over,code", [
    ({"task": "req990022backend1"}, "COMPOSITE_TASK_NOT_OF_REQUEST"),
    ({"task": "req9900210"}, "COMPOSITE_TASK_NOT_OF_REQUEST"),
    ({"task": "req990021backend1/../req990022backend1"}, "COMPOSITE_TASK_NOT_OF_REQUEST"),
    ({"task": "req990021backend1\n"}, "COMPOSITE_TASK_NOT_OF_REQUEST"),
    ({"request": "req-*"}, "COMPOSITE_REQUEST_INVALID"),
    ({"request": "req-990021/../req-990022"}, "COMPOSITE_REQUEST_INVALID"),
    ({"project": "../saly"}, "COMPOSITE_PROJECT_INVALID"),
    ({"project": "otro"}, "COMPOSITE_LAYER_MISSING:pilot/config/projects/otro.json")])
def test_identifiers_are_exact(repos, tmp_path, over, code):
    with pytest.raises(cs.CompositeError, match="^" + code):
        compose(repos, tmp_path / "out", **over)


def test_the_tools_cover_every_command_of_a_core_lot():
    """The route files the generated commands of saly's core name are in the list."""
    skeleton = f"{RUNS}/req-990021/templates/sbx-x.skeleton.json"
    data = ["core/src/main/resources/db/migration/V2__x.sql", "core/src/main/resources/db/rollback/U2__x.sql"]
    commands = [
        *acceptance("CONTRATO", ["contracts/sbx-x.openapi.yaml"], run="req-990021", module="sbx-x",
                    skeleton_path=skeleton, project="saly"),
        *acceptance("BACKEND", ["core/src/main/java/A.java"], has_contract=True, project="saly"),
        *acceptance("DATA", data, data_chain=["core/src/main/resources/db/migration/V1__init.sql"],
                    project="saly"),
        *acceptance("INFRA", ["core/pom.xml"], infra_dependencies=[], project="saly")]
    named = {arg for command in commands for arg in command["argv"]
             if arg.split("/", 1)[0] in cs.RESERVED and arg != skeleton}
    assert named and named <= set(cs.TOOLS)


def test_the_tools_bring_every_route_module_they_import():
    # contract_ficha.declared reads the analysis package: the planner calls it,
    # never contract_validate, the only tool here that loads contract_ficha.
    planner_only = {("pilot/orchestrator/contract_ficha.py", "analysis/host/ficha_request_readiness.py")}
    missing = set()
    for tool in cs.TOOLS:
        if not tool.endswith(".py"):
            continue
        for node in ast.walk(ast.parse((ROOT / tool).read_text("utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
            else:
                continue
            for name in names:
                for path in (name.replace(".", "/") + ".py", f"pilot/orchestrator/{name}.py"):
                    if (ROOT / path).is_file() and path not in cs.TOOLS:
                        missing.add((tool, path))
    assert missing == planner_only


def test_the_tools_run_in_the_workspace_with_the_product_s_profile(repos, tmp_path):
    compose(repos, tmp_path / "out")
    clean = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1"}
    for tool in ("component_service", "contract_validate", "infra_validate"):
        subprocess.run([sys.executable, f"pilot/orchestrator/{tool}.py", "--help"], cwd=tmp_path / "out",
                       env=clean, check=True, capture_output=True)
    code = ("import sys; sys.path.insert(0, '.'); from pilot.config import project_config as p; "
            "print(p.active_project(), p.area_component('BACKEND', 'maven')['root'])")
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path / "out", env=clean, check=True,
                          capture_output=True, text=True)
    assert done.stdout.split() == ["saly", "core"]


# ---------------------------------------------------- the vendored Worker's view
def test_the_vendored_worker_accepts_the_workspace(repos, tmp_path):
    receipt = compose(repos, tmp_path / "out")
    spec = SimpleNamespace(base_head_sha=receipt["composite_sha"],
                           source_snapshot_sha256=source_snapshot_sha256(tmp_path / "out"))
    identity = ww.verify_source_repository(tmp_path / "out", spec)
    ww.create_disposable_workspace(tmp_path / "out", tmp_path / "copy", identity)
    assert files(tmp_path / "copy") == files(tmp_path / "out")
    assert len(git(tmp_path / "copy", "ls-files").splitlines()) == len(identity.tracked_paths)


def test_a_product_that_ignores_a_layer_file_stops(repos, tmp_path):
    repos.product, repos.product_sha = make(tmp_path / "bad", {**PRODUCT, ".gitignore": ".lf/\n"})
    with pytest.raises(cs.CompositeError, match="COMPOSITE_IGNORED_PATH:[.]lf/"):
        compose(repos, tmp_path / "out")
    assert not (tmp_path / "out").exists()


# ------------------------------------------------------------- the other stops
def test_output_commits_and_repository_are_checked(repos, tmp_path):
    (tmp_path / "out").mkdir()
    with pytest.raises(cs.CompositeError, match="COMPOSITE_OUTPUT_EXISTS"):
        compose(repos, tmp_path / "out")
    for bad in ("main", "0" * 40, repos.product_sha[:12], git(repos.product, "rev-parse", "HEAD^{tree}")):
        with pytest.raises(cs.CompositeError, match="COMPOSITE_PRODUCT_COMMIT_INVALID"):
            cs.product_entries(repos.product, bad)
    for bad in ("https://example.invalid/a/b", "a", "a/b/c", "-x/../b c"):
        with pytest.raises(cs.CompositeError, match="COMPOSITE_PRODUCT_REPO_INVALID"):
            cs.fetch_product(bad, repos.product_sha, tmp_path / "p")


@pytest.mark.parametrize("path", ["../a", "a/../b", "/a", "a//b", ".git/config", "a/.GIT/x", "a\\b", "a\nb"])
def test_unsafe_paths_stop(path):
    with pytest.raises(cs.CompositeError, match="COMPOSITE_PATH_UNSAFE"):
        cs._safe(path)


def test_the_command_reads_the_product_without_a_token(repos, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cs, "product_url", lambda repo: repos.product.as_uri())
    seen = []
    real = subprocess.run
    monkeypatch.setattr(cs.subprocess, "run", lambda *a, **k: (seen.append(k["env"]), real(*a, **k))[1])
    monkeypatch.setenv("GH_TOKEN", "no-debe-llegar")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'http.extraheader=no-debe-llegar'")
    monkeypatch.setattr(cs, "ROOT", repos.route)
    args = ["--product-repo", "alguien/producto", "--project", LOT["project"], "--request", LOT["request"],
            "--task", LOT["task"], "--output", str(tmp_path / "out")]
    assert cs.main([*args, "--product-sha", repos.product_sha]) == 0
    assert seen and not [e for e in seen if "no-debe-llegar" in " ".join(e.values())]
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["composite_sha"] == git(tmp_path / "out", "rev-parse", "HEAD")
    assert receipt["route_sha"] == repos.route_sha
    shutil.rmtree(tmp_path / "out")
    assert cs.main([*args, "--product-sha", "0" * 40]) == 2
    assert capsys.readouterr().err.startswith("BLOCKED:COMPOSITE_GIT_FAILED:fetch")
    assert not (tmp_path / "out").exists()


def test_only_the_worker_s_remote_lots_use_it():
    found = subprocess.run(["git", "grep", "-l", "composite_source", "--", "*.py", "*.sh", "*.yml", "*.yaml"],
                           cwd=ROOT, capture_output=True, text=True).stdout.split()
    assert set(found) <= {"pilot/orchestrator/composite_source.py",
                          "pilot/orchestrator/test_chg1128_composite_source.py",
                          ".github/workflows/ci.yml",      # its own test and its informative run
                          "pilot/orchestrator/composite_lot.py",      # CHG-1142
                          "pilot/orchestrator/test_chg1142_composite_lot.py",
                          "pilot/worker_v08/lot_preflight.py",
                          "pilot/orchestrator/native_lot_registration.py",      # CHG-1145
                          "pilot/orchestrator/test_chg1145_remote_registration.py",
                          "pilot/orchestrator/remote_branch.py",      # CHG-1143
                          "pilot/orchestrator/remote_chain.py",      # CHG-1147
                          "pilot/orchestrator/test_chg1147_remote_chain.py",
                          "pilot/orchestrator/test_chg1148_remote_t7.py",      # CHG-1148
                          "pilot/orchestrator/reuse_assessment.py",      # CHG-1329
                          "pilot/orchestrator/test_chg1329_product_findings.py",
                          "pilot/orchestrator/test_chg1330_product_plan_check.py",      # CHG-1330
                          "pilot/orchestrator/test_chg1331_remote_reuse.py",      # CHG-1331
                          "pilot/orchestrator/test_chg1332_verified_record.py",      # CHG-1332
                          "pilot/orchestrator/chain_lots.py",
                          "pilot/orchestrator/native_verified_integration.py",
                          "pilot/orchestrator/publish_exam.py",      # CHG-1146
                          "pilot/worker_v08/exam_rehearsal.py",
                          "pilot/orchestrator/test_chg1146_remote_exam.py",
                          "pilot/orchestrator/test_chg1143_remote_branch.py"}
