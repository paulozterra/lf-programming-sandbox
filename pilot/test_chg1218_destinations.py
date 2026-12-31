"""CHG-1218 (E1-b, owner 27/12/2026): the closed list of destinations, the
request destination reader and LF_ACTIVE_PROJECT.

E1 has one destination, the sandbox; nothing changes for a request without
destination.json, and nothing new is read without LF_ACTIVE_PROJECT. No test
reaches the network and none needs a token.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "pilot/config"
if str(CONFIG) not in sys.path:
    sys.path.insert(0, str(CONFIG))

import destinations as dst  # noqa: E402
import project_config as pc  # noqa: E402
import route_identity as ri  # noqa: E402

SANDBOX = json.loads((CONFIG / "destinations.json").read_text("utf-8"))


@pytest.fixture(autouse=True)
def _no_override(monkeypatch):
    monkeypatch.delenv(pc.ACTIVE_PROJECT_ENV, raising=False)


def _root(tmp_path, value=SANDBOX, raw=None):
    target = tmp_path / ri.DESTINATIONS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw if raw is not None else json.dumps(value), "utf-8")
    return tmp_path


def _edit(**fields):
    value = json.loads(json.dumps(SANDBOX))
    value["destinations"]["sandbox"].update(fields)
    return value


def test_the_sandbox_is_the_route_itself():
    sandbox = dst.load()["sandbox"]
    assert sandbox == {"repo": ri.ROUTE_REPO, "project": "sandbox", "mode": "in_repo", "label": None,
                       "enabled": True, "registry_path": "pilot/registry/implemented.json",
                       "fichas": None}  # CHG-1223: null = every ficha, as before
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator import implemented_registry
    assert sandbox["registry_path"] == implemented_registry.REGISTRY_FILE
    assert json.loads((CONFIG / "active_project.json").read_text())["project_id"] == sandbox["project"]
    assert dst.enabled_projects() == {"sandbox"}


@pytest.mark.parametrize("value", [
    _edit(repo="paulozterra/saly-main"), _edit(repo="otro/lf-programming-sandbox"), _edit(repo=""),
    _edit(project="lf_java"), _edit(mode="remote"), _edit(label="lf-destino-sandbox"),
    _edit(enabled=False), _edit(registry_path="pilot/registry/destinations/x/implemented.json"),
    {"schema_version": "LF_ROUTE_DESTINATIONS_V2", "destinations": {}},
    # CHG-1223: the schema is V2; V1 and an unknown version are rejected.
    {"schema_version": "LF_ROUTE_DESTINATIONS_V1", "destinations": SANDBOX["destinations"]},
    {"schema_version": "LF_ROUTE_DESTINATIONS_V3", "destinations": SANDBOX["destinations"]},
    _edit(fichas=[]), _edit(fichas=["SBX-SALY-LOGIN"]),
    {"schema_version": "LF_ROUTE_DESTINATIONS_V1", "destinations": SANDBOX["destinations"], "x": 1},
    {"schema_version": "LF_ROUTE_DESTINATIONS_V1", "destinations": dict(
        SANDBOX["destinations"], saly=dict(SANDBOX["destinations"]["sandbox"], repo="paulozterra/saly-main",
                                           project="saly", label="lf-destino-saly", enabled=False))},
    [], "x", None,
])
def test_an_invalid_destinations_file_is_rejected(value, tmp_path):
    with pytest.raises(dst.DestinationError, match="DESTINATIONS_INVALID"):
        dst.load(root=_root(tmp_path, value))


def test_duplicate_keys_a_missing_file_and_a_symlink_are_rejected(tmp_path):
    raw = (CONFIG / "destinations.json").read_text().replace('"mode": "in_repo",', '"mode": "in_repo", "mode": "in_repo",')
    with pytest.raises(dst.DestinationError):
        dst.load(root=_root(tmp_path / "dup", raw=raw))
    with pytest.raises(dst.DestinationError):
        dst.load(root=tmp_path / "missing")
    real = _root(tmp_path / "real")
    link = tmp_path / "link" / "pilot/config"
    link.parent.mkdir(parents=True)
    link.symlink_to(real / "pilot/config")
    with pytest.raises(dst.DestinationError):
        dst.load(root=tmp_path / "link")


def test_every_label_is_unknown_in_e1():
    for label in ("lf-destino-saly", "lf-destino-sandbox", "lf-destino-", "lf-destino-prueba"):
        assert dst.label_destination(label) is None


def test_a_request_without_destination_json_is_the_sandbox(tmp_path):
    root = _root(tmp_path)
    (root / "pilot/runs/req-1571").mkdir(parents=True)
    assert dst.request_destination("req-1571", root=root) == "sandbox"
    assert dst.request_destination("req-9", root=root) == "sandbox"
    # Every real request has none: main 14f9e034 (27/12/2026), pinned (CHG-0972).
    sys.path.insert(0, str(ROOT))
    from pilot import pinned_repo
    main = "14f9e03412d952b2912004576af85da250cff008"
    requests = pinned_repo.files("pilot/runs/", sha=main)
    assert len(requests) > 500 and not [f for f in requests if f.endswith("/destination.json")]
    for bad in ("req-0", "req-01", "../req-1", "req-1/x", "", None):
        with pytest.raises(dst.DestinationError, match="REQUEST_DESTINATION_INVALID"):
            dst.request_destination(bad, root=root)


@pytest.mark.parametrize("value", [
    {"schema_version": "LF_REQUEST_DESTINATION_V1", "destination": "sandbox", "product_repo": ri.ROUTE_REPO,
     "product_base_sha_at_t7": "a" * 40, "labeled_by": "paulozterra", "labeled_at": "2026-12-27T00:00:00Z"},
    {"schema_version": "LF_REQUEST_DESTINATION_V1", "destination": "saly", "product_repo": "paulozterra/saly-main",
     "product_base_sha_at_t7": "a" * 40, "labeled_by": "paulozterra", "labeled_at": "2026-12-27T00:00:00Z"},
    {"destination": "sandbox"}, [], "sandbox",
])
def test_a_destination_json_in_e1_is_incoherent(value, tmp_path):
    root = _root(tmp_path)
    folder = root / "pilot/runs/req-7"
    folder.mkdir(parents=True)
    (folder / "destination.json").write_text(json.dumps(value))
    with pytest.raises(dst.DestinationError, match="REGISTRO_DESTINO_INCOHERENTE"):
        dst.request_destination("req-7", root=root)
    (folder / "destination.json").write_text("{not json")
    with pytest.raises(dst.DestinationError, match="REGISTRO_DESTINO_INCOHERENTE"):
        dst.request_destination("req-7", root=root)


def test_without_the_variable_active_project_reads_nothing_new(tmp_path, monkeypatch):
    """A partial tree (ci.yml cp3-2, p4, cp33; f5-package.yml) copies only
    active_project.json and the profile: no destinations.json, no destinations.py."""
    root = tmp_path / "partial"
    (root / "pilot/config/projects").mkdir(parents=True)
    shutil.copy2(CONFIG / "active_project.json", root / "pilot/config/active_project.json")
    shutil.copy2(CONFIG / "projects/sandbox.json", root / "pilot/config/projects/sandbox.json")
    assert pc.active_project(root=root) == "sandbox"
    opened = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (opened.append(self.name), real(self, *a, **k))[1])
    assert pc.active_project() == "sandbox"
    assert "destinations.json" not in opened


def test_the_variable_names_only_an_enabled_destination(tmp_path, monkeypatch):
    monkeypatch.setenv(pc.ACTIVE_PROJECT_ENV, "sandbox")
    assert pc.active_project() == "sandbox"
    assert pc.storage() == pc.load("sandbox")["storage"]
    for bad in ("", "lf_java", "saly", "Sandbox", "sandbox ", "../sandbox", "a" * 40):
        monkeypatch.setenv(pc.ACTIVE_PROJECT_ENV, bad)
        with pytest.raises(pc.ProjectConfigError):
            pc.active_project()
    # With the variable, a tree without destinations.json is denied (fail closed).
    root = tmp_path / "partial"
    (root / "pilot/config/projects").mkdir(parents=True)
    shutil.copy2(CONFIG / "projects/sandbox.json", root / "pilot/config/projects/sandbox.json")
    monkeypatch.setenv(pc.ACTIVE_PROJECT_ENV, "sandbox")
    with pytest.raises(pc.ProjectConfigError):
        pc.active_project(root=root)


def test_no_workflow_sets_the_variable():
    # CHG-1142: the Worker's clean environment (env -i) may only pass on the value
    # composite_lot.py wrote for a lot of an enabled destination; no file sets one.
    passed_on = '${LF_ACTIVE_PROJECT:+"LF_ACTIVE_PROJECT=$LF_ACTIVE_PROJECT"}'
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        text = path.read_text("utf-8")
        if path.name == "worker-native.yml":
            assert text.count(passed_on) == 1
            text = text.replace(passed_on, "")
        assert pc.ACTIVE_PROJECT_ENV not in text, path.name


def test_the_modules_load_alone_from_a_clean_copy(tmp_path):
    copy = tmp_path / "copy"
    (copy / "pilot/config/projects").mkdir(parents=True)
    for name in ("route_identity.py", "destinations.py", "destinations.json", "project_config.py",
                 "active_project.json", "projects/sandbox.json"):
        shutil.copy2(CONFIG / name, copy / "pilot/config" / name)
    code = ("import sys; sys.path.insert(0, 'pilot/config'); import destinations as d, project_config as p; "
            "print(sorted(d.load(root=d.ROOT)), p.active_project(root=p.ROOT))")
    env = {k: v for k, v in os.environ.items() if k != pc.ACTIVE_PROJECT_ENV}
    out = subprocess.run([sys.executable, "-I", "-c", code], cwd=copy, capture_output=True, text=True,
                         timeout=60, env=env)
    # CHG-1223: saly is listed (off) and needs no profile to load.
    assert out.stdout.strip() == "['saly', 'sandbox'] sandbox", out.stderr
