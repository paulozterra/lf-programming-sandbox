package lf.sandbox.time.sbxsalylogin;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.within;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.jayway.jsonpath.JsonPath;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.classic.spi.IThrowableProxy;
import ch.qos.logback.core.read.ListAppender;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.slf4j.LoggerFactory;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * Characterization of the EXISTING Saly login endpoints (SBX-SALY-LOGIN): GET /api/saly/auth/session,
 * POST /api/saly/auth/login and POST /api/saly/auth/logout, exercised through MockMvc against the real
 * service and the isolated test schema (sbx_tests). Every account is fictitious and unique to the test
 * run, and the policy parameters are set explicitly so the observed times come from them.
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
class SolK248c4ac37bd7CharacterizationTest {
    private static final String LOGIN = "/api/saly/auth/login";
    private static final String SESSION = "/api/saly/auth/session";
    private static final String LOGOUT = "/api/saly/auth/logout";
    private static final String TRACE_PATTERN = "SBX-\\d{8}-[0-9A-F]{8}";
    private static final String UUID_PATTERN = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
    private static final String CLAVE_PREFIJO = "Clave-Prueba-";
    private static final Set<String> FAILURE_KEYS = Set.of("outcome", "error_code", "trace_code", "correlation_id");
    private static final Set<String> SUCCESS_KEYS = Set.of("outcome", "session_token", "expires_at", "correlation_id");

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Autowired
    BCryptPasswordEncoder encoder;

    @Autowired
    Clock clock;

    private String run;
    private String password;
    private String passwordHash;

    private final ListAppender<ILoggingEvent> logs = new ListAppender<>();
    private final Map<Logger, Level> previousLevels = new java.util.HashMap<>();

    @BeforeEach
    void captureServerLogs() {
        // The server's own log records (audit, trace_code), read straight from the logging framework so the
        // assertions do not depend on the console configuration of the environment running the tests.
        logs.start();
        rootLogger().addAppender(logs);
        for (Class<?> type : List.of(SbxSalyLoginController.class, SbxSalyLoginService.class)) {
            Logger logger = (Logger) LoggerFactory.getLogger(type);
            previousLevels.put(logger, logger.getLevel());
            logger.setLevel(Level.INFO);
        }
    }

    @AfterEach
    void releaseServerLogs() {
        rootLogger().detachAppender(logs);
        logs.stop();
        previousLevels.forEach(Logger::setLevel);
        previousLevels.clear();
    }

    private static Logger rootLogger() {
        return (Logger) LoggerFactory.getLogger(org.slf4j.Logger.ROOT_LOGGER_NAME);
    }

    @BeforeEach
    void freshFixtures() {
        run = UUID.randomUUID().toString().substring(0, 8);
        password = CLAVE_PREFIJO + UUID.randomUUID().toString().substring(0, 12);
        passwordHash = encoder.encode(password);
    }

    // ---------------------------------------------------------------- helpers

    private String account(String label, String profile, String status, boolean portalEmpresas) {
        String email = "sbx-char-" + label + "-" + run + "@saly.test";
        jdbc.update(
                "INSERT INTO sbx_saly_accounts (email, password_hash, display_name, profile, status, portal_empresas) "
                        + "VALUES (?, ?, ?, ?, ?, ?)",
                email,
                passwordHash,
                "Cuenta prueba " + label,
                profile,
                status,
                portalEmpresas);
        return email;
    }

    private String activeAccount(String label) {
        return account(label, "SBX-SALY-PROFILE-CHECKER", "ACTIVE", true);
    }

    private long accountId(String email) {
        return jdbc.queryForObject("SELECT id FROM sbx_saly_accounts WHERE lower(email) = lower(?)", Long.class, email);
    }

    private static String json(String email, String password) {
        return "{\"email\":\"" + email + "\",\"password\":\"" + password + "\"}";
    }

    private MvcResult login(String body) throws Exception {
        return mvc.perform(post(LOGIN).contentType(MediaType.APPLICATION_JSON).content(body))
                .andReturn();
    }

    private MvcResult login(String email, String password) throws Exception {
        return login(json(email, password));
    }

    private MvcResult session(String authorization) throws Exception {
        var request = get(SESSION);
        if (authorization != null) {
            request = request.header("Authorization", authorization);
        }
        return mvc.perform(request).andReturn();
    }

    private MvcResult logout(String authorization) throws Exception {
        var request = post(LOGOUT);
        if (authorization != null) {
            request = request.header("Authorization", authorization);
        }
        return mvc.perform(request).andReturn();
    }

    private static String body(MvcResult result) throws Exception {
        return result.getResponse().getContentAsString(StandardCharsets.UTF_8);
    }

    private static Map<String, Object> map(MvcResult result) throws Exception {
        return JsonPath.read(body(result), "$");
    }

    private static String field(MvcResult result, String name) throws Exception {
        return (String) map(result).get(name);
    }

    private String authenticatedToken(String email) throws Exception {
        MvcResult result = login(email, password);
        assertThat(result.getResponse().getStatus()).isEqualTo(200);
        return field(result, "session_token");
    }

