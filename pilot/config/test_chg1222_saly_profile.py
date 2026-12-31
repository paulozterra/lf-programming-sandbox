"""CHG-1222 (E2-b, owner 28/12/2026): the profile of the saly product, inert.

``pilot/config/projects/saly.json`` describes the ``core`` component of
paulozterra/saly-main (Quarkus) with its complete ``commands`` block
(CHG-1118). It starts from the Quarkus canary's profile
(pilot/orchestrator/fixtures/quarkus_canary/project.json, which passed the
validator and the canary), changing only what did not match the real
repository: the project id and the lot protections, which in the fixture still
named the sandbox's paths. ``payments`` is outside the pilot.

The profile is inert: no destination enables it (destinations.json has only
the sandbox), LF_ACTIVE_PROJECT=saly is rejected and the active project stays
the sandbox. Runs offline, without a token.
"""
from __future__ import annotations

import copy
import fnmatch
import hashlib
import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.config import destinations, project_config as pc  # noqa: E402

PROFILE = ROOT / "pilot/config/projects/saly.json"
FIXTURE = ROOT / "pilot/orchestrator/fixtures/quarkus_canary/project.json"
# sha256 of pilot/config/projects/sandbox.json on main 564e5cb6: E2-b never
# changes the sandbox's own profile.
SANDBOX_SHA256 = "ceba339c24fa908b41cb8b310ca82c6eeea8a09368ca1fd794db3bbc6fd9de88"

