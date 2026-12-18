"""CHG-1100: DEPLOY_HANDOFF_PACKAGE_V2 schema and validator (offline)."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import package_v2 as p  # noqa: E402

FIX = HERE / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def deploy(name: str) -> dict:
    return load(name)["deploy"]


def codes(report: dict) -> list[str]:
    return [(g["code"], g.get("unit") or g.get("file") or g.get("lot")) for g in report["gaps"]]


# -- The two examples of the deployment template ----------------------------

def test_sandbox_gap_example_is_valid_and_lists_its_gaps():
    report = p.validate(load("sandbox-gap.json"), deploy("profile-sandbox.json"))
    assert report["valid"], report["errors"]
    assert sorted(codes(report)) == sorted([
        ("PACKAGE_GAP:identity.package_sha256", None),
        ("PACKAGE_GAP:units.build.dockerfile", "time-service"),
        ("PACKAGE_GAP:units.build.dockerfile", "web"),
        ("PACKAGE_GAP:runtime", "web"),
        ("PACKAGE_GAP:runtime.health_path", "time-service"),
    ])
    assert report["notes"] == []


def test_two_service_example_is_valid_with_its_placeholders_as_gaps():
    report = p.validate(load("example-two-services.json"), deploy("profile-example.json"))
    assert report["valid"], report["errors"]
    got = {c for c, _ in codes(report)}
    assert {"PACKAGE_GAP:identity.commit_sha", "PACKAGE_GAP:identity.package_sha256",
            "PACKAGE_GAP:database.migrations.checksum", "PACKAGE_GAP:quality.ci_run",
            "PACKAGE_GAP:quality.integration_tests"} <= got
    assert not any("dockerfile" in c or "health_path" in c for c in got)


@pytest.mark.skipif(not os.environ.get("DEPLOY_V2_EXAMPLES_DIR"),
                    reason="the template's own examples live in a private repo; opt-in")
def test_template_examples_from_their_repo_validate():
    directory = Path(os.environ["DEPLOY_V2_EXAMPLES_DIR"])
    for name in ("example-dev.json", "sandbox-gap.json"):
        report = p.validate(json.loads((directory / name).read_text(encoding="utf-8")))
        assert report["valid"], (name, report["errors"])


def test_validation_without_profile_is_noted_not_failed():
    report = p.validate(load("sandbox-gap.json"))
    assert report["valid"]
    assert report["notes"] == ["PROFILE_DEPLOY_NOT_CHECKED"]


# -- Canonical fingerprint ---------------------------------------------------

def test_sealed_package_has_canonical_sha_and_drops_that_gap():
    sealed = p.seal(load("sandbox-gap.json"))
    assert sealed["identity"]["package_sha256"] == p.package_sha256(sealed)
    report = p.validate(sealed, deploy("profile-sandbox.json"))
    assert report["valid"]
    assert "PACKAGE_GAP:identity.package_sha256" not in {c for c, _ in codes(report)}


def test_canonical_sha_ignores_key_order_and_its_own_field():
    a = load("sandbox-gap.json")
    b = json.loads(json.dumps(a, sort_keys=True))
    b["identity"]["package_sha256"] = "f" * 64
    assert p.package_sha256(a) == p.package_sha256(b)


def test_tampered_sealed_package_is_rejected():
    sealed = p.seal(load("sandbox-gap.json"))
    sealed["risk"]["level"] = "high"
    assert "PACKAGE_SHA256_MISMATCH" in p.validate(sealed)["errors"]


# -- Negatives ---------------------------------------------------------------

def mutate(change):
    package = load("sandbox-gap.json")
    change(package)
    return p.validate(package, deploy("profile-sandbox.json"))


def env(package, unit="time-service"):
    return package["runtime"][unit]["env"]


@pytest.mark.parametrize("change, error", [
    (lambda d: d.update(schema_version="DEPLOY_HANDOFF_PACKAGE_V1"), "SCHEMA:schema_version:const"),
    (lambda d: d.pop("risk"), "SCHEMA:$:required"),
    (lambda d: d.update(extra=1), "SCHEMA:$:additionalProperties"),
    (lambda d: d["identity"].update(commit_sha="5b28cc5"), "SCHEMA:identity.commit_sha:pattern"),
    (lambda d: d["identity"].update(chg="CHG-12"), "SCHEMA:identity.chg:pattern"),
    (lambda d: d.update(units=[]), "SCHEMA:units:minItems"),
    (lambda d: d["units"][0].update(platform="windows/amd64"), "SCHEMA:units.0.platform:pattern"),
    (lambda d: env(d).append({"name": "X", "type": "string", "secret": False, "value": "v"}),
     "SCHEMA:runtime.time-service.env.5:additionalProperties"),
    (lambda d: env(d).append({"name": "lower", "type": "string", "secret": False}),
     "SCHEMA:runtime.time-service.env.5.name:pattern"),
    (lambda d: d["runtime"]["time-service"].update(health_path="actuator"),
     "SCHEMA:runtime.time-service.health_path:pattern"),
    (lambda d: d["quality"].update(ci_status="failure"), "SCHEMA:quality.ci_status:const"),
    (lambda d: d["risk"].update(level="none"), "SCHEMA:risk.level:enum"),
    (lambda d: d["external_config"].append({"kind": "vpc", "description": "x"}),
     "SCHEMA:external_config.0.kind:enum"),
])
def test_schema_rejects(change, error):
    report = mutate(change)
    assert not report["valid"]
    assert error in report["errors"], report["errors"]


def test_env_value_is_never_accepted_even_as_default():
    report = mutate(lambda d: env(d)[0].update(default="jdbc:postgresql://db/app"))
    assert not report["valid"]


@pytest.mark.parametrize("change, error", [
    (lambda d: d["units"].append(copy.deepcopy(d["units"][0])), "UNIT_DUPLICATE:time-service"),
    (lambda d: d["units"][1].update(name="admin"), "UNIT_NOT_IN_PROFILE:admin"),
    (lambda d: d["runtime"].update(ghost={"port": 1, "health_path": None, "env": []}),
     "RUNTIME_UNIT_UNKNOWN:ghost"),
    (lambda d: env(d)[0].pop("secret_ref"), "SECRET_REF_MISSING:time-service.DB_URL"),
    (lambda d: env(d).append(dict(env(d)[3])), "ENV_DUPLICATE:time-service.APP_AUTH_DEFAULT_USERNAME"),
    (lambda d: d["database"].update(path="m", migrations=[
        {"file": "V1__a.sql", "checksum": "a" * 64, "order": 1},
        {"file": "V2__b.sql", "checksum": "b" * 64, "order": 3}]), "MIGRATION_ORDER_INVALID"),
    (lambda d: d["database"].update(path="m", migrations=[
        {"file": "V1__a.sql", "checksum": "a" * 64, "order": 1},
        {"file": "V1__a.sql", "checksum": "a" * 64, "order": 2}]), "MIGRATION_DUPLICATE:V1__a.sql"),
    (lambda d: d["units"][0].update(platform="linux/amd64"), "PROFILE_MISMATCH:time-service.platform"),
    (lambda d: d["runtime"]["time-service"].update(port=9090), "PROFILE_MISMATCH:time-service.port"),
    (lambda d: d.update(environments=["prod"]), "ENVIRONMENT_NOT_IN_PROFILE:prod"),
    (lambda d: d["risk"].update(rollback="usar password=hunter2"), "CREDENTIAL_SHAPED:risk.rollback"),
    (lambda d: d["risk"]["breaking_changes"].append("postgresql://app:pw@db:5432/x"),
     "CREDENTIAL_SHAPED:risk.breaking_changes[0]"),
    (lambda d: d["risk"]["breaking_changes"].append("ghp_" + "a" * 36),
     "CREDENTIAL_SHAPED:risk.breaking_changes[0]"),
])
def test_rules_reject(change, error):
    report = mutate(change)
    assert not report["valid"]
    assert error in report["errors"], report["errors"]


def test_missing_database_path_with_migrations_is_a_gap():
    package = load("sandbox-gap.json")
    package["database"]["migrations"] = [{"file": "V3__x.sql", "checksum": "c" * 64, "order": 1}]
    report = p.validate(package, deploy("profile-sandbox.json"))
    assert report["valid"]
    assert ("PACKAGE_GAP:database.path", None) in codes(report)


def test_hole_is_not_a_profile_mismatch():
    # dockerfile null in the package vs a Dockerfile in the profile: a gap, not an error.
    report = p.validate(load("sandbox-gap.json"), deploy("profile-sandbox.json"))
    assert not any(e.startswith("PROFILE_MISMATCH") for e in report["errors"])


# -- Profile lookup and CLI ---------------------------------------------------

def test_find_profile_by_project_name_and_skip_profiles_without_deploy(tmp_path):
    projects = tmp_path / p.PROFILES_DIR
    projects.mkdir(parents=True, exist_ok=True)
    for old in projects.glob("*.json"):
        old.unlink()
    (projects / "sandbox.json").write_text(json.dumps(load("profile-sandbox.json")))
    (projects / "other.json").write_text(json.dumps({"project_id": "other"}))
    path, found = p.find_deploy_profile("lf-sandbox", root=tmp_path)
    assert path.name == "sandbox.json" and found["project_name"] == "lf-sandbox"
    assert p.find_deploy_profile("sandbox", root=tmp_path)[0].name == "sandbox.json"
    assert p.find_deploy_profile("other", root=tmp_path) is None


def test_cli_validates_and_exits_by_validity(tmp_path, capsys):
    good = FIX / "sandbox-gap.json"
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert p.main(["validate", str(good), "--profile", str(FIX / "profile-sandbox.json")]) == 0
    out = capsys.readouterr().out
    assert "VALID" in out and "PACKAGE_GAP:runtime.health_path unit=time-service" in out
    assert p.main(["validate", str(good), str(bad), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data[str(bad)]["errors"] == [f"PACKAGE_UNREADABLE:{bad}"]
    assert p.main(["sha256", str(good)]) == 0
    assert capsys.readouterr().out.strip() == p.package_sha256(load("sandbox-gap.json"))


def test_schema_file_is_valid_draft_2020_12():
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.Draft202012Validator.check_schema(p.load_schema())