    private static String sha256(String value) throws Exception {
        return HexFormat.of()
                .formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
    }

    private void assertInvalidCredentials(MvcResult result) throws Exception {
        assertThat(result.getResponse().getStatus()).isEqualTo(401);
        assertThat(result.getResponse().getContentType()).contains("application/json");
        Map<String, Object> failure = map(result);
        assertThat(failure.keySet()).isEqualTo(FAILURE_KEYS);
        assertThat(failure.get("outcome")).isEqualTo("INVALID_CREDENTIALS");
        assertThat(failure.get("error_code")).isEqualTo("SBX-SALY-LOGIN-E-CREDENTIALS");
        assertThat((String) failure.get("trace_code")).matches(TRACE_PATTERN);
        assertThat((String) failure.get("correlation_id")).matches(UUID_PATTERN);
    }

    private List<Map<String, Object>> attempts(String normalizedEmail) {
        return jdbc.queryForList(
                "SELECT account_id, normalized_email, outcome, correlation_id, occurred_at "
                        + "FROM sbx_saly_login_attempts WHERE normalized_email = ? ORDER BY id",
                normalizedEmail);
    }

    private Map<String, Object> sessionRow(String token) throws Exception {
        return jdbc.queryForMap(
                "SELECT account_id, portal, token_hash, created_at, last_seen_at, expires_at, revoked_at, revoked_reason "
                        + "FROM sbx_saly_sessions WHERE token_hash = ?",
                sha256(token));
    }

    private static Instant instant(Object timestamp) {
        return ((Timestamp) timestamp).toInstant();
    }

    private String since(int mark) {
        StringBuilder text = new StringBuilder();
        List<ILoggingEvent> events = List.copyOf(logs.list);
        for (ILoggingEvent event : events.subList(Math.min(mark, events.size()), events.size())) {
            text.append(event.getLoggerName()).append(' ').append(event.getFormattedMessage()).append('\n');
            for (IThrowableProxy error = event.getThrowableProxy(); error != null; error = error.getCause()) {
                text.append(error.getClassName()).append(": ").append(error.getMessage()).append('\n');
            }
        }
        return text.toString();
    }

    private static String audit(String event, String correlationId) {
        return "{\"event\":\"" + event + "\",\"correlation_id\":\"" + correlationId + "\"}";
    }

    // ------------------------------------------------------------------ tests

    @Test
    // login, fallo, bloqueo, reemplazo y cierre se auditan con correlation id
    @DisplayName("REQ-SBX-SALY-LOGIN-R-AUDIT-EVENTS")
    void auditEvents() throws Exception {
        String email = activeAccount("audit");

        int mark = logs.list.size();
        MvcResult first = login(email, password);
        assertThat(first.getResponse().getStatus()).isEqualTo(200);
        String firstCorrelation = field(first, "correlation_id");
        assertThat(since(mark)).contains(audit("AUTHENTICATED", firstCorrelation));
        assertThat(since(mark)).doesNotContain("\"event\":\"SESSION_REPLACED\"");

        mark = logs.list.size();
        MvcResult second = login(email, password);
        assertThat(second.getResponse().getStatus()).isEqualTo(200);
        String secondCorrelation = field(second, "correlation_id");
        assertThat(secondCorrelation).isNotEqualTo(firstCorrelation);
        assertThat(since(mark))
                .contains(audit("SESSION_REPLACED", secondCorrelation))
                .contains(audit("AUTHENTICATED", secondCorrelation));

        mark = logs.list.size();
        assertThat(logout("Bearer " + field(second, "session_token")).getResponse().getStatus())
                .isEqualTo(204);
        assertThat(since(mark)).containsPattern("\\{\"event\":\"LOGOUT\",\"correlation_id\":\"" + UUID_PATTERN + "\"}");

        mark = logs.list.size();
        assertThat(logout("Bearer " + field(second, "session_token")).getResponse().getStatus())
                .isEqualTo(204);
        assertThat(since(mark)).as("a second logout is idempotent and not audited again")
                .doesNotContain("\"event\":\"LOGOUT\"");

        String locked = activeAccount("audit-lock");
        for (int i = 0; i < 3; i++) {
            mark = logs.list.size();
            MvcResult failed = login(locked, "otra-clave-" + i);
            assertInvalidCredentials(failed);
            assertThat(since(mark)).contains(audit("INVALID_CREDENTIALS", field(failed, "correlation_id")));
        }
        mark = logs.list.size();
        MvcResult blocked = login(locked, password);
        assertThat(blocked.getResponse().getStatus()).isEqualTo(429);
        assertThat(since(mark))
                .contains(audit("LOCKED", field(blocked, "correlation_id")))
                .doesNotContain("\"event\":\"AUTHENTICATED\"");
    }

