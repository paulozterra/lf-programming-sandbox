package lf.sandbox.time.sbxsalyhome;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.jayway.jsonpath.JsonPath;
import java.net.ConnectException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.SQLException;
import java.sql.SQLRecoverableException;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * Characterization of the EXISTING Saly Inicio endpoints (SBX-SALY-HOME): GET /api/saly/context and
 * GET /api/saly/home, exercised through MockMvc against the real service and the isolated test schema
 * (sbx_tests). Every corporation, company, account and operation created here is fictitious and unique to
 * the test run, so nothing depends on, or changes, the seeded portal data.
 */
@SpringBootTest
@AutoConfigureMockMvc
@TestPropertySource(
        properties = {
            "app.saly.auth.max-failures=3",
            "app.saly.auth.window-seconds=900",
            "app.saly.auth.lock-seconds=600",
            "app.saly.session.idle-timeout-seconds=900",
            "app.saly.session.absolute-timeout-seconds=3600"
        })
class SolK2c3b78437dc2CharacterizationTest {
    private static final String CONTEXT = "/api/saly/context";
    private static final String HOME = "/api/saly/home";
    private static final String LOGIN = "/api/saly/auth/login";
    private static final String LOGOUT = "/api/saly/auth/logout";
    private static final String ALL = "all";
    private static final String ALL_LABEL = "Todas las empresas autorizadas";
    private static final String CHECKER = "SBX-SALY-PROFILE-CHECKER";
    private static final String MAKER = "SBX-SALY-PROFILE-MAKER";
    private static final String LIMITED = "SBX-SALY-PROFILE-LIMITED";
    private static final String TRACE_PATTERN = "SBX-\\d{8}-[0-9A-F]{8}";
    private static final String UUID_PATTERN = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
    private static final String CLAVE_PREFIJO = "Clave-Prueba-";
    private static final String DUMMY_HASH = "$2b$12$kB2sI7.HWLTiJqhxX0K1GOTAtwZF98sGXc.37Y0TZu01kZ09Ippp2";
    private static final Set<String> CONTEXT_KEYS =
            Set.of("companies", "corporations", "permissions", "profile", "user_display_name");
    private static final Set<String> HOME_KEYS = Set.of("recent_operations", "scope", "tasks");
    private static final Set<String> ERROR_KEYS = Set.of("error_code", "trace_code", "correlation_id");
    private static final Set<String> REJECTED_KEYS = Set.of("session_rejected", "trace_code", "correlation_id");

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Autowired
    BCryptPasswordEncoder encoder;

    @Autowired
    Clock clock;

    private String run;

    // Fictitious portal of this run: corporation A has companies A1, A2 (authorized) and A3 (not authorized);
    // corporation B has company B1 (authorized); corporation C has no company the account can reach.
    private long corpA;
    private long corpB;
    private long corpC;
    private long companyA1;
    private long companyA2;
    private long companyA3;
    private long companyB1;

    @BeforeEach
    void freshRun() {
        run = UUID.randomUUID().toString().substring(0, 8);
    }

    // ---------------------------------------------------------------- fixtures

    private String code(String suffix) {
        return "SBX-T-" + run + "-" + suffix;
    }

    private long corporation(String suffix, String name) {
        return jdbc.queryForObject(
                "INSERT INTO sbx_saly_corporations (code, name) VALUES (?, ?) RETURNING id",
                Long.class,
                code(suffix),
                name);
    }

    private long company(String suffix, String name, long corporationId) {
        return jdbc.queryForObject(
                "INSERT INTO sbx_saly_companies (code, name, corporation_id) VALUES (?, ?, ?) RETURNING id",
                Long.class,
                code(suffix),
                name,
                corporationId);
    }

    private void pending(long companyId, String taskType, int count) {
        jdbc.update(
                "INSERT INTO sbx_saly_pending_tasks (company_id, task_type, pending_count) VALUES (?, ?, ?)",
                companyId,
                taskType,
                count);
    }

    private void operation(long companyId, String label, String date, String status) {
        jdbc.update(
                "INSERT INTO sbx_saly_operations (company_id, label, operation_date, status) "
                        + "VALUES (?, ?, ?::date, ?)",
                companyId,
                label,
                date,
                status);
    }

    private void portal() {
        corpA = corporation("CA", "Corporaci\u00f3n Prueba A");
        corpB = corporation("CB", "Corporaci\u00f3n Prueba B");
        corpC = corporation("CC", "Corporaci\u00f3n Prueba C");
        companyA1 = company("A1", "Empresa Prueba A1", corpA);
        companyA2 = company("A2", "Empresa Prueba A2", corpA);
        companyA3 = company("A3", "Empresa Prueba A3", corpA);
        companyB1 = company("B1", "Empresa Prueba B1", corpB);
        company("C1", "Empresa Prueba C1", corpC);

        pending(companyA1, "LOAD_REQUESTS", 3);
        pending(companyA1, "HR_EXCEPTIONS", 2);
        pending(companyA2, "LOAD_REQUESTS", 1);
        pending(companyA3, "LOAD_REQUESTS", 7);
        pending(companyB1, "HR_EXCEPTIONS", 4);

        operation(companyA1, "Operaci\u00f3n prueba 1", "2026-12-01", "Procesada");
        operation(companyA1, "Operaci\u00f3n prueba 2", "2026-12-05", "Pendiente");
        operation(companyA2, "Operaci\u00f3n prueba 3", "2026-12-03", "Procesada");
        operation(companyA2, "Operaci\u00f3n prueba 4", "2026-12-05", "Procesada");
        operation(companyA3, "Operaci\u00f3n prueba 5", "2026-12-20", "Procesada");
    }

