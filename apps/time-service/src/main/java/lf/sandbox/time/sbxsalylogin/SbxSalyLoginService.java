package lf.sandbox.time.sbxsalylogin;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class SbxSalyLoginService {
    private static final Logger LOGGER = LoggerFactory.getLogger(SbxSalyLoginService.class);
    private static final String PORTAL = "SALY_EMPRESAS";
    private static final String BOOTSTRAP_HASH = "$2b$12$kB2sI7.HWLTiJqhxX0K1GOTAtwZF98sGXc.37Y0TZu01kZ09Ippp2";

    private final JdbcTemplate jdbc;
    private final BCryptPasswordEncoder encoder;
    private final Clock clock;
    private final SecureRandom random = new SecureRandom();
    private final String defaultPasswordHash;
    private final String timingHash;
    private final int maxFailures;
    private final int lockSeconds;
    private final int idleTimeoutSeconds;
    private final int absoluteTimeoutSeconds;

    public SbxSalyLoginService(
            JdbcTemplate jdbc,
            BCryptPasswordEncoder encoder,
            Clock clock,
            @Value("${app.saly.auth.default-password-bcrypt:}") String defaultPasswordHash,
            @Value("${app.saly.auth.max-failures:5}") int maxFailures,
            @Value("${app.saly.auth.lock-seconds:900}") int lockSeconds,
            @Value("${app.saly.session.idle-timeout-seconds:900}") int idleTimeoutSeconds,
            @Value("${app.saly.session.absolute-timeout-seconds:28800}") int absoluteTimeoutSeconds) {
        if (maxFailures <= 0 || lockSeconds <= 0 || idleTimeoutSeconds <= 0 || absoluteTimeoutSeconds <= 0) {
            throw new IllegalArgumentException("Invalid Saly authentication policy");
        }
        this.jdbc = jdbc;
        this.encoder = encoder;
        this.clock = clock;
        this.defaultPasswordHash = defaultPasswordHash;
        // Unknown identities are verified against a hash with the same cost as the accounts' hash: the configured
        // hash when there is one (it replaces the bootstrap hash of the accounts), otherwise the bootstrap hash.
        this.timingHash = hasDefaultPasswordHash(defaultPasswordHash) ? defaultPasswordHash : BOOTSTRAP_HASH;
        this.maxFailures = maxFailures;
        this.lockSeconds = lockSeconds;
        this.idleTimeoutSeconds = idleTimeoutSeconds;
        this.absoluteTimeoutSeconds = absoluteTimeoutSeconds;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void prepareDemoAccounts() {
        if (hasDefaultPasswordHash(defaultPasswordHash)) {
            jdbc.update(
                    "UPDATE sbx_saly_accounts SET password_hash = ? "
                            + "WHERE email IN ('checker@saly.test', 'maker@saly.test', 'limitado@saly.test', "
                            + "'inactivo@saly.test') AND password_hash = ?",
                    defaultPasswordHash,
                    BOOTSTRAP_HASH);
        }
    }

    @Transactional
    public SalyLoginOutcome login(String suppliedEmail, String password, String correlationId) {
        String email = suppliedEmail.strip().toLowerCase(Locale.ROOT);
        // Serialize authentication by normalized identity, including accounts not yet present.
        jdbc.query("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", rs -> null, email);
        Instant now = clock.instant();
        List<SalyAccount> rows = jdbc.query(
                "SELECT id, password_hash, display_name, profile, status, portal_empresas "
                        + "FROM sbx_saly_accounts WHERE lower(email) = ?",
                (rs, row) -> new SalyAccount(
                        rs.getLong("id"),
                        rs.getString("password_hash"),
                        rs.getString("display_name"),
                        rs.getString("profile"),
                        rs.getString("status"),
                        rs.getBoolean("portal_empresas")),
                email);
        SalyAccount account = rows.isEmpty() ? null : rows.get(0);
        Long accountId = account == null ? null : account.id();

        // Replay every stored credential failure after the last successful login, in order and without a time window:
        // an active lock is never released early because an older failure falls out of a period.
        List<Instant> failures = jdbc.query(
                "SELECT occurred_at FROM sbx_saly_login_attempts "
                        + "WHERE normalized_email = ? AND outcome = 'INVALID_CREDENTIALS' "
                        + "AND occurred_at > COALESCE("
                        + "(SELECT max(created_at) FROM sbx_saly_sessions WHERE account_id = ?), "
                        + "'-infinity'::timestamptz) ORDER BY occurred_at, id",
                (rs, row) -> rs.getTimestamp(1).toInstant(),
                email,
                accountId);
        Instant lockedUntil = lockedUntil(failures);
        if (lockedUntil != null && now.isBefore(lockedUntil)) {
            recordAttempt(accountId, email, "LOCKED", correlationId, now);
            audit("LOCKED", correlationId);
            long remainingMillis = Duration.between(now, lockedUntil).toMillis();
            long retryAfter = Math.max(1, (remainingMillis + 999) / 1000);
            return new SalyLoginOutcome("LOCKED", null, null, retryAfter);
        }

        // Even unknown or restricted identities incur a bcrypt verification with the same cost.
        boolean passwordMatches = encoder.matches(password, account == null ? timingHash : account.passwordHash());
        if (account == null || !passwordMatches || !"ACTIVE".equals(account.status()) || !account.portalEmpresas()) {
            recordAttempt(accountId, email, "INVALID_CREDENTIALS", correlationId, now);
            audit("INVALID_CREDENTIALS", correlationId);
            return new SalyLoginOutcome("INVALID_CREDENTIALS", null, null, 0);
        }

        byte[] bytes = new byte[32];
        random.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        Instant expiry = now.plusSeconds(absoluteTimeoutSeconds);
        int replaced = jdbc.update(
                "UPDATE sbx_saly_sessions SET revoked_at = ?, revoked_reason = 'REPLACED' "
                        + "WHERE account_id = ? AND portal = ? AND revoked_at IS NULL",
                Timestamp.from(now),
                account.id(),
                PORTAL);
        jdbc.update(
                "INSERT INTO sbx_saly_sessions "
                        + "(account_id, portal, token_hash, created_at, last_seen_at, expires_at) "
                        + "VALUES (?, ?, ?, ?, ?, ?)",
                account.id(),
                PORTAL,
                digest(token),
                Timestamp.from(now),
                Timestamp.from(now),
                Timestamp.from(expiry));
        if (replaced > 0) {
            audit("SESSION_REPLACED", correlationId);
        }
        audit("AUTHENTICATED", correlationId);
        return new SalyLoginOutcome("AUTHENTICATED", token, expiry, 0);
    }

    @Transactional
    public SalySessionOutcome session(String authorization) {
        String token = bearer(authorization);
        if (token == null) {
            return SalySessionOutcome.rejected(
                    authorization == null || authorization.isBlank() ? "MISSING" : "INVALID");
        }
        List<SalySession> rows = jdbc.query(
                "SELECT s.id, s.expires_at, s.last_seen_at, s.revoked_reason, s.revoked_at, "
                        + "a.status, a.portal_empresas, a.display_name, a.profile "
                        + "FROM sbx_saly_sessions s JOIN sbx_saly_accounts a ON a.id = s.account_id "
                        + "WHERE s.token_hash = ? AND s.portal = ?",
                (rs, row) -> new SalySession(
                        rs.getLong("id"),
                        rs.getTimestamp("expires_at").toInstant(),
                        rs.getTimestamp("last_seen_at").toInstant(),
                        rs.getString("revoked_reason"),
                        rs.getTimestamp("revoked_at") != null,
                        rs.getString("status"),
                        rs.getBoolean("portal_empresas"),
                        rs.getString("display_name"),
                        rs.getString("profile")),
                digest(token),
                PORTAL);
        if (rows.isEmpty()) {
            return SalySessionOutcome.rejected("INVALID");
        }
        SalySession session = rows.get(0);
        if (session.revoked()) {
            return SalySessionOutcome.rejected(
                    switch (session.revokedReason()) {
                        case "REPLACED" -> "REPLACED";
                        case "LOGOUT" -> "LOGGED_OUT";
                        default -> "EXPIRED";
                    });
        }
        Instant now = clock.instant();
        if (!now.isBefore(session.expiresAt())
                || now.isAfter(session.lastSeenAt().plusSeconds(idleTimeoutSeconds))
                || !"ACTIVE".equals(session.status())
                || !session.portalEmpresas()) {
            expire(session.id(), now);
            return SalySessionOutcome.rejected("EXPIRED");
        }
        jdbc.update(
                "UPDATE sbx_saly_sessions SET last_seen_at = ? WHERE id = ? AND revoked_at IS NULL",
                Timestamp.from(now),
                session.id());
        return new SalySessionOutcome(null, session.expiresAt(), session.profile(), session.displayName());
    }

    @Transactional
    public void logout(String authorization, String correlationId) {
        String token = bearer(authorization);
        if (token == null) {
            return;
        }
        List<SalySessionState> rows = jdbc.query(
                "SELECT id, revoked_at, expires_at, last_seen_at FROM sbx_saly_sessions "
                        + "WHERE token_hash = ? AND portal = ?",
                (rs, row) -> new SalySessionState(
                        rs.getLong("id"),
                        rs.getTimestamp("revoked_at") != null,
                        rs.getTimestamp("expires_at").toInstant(),
                        rs.getTimestamp("last_seen_at").toInstant()),
                digest(token),
                PORTAL);
        if (rows.isEmpty() || rows.get(0).revoked()) {
            return;
        }
        SalySessionState session = rows.get(0);
        Instant now = clock.instant();
        if (!now.isBefore(session.expiresAt())
                || now.isAfter(session.lastSeenAt().plusSeconds(idleTimeoutSeconds))) {
            expire(session.id(), now);
            return;
        }
        if (jdbc.update(
                        "UPDATE sbx_saly_sessions SET revoked_at = ?, revoked_reason = 'LOGOUT' "
                                + "WHERE id = ? AND revoked_at IS NULL",
                        Timestamp.from(now),
                        session.id())
                > 0) {
            audit("LOGOUT", correlationId);
        }
    }

    private void expire(long id, Instant now) {
        jdbc.update(
                "UPDATE sbx_saly_sessions SET revoked_at = ?, revoked_reason = 'EXPIRED' "
                        + "WHERE id = ? AND revoked_at IS NULL",
                Timestamp.from(now),
                id);
    }

    private Instant lockedUntil(List<Instant> failures) {
        int count = 0;
        Instant until = null;
        for (Instant occurredAt : failures) {
            if (until != null) {
                if (occurredAt.isBefore(until)) {
                    continue;
                }
                count = 0;
                until = null;
            }
            if (++count == maxFailures) {
                until = occurredAt.plusSeconds(lockSeconds);
            }
        }
        return until;
    }

    private void recordAttempt(Long accountId, String email, String outcome, String correlationId, Instant now) {
        jdbc.update(
                "INSERT INTO sbx_saly_login_attempts "
                        + "(account_id, normalized_email, outcome, correlation_id, occurred_at) "
                        + "VALUES (?, ?, ?, ?, ?)",
                accountId,
                email,
                outcome,
                correlationId,
                Timestamp.from(now));
    }

    private static boolean hasDefaultPasswordHash(String hash) {
        return hash != null && !hash.isBlank();
    }

    private static void audit(String event, String correlationId) {
        LOGGER.info("{{\"event\":\"{}\",\"correlation_id\":\"{}\"}}", event, correlationId);
    }

    private static String bearer(String authorization) {
        if (authorization == null || !authorization.startsWith("Bearer ")) {
            return null;
        }
        String token = authorization.substring("Bearer ".length());
        return token.isBlank() ? null : token;
    }

    private static String digest(String token) {
        try {
            return HexFormat.of()
                    .formatHex(MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("SHA-256 unavailable", exception);
        }
    }

    private record SalyAccount(
            long id, String passwordHash, String displayName, String profile, String status, boolean portalEmpresas) {}

    private record SalySession(
            long id,
            Instant expiresAt,
            Instant lastSeenAt,
            String revokedReason,
            boolean revoked,
            String status,
            boolean portalEmpresas,
            String displayName,
            String profile) {}

    private record SalySessionState(long id, boolean revoked, Instant expiresAt, Instant lastSeenAt) {}

    public record SalyLoginOutcome(String outcome, String token, Instant expiresAt, long retryAfterSeconds) {}

    public record SalySessionOutcome(String rejected, Instant expiresAt, String profile, String userDisplayName) {
        static SalySessionOutcome rejected(String reason) {
            return new SalySessionOutcome(reason, null, null, null);
        }
    }
}