    @Test
    // la sesión es solo del portal Empresas
    @DisplayName("REQ-SBX-SALY-LOGIN-R-AUTH-IDENTITY-PER-PORTAL")
    void identityPerPortal() throws Exception {
        String email = activeAccount("portal");
        String token = authenticatedToken(email);

        MvcResult ok = session("Bearer " + token);
        assertThat(ok.getResponse().getStatus()).isEqualTo(200);
        assertThat(field(ok, "portal")).isEqualTo("SALY_EMPRESAS");
        assertThat(sessionRow(token).get("portal")).isEqualTo("SALY_EMPRESAS");

        // Same credentials without access to the Empresas portal: invalid credentials, no session.
        String noPortal = account("sin-portal", "SBX-SALY-PROFILE-MAKER", "ACTIVE", false);
        assertInvalidCredentials(login(noPortal, password));
        assertThat(jdbc.queryForObject(
                        "SELECT count(*) FROM sbx_saly_sessions WHERE account_id = ?", Integer.class, accountId(noPortal)))
                .isZero();

        // A session issued for another portal is not accepted by the Empresas session endpoint.
        String otherToken = "otro-portal-" + UUID.randomUUID();
        Instant now = clock.instant();
        String other = activeAccount("otro-portal");
        jdbc.update(
                "INSERT INTO sbx_saly_sessions (account_id, portal, token_hash, created_at, last_seen_at, expires_at) "
                        + "VALUES (?, 'SALY_OTRO', ?, ?, ?, ?)",
                accountId(other),
                sha256(otherToken),
                Timestamp.from(now),
                Timestamp.from(now),
                Timestamp.from(now.plusSeconds(3600)));
        MvcResult rejected = session("Bearer " + otherToken);
        assertThat(rejected.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(rejected, "session_rejected")).isEqualTo("INVALID");
    }

    @Test
    // la contraseña no se guarda, devuelve ni registra
    @DisplayName("REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-RUNTIME-ONLY-BACKEND")
    void passwordRuntimeOnly() throws Exception {
        String email = activeAccount("clave");
        int mark = logs.list.size();

        MvcResult failed = login(email, password + "-mal");
        assertInvalidCredentials(failed);
        MvcResult ok = login(email, password);
        assertThat(ok.getResponse().getStatus()).isEqualTo(200);

        assertThat(body(failed)).doesNotContain(password).doesNotContain("password");
        assertThat(body(ok)).doesNotContain(password).doesNotContain("password");
        assertThat(since(mark)).doesNotContain(password);

        String stored = jdbc.queryForObject(
                "SELECT password_hash FROM sbx_saly_accounts WHERE id = ?", String.class, accountId(email));
        assertThat(stored).isNotEqualTo(password).doesNotContain(password).matches("^\\$2[aby]\\$\\d{2}\\$.{53}$");
        for (Map<String, Object> attempt : attempts(email)) {
            assertThat(attempt.values().toString()).doesNotContain(password);
        }
        String token = field(ok, "session_token");
        Map<String, Object> row = sessionRow(token);
        assertThat(row.values().toString()).doesNotContain(token).doesNotContain(password);
    }

    @Test
    // correo único sin mayúsculas; inactivas, restringidas o sin portal son inválidas
    @DisplayName("REQ-SBX-SALY-LOGIN-R-DATA-ACCOUNTS-BACKEND")
    void dataAccounts() throws Exception {
        String email = activeAccount("cuentas");
        MvcResult upper = login(email.toUpperCase(Locale.ROOT), password);
        assertThat(upper.getResponse().getStatus()).isEqualTo(200);
        assertThat(field(upper, "outcome")).isEqualTo("AUTHENTICATED");
        MvcResult padded = login("  " + email + "  ", password);
        assertThat(padded.getResponse().getStatus()).isEqualTo(200);

        String inactive = account("inactiva", "SBX-SALY-PROFILE-LIMITED", "INACTIVE", true);
        String restricted = account("restringida", "SBX-SALY-PROFILE-LIMITED", "RESTRICTED", true);
        String noPortal = account("sin-acceso", "SBX-SALY-PROFILE-MAKER", "ACTIVE", false);
        String unknown = "sbx-char-desconocida-" + run + "@saly.test";
        for (String candidate : List.of(inactive, restricted, noPortal, unknown)) {
            MvcResult result = login(candidate, password);
            assertInvalidCredentials(result);
        }
        assertThat(jdbc.queryForObject(
                        "SELECT count(*) FROM sbx_saly_sessions WHERE account_id IN (?, ?, ?)",
                        Integer.class,
                        accountId(inactive),
                        accountId(restricted),
                        accountId(noPortal)))
                .isZero();

        // The email is unique without regard to case.
        org.junit.jupiter.api.Assertions.assertThrows(
                org.springframework.dao.DataIntegrityViolationException.class,
                () -> jdbc.update(
                        "INSERT INTO sbx_saly_accounts (email, password_hash, display_name, profile) VALUES (?, ?, ?, ?)",
                        email.toUpperCase(Locale.ROOT),
                        passwordHash,
                        "Duplicada",
                        "SBX-SALY-PROFILE-CHECKER"));
    }

