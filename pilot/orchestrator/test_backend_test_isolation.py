"""CHG-0908: the backend's tests use their own schema, never the application's.

Offline: the lint on the live tree and on synthetic trees (a pom without the
isolation, with two schemas, with "public", and a test that moves itself back
to another database or schema). The real run is the product test
TestDatabaseIsolationTest inside the visible "backend-package" (CI backend job,
examiner canary, Worker) and the rehearsal backend-demo-login.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.orchestrator import backend_test_isolation as bti  # noqa: E402

BACKEND = {"build_file": "svc/pom.xml", "test_roots": ["svc/src/test", "svc/visible-tests"]}
SUREFIRE = """<plugin><groupId>org.apache.maven.plugins</groupId>
<artifactId>maven-surefire-plugin</artifactId><configuration><systemPropertyVariables>
{vars}</systemPropertyVariables></configuration></plugin>"""


def pom(tmp_path: Path, plugins: str) -> Path:
    path = tmp_path / "svc/pom.xml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('<project xmlns="http://maven.apache.org/POM/4.0.0"><build><plugins>'
                    + plugins + "</plugins></build></project>", "utf-8")
    return path


def variables(flyway="sbx_tests", hikari="sbx_tests"):
    out = ""
    if flyway is not None:
        out += f"<spring.flyway.schemas>{flyway}</spring.flyway.schemas>"
    if hikari is not None:
        out += f"<spring.datasource.hikari.schema>{hikari}</spring.datasource.hikari.schema>"
    return SUREFIRE.format(vars=out)


def test_live_backend_isolates_its_tests():
    result = bti.check(ROOT)
    assert result == {"status": "PASS", "schema": "sbx_tests"}
    backend = bti.component()
    guard = [p for r in backend["test_roots"] for p in (ROOT / r).rglob("TestDatabaseIsolationTest.java")]
    assert len(guard) == 1
    assert '"sbx_tests"' in guard[0].read_text("utf-8")


def test_a_pom_with_one_schema_passes(tmp_path):
    pom(tmp_path, variables())
    assert bti.check(tmp_path, BACKEND) == {"status": "PASS", "schema": "sbx_tests"}


@pytest.mark.parametrize("plugins,code", [
    ("", "BACKEND_TEST_DB_ISOLATION_MISSING"),                                # main before CHG-0908
    (variables(hikari=None), "BACKEND_TEST_DB_ISOLATION_MISSING"),
    (variables(flyway=None), "BACKEND_TEST_DB_ISOLATION_MISSING"),
    (variables(hikari="other"), "BACKEND_TEST_DB_ISOLATION_MISSING"),
    (variables() + variables(), "BACKEND_TEST_DB_ISOLATION_MISSING"),
    (variables("public", "public"), "BACKEND_TEST_DB_ISOLATION_INVALID"),
    (variables("Bad-Name", "Bad-Name"), "BACKEND_TEST_DB_ISOLATION_INVALID"),
    (variables().replace("maven-surefire-plugin", "maven-failsafe-plugin"),
     "BACKEND_TEST_DB_ISOLATION_MISSING"),
])
def test_a_pom_without_a_single_own_schema_fails(tmp_path, plugins, code):
    pom(tmp_path, plugins)
    result = bti.check(tmp_path, BACKEND)
    assert result["status"] == "FAIL" and result["code"] == code


def test_an_unreadable_pom_fails(tmp_path):
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc/pom.xml").write_text("<project", "utf-8")
    assert bti.check(tmp_path, BACKEND)["code"] == "BACKEND_TEST_DB_POM_UNREADABLE"


@pytest.mark.parametrize("rel,text", [
    ("svc/src/test/java/a/ATest.java",
     '@TestPropertySource(properties = "spring.datasource.url=jdbc:postgresql://x/other")'),
    ("svc/src/test/java/a/BTest.java", '@SpringBootTest(properties = "spring.flyway.schemas=public")'),
    ("svc/src/test/java/a/CTest.java", '@SpringBootTest(properties = "spring.datasource.hikari.schema=public")'),
    ("svc/src/test/resources/application.properties", "spring.flyway.default-schema=public\n"),
    ("svc/src/test/resources/application-test.yml", "url: jdbc:postgresql://h/db?currentSchema=public\n"),
    ("svc/visible-tests/x.json", '{"env": {"SPRING_DATASOURCE_URL": "jdbc:postgresql://h/db"}}'),
])
def test_a_test_that_moves_itself_to_another_schema_fails(tmp_path, rel, text):
    pom(tmp_path, variables())
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text(text, "utf-8")
    result = bti.check(tmp_path, BACKEND)
    assert result["status"] == "FAIL"
    assert result["findings"] == ["BACKEND_TEST_DB_OVERRIDE:" + rel]


def test_ordinary_test_properties_pass(tmp_path):
    """The reminder tests' own overrides (demo user and hash) stay allowed:
    with the schema isolated they only reach the tests' schema."""
    pom(tmp_path, variables())
    rel = tmp_path / "svc/src/test/java/a/ReminderTest.java"
    rel.parent.mkdir(parents=True)
    rel.write_text('@TestPropertySource(properties = {"app.auth.default-username=u",'
                   ' "app.auth.default-password-bcrypt=$2y$10$x"})', "utf-8")
    assert bti.check(tmp_path, BACKEND)["status"] == "PASS"


def test_cli(capsys, tmp_path):
    assert bti.main(["--root", str(ROOT)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "PASS"