    private long account(String label, String profile, String status, boolean portalEmpresas, String hash) {
        return jdbc.queryForObject(
                "INSERT INTO sbx_saly_accounts (email, password_hash, display_name, profile, status, portal_empresas) "
                        + "VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                Long.class,
                "sbx-home-" + label + "-" + run + "@saly.test",
                hash,
                "Cuenta prueba " + label,
                profile,
                status,
                portalEmpresas);
    }

    private void authorize(long accountId, long... companyIds) {
        for (long companyId : companyIds) {
            jdbc.update(
                    "INSERT INTO sbx_saly_account_companies (account_id, company_id) VALUES (?, ?)",
                    accountId,
                    companyId);
        }
    }

    /** An account of the given profile authorized for A1, A2 and B1, with an active session; returns its token. */
    private String sessionOf(String label, String profile) throws Exception {
        long accountId = account(label, profile, "ACTIVE", true, DUMMY_HASH);
        authorize(accountId, companyA1, companyA2, companyB1);
        return sessionFor(accountId);
    }

    private String sessionFor(long accountId) throws Exception {
        Instant now = clock.instant();
        return insertSession(accountId, now, now, now.plusSeconds(1800), null);
    }

    private String insertSession(long accountId, Instant created, Instant lastSeen, Instant expires, String revoked)
            throws Exception {
        String token = "home-" + UUID.randomUUID();
        if (revoked == null) {
            jdbc.update(
                    "INSERT INTO sbx_saly_sessions (account_id, portal, token_hash, created_at, last_seen_at, expires_at) "
                            + "VALUES (?, 'SALY_EMPRESAS', ?, ?, ?, ?)",
                    accountId,
                    sha256(token),
                    Timestamp.from(created),
                    Timestamp.from(lastSeen),
                    Timestamp.from(expires));
        } else {
            jdbc.update(
                    "INSERT INTO sbx_saly_sessions (account_id, portal, token_hash, created_at, last_seen_at, "
                            + "expires_at, revoked_at, revoked_reason) "
                            + "VALUES (?, 'SALY_EMPRESAS', ?, ?, ?, ?, ?, ?)",
                    accountId,
                    sha256(token),
                    Timestamp.from(created),
                    Timestamp.from(lastSeen),
                    Timestamp.from(expires),
                    Timestamp.from(lastSeen),
                    revoked);
        }
        return token;
    }

    private static String sha256(String value) throws Exception {
        return HexFormat.of()
                .formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
    }

    // ---------------------------------------------------------------- requests

    private static String bearer(String token) {
        return token == null ? null : "Bearer " + token;
    }

    private MvcResult context(String authorization) throws Exception {
        var request = get(CONTEXT);
        if (authorization != null) {
            request = request.header("Authorization", authorization);
        }
        return mvc.perform(request).andReturn();
    }

    private MvcResult home(String authorization, String corporation, String company) throws Exception {
        var request = get(HOME);
        if (authorization != null) {
            request = request.header("Authorization", authorization);
        }
        if (corporation != null) {
            request = request.param("corporation", corporation);
        }
        if (company != null) {
            request = request.param("company", company);
        }
        return mvc.perform(request).andReturn();
    }

    private static String body(MvcResult result) throws Exception {
        return result.getResponse().getContentAsString(StandardCharsets.UTF_8);
    }

    private static Map<String, Object> map(MvcResult result) throws Exception {
        return JsonPath.read(body(result), "$");
    }

    private static List<Map<String, Object>> maps(MvcResult result, String path) throws Exception {
        return JsonPath.read(body(result), path);
    }

    private static List<String> strings(MvcResult result, String path) throws Exception {
        return JsonPath.read(body(result), path);
    }

    private static int status(MvcResult result) {
        return result.getResponse().getStatus();
    }

    private String today() {
        return LocalDate.ofInstant(clock.instant(), ZoneOffset.UTC).format(DateTimeFormatter.BASIC_ISO_DATE);
    }

    private void assertRejected(MvcResult result, String reason) throws Exception {
        assertThat(status(result)).isEqualTo(401);
        assertThat(result.getResponse().getContentType()).contains("application/json");
        Map<String, Object> failure = map(result);
        assertThat(failure.keySet()).isEqualTo(REJECTED_KEYS);
        assertThat(failure.get("session_rejected")).isEqualTo(reason);
        assertThat((String) failure.get("trace_code")).matches(TRACE_PATTERN);
        assertThat((String) failure.get("correlation_id")).matches(UUID_PATTERN);
        assertThat(body(result)).doesNotContain("companies", "corporations", "permissions", "tasks", "scope");
    }

    private void assertSafeError(MvcResult result, int httpStatus, String errorCode, String dayBefore)
            throws Exception {
        assertThat(status(result)).isEqualTo(httpStatus);
        assertThat(result.getResponse().getContentType()).contains("application/json");
        Map<String, Object> failure = map(result);
        assertThat(failure.keySet()).isEqualTo(ERROR_KEYS);
        assertThat(failure.get("error_code")).isEqualTo(errorCode);
        String trace = (String) failure.get("trace_code");
        assertThat(trace).matches(TRACE_PATTERN);
        assertThat(trace.substring(4, 12)).isIn(dayBefore, today());
        assertThat((String) failure.get("correlation_id")).matches(UUID_PATTERN);
        assertNoTechnicalDetail(body(result));
    }