    @Test
    // cada intento fallido se registra con cuenta, correo normalizado, hora, resultado y correlation id
    @DisplayName("REQ-SBX-SALY-LOGIN-R-DATA-ATTEMPTS-BACKEND")
    void dataAttempts() throws Exception {
        String email = activeAccount("intentos");
        long id = accountId(email);
        Instant before = clock.instant().minusSeconds(2);

        MvcResult failed = login("  " + email.toUpperCase(Locale.ROOT) + " ", "clave-incorrecta");
        assertInvalidCredentials(failed);
        Instant after = clock.instant().plusSeconds(2);

        List<Map<String, Object>> rows = attempts(email);
        assertThat(rows).hasSize(1);
        Map<String, Object> row = rows.get(0);
        assertThat(((Number) row.get("account_id")).longValue()).isEqualTo(id);
        assertThat(row.get("normalized_email")).isEqualTo(email);
        assertThat(row.get("outcome")).isEqualTo("INVALID_CREDENTIALS");
        assertThat(row.get("correlation_id")).isEqualTo(field(failed, "correlation_id"));
        assertThat(instant(row.get("occurred_at"))).isBetween(before, after);

        // Unknown identities are recorded by normalized email without an account.
        String unknown = "sbx-char-nadie-" + run + "@saly.test";
        MvcResult unknownResult = login(unknown.toUpperCase(Locale.ROOT), "x");
        assertInvalidCredentials(unknownResult);
        List<Map<String, Object>> unknownRows = attempts(unknown);
        assertThat(unknownRows).hasSize(1);
        assertThat(unknownRows.get(0).get("account_id")).isNull();
        assertThat(unknownRows.get(0).get("outcome")).isEqualTo("INVALID_CREDENTIALS");
        assertThat(unknownRows.get(0).get("correlation_id")).isEqualTo(field(unknownResult, "correlation_id"));

        // A successful login is not recorded as an attempt.
        assertThat(login(email, password).getResponse().getStatus()).isEqualTo(200);
        assertThat(attempts(email)).hasSize(1);

        // The lock is computed from the stored attempts: rows written earlier (as after a restart) lock the identity.
        String stored = activeAccount("intentos-previos");
        Instant now = clock.instant();
        for (int i = 3; i >= 1; i--) {
            jdbc.update(
                    "INSERT INTO sbx_saly_login_attempts (account_id, normalized_email, outcome, correlation_id, occurred_at) "
                            + "VALUES (?, ?, 'INVALID_CREDENTIALS', ?, ?)",
                    accountId(stored),
                    stored,
                    UUID.randomUUID().toString(),
                    Timestamp.from(now.minusSeconds(i * 10L)));
        }
        MvcResult locked = login(stored, password);
        assertThat(locked.getResponse().getStatus()).isEqualTo(429);
        assertThat(field(locked, "outcome")).isEqualTo("LOCKED");
        List<Map<String, Object>> storedRows = attempts(stored);
        assertThat(storedRows).hasSize(4);
        assertThat(storedRows.get(3).get("outcome")).isEqualTo("LOCKED");
        assertThat(storedRows.get(3).get("correlation_id")).isEqualTo(field(locked, "correlation_id"));

        // Failures older than the window do not count.
        String old = activeAccount("intentos-viejos");
        for (int i = 0; i < 3; i++) {
            jdbc.update(
                    "INSERT INTO sbx_saly_login_attempts (account_id, normalized_email, outcome, correlation_id, occurred_at) "
                            + "VALUES (?, ?, 'INVALID_CREDENTIALS', ?, ?)",
                    accountId(old),
                    old,
                    UUID.randomUUID().toString(),
                    Timestamp.from(now.minusSeconds(1000L + i)));
        }
        assertThat(login(old, password).getResponse().getStatus()).isEqualTo(200);
    }

