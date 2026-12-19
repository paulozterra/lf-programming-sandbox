"""CHG-1101: the generic, optional deploy section of a project profile."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pilot/config"))
sys.path.insert(0, str(ROOT / "pilot/deploy"))
import project_config as pc  # noqa: E402
import package_v2  # noqa: E402

REAL = json.loads((ROOT / "pilot/config/projects/sandbox.json").read_text(encoding="utf-8"))


def check(data):
    return pc.validate(data, root=ROOT, project="sandbox")


def with_deploy(change):
    data = copy.deepcopy(REAL)
    change(data["deploy"])
    return data


def test_real_sandbox_profile_declares_its_two_local_units():
    deploy = pc.deploy("sandbox")
    assert deploy == REAL["deploy"]
    units = {u["name"]: u for u in deploy["units"]}
    assert set(units) == {"time-service", "web"}
    assert units["time-service"]["path"] == "apps/time-service"
    assert units["web"]["path"] == "frontend"
    assert {u["platform"] for u in units.values()} == {"linux/arm64"}
    assert deploy["environments"] == ["local"]  # rule 5: the sandbox never goes to the cloud
    assert deploy["trigger"] == "workflow_dispatch"
    assert deploy["migrations"]["path"] == pc.load("sandbox")["components"]["backend"]["migrations_root"]
    roots = {c["root"] for c in pc.load("sandbox")["components"].values()}
    assert {u["path"] for u in units.values()} == roots


def test_profile_without_deploy_is_valid_and_does_not_deploy(monkeypatch):
    data = copy.deepcopy(REAL)
    del data["deploy"]
    assert "deploy" not in check(data)
    monkeypatch.setattr(pc, "_repo_config", lambda project=None: data)
    assert pc.deploy() is None


def test_variables_are_names_only_with_secret_refs():
    for unit in REAL["deploy"]["units"]:
        for env in unit["env"]:
            assert set(env) <= {"name", "type", "secret", "secret_ref"}
            assert env["secret"] == ("secret_ref" in env)
            if env["secret"]:
                assert env["secret_ref"].startswith("lf-sandbox/")


def first(d):
    return d["units"][0]


@pytest.mark.parametrize("change", [
    lambda d: d.update(schema_version="LF_PROJECT_DEPLOY_V0"),
    lambda d: d.update(extra=1),
    lambda d: d.pop("trigger"),
    lambda d: d.update(project_name="LF Sandbox"),
    lambda d: d.update(units=[]),
    lambda d: d["units"].append(copy.deepcopy(first(d))),
    lambda d: first(d).update(name="Time Service"),
    lambda d: first(d).update(path="docs/elsewhere"),
    lambda d: first(d).update(path="../outside"),
    lambda d: first(d).update(component="backend"),
    lambda d: first(d)["build"].update(context="frontend"),
    lambda d: first(d)["build"].update(dockerfile="frontend/Dockerfile"),
    lambda d: first(d).update(platform="windows/amd64"),
    lambda d: first(d).update(port=0),
    lambda d: first(d).update(port="8080"),
    lambda d: first(d).update(health_path="health"),
    lambda d: first(d)["env"].append({"name": "X", "type": "string", "secret": False, "value": "v"}),
    lambda d: first(d)["env"].append({"name": "X", "type": "string", "secret": True}),
    lambda d: first(d)["env"].append({"name": "X", "type": "string", "secret": False, "secret_ref": "a/b"}),
    lambda d: first(d)["env"].append(copy.deepcopy(first(d)["env"][0])),
    lambda d: first(d)["env"].append({"name": "lower", "type": "string", "secret": False}),
    lambda d: first(d)["env"].append({"name": "X", "type": "float", "secret": False}),
    lambda d: d["migrations"].update(unit="web"),
    lambda d: d["migrations"].update(tool="liquibase"),
    lambda d: d["migrations"].update(path=None),
    lambda d: d.update(environments=[]),
    lambda d: d.update(environments=["local", "local"]),
    lambda d: d.update(environments=["Prod"]),
    lambda d: d.update(trigger="push"),
])
def test_invalid_deploy_section_is_rejected(change):
    with pytest.raises(pc.ProjectConfigError):
        check(with_deploy(change))


@pytest.mark.parametrize("change", [
    lambda d: first(d)["build"].update(dockerfile=None),
    lambda d: first(d).update(port=None, health_path=None),
    lambda d: d.update(migrations=None),
    lambda d: d.update(environments=["dev", "qa", "prod"], trigger="tag"),
])
def test_explicit_holes_and_other_projects_shapes_are_valid(change):
    check(with_deploy(change))


def test_the_package_validator_finds_this_profile_and_its_units():
    path, deploy = package_v2.find_deploy_profile("lf-sandbox", root=ROOT)
    assert path.name == "sandbox.json" and deploy == REAL["deploy"]
    example = json.loads((ROOT / "pilot/deploy/fixtures/sandbox-gap.json").read_text(encoding="utf-8"))
    report = package_v2.validate(example, deploy)
    assert report["valid"], report["errors"]
    assert {g["code"] for g in report["gaps"]} >= {"PACKAGE_GAP:units.build.dockerfile",
                                                   "PACKAGE_GAP:runtime.health_path"}


def test_validator_fixture_profile_matches_the_real_profile():
    fixture = json.loads((ROOT / "pilot/deploy/fixtures/profile-sandbox.json").read_text(encoding="utf-8"))
    keys = ("name", "path", "build", "platform", "port", "health_path")
    real = [{k: u[k] for k in keys} for u in REAL["deploy"]["units"]]
    assert [{k: u[k] for k in keys} for u in fixture["deploy"]["units"]] == real
    assert fixture["deploy"]["environments"] == REAL["deploy"]["environments"]