# Every file of paulozterra/saly-main at the commit the Quarkus canary pins
# (pilot/orchestrator/fixtures/quarkus_canary/source.json on main 564e5cb6; the
# commit is written only there, CHG-1117), read on 28/12/2026 without a token
# from its public tarball. The profile's paths are checked against this tree.
SALY_MAIN_FILES = (
    ".github/maven/settings.xml",
    ".github/workflows/ci.yml",
    ".gitignore",
    "README.md",
    "core/.dockerignore",
    "core/Dockerfile",
    "core/pom.xml",
    "core/src/main/java/pe/saly/core/InfoResource.java",
    "core/src/main/java/pe/saly/core/shared/infrastructure/DatabaseHealthCheck.java",
    "core/src/main/resources/application.properties",
    "core/src/main/resources/db/migration/V1__init.sql",
    "core/src/main/resources/db/rollback/U1__init.sql",
    "core/src/test/java/pe/saly/archfixture/appcross/sales/application/SellService.java",
    "core/src/test/java/pe/saly/archfixture/appcross/stock/application/port/in/Reserve.java",
    "core/src/test/java/pe/saly/archfixture/apphttp/sales/application/SellService.java",
    "core/src/test/java/pe/saly/archfixture/appjpa/sales/application/SellService.java",
    "core/src/test/java/pe/saly/archfixture/apptoinfra/sales/application/SellService.java",
    "core/src/test/java/pe/saly/archfixture/apptoinfra/sales/infrastructure/Db.java",
    "core/src/test/java/pe/saly/archfixture/domaincross/sales/domain/Sale.java",
    "core/src/test/java/pe/saly/archfixture/domaincross/stock/domain/Item.java",
    "core/src/test/java/pe/saly/archfixture/domainjakarta/sales/domain/Sale.java",
    "core/src/test/java/pe/saly/archfixture/domainjpa/sales/domain/Sale.java",
    "core/src/test/java/pe/saly/archfixture/domainquarkus/sales/domain/Sale.java",
    "core/src/test/java/pe/saly/archfixture/domaintoapp/sales/application/Helper.java",
    "core/src/test/java/pe/saly/archfixture/domaintoapp/sales/domain/Sale.java",
    "core/src/test/java/pe/saly/archfixture/infracross/sales/infrastructure/SalesDb.java",
    "core/src/test/java/pe/saly/archfixture/infracross/stock/infrastructure/StockDb.java",
    "core/src/test/java/pe/saly/archfixture/infranotout/sales/infrastructure/web/SaleResource.java",
    "core/src/test/java/pe/saly/archfixture/infranotout/stock/application/port/in/Reserve.java",
    "core/src/test/java/pe/saly/archfixture/infraoutnotport/sales/infrastructure/adapter/out/StockAdapter.java",
    "core/src/test/java/pe/saly/archfixture/infraoutnotport/stock/domain/Item.java",
    "core/src/test/java/pe/saly/archfixture/layers/sales/misc/Stray.java",
    "core/src/test/java/pe/saly/archfixture/ok/billing/application/port/out/OrderSource.java",
    "core/src/test/java/pe/saly/archfixture/ok/billing/domain/Invoice.java",
    "core/src/test/java/pe/saly/archfixture/ok/billing/infrastructure/adapter/out/OrdersAdapter.java",
    "core/src/test/java/pe/saly/archfixture/ok/orders/application/PlaceOrderService.java",
    "core/src/test/java/pe/saly/archfixture/ok/orders/application/port/in/PlaceOrder.java",
    "core/src/test/java/pe/saly/archfixture/ok/orders/application/port/out/OrderStore.java",
    "core/src/test/java/pe/saly/archfixture/ok/orders/domain/Order.java",
    "core/src/test/java/pe/saly/archfixture/ok/orders/infrastructure/JpaOrderStore.java",
    "core/src/test/java/pe/saly/archfixture/ok/orders/infrastructure/OrderResource.java",
    "core/src/test/java/pe/saly/archfixture/ok/shared/Money.java",
    "core/src/test/java/pe/saly/archfixture/outside/core/orders/domain/Order.java",
    "core/src/test/java/pe/saly/archfixture/outside/orders/domain/Stray.java",
    "core/src/test/java/pe/saly/archfixture/sharedcap/sales/domain/Sale.java",
    "core/src/test/java/pe/saly/archfixture/sharedcap/shared/Ids.java",
    "core/src/test/java/pe/saly/architecture/ArchitectureTest.java",
    "core/src/test/java/pe/saly/architecture/CoreArchitecture.java",
    "core/src/test/java/pe/saly/core/CoreTest.java",
    "core/src/test/java/pe/saly/core/DatabaseTest.java",
    "core/src/test/java/pe/saly/core/HealthWithoutDatabaseTest.java",
    "core/src/test/java/pe/saly/core/MigrationCycleTest.java",
    "core/src/test/java/pe/saly/core/NoDatabaseProfile.java",
    "core/src/test/java/pe/saly/core/OpenApiContractTest.java",
    "deploy/packages/expected_gaps.json",
    "deploy/packages/saly-main-dev-001.json",
    "deploy/packages/saly-main-gap-001.json",
    "deploy/schema/SOURCE.json",
    "deploy/schema/deploy_handoff_package_v2.schema.json",
    "deploy/tools/check_packages.py",
    "payments/.dockerignore",
    "payments/Dockerfile",
    "payments/pom.xml",
    "payments/src/main/resources/application.properties",
    "payments/src/test/java/pe/saly/payments/PaymentsTest.java",
    "tools/check_reserved_paths.sh",
)

# Declared on purpose although they do not exist yet in that tree.
NOT_YET = {
    "contracts/": "CONTRATO: carpeta de contratos, aún no creada en saly-main",
    "web/": "FRONTEND: llega en E7",
    ".lf/**": "plano de control: el validador lo exige y el CI de saly-main lo rechaza",
    "pilot/**": "plano de control: el validador lo exige y el CI de saly-main lo rechaza",
    "vendor/**": "plano de control: el validador lo exige y el CI de saly-main lo rechaza",
}


def profile() -> dict:
    return json.loads(PROFILE.read_text("utf-8"))


def exists(path: str) -> bool:
    bare = path.rstrip("/")
    if "*" in bare:
        return any(fnmatch.fnmatchcase(f, bare) for f in SALY_MAIN_FILES)
    return bare in SALY_MAIN_FILES or any(f.startswith(bare + "/") for f in SALY_MAIN_FILES)