    @Test
    // la sesión se guarda con hash, vencimiento y revocación
    @DisplayName("REQ-SBX-SALY-LOGIN-R-DATA-SESSIONS-BACKEND")
    void dataSessions() throws Exception {
        String email = activeAccount("sesiones");
        long id = accountId(email);
        MvcResult ok = login(email, password);
        assertThat(ok.getResponse().getStatus()).isEqualTo(200);
        String token = field(ok, "session_token");

        Map<String, Object> row = sessionRow(token);
        assertThat(((Number) row.get("account_id")).longValue()).isEqualTo(id);
        assertThat(row.get("token_hash")).isEqualTo(sha256(token));
        assertThat(row.get("revoked_at")).isNull();
        assertThat(row.get("revoked_reason")).isNull();
        // PostgreSQL keeps microseconds; the response carries the instant computed by the service.
        assertThat(instant(row.get("expires_at")))
                .isCloseTo(Instant.parse(field(ok, "expires_at")), within(1, ChronoUnit.MILLIS));
        assertThat(instant(row.get("last_seen_at"))).isEqualTo(instant(row.get("created_at")));

        // Replacing: the previous active session of the same account and portal is revoked.
        String second = authenticatedToken(email);
        Map<String, Object> replaced = sessionRow(token);
        assertThat(replaced.get("revoked_reason")).isEqualTo("REPLACED");
        assertThat(replaced.get("revoked_at")).isNotNull();
        assertThat(jdbc.queryForObject(
                        "SELECT count(*) FROM sbx_saly_sessions WHERE account_id = ? AND revoked_at IS NULL",
                        Integer.class,
                        id))
                .isEqualTo(1);

        // Logout revokes the row and the token is rejected afterwards.
        assertThat(logout("Bearer " + second).getResponse().getStatus()).isEqualTo(204);
        Map<String, Object> loggedOut = sessionRow(second);
        assertThat(loggedOut.get("revoked_reason")).isEqualTo("LOGOUT");
        assertThat(loggedOut.get("revoked_at")).isNotNull();
        MvcResult afterLogout = session("Bearer " + second);
        assertThat(afterLogout.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(afterLogout, "session_rejected")).isEqualTo("LOGGED_OUT");

        // An expired token (past its absolute expiry) is rejected and revoked as EXPIRED.
        String third = authenticatedToken(email);
        Instant now = clock.instant();
        jdbc.update(
                "UPDATE sbx_saly_sessions SET created_at = ?, last_seen_at = ?, expires_at = ? WHERE token_hash = ?",
                Timestamp.from(now.minusSeconds(7200)),
                Timestamp.from(now.minusSeconds(60)),
                Timestamp.from(now.minusSeconds(1)),
                sha256(third));
        MvcResult expired = session("Bearer " + third);
        assertThat(expired.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(expired, "session_rejected")).isEqualTo("EXPIRED");
        assertThat(sessionRow(third).get("revoked_reason")).isEqualTo("EXPIRED");
        MvcResult stillExpired = session("Bearer " + third);
        assertThat(field(stillExpired, "session_rejected")).isEqualTo("EXPIRED");

        // A valid session updates its last use.
        String fourth = authenticatedToken(email);
        jdbc.update(
                "UPDATE sbx_saly_sessions SET last_seen_at = ? WHERE token_hash = ?",
                Timestamp.from(clock.instant().minusSeconds(120)),
                sha256(fourth));
        Instant beforeUse = clock.instant().minusSeconds(2);
        assertThat(session("Bearer " + fourth).getResponse().getStatus()).isEqualTo(200);
        assertThat(instant(sessionRow(fourth).get("last_seen_at"))).isAfter(beforeUse);
    }

    @Test
    // el error trae resultado, código de la ficha y referencia, sin detalles técnicos
    @DisplayName("REQ-SBX-SALY-LOGIN-R-ERROR-SAFE-MESSAGE")
    void errorSafeMessage() throws Exception {
        String email = activeAccount("error-seguro");
        List<MvcResult> failures = List.of(
                login(email, "clave-incorrecta"),
                login("{\"email\":"),
                login("{\"email\":123,\"password\":[1]}"));
        for (MvcResult failure : failures) {
            assertInvalidCredentials(failure);
            assertThat(body(failure))
                    .doesNotContainIgnoringCase("exception")
                    .doesNotContainIgnoringCase("stack")
                    .doesNotContainIgnoringCase("sql")
                    .doesNotContainIgnoringCase("jdbc")
                    .doesNotContain("sbx_saly")
                    .doesNotContain(email);
        }

        for (int i = 0; i < 2; i++) {
            assertInvalidCredentials(login(email, "clave-incorrecta-" + i));
        }
        MvcResult locked = login(email, "clave-incorrecta");
        assertThat(locked.getResponse().getStatus()).isEqualTo(429);
        Map<String, Object> lockedBody = map(locked);
        assertThat(lockedBody.keySet()).isEqualTo(FAILURE_KEYS);
        assertThat(lockedBody.get("outcome")).isEqualTo("LOCKED");
        assertThat(lockedBody.get("error_code")).isEqualTo("SBX-SALY-LOGIN-E-LOCKED");
        assertThat((String) lockedBody.get("trace_code")).matches(TRACE_PATTERN);

        MvcResult sessionFailure = session("Bearer no-existe-" + run);
        assertThat(sessionFailure.getResponse().getStatus()).isEqualTo(401);
        Map<String, Object> sessionBody = map(sessionFailure);
        assertThat(sessionBody.keySet()).isEqualTo(Set.of("session_rejected", "trace_code", "correlation_id"));
        assertThat(body(sessionFailure)).doesNotContainIgnoringCase("exception").doesNotContainIgnoringCase("sql");
    }