    private static void assertNoTechnicalDetail(String text) {
        assertThat(text)
                .doesNotContain("Exception")
                .doesNotContain("SQL")
                .doesNotContain("sbx_saly")
                .doesNotContain("lf.sandbox")
                .doesNotContain("stack")
                .doesNotContain("at java.")
                .doesNotContain("password");
    }

    private long count(String table) {
        return jdbc.queryForObject("SELECT count(*) FROM " + table, Long.class);
    }

    // ------------------------------------------------------------------ tests

    @Test
    // solo se listan las corporaciones y empresas autorizadas; el alcance «all» y su cambio llegan del servidor
    @DisplayName("REQ-SBX-SALY-HOME-R-CONTEXT-SELECTION-BACKEND")
    void contextSelection() throws Exception {
        portal();
        String token = sessionOf("selector", CHECKER);

        MvcResult context = context(bearer(token));
        assertThat(status(context)).isEqualTo(200);
        assertThat(strings(context, "$.companies[*].code"))
                .containsExactly(code("A1"), code("A2"), code("B1"));
        assertThat(strings(context, "$.companies[*].name"))
                .containsExactly("Empresa Prueba A1", "Empresa Prueba A2", "Empresa Prueba B1");
        assertThat(strings(context, "$.companies[*].corporation_code"))
                .containsExactly(code("CA"), code("CA"), code("CB"));
        assertThat(strings(context, "$.corporations[*].code")).containsExactly(code("CA"), code("CB"));
        assertThat(strings(context, "$.corporations[*].name"))
                .containsExactly("Corporaci\u00f3n Prueba A", "Corporaci\u00f3n Prueba B");
        // Not authorized: the company A3 of an authorized corporation and the corporation C.
        assertThat(body(context)).doesNotContain(code("A3")).doesNotContain(code("CC")).doesNotContain(code("C1"));

        // "all" is the aggregate of the authorized companies of the chosen corporation.
        MvcResult everyCompany = home(bearer(token), code("CA"), ALL);
        assertThat(status(everyCompany)).isEqualTo(200);
        assertThat(map(everyCompany).keySet()).isEqualTo(HOME_KEYS);
        Map<String, Object> scope = JsonPath.read(body(everyCompany), "$.scope");
        assertThat(scope.keySet()).isEqualTo(Set.of("company", "corporation", "label"));
        assertThat(scope.get("company")).isEqualTo(ALL);
        assertThat(scope.get("corporation")).isEqualTo(code("CA"));
        assertThat(scope.get("label")).isEqualTo(ALL_LABEL);

        // Changing the scope returns only the data of the new scope.
        MvcResult oneCompany = home(bearer(token), code("CA"), code("A2"));
        assertThat(status(oneCompany)).isEqualTo(200);
        assertThat(JsonPath.<String>read(body(oneCompany), "$.scope.label")).isEqualTo("Empresa Prueba A2");
        assertThat(JsonPath.<String>read(body(oneCompany), "$.scope.company")).isEqualTo(code("A2"));
        MvcResult otherCorporation = home(bearer(token), code("CB"), code("B1"));
        assertThat(status(otherCorporation)).isEqualTo(200);
        assertThat(JsonPath.<String>read(body(otherCorporation), "$.scope.corporation")).isEqualTo(code("CB"));
        assertThat(body(otherCorporation)).doesNotContain(code("A1")).doesNotContain(code("A2"));

        // The server rejects any scope outside the authorized ones: another corporation, an unlinked company,
        // a corporation without authorized companies or an unknown code.
        String before = today();
        assertSafeError(home(bearer(token), code("CB"), code("A1")), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), code("CA"), code("A3")), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), code("CC"), ALL), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), code("CC"), code("C1")), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), "NO-EXISTE-" + run, ALL), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
    }

    @Test
    // los datos del portal viven en tablas del sandbox con datos ficticios y Inicio solo lee
    @DisplayName("REQ-SBX-SALY-HOME-R-DATA-PORTAL-SEED-BACKEND")
    void portalSeedAndReadOnly() throws Exception {
        // Seed of the portal (fictitious test data), read straight from the sandbox tables.
        assertThat(jdbc.queryForObject(
                        "SELECT name FROM sbx_saly_corporations WHERE code = 'SBX-CORP-1'", String.class))
                .isEqualTo("Corporaci\u00f3n Demo");
        assertThat(jdbc.queryForObject(
                        "SELECT name FROM sbx_saly_corporations WHERE code = 'SBX-CORP-2'", String.class))
                .isEqualTo("Grupo Demo Norte");
        assertThat(jdbc.queryForList(
                        "SELECT c.code || '|' || c.name || '|' || k.code FROM sbx_saly_companies c "
                                + "JOIN sbx_saly_corporations k ON k.id = c.corporation_id "
                                + "WHERE c.code IN ('SBX-CO-A', 'SBX-CO-B', 'SBX-CO-C') ORDER BY c.code",
                        String.class))
                .containsExactly(
                        "SBX-CO-A|Empresa Demo A|SBX-CORP-1",
                        "SBX-CO-B|Empresa Demo B|SBX-CORP-1",
                        "SBX-CO-C|Empresa Demo C|SBX-CORP-2");
        assertThat(jdbc.queryForList(
                        "SELECT c.code || ':' || t.task_type || ':' || t.pending_count FROM sbx_saly_pending_tasks t "
                                + "JOIN sbx_saly_companies c ON c.id = t.company_id "
                                + "WHERE c.code IN ('SBX-CO-A', 'SBX-CO-B', 'SBX-CO-C') "
                                + "ORDER BY c.code, t.task_type",
                        String.class))
                .containsExactly(
                        "SBX-CO-A:HR_EXCEPTIONS:2",
                        "SBX-CO-A:LOAD_REQUESTS:3",
                        "SBX-CO-B:HR_EXCEPTIONS:1",
                        "SBX-CO-B:LOAD_REQUESTS:1");
        assertThat(jdbc.queryForList(
                        "SELECT c.code || ':' || o.status || ':' || o.operation_date FROM sbx_saly_operations o "
                                + "JOIN sbx_saly_companies c ON c.id = o.company_id "
                                + "WHERE c.code IN ('SBX-CO-A', 'SBX-CO-B', 'SBX-CO-C') "
                                + "ORDER BY o.operation_date DESC, o.id DESC",
                        String.class))
                .containsExactly(
                        "SBX-CO-A:Procesada:2026-12-11",
                        "SBX-CO-B:Pendiente:2026-12-10",
                        "SBX-CO-A:Procesada:2026-12-09");
        assertThat(jdbc.queryForList(
                        "SELECT a.profile || ':' || c.code FROM sbx_saly_account_companies ac "
                                + "JOIN sbx_saly_accounts a ON a.id = ac.account_id "
                                + "JOIN sbx_saly_companies c ON c.id = ac.company_id "
                                + "WHERE a.email IN ('checker@saly.test', 'maker@saly.test', 'limitado@saly.test') "
                                + "ORDER BY a.profile, c.code",
                        String.class))
                .containsExactly(
                        "SBX-SALY-PROFILE-CHECKER:SBX-CO-A",
                        "SBX-SALY-PROFILE-CHECKER:SBX-CO-B",
                        "SBX-SALY-PROFILE-CHECKER:SBX-CO-C",
                        "SBX-SALY-PROFILE-LIMITED:SBX-CO-A",
                        "SBX-SALY-PROFILE-MAKER:SBX-CO-A",
                        "SBX-SALY-PROFILE-MAKER:SBX-CO-C");
        assertThat(count("sbx_saly_profile_permissions")).isEqualTo(17);

        // Inicio only reads: no portal table changes when the context and the home are requested.
        portal();
        String token = sessionOf("lectura", CHECKER);
        List<String> tables = List.of(
                "sbx_saly_corporations",
                "sbx_saly_companies",
                "sbx_saly_account_companies",
                "sbx_saly_profile_permissions",
                "sbx_saly_pending_tasks",
                "sbx_saly_operations");
        List<Long> before = tables.stream().map(this::count).toList();
        long pendingTotal = jdbc.queryForObject("SELECT sum(pending_count) FROM sbx_saly_pending_tasks", Long.class);
        String stamps = jdbc.queryForObject(
                "SELECT string_agg(id || '@' || updated_at, ',' ORDER BY id) FROM sbx_saly_operations", String.class);
        assertThat(status(context(bearer(token)))).isEqualTo(200);
        assertThat(status(home(bearer(token), code("CA"), ALL))).isEqualTo(200);
        assertThat(status(home(bearer(token), code("CB"), code("B1")))).isEqualTo(200);
        assertThat(tables.stream().map(this::count).toList()).isEqualTo(before);
        assertThat(jdbc.queryForObject("SELECT sum(pending_count) FROM sbx_saly_pending_tasks", Long.class))
                .isEqualTo(pendingTotal);
        assertThat(jdbc.queryForObject(
                        "SELECT string_agg(id || '@' || updated_at, ',' ORDER BY id) FROM sbx_saly_operations",
                        String.class))
                .isEqualTo(stamps);
    }

    @Test
    // los errores llevan código de error y de referencia; nunca detalles técnicos
    @DisplayName("REQ-SBX-SALY-HOME-R-ERROR-SAFE-MESSAGE")
    void errorsAreSafe() throws Exception {
        portal();
        String token = sessionOf("errores", CHECKER);
        String before = today();

        // 403: an invalid or unauthorized scope (the contract declares neither 400 nor 422).
        assertSafeError(home(bearer(token), null, null), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), code("CA"), null), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), null, ALL), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), " ", ALL), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertSafeError(home(bearer(token), code("CA"), ""), 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        MvcResult unauthorized = home(bearer(token), code("CA"), code("A3"));
        assertSafeError(unauthorized, 403, "SBX-SALY-HOME-E-FORBIDDEN", before);
        assertThat(body(unauthorized)).doesNotContain(code("A3")).doesNotContain("Empresa Prueba A3");

        // 401: a rejected session carries the reason and the reference codes, nothing else.
        MvcResult rejected = context(bearer("no-existe-" + run));
        assertRejected(rejected, "INVALID");
        assertNoTechnicalDetail(body(rejected));
        MvcResult missing = home(null, code("CA"), ALL);
        assertRejected(missing, "MISSING");
        assertNoTechnicalDetail(body(missing));
        // Each response has its own correlation id and reference code.
        MvcResult again = home(null, code("CA"), ALL);
        assertThat(map(again).get("correlation_id")).isNotEqualTo(map(missing).get("correlation_id"));
        assertThat(map(again).get("trace_code")).isNotEqualTo(map(missing).get("trace_code"));

        // 503 is the answer to a connection or transaction failure of the database (found among the causes);
        // any other failure is the generic 500. The classification is what the controller uses.
        assertThat(SbxSalyHomeController.databaseUnavailable(new DataAccessResourceFailureException("down")))
                .isTrue();
        assertThat(SbxSalyHomeController.databaseUnavailable(
                        new IllegalStateException("wrapper", new SQLRecoverableException("lost"))))
                .isTrue();
        assertThat(SbxSalyHomeController.databaseUnavailable(
                        new RuntimeException("wrapper", new ConnectException("refused"))))
                .isTrue();
        assertThat(SbxSalyHomeController.databaseUnavailable(new SQLException("shutdown", "57P01"))).isTrue();
        assertThat(SbxSalyHomeController.databaseUnavailable(new SQLException("no connection", "08006")))
                .isTrue();
        assertThat(SbxSalyHomeController.databaseUnavailable(new SQLException("syntax", "42601"))).isFalse();
        assertThat(SbxSalyHomeController.databaseUnavailable(new IllegalStateException("bug"))).isFalse();
        assertThat(SbxSalyHomeController.databaseUnavailable(new RuntimeException("no cause"))).isFalse();
    }

    @Test
    // el contexto se pide con el token: usuario, perfil, corporaciones, empresas y permisos los decide el servidor
    @DisplayName("REQ-SBX-SALY-HOME-R-INT-CONTEXT-API")
    void contextApi() throws Exception {
        portal();
        String token = sessionOf("contexto", MAKER);

        MvcResult context = context(bearer(token));
        assertThat(status(context)).isEqualTo(200);
        assertThat(context.getResponse().getContentType()).contains("application/json");
        Map<String, Object> payload = map(context);
        assertThat(payload.keySet()).isEqualTo(CONTEXT_KEYS);
        assertThat(payload.get("user_display_name")).isEqualTo("Cuenta prueba contexto");
        assertThat(payload.get("profile")).isEqualTo(MAKER);
        Map<String, Object> firstCompany = JsonPath.read(body(context), "$.companies[0]");
        assertThat(firstCompany.keySet()).isEqualTo(Set.of("code", "corporation_code", "name"));
        Map<String, Object> firstCorporation = JsonPath.read(body(context), "$.corporations[0]");
        assertThat(firstCorporation.keySet()).isEqualTo(Set.of("code", "name"));
        assertThat(strings(context, "$.permissions"))
                .containsExactlyInAnyOrder("home", "people", "upload", "offboard", "approvals", "history");
        assertThat(strings(context, "$.permissions"))
                .isEqualTo(jdbc.queryForList(
                        "SELECT permission FROM sbx_saly_profile_permissions WHERE profile = ? ORDER BY id",
                        String.class,
                        MAKER));

        // The server decides: the browser cannot widen permissions or scope with parameters or headers.
        MvcResult widened = mvc.perform(get(CONTEXT)
                        .header("Authorization", bearer(token))
                        .param("permissions", "reports,payments,review")
                        .param("profile", CHECKER)
                        .param("company", code("A3"))
                        .header("X-Profile", CHECKER))
                .andReturn();
        assertThat(status(widened)).isEqualTo(200);
        assertThat(body(widened)).isEqualTo(body(context));

        // The context follows the account: another account sees its own name, profile and companies.
        long other = account("contexto-otra", LIMITED, "ACTIVE", true, DUMMY_HASH);
        authorize(other, companyA1);
        MvcResult otherContext = context(bearer(sessionFor(other)));
        assertThat(status(otherContext)).isEqualTo(200);
        assertThat(map(otherContext).get("user_display_name")).isEqualTo("Cuenta prueba contexto-otra");
        assertThat(map(otherContext).get("profile")).isEqualTo(LIMITED);
        assertThat(strings(otherContext, "$.companies[*].code")).containsExactly(code("A1"));
        assertThat(strings(otherContext, "$.corporations[*].code")).containsExactly(code("CA"));
        assertThat(strings(otherContext, "$.permissions")).containsExactly("home");

        // An account without any linked company still gets its context, with empty lists.
        long alone = account("contexto-sola", CHECKER, "ACTIVE", true, DUMMY_HASH);
        MvcResult aloneContext = context(bearer(sessionFor(alone)));
        assertThat(status(aloneContext)).isEqualTo(200);
        assertThat(strings(aloneContext, "$.companies[*].code")).isEmpty();
        assertThat(strings(aloneContext, "$.corporations[*].code")).isEmpty();
        assertThat(strings(aloneContext, "$.permissions")).contains("home", "approvals", "review");
    }

    @Test
    // Inicio solo sirve datos con una sesión válida del login de Saly; cada rechazo trae su motivo
    @DisplayName("REQ-SBX-SALY-HOME-R-INT-SESSION-REQUIRED")
    void sessionRequired() throws Exception {
        portal();

        // Without a token, or with something that is not a bearer token, nothing is served.
        assertRejected(context(null), "MISSING");
        assertRejected(home(null, code("CA"), ALL), "MISSING");
        assertRejected(context("Basic abc"), "INVALID");
        assertRejected(context("bearer minusculas"), "INVALID");
        assertRejected(home("Basic abc", code("CA"), ALL), "INVALID");
        assertRejected(context(bearer("desconocido-" + run)), "INVALID");
        assertRejected(home(bearer("desconocido-" + run), code("CA"), ALL), "INVALID");

        // The session is validated before the scope: a missing scope with a bad token is still a 401.
        assertRejected(home(bearer("desconocido-" + run), null, null), "INVALID");

        // A session issued for another portal is not a Saly Empresas session.
        long foreign = account("otro-portal", CHECKER, "ACTIVE", true, DUMMY_HASH);
        authorize(foreign, companyA1);
        Instant now = clock.instant();
        String foreignToken = "otro-portal-" + UUID.randomUUID();
        jdbc.update(
                "INSERT INTO sbx_saly_sessions (account_id, portal, token_hash, created_at, last_seen_at, expires_at) "
                        + "VALUES (?, 'SALY_OTRO', ?, ?, ?, ?)",
                foreign,
                sha256(foreignToken),
                Timestamp.from(now),
                Timestamp.from(now),
                Timestamp.from(now.plusSeconds(1800)));
        assertRejected(context(bearer(foreignToken)), "INVALID");
        assertRejected(home(bearer(foreignToken), code("CA"), ALL), "INVALID");

        // Expired in each way: absolute expiry, idle timeout, revoked as expired, inactive account, no portal.
        long expired = account("vencida", CHECKER, "ACTIVE", true, DUMMY_HASH);
        authorize(expired, companyA1);
        String absolute = insertSession(expired, now.minusSeconds(7200), now.minusSeconds(60), now.minusSeconds(10), null);
        assertRejected(context(bearer(absolute)), "EXPIRED");
        assertRejected(home(bearer(absolute), code("CA"), ALL), "EXPIRED");

        long idle = account("inactiva-sesion", CHECKER, "ACTIVE", true, DUMMY_HASH);
        authorize(idle, companyA1);
        String idleToken = insertSession(idle, now.minusSeconds(3000), now.minusSeconds(1000), now.plusSeconds(600), null);
        assertRejected(home(bearer(idleToken), code("CA"), ALL), "EXPIRED");

        long revokedExpired = account("revocada-expirada", CHECKER, "ACTIVE", true, DUMMY_HASH);
        authorize(revokedExpired, companyA1);
        String revokedAsExpired = insertSession(
                revokedExpired, now.minusSeconds(100), now.minusSeconds(50), now.plusSeconds(1800), "EXPIRED");
        assertRejected(context(bearer(revokedAsExpired)), "EXPIRED");

        long inactive = account("cuenta-inactiva", CHECKER, "INACTIVE", true, DUMMY_HASH);
        authorize(inactive, companyA1);
        assertRejected(context(bearer(sessionFor(inactive))), "EXPIRED");

        long noPortal = account("sin-portal", CHECKER, "ACTIVE", false, DUMMY_HASH);
        authorize(noPortal, companyA1);
        assertRejected(home(bearer(sessionFor(noPortal)), code("CA"), ALL), "EXPIRED");

        // Rows revoked by a login replacement or a logout report their own reason.
        long replaced = account("reemplazada", CHECKER, "ACTIVE", true, DUMMY_HASH);
        authorize(replaced, companyA1);
        String replacedToken = insertSession(replaced, now.minusSeconds(100), now.minusSeconds(50), now.plusSeconds(1800), "REPLACED");
        assertRejected(context(bearer(replacedToken)), "REPLACED");
        long loggedOut = account("cerrada", CHECKER, "ACTIVE", true, DUMMY_HASH);
        authorize(loggedOut, companyA1);
        String loggedOutToken = insertSession(loggedOut, now.minusSeconds(100), now.minusSeconds(50), now.plusSeconds(1800), "LOGOUT");
        assertRejected(home(bearer(loggedOutToken), code("CA"), ALL), "LOGGED_OUT");

        // The session the Saly login issues is the one Inicio accepts, and a new login or a logout ends it.
        String password = CLAVE_PREFIJO + UUID.randomUUID().toString().substring(0, 12);
        long login = account("login", CHECKER, "ACTIVE", true, encoder.encode(password));
        authorize(login, companyA1, companyA2, companyB1);
        String email = "sbx-home-login-" + run + "@saly.test";
        String first = loginToken(email, password);
        MvcResult served = home(bearer(first), code("CA"), code("A1"));
        assertThat(status(served)).isEqualTo(200);
        assertThat(status(context(bearer(first)))).isEqualTo(200);
        String second = loginToken(email, password);
        assertRejected(home(bearer(first), code("CA"), code("A1")), "REPLACED");
        assertThat(status(home(bearer(second), code("CA"), code("A1")))).isEqualTo(200);
        assertThat(status(mvc.perform(post(LOGOUT).header("Authorization", bearer(second))).andReturn()))
                .isEqualTo(204);
        assertRejected(context(bearer(second)), "LOGGED_OUT");
        assertRejected(home(bearer(second), code("CA"), code("A1")), "LOGGED_OUT");
    }

    private String loginToken(String email, String password) throws Exception {
        MvcResult result = mvc.perform(post(LOGIN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"" + email + "\",\"password\":\"" + password + "\"}"))
                .andReturn();
        assertThat(status(result)).isEqualTo(200);
        return JsonPath.read(body(result), "$.session_token");
    }

    @Test
    // MAKER y CHECKER: el servidor decide por perfil qué secciones y operaciones se sirven
    @DisplayName("REQ-SBX-SALY-HOME-R-MAKER-CHECKER")
    void makerAndChecker() throws Exception {
        portal();
        String checker = sessionOf("checker", CHECKER);
        String maker = sessionOf("maker", MAKER);
        String limited = sessionOf("limitado", LIMITED);

        MvcResult checkerContext = context(bearer(checker));
        MvcResult makerContext = context(bearer(maker));
        MvcResult limitedContext = context(bearer(limited));
        assertThat(map(checkerContext).get("profile")).isEqualTo(CHECKER);
        assertThat(map(makerContext).get("profile")).isEqualTo(MAKER);
        assertThat(map(limitedContext).get("profile")).isEqualTo(LIMITED);

        // The approving profile has what the preparing one does not: review, payments, reports and advances.
        assertThat(strings(checkerContext, "$.permissions"))
                .containsExactlyInAnyOrder(
                        "home", "people", "upload", "offboard", "approvals", "review", "payments", "reports",
                        "history", "advances");
        assertThat(strings(makerContext, "$.permissions"))
                .containsExactlyInAnyOrder("home", "people", "upload", "offboard", "approvals", "history")
                .doesNotContain("review", "payments", "reports", "advances");
        assertThat(strings(limitedContext, "$.permissions")).containsExactly("home");

        // Both preparing and approving profiles see the pending tasks and the recent operations;
        // the limited profile gets neither (null: the sections are not served, which is not zero).
        for (String token : List.of(checker, maker)) {
            MvcResult served = home(bearer(token), code("CA"), code("A1"));
            assertThat(status(served)).isEqualTo(200);
            assertThat(strings(served, "$.tasks[*].task_type")).containsExactly("LOAD_REQUESTS", "HR_EXCEPTIONS");
            assertThat(strings(served, "$.recent_operations[*].label"))
                    .containsExactly("Operaci\u00f3n prueba 2", "Operaci\u00f3n prueba 1");
        }
        MvcResult limitedHome = home(bearer(limited), code("CA"), code("A1"));
        assertThat(status(limitedHome)).isEqualTo(200);
        Map<String, Object> limitedBody = map(limitedHome);
        assertThat(limitedBody.keySet()).isEqualTo(HOME_KEYS);
        assertThat(limitedBody.get("tasks")).isNull();
        assertThat(limitedBody.get("recent_operations")).isNull();
        assertThat(JsonPath.<String>read(body(limitedHome), "$.scope.label")).isEqualTo("Empresa Prueba A1");

        // The profile comes from the account on the server: the same scope serves the same data to both profiles
        // and the response does not change with a profile claimed by the caller.
        MvcResult claimed = mvc.perform(get(HOME)
                        .header("Authorization", bearer(limited))
                        .header("X-Profile", CHECKER)
                        .param("profile", CHECKER)
                        .param("corporation", code("CA"))
                        .param("company", code("A1")))
                .andReturn();
        assertThat(body(claimed)).isEqualTo(body(limitedHome));
    }

    @Test
    // el menú depende de los permisos que el servidor entrega, en el orden de la ficha y solo si hay permiso
    @DisplayName("REQ-SBX-SALY-HOME-R-NAV-BY-PERMISSION")
    void navigationByPermission() throws Exception {
        portal();
        MvcResult checker = context(bearer(sessionOf("nav-checker", CHECKER)));
        MvcResult maker = context(bearer(sessionOf("nav-maker", MAKER)));
        MvcResult limited = context(bearer(sessionOf("nav-limitado", LIMITED)));

        // The permission behind each menu item: Inicio = home, Colaboradores = people,
        // Gestion de adelantos = advances, Autorizaciones = approvals, Pagos y conciliacion = payments,
        // Reportes = reports.
        List<String> menu = List.of("home", "people", "advances", "approvals", "payments", "reports");
        assertThat(strings(checker, "$.permissions")).containsAll(menu);
        assertThat(strings(maker, "$.permissions"))
                .contains("home", "people", "approvals")
                .doesNotContain("advances", "payments", "reports");
        assertThat(strings(limited, "$.permissions")).containsExactly("home").doesNotContainAnyElementsOf(
                menu.subList(1, menu.size()));

        // The permissions follow the profile, not the chosen scope or the linked companies.
        String token = sessionOf("nav-alcance", MAKER);
        List<String> expected = strings(context(bearer(token)), "$.permissions");
        assertThat(expected).isEqualTo(strings(maker, "$.permissions"));
        long narrow = account("nav-estrecha", MAKER, "ACTIVE", true, DUMMY_HASH);
        authorize(narrow, companyB1);
        assertThat(strings(context(bearer(sessionFor(narrow))), "$.permissions")).isEqualTo(expected);

        // Sections tied to a permission are only served with it: the home answers by permission too.
        MvcResult makerHome = home(bearer(token), code("CB"), ALL);
        assertThat(status(makerHome)).isEqualTo(200);
        assertThat(map(makerHome).get("tasks")).isNotNull();
        assertThat(map(makerHome).get("recent_operations")).isNotNull();
        MvcResult limitedHome = home(bearer(sessionOf("nav-limitado-2", LIMITED)), code("CB"), ALL);
        assertThat(status(limitedHome)).isEqualTo(200);
        assertThat(map(limitedHome).get("tasks")).isNull();
        assertThat(map(limitedHome).get("recent_operations")).isNull();
    }

    @Test
    // cada sección trae sus datos, vacío o error: un error nunca se entrega como cero
    @DisplayName("REQ-SBX-SALY-HOME-R-SECTION-STATES")
    void sectionStates() throws Exception {
        portal();
        String token = sessionOf("secciones", CHECKER);

        // With data: all authorized companies of the corporation, summed, without the unauthorized A3.
        MvcResult everyCompany = home(bearer(token), code("CA"), ALL);
        assertThat(status(everyCompany)).isEqualTo(200);
        List<Map<String, Object>> tasks = maps(everyCompany, "$.tasks");
        assertThat(tasks).hasSize(2);
        assertThat(tasks.get(0).keySet()).isEqualTo(Set.of("count", "label", "task_type"));
        assertThat(tasks.get(0).get("task_type")).isEqualTo("LOAD_REQUESTS");
        assertThat(tasks.get(0).get("label")).isEqualTo("Solicitudes de carga");
        assertThat(tasks.get(0).get("count")).isEqualTo(4);
        assertThat(tasks.get(1).get("task_type")).isEqualTo("HR_EXCEPTIONS");
        assertThat(tasks.get(1).get("label")).isEqualTo("Excepciones RR.HH.");
        assertThat(tasks.get(1).get("count")).isEqualTo(2);
        // Only the three most recent operations, newest first (ties by the latest created).
        List<Map<String, Object>> operations = maps(everyCompany, "$.recent_operations");
        assertThat(operations).hasSize(3);
        assertThat(operations.get(0).keySet())
                .isEqualTo(Set.of("company_code", "company_name", "label", "operation_date", "status"));
        assertThat(strings(everyCompany, "$.recent_operations[*].label"))
                .containsExactly("Operaci\u00f3n prueba 4", "Operaci\u00f3n prueba 2", "Operaci\u00f3n prueba 3");
        assertThat(strings(everyCompany, "$.recent_operations[*].operation_date"))
                .containsExactly("2026-12-05", "2026-12-05", "2026-12-03");
        assertThat(strings(everyCompany, "$.recent_operations[*].status"))
                .containsExactly("Procesada", "Pendiente", "Procesada");
        assertThat(strings(everyCompany, "$.recent_operations[*].company_code"))
                .containsExactly(code("A2"), code("A1"), code("A2"));
        assertThat(strings(everyCompany, "$.recent_operations[*].company_name"))
                .containsExactly("Empresa Prueba A2", "Empresa Prueba A1", "Empresa Prueba A2");
        assertThat(body(everyCompany)).doesNotContain("Operaci\u00f3n prueba 5").doesNotContain(code("A3"));

        // One company: its own counts and operations only.
        MvcResult oneCompany = home(bearer(token), code("CA"), code("A1"));
        assertThat(strings(oneCompany, "$.tasks[*].task_type")).containsExactly("LOAD_REQUESTS", "HR_EXCEPTIONS");
        assertThat(JsonPath.<List<Integer>>read(body(oneCompany), "$.tasks[*].count")).containsExactly(3, 2);
        assertThat(strings(oneCompany, "$.recent_operations[*].label"))
                .containsExactly("Operaci\u00f3n prueba 2", "Operaci\u00f3n prueba 1");

        // Without pending tasks of one type, only the type that has them is listed.
        MvcResult partial = home(bearer(token), code("CA"), code("A2"));
        assertThat(strings(partial, "$.tasks[*].task_type")).containsExactly("LOAD_REQUESTS");
        assertThat(JsonPath.<List<Integer>>read(body(partial), "$.tasks[*].count")).containsExactly(1);

        // Without data: empty lists (the empty-state message), never null and never a zero count.
        MvcResult quiet = home(bearer(token), code("CB"), code("B1"));
        assertThat(status(quiet)).isEqualTo(200);
        assertThat(strings(quiet, "$.tasks[*].task_type")).containsExactly("HR_EXCEPTIONS");
        Map<String, Object> quietBody = map(quiet);
        assertThat(quietBody.get("recent_operations")).isEqualTo(List.of());
        long quietCompany = company("B2", "Empresa Prueba B2 sin datos", corpB);
        long quietAccount = account("secciones-vacias", CHECKER, "ACTIVE", true, DUMMY_HASH);
        authorize(quietAccount, quietCompany);
        MvcResult empty = home(bearer(sessionFor(quietAccount)), code("CB"), code("B2"));
        assertThat(status(empty)).isEqualTo(200);
        Map<String, Object> emptyBody = map(empty);
        assertThat(emptyBody.get("tasks")).isEqualTo(List.of());
        assertThat(emptyBody.get("recent_operations")).isEqualTo(List.of());
        assertThat(JsonPath.<String>read(body(empty), "$.scope.label")).isEqualTo("Empresa Prueba B2 sin datos");

        // A failure is never served as zero: an unauthorized scope or a missing session has no sections at all.
        MvcResult forbidden = home(bearer(token), code("CA"), code("A3"));
        assertThat(status(forbidden)).isEqualTo(403);
        assertThat(map(forbidden).keySet()).isEqualTo(ERROR_KEYS);
        assertThat(body(forbidden)).doesNotContain("tasks").doesNotContain("recent_operations").doesNotContain("count");
        MvcResult unauthenticated = home(null, code("CA"), ALL);
        assertThat(status(unauthenticated)).isEqualTo(401);
        assertThat(body(unauthenticated)).doesNotContain("tasks").doesNotContain("recent_operations");
    }
}