def declared_paths(data: dict) -> list[str]:
    core = data["components"]["core"]
    out = [core["root"], core["build_file"], core["migrations_root"]]
    for key in ("source_roots", "resource_roots", "test_roots", "affected_test_roots", "config_files"):
        out += core[key]
    out += [core["commands"]["maven_settings"], core["commands"]["rollback_root"]]
    for area in data["areas"].values():
        out += area["write_prefixes"] + area["project_roots"]
    out += data["lot_policy"]["protected_base"]
    for area in data["lot_policy"]["areas"].values():
        for key in ("unprotect", "unprotect_if_written", "protect", "context_files"):
            out += area[key]
    out += data["protected_paths"]
    return sorted(set(out))


def test_profile_validates_by_name():
    assert pc.load("saly")["project_id"] == "saly"


def test_only_core_with_its_complete_commands_block():
    data = profile()
    assert set(data["components"]) == {"core"}
    core = data["components"]["core"]
    assert set(core["commands"]) == pc.COMMANDS_KEYS["maven"]
    block = pc.component_commands(core, "saly")
    assert block == core["commands"]
    assert block["service"]["readiness"] == {"kind": "http", "path": "/api/q/health",
                                             "timeout_seconds": 120}
    assert block["service"]["contract_url"] == "http://127.0.0.1:8080/api/q/openapi?format=json"
    assert block["service"]["run"][0] == "java" and block["service"]["start"] is None
    assert block["maven_settings"] == ".github/maven/settings.xml"


def test_differs_from_the_canary_fixture_only_where_the_repo_differs():
    data, fixture = profile(), json.loads(FIXTURE.read_text("utf-8"))
    changed = {key for key in set(data) | set(fixture) if data.get(key) != fixture.get(key)}
    # CHG-1140: the product also names the route skills its lots get.
    assert changed == {"project_id", "lot_policy", "protected_paths", "stack_pins"}
    assert fixture["project_id"] == "quarkus-canary" and data["project_id"] == "saly"
    # The fixture's lot protections named the sandbox's paths; the profile's
    # name only saly-main's.
    for path in declared_paths(data):
        assert not path.startswith(("apps/", "frontend/", "db/")), path


def test_payments_is_outside_the_pilot():
    data = profile()
    assert "payments" not in data["components"]
    assert "payments/**" in data["lot_policy"]["protected_base"]
    for area in data["areas"].values():
        assert not any(p.startswith("payments") for p in area["write_prefixes"])


@pytest.mark.parametrize("path", declared_paths(json.loads(PROFILE.read_text("utf-8"))))
def test_every_declared_path_exists_in_saly_main_or_is_noted(path):
    assert exists(path) or path in NOT_YET, path


def test_noted_paths_really_are_missing_and_declared():
    paths = declared_paths(profile())
    for path in NOT_YET:
        assert path in paths and not exists(path), path


def test_profile_is_inert():
    assert destinations.enabled_projects() == frozenset({"sandbox"})
    assert pc.active_project() == "sandbox"
    with mock.patch.dict(os.environ, {pc.ACTIVE_PROJECT_ENV: "saly"}):
        with pytest.raises(pc.ProjectConfigError):
            pc.active_project()
    # No deploy section: the package tooling never matches it.
    from pilot.deploy import package_v2
    assert "deploy" not in profile()
    assert package_v2.find_deploy_profile("saly") is None
    assert package_v2.find_deploy_profile("saly-main") is None


def test_sandbox_profile_unchanged():
    raw = (ROOT / "pilot/config/projects/sandbox.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SANDBOX_SHA256


def test_a_copy_without_commands_is_rejected():
    """CHG-1118 still holds for saly: no project but the sandbox inherits the
    Spring Boot commands."""
    data = copy.deepcopy(profile())
    del data["components"]["core"]["commands"]
    with pytest.raises(pc.ProjectConfigError):
        pc.validate(data, project="saly")