    @Test
    // el servidor registra cada error con trace_code y correlation_id
    @DisplayName("REQ-SBX-SALY-LOGIN-R-ERROR-TRACE")
    void errorTrace() throws Exception {
        String email = activeAccount("traza");
        String dateBefore = LocalDate.ofInstant(clock.instant(), ZoneOffset.UTC).format(DateTimeFormatter.BASIC_ISO_DATE);

        int mark = logs.list.size();
        MvcResult failed = login(email, "clave-incorrecta");
        assertInvalidCredentials(failed);
        String trace = field(failed, "trace_code");
        String correlation = field(failed, "correlation_id");
        String dateAfter = LocalDate.ofInstant(clock.instant(), ZoneOffset.UTC).format(DateTimeFormatter.BASIC_ISO_DATE);
        assertThat(trace.substring(4, 12)).isIn(dateBefore, dateAfter);
        assertThat(since(mark))
                .contains("trace_code=" + trace + " correlation_id=" + correlation
                        + " error_code=SBX-SALY-LOGIN-E-CREDENTIALS");

        mark = logs.list.size();
        MvcResult malformed = login("no es json");
        assertInvalidCredentials(malformed);
        assertThat(since(mark))
                .contains("trace_code=" + field(malformed, "trace_code") + " correlation_id="
                        + field(malformed, "correlation_id") + " error_code=SBX-SALY-LOGIN-E-CREDENTIALS");

        mark = logs.list.size();
        MvcResult missing = session(null);
        assertThat(missing.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(missing, "session_rejected")).isEqualTo("MISSING");
        assertThat(field(missing, "trace_code")).matches(TRACE_PATTERN);
        assertThat(field(missing, "correlation_id")).matches(UUID_PATTERN);
        assertThat(since(mark))
                .contains("trace_code=" + field(missing, "trace_code") + " correlation_id="
                        + field(missing, "correlation_id") + " error_code=SESSION_REJECTED");

        // Each error gets its own references.
        MvcResult again = login(email, "clave-incorrecta");
        assertThat(field(again, "trace_code")).isNotEqualTo(trace);
        assertThat(field(again, "correlation_id")).isNotEqualTo(correlation);
    }

    @Test
    // POST /api/saly/auth/login responde 200 con token o 401, nunca 400 ni 422
    @DisplayName("REQ-SBX-SALY-LOGIN-R-INT-LOGIN-API")
    void loginApi() throws Exception {
        String email = activeAccount("api");
        MvcResult ok = login(email, password);
        assertThat(ok.getResponse().getStatus()).isEqualTo(200);
        assertThat(ok.getResponse().getContentType()).contains("application/json");
        Map<String, Object> success = map(ok);
        assertThat(success.keySet()).isEqualTo(SUCCESS_KEYS);
        assertThat(success.get("outcome")).isEqualTo("AUTHENTICATED");
        assertThat((String) success.get("session_token")).matches("[A-Za-z0-9_-]{43}");
        assertThat((String) success.get("correlation_id")).matches(UUID_PATTERN);
        assertThat(Instant.parse((String) success.get("expires_at"))).isAfter(clock.instant());

        List<String> invalid = List.of(
                "{}",
                "null",
                "[]",
                "{\"email\":\"" + email + "\"}",
                "{\"password\":\"" + password + "\"}",
                "{\"email\":\"\",\"password\":\"" + password + "\"}",
                "{\"email\":\"   \",\"password\":\"" + password + "\"}",
                "{\"email\":\"" + email + "\",\"password\":\"\"}",
                "{\"email\":\"sin-arroba\",\"password\":\"" + password + "\"}",
                "{\"email\":\"a@b\",\"password\":\"" + password + "\"}",
                "{\"email\":\"" + "a".repeat(250) + "@saly.test\",\"password\":\"" + password + "\"}",
                "{\"email\":42,\"password\":\"" + password + "\"}",
                "{\"email\":\"" + email + "\",\"password\":42}",
                "{\"email\":\"" + email + "\",\"password\":null}",
                "{\"email\":",
                "texto");
        for (String body : invalid) {
            MvcResult result = login(body);
            assertThat(result.getResponse().getStatus()).as(body).isNotIn(400, 422);
            assertInvalidCredentials(result);
        }
        MvcResult empty = mvc.perform(post(LOGIN).contentType(MediaType.APPLICATION_JSON)).andReturn();
        assertInvalidCredentials(empty);
    }

    @Test
    // el token emitido se valida por Authorization Bearer en GET /api/saly/auth/session
    @DisplayName("REQ-SBX-SALY-LOGIN-R-INT-SESSION-ISSUE")
    void sessionIssue() throws Exception {
        String email = account("emision", "SBX-SALY-PROFILE-MAKER", "ACTIVE", true);
        MvcResult ok = login(email, password);
        String token = field(ok, "session_token");
        assertThat(ok.getResponse().getHeader("Set-Cookie")).isNull();
        assertThat(ok.getResponse().getHeader("Location")).isNull();

        MvcResult valid = session("Bearer " + token);
        assertThat(valid.getResponse().getStatus()).isEqualTo(200);
        Map<String, Object> current = map(valid);
        assertThat(current.keySet()).isEqualTo(Set.of("expires_at", "portal", "profile", "user_display_name"));
        assertThat(current.get("portal")).isEqualTo("SALY_EMPRESAS");
        assertThat(current.get("profile")).isEqualTo("SBX-SALY-PROFILE-MAKER");
        assertThat(current.get("user_display_name")).isEqualTo("Cuenta prueba emision");
        assertThat(Instant.parse((String) current.get("expires_at")))
                .isCloseTo(Instant.parse(field(ok, "expires_at")), within(1, ChronoUnit.MILLIS));
        assertThat(body(valid)).doesNotContain(token).doesNotContain(email);

        MvcResult missing = session(null);
        assertThat(missing.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(missing, "session_rejected")).isEqualTo("MISSING");
        assertThat(field(session("   "), "session_rejected")).isEqualTo("MISSING");
        for (String header : List.of(token, "Basic " + token, "bearer " + token, "Bearer ", "Bearer otro-" + run)) {
            MvcResult rejected = session(header);
            assertThat(rejected.getResponse().getStatus()).as(header).isEqualTo(401);
            assertThat(field(rejected, "session_rejected")).as(header).isEqualTo("INVALID");
        }
        // The token is not accepted from the URL.
        MvcResult query = mvc.perform(get(SESSION).param("session_token", token)).andReturn();
        assertThat(query.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(query, "session_rejected")).isEqualTo("MISSING");

        // Logout is idempotent and always 204.
        assertThat(logout(null).getResponse().getStatus()).isEqualTo(204);
        assertThat(logout("Bearer otro-" + run).getResponse().getStatus()).isEqualTo(204);
        assertThat(session("Bearer " + token).getResponse().getStatus()).isEqualTo(200);
        assertThat(logout("Bearer " + token).getResponse().getStatus()).isEqualTo(204);
        assertThat(logout("Bearer " + token).getResponse().getStatus()).isEqualTo(204);
        assertThat(field(session("Bearer " + token), "session_rejected")).isEqualTo("LOGGED_OUT");
    }

