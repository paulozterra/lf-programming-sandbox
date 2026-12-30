"""CHG-1141 (E3 B2): each project says which files its lots may write, which
dependencies are allowed and how many files fit; the sandbox does not change."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from pilot.config import project_config as pc  # noqa: E402
from pilot.orchestrator import atomize, frontend_routes, infra_lot, infra_validate  # noqa: E402
from pilot.orchestrator import native_lot_binding as binding, native_write_scope as scope  # noqa: E402
import register_task_context as rtc  # noqa: E402

DB = "core/src/main/resources/db/"
V2, U2 = DB + "migration/V2__orders.sql", DB + "rollback/U2__orders.sql"
POM, PROPS = "core/pom.xml", "core/src/main/resources/application.properties"
JAVA = "core/src/main/java/pe/saly/core/orders/"
SANDBOX_FILES = {"apps/time-service/pom.xml", "frontend/package.json", "frontend/package-lock.json",
                 "apps/time-service/src/main/resources/application.properties"}


def dep(group, artifact, version=""):
    return (f"<dependency><groupId>{group}</groupId><artifactId>{artifact}</artifactId>"
            + (f"<version>{version}</version>" if version else "") + "</dependency>")


def pom(deps, *, bom="${q.v}", scope_="import"):
    managed = (dep("io.quarkus.platform", "quarkus-bom", bom).replace(
        "</dependency>", f"<type>pom</type><scope>{scope_}</scope></dependency>") if bom else "")
    return ('<project xmlns="http://maven.apache.org/POM/4.0.0"><properties><q.v>3.40.2</q.v></properties>'
            f"<dependencyManagement><dependencies>{managed}</dependencies></dependencyManagement>"
            f"<dependencies>{''.join(deps)}</dependencies></project>")


DEPS = [dep("io.quarkus", "quarkus-jdbc-postgresql"), dep("io.quarkus", "quarkus-flyway"),
        dep("org.flywaydb", "flyway-database-postgresql")]


@pytest.fixture
def saly(monkeypatch):
    monkeypatch.setattr(pc, "active_project", lambda *, root=None: "saly")


@pytest.fixture
def product(tmp_path):
    root = tmp_path / "product"
    props = infra_lot.policy("saly")["database"]["properties"]
    for name, body in {POM: pom(DEPS), PROPS: "".join(f"{k}={v}\n" for k, v in props.items()),
                       V2: "create table t();\n", U2: "drop table t;\n"}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body)
    return root


def test_the_sandbox_reads_the_same_list_and_the_same_files():
    assert infra_lot.policy_ref() == "pilot/orchestrator/dependency_allowlist_v1.json"
    assert infra_lot.policy() == json.loads(infra_lot.POLICY.read_text())
    assert infra_lot.allowed_paths(infra_lot.policy()) == SANDBOX_FILES
    assert atomize._rules() == atomize._shared_rules()
    assert pc.lot_file_limit() == frontend_routes.MAX_LOT_FILES == scope.MAX_PATHS == 6


def test_a_saly_data_lot_is_accepted_from_registration_to_the_visible_command(saly, product):
    assert rtc.select_area([V2, U2], "DATA") == "DATA"
    assert scope.validate_write_paths([V2, U2], area="DATA") == {V2, U2}
    assert binding.real_write_paths(product, "DATA", [V2, U2]) == sorted([V2, U2])
    assert infra_validate.check_data(product, [V2, U2])
    assert infra_validate.check_infra(product)


def test_a_saly_infra_lot_writes_only_its_own_manifest_and_properties(saly, product):
    assert rtc.select_area([POM, PROPS], "INFRA") == "BACKEND"
    assert binding.real_write_paths(product, "INFRA", [POM, PROPS]) == [POM, PROPS]
    for path in (*SANDBOX_FILES, "core/Dockerfile", "payments/pom.xml"):
        with pytest.raises(rtc.ContextBlocked, match="DEPENDENCIA_NO_PERMITIDA"):
            rtc.select_area([path], "INFRA")


def test_the_two_products_never_mix(product):
    # The sandbox does not accept saly's folders either.
    with pytest.raises(rtc.ContextBlocked):
        rtc.select_area([V2, U2], "DATA")
    with pytest.raises(infra_lot.DependencyBlocked, match="T3_DATA_MIGRATION_PATH_INVALID"):
        infra_validate.check_data(product, [V2, U2])


@pytest.mark.parametrize("text", [
    pom(DEPS[1:]),                                   # one dependency missing
    pom([*DEPS[:2], dep("org.flywaydb", "flyway-database-postgresql", "9.9.9")]),  # outside the BOM
    pom(DEPS, bom=None), pom(DEPS, bom="LATEST"), pom(DEPS, bom="${none}"), pom(DEPS, scope_="compile")])
def test_a_managed_dependency_needs_the_bom_at_an_exact_version(saly, product, text):
    (product / POM).write_text(text)
    with pytest.raises(infra_lot.DependencyBlocked, match="T3_DEPENDENCY_MISSING_OR_UNPINNED"):
        infra_validate.check_infra(product)


FLYWAY = dep("io.quarkus", "quarkus-flyway", "1.0.0.Final")
MANAGEMENT = "<dependencyManagement><dependencies>"
OTHER_BOM = dep("org.example", "other-bom", "1.0.0").replace(
    "</dependency>", "<type>pom</type><scope>import</scope></dependency>")


def managing(entry, *, after=False):
    end = "</dependencies></dependencyManagement>"
    return pom(DEPS).replace(end, entry + end) if after else pom(DEPS).replace(MANAGEMENT, MANAGEMENT + entry)


def with_project(extra):
    return pom(DEPS).replace("</project>", extra + "</project>")


@pytest.mark.parametrize("text", [
    managing(FLYWAY), managing(FLYWAY, after=True),
    managing(FLYWAY.replace("quarkus-flyway", " quarkus-flyway\n")),
    managing(FLYWAY.replace("quarkus-flyway", "${name}")), managing(OTHER_BOM),
    with_project("<parent><groupId>a</groupId><artifactId>b</artifactId><version>1</version></parent>"),
    with_project(f"<profiles><profile>{MANAGEMENT}{FLYWAY}</dependencies></dependencyManagement></profile></profiles>"),
    with_project(f"<profiles><profile><dependencies>{FLYWAY}</dependencies></profile></profiles>"),
    with_project("<profiles><profile><properties><q.v>1.0.0</q.v></properties></profile></profiles>")],
    ids=["before", "after", "spaces", "property", "other-bom", "parent", "profile-management",
         "profile-dependency", "profile-property"])
def test_a_version_that_does_not_come_from_the_bom_is_refused(saly, product, text):
    (product / POM).write_text(text)
    with pytest.raises(infra_lot.DependencyBlocked, match="T3_DEPENDENCY_MISSING_OR_UNPINNED"):
        infra_validate.check_infra(product)
    # T1 does not take it for a missing dependency either.
    with pytest.raises(infra_lot.DependencyBlocked, match="DEPENDENCIA_VERSION_NO_PERMITIDA"):
        infra_lot.unresolved({}, [{"area": "DATA"}], product)


def test_managing_another_dependency_is_still_accepted(saly, product):
    (product / POM).write_text(managing(dep("org.example", "unrelated", "1.0.0")))
    assert infra_validate.check_infra(product)


def test_a_literal_database_password_is_refused(saly, product):
    text = (product / PROPS).read_text().replace("${DB_PASSWORD:}", "x")
    (product / PROPS).write_text(text)
    with pytest.raises(infra_lot.DependencyBlocked, match="T3_DATABASE_CONFIG_INVALID"):
        infra_validate.check_infra(product)


def test_a_project_without_its_files_stops(monkeypatch):
    monkeypatch.setattr(pc, "active_project", lambda *, root=None: "other")
    with pytest.raises(infra_lot.DependencyBlocked, match="T3_ALLOWLIST_PROJECT_MISSING"):
        infra_lot.policy()
    with pytest.raises(atomize.AtomBlocked, match="ATOM_ROUTES_PROJECT_MISSING:other"):
        atomize._rules()


def test_new_saly_lots_are_planned_on_core(saly, tmp_path):
    rules = atomize._rules()
    first, second = atomize._route("DATA", "orders", rules, tmp_path)
    assert first.startswith(DB + "migration/V") and second.startswith(DB + "rollback/U")
    # D4 (owner, 30/12/2026): one BACKEND lot per capability, six files.
    paths = atomize._route("BACKEND", "purchase-orders", rules, tmp_path)
    root = "core/src/main/java/pe/saly/core/purchaseorders/"
    assert paths == [root + name for name in (
        "domain/PurchaseOrders.java", "application/port/in/PurchaseOrdersUseCase.java",
        "application/port/out/PurchaseOrdersRepository.java", "application/PurchaseOrdersService.java",
        "infrastructure/PurchaseOrdersResource.java",
        "infrastructure/adapter/out/JpaPurchaseOrdersRepository.java")]
    assert scope.validate_write_paths(paths, area="BACKEND")
    with pytest.raises(atomize.AtomBlocked, match="ATOM_ROUTES_AREA_NOT_DECLARED:FRONTEND"):
        atomize._route("FRONTEND", "orders", rules, tmp_path)


def test_the_sandbox_backend_routes_do_not_change(tmp_path):
    rules = atomize._rules()
    assert rules == atomize._shared_rules()
    paths = atomize._route("BACKEND", "orders", rules, tmp_path)
    assert len(paths) == len(rules["backend_classes"]) and all(p.startswith("apps/") for p in paths)


def test_the_first_contract_of_a_product_and_never_of_the_sandbox(monkeypatch, product):
    path = "contracts/orders.openapi.yaml"
    with pytest.raises(binding.NativeLotBlocked, match="CP34_PROJECT_ROOT_MISSING"):
        binding.real_write_paths(product, "CONTRATO", [path])
    monkeypatch.setattr(pc, "active_project", lambda *, root=None: "saly")
    assert binding.real_write_paths(product, "CONTRATO", [path]) == [path]


@pytest.mark.parametrize("limit", [None, 6, 8, 12])
def test_the_file_limit_of_a_lot(saly, monkeypatch, limit):
    policy = dict(pc.lot_policy("saly"))
    if limit is not None:
        policy["max_lot_files"] = limit
    monkeypatch.setattr(pc, "lot_policy", lambda project=None: policy)
    top = limit or 6
    paths = [f"{JAVA}domain/A{n}.java" for n in range(top + 1)]
    assert scope.validate_write_paths(paths[:top], area="BACKEND")
    with pytest.raises(scope.WriteScopeError):
        scope.validate_write_paths(paths, area="BACKEND")


@pytest.mark.parametrize("value", [5, 13, "8", True, None])
def test_the_profile_refuses_a_bad_limit(value):
    data = json.loads((ROOT / "pilot/config/projects/saly.json").read_text())
    data["lot_policy"]["max_lot_files"] = value
    with pytest.raises(pc.ProjectConfigError):
        pc.validate(data, project="saly")


def test_the_list_matches_saly_main_when_it_is_at_hand(saly):
    """Informative: the real manifest, only where the public repository is
    cloned beside this one; skipped in the CI."""
    real = ROOT.parent / "saly-main"
    if not (real / POM).is_file():
        pytest.skip("saly-main is not cloned here")
    assert infra_validate.check_infra(real)
