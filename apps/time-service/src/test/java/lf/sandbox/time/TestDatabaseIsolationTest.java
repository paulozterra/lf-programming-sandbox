package lf.sandbox.time;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * CHG-0908: the automated tests never write the application's schema. The
 * build (pom.xml, maven-surefire-plugin) points every test context at its own
 * schema, sbx_tests, in the same database: what a test seeds (for example the
 * demo account with a test-only password hash) never reaches the application
 * started afterwards, the visible commands or the hidden exam.
 */
@SpringBootTest
class TestDatabaseIsolationTest {
    @Autowired
    JdbcTemplate jdbc;

    @Test
    void testsUseTheirOwnSchema() {
        assertThat(jdbc.queryForObject("SELECT current_schema()", String.class))
                .isEqualTo("sbx_tests");
        assertThat(jdbc.queryForObject("SELECT to_regclass('sbx_tests.flyway_schema_history') IS NOT NULL",
                        Boolean.class))
                .isTrue();
    }
}