    @Test
    // vencimientos, inactividad y bloqueo salen de los parámetros
    @DisplayName("REQ-SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES")
    void paramsNoHardcodedTimes() throws Exception {
        String email = activeAccount("parametros");
        Instant before = clock.instant();
        MvcResult ok = login(email, password);
        Instant after = clock.instant();
        String token = field(ok, "session_token");
        Instant expires = Instant.parse(field(ok, "expires_at"));
        // app.saly.session.absolute-timeout-seconds=3600 (default would be 28800).
        assertThat(expires).isBetween(before.plusSeconds(3600), after.plusSeconds(3600));
        Map<String, Object> row = sessionRow(token);
        assertThat(Duration.between(instant(row.get("created_at")), instant(row.get("expires_at"))))
                .isEqualTo(Duration.ofSeconds(3600));

        // app.saly.session.idle-timeout-seconds=900: 800 s idle is still valid, 1000 s idle is expired.
        jdbc.update(
                "UPDATE sbx_saly_sessions SET created_at = ?, last_seen_at = ? WHERE token_hash = ?",
                Timestamp.from(clock.instant().minusSeconds(800)),
                Timestamp.from(clock.instant().minusSeconds(800)),
                sha256(token));
        assertThat(session("Bearer " + token).getResponse().getStatus()).isEqualTo(200);
        jdbc.update(
                "UPDATE sbx_saly_sessions SET last_seen_at = ? WHERE token_hash = ?",
                Timestamp.from(clock.instant().minusSeconds(1000)),
                sha256(token));
        MvcResult idle = session("Bearer " + token);
        assertThat(idle.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(idle, "session_rejected")).isEqualTo("EXPIRED");

        // app.saly.auth.max-failures=3 and app.saly.auth.lock-seconds=600.
        String locked = activeAccount("parametros-bloqueo");
        for (int i = 0; i < 2; i++) {
            assertInvalidCredentials(login(locked, "mal-" + i));
        }
        Instant lastFailure = clock.instant();
        assertInvalidCredentials(login(locked, "mal-2"));
        MvcResult blocked = login(locked, password);
        assertThat(blocked.getResponse().getStatus()).isEqualTo(429);
        long retryAfter = Long.parseLong(blocked.getResponse().getHeader("Retry-After"));
        long elapsed = Duration.between(lastFailure, clock.instant()).toSeconds();
        assertThat(retryAfter).isBetween(600 - elapsed - 2, 600L);
    }

    @Test
    // registros y errores no reciben el correo ni la contraseña
    @DisplayName("REQ-SBX-SALY-LOGIN-R-PRIVACY-NO-PII")
    void privacyNoPii() throws Exception {
        String email = activeAccount("privacidad");
        String supplied = email.toUpperCase(Locale.ROOT);
        int mark = logs.list.size();

        List<MvcResult> results = new java.util.ArrayList<>();
        results.add(login(supplied, password));
        String token = field(results.get(0), "session_token");
        results.add(session("Bearer " + token));
        results.add(logout("Bearer " + token));
        for (int i = 0; i < 3; i++) {
            results.add(login(email, "mal-" + password + "-" + i));
        }
        results.add(login(email, password));
        results.add(login("{\"email\":\"" + email + "\"}"));
        results.add(login("sbx-char-nadie-" + run + "@saly.test", password));
        assertThat(results.get(6).getResponse().getStatus()).isEqualTo(429);

        String logged = since(mark);
        assertThat(logged).contains("\"event\":\"AUTHENTICATED\"").contains("\"event\":\"LOCKED\"");
        assertThat(logged)
                .doesNotContainIgnoringCase(email)
                .doesNotContain("sbx-char-nadie-" + run)
                .doesNotContain(password)
                .doesNotContain(token)
                .doesNotContain("privacidad-" + run);
        for (MvcResult result : results) {
            assertThat(body(result))
                    .doesNotContainIgnoringCase(email)
                    .doesNotContain(password)
                    .doesNotContain("sbx-char-nadie-" + run);
        }
    }

    @Test
    // el servidor bloquea temporalmente tras fallos repetidos (429 con Retry-After)
    @DisplayName("REQ-SBX-SALY-LOGIN-R-SECURITY-ANTIBOT")
    void securityAntibot() throws Exception {
        String email = activeAccount("antibot");
        for (int i = 0; i < 3; i++) {
            MvcResult failed = login(email, "intento-" + i);
            assertInvalidCredentials(failed);
            assertThat(failed.getResponse().getHeader("Retry-After")).isNull();
        }
        // Once locked, even the correct password is refused without creating a session.
        MvcResult locked = login(email, password);
        assertThat(locked.getResponse().getStatus()).isEqualTo(429);
        assertThat(locked.getResponse().getHeader("Retry-After")).matches("[1-9]\\d*");
        assertThat(field(locked, "outcome")).isEqualTo("LOCKED");
        assertThat(field(locked, "error_code")).isEqualTo("SBX-SALY-LOGIN-E-LOCKED");
        assertThat(map(locked)).doesNotContainKey("session_token");
        assertThat(jdbc.queryForObject(
                        "SELECT count(*) FROM sbx_saly_sessions WHERE account_id = ?", Integer.class, accountId(email)))
                .isZero();
        // Case and padding do not bypass the lock.
        assertThat(login(" " + email.toUpperCase(Locale.ROOT), password).getResponse().getStatus())
                .isEqualTo(429);

        // Fewer failures than the threshold do not lock.
        String other = activeAccount("antibot-ok");
        for (int i = 0; i < 2; i++) {
            assertInvalidCredentials(login(other, "intento-" + i));
        }
        assertThat(login(other, password).getResponse().getStatus()).isEqualTo(200);
        // A successful login resets the count: two more failures still do not lock.
        for (int i = 0; i < 2; i++) {
            assertInvalidCredentials(login(other, "otra-" + i));
        }
        assertThat(login(other, password).getResponse().getStatus()).isEqualTo(200);
    }

    @Test
    // un cuerpo sin Content-Type JSON tampoco es un error de esquema: 401 genérico, nunca 415
    @DisplayName("REQ-SBX-SALY-LOGIN-R-AUTH-SERVER-BOUNDARY (Content-Type)")
    void loginWithoutJsonContentTypeIsInvalidCredentials() throws Exception {
        String email = activeAccount("ctype");
        String body = json(email, password);
        assertInvalidCredentials(mvc.perform(post(LOGIN).content(body)).andReturn());
        assertInvalidCredentials(
                mvc.perform(post(LOGIN).contentType(MediaType.TEXT_PLAIN).content(body)).andReturn());
        assertThat(attempts(email.toLowerCase(Locale.ROOT))).isEmpty();
    }

    @Test
    // un login exitoso reemplaza la sesión anterior; uno fallido no
    @DisplayName("REQ-SBX-SALY-LOGIN-R-SESSION-SINGLE-PER-PORTAL")
    void singleSessionPerPortal() throws Exception {
        String email = activeAccount("unica");
        String first = authenticatedToken(email);
        assertThat(session("Bearer " + first).getResponse().getStatus()).isEqualTo(200);

        // A failed attempt does not replace the current session.
        assertInvalidCredentials(login(email, "clave-incorrecta"));
        assertThat(session("Bearer " + first).getResponse().getStatus()).isEqualTo(200);
        assertThat(sessionRow(first).get("revoked_at")).isNull();

        // A successful login replaces it without asking.
        String second = authenticatedToken(email);
        assertThat(second).isNotEqualTo(first);
        MvcResult replaced = session("Bearer " + first);
        assertThat(replaced.getResponse().getStatus()).isEqualTo(401);
        assertThat(field(replaced, "session_rejected")).isEqualTo("REPLACED");
        assertThat(field(replaced, "trace_code")).matches(TRACE_PATTERN);
        assertThat(session("Bearer " + second).getResponse().getStatus()).isEqualTo(200);
        assertThat(jdbc.queryForObject(
                        "SELECT count(*) FROM sbx_saly_sessions WHERE account_id = ? AND portal = 'SALY_EMPRESAS' "
                                + "AND revoked_at IS NULL",
                        Integer.class,
                        accountId(email)))
                .isEqualTo(1);

        // Another account's login does not touch this session.
        String otherEmail = activeAccount("unica-otra");
        authenticatedToken(otherEmail);
        assertThat(session("Bearer " + second).getResponse().getStatus()).isEqualTo(200);

        // Logging out the replaced token does not revoke the current one.
        assertThat(logout("Bearer " + first).getResponse().getStatus()).isEqualTo(204);
        assertThat(session("Bearer " + second).getResponse().getStatus()).isEqualTo(200);
    }
}
