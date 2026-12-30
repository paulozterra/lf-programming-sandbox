package lf.sandbox.time.sbxsalyhome;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import lf.sandbox.time.sbxsalylogin.SbxSalyLoginService;
import lf.sandbox.time.sbxsalylogin.SbxSalyLoginService.SalySessionOutcome;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

@Service
public class SbxSalyHomeService {
    static final String ALL_COMPANIES = "all";
    private static final String PORTAL = "SALY_EMPRESAS";
    private static final String PERMISSION_APPROVALS = "approvals";
    private static final String PERMISSION_HISTORY = "history";
    private static final String ALL_SCOPE_LABEL = "Todas las empresas autorizadas";
    private static final int RECENT_OPERATIONS_MAX = 3;
    private static final Map<String, String> TASK_LABELS =
            Map.of("LOAD_REQUESTS", "Solicitudes de carga", "HR_EXCEPTIONS", "Excepciones RR.HH.");

    private final JdbcTemplate jdbc;
    private final SbxSalyLoginService sessions;

    public SbxSalyHomeService(JdbcTemplate jdbc, SbxSalyLoginService sessions) {
        this.jdbc = jdbc;
        this.sessions = sessions;
    }

    public ContextResponse context(String authorization) {
        AuthorizedSession session = authorize(authorization);
        List<Company> companies = jdbc.query(
                "SELECT c.code, c.name, k.code AS corporation_code "
                        + "FROM sbx_saly_account_companies ac "
                        + "JOIN sbx_saly_companies c ON c.id = ac.company_id "
                        + "JOIN sbx_saly_corporations k ON k.id = c.corporation_id "
                        + "WHERE ac.account_id = ? ORDER BY c.id",
                (rs, row) -> new Company(rs.getString("code"), rs.getString("corporation_code"), rs.getString("name")),
                session.accountId());
        List<Corporation> corporations = jdbc.query(
                "SELECT k.code, k.name FROM sbx_saly_corporations k WHERE EXISTS ("
                        + "SELECT 1 FROM sbx_saly_account_companies ac "
                        + "JOIN sbx_saly_companies c ON c.id = ac.company_id "
                        + "WHERE ac.account_id = ? AND c.corporation_id = k.id) ORDER BY k.id",
                (rs, row) -> new Corporation(rs.getString("code"), rs.getString("name")),
                session.accountId());
        return new ContextResponse(
                companies, corporations, permissions(session.profile()), session.profile(), session.displayName());
    }

    public HomeResponse home(String authorization, String corporation, String company) {
        AuthorizedSession session = authorize(authorization);
        if (invalidCode(corporation) || invalidCode(company)) {
            throw new ForbiddenException();
        }
        boolean allCompanies = ALL_COMPANIES.equals(company);
        List<String> scopeNames = jdbc.query(
                "SELECT c.name FROM sbx_saly_account_companies ac "
                        + "JOIN sbx_saly_companies c ON c.id = ac.company_id "
                        + "JOIN sbx_saly_corporations k ON k.id = c.corporation_id "
                        + "WHERE ac.account_id = ? AND k.code = ? AND (? OR c.code = ?)",
                (rs, row) -> rs.getString("name"),
                session.accountId(),
                corporation,
                allCompanies,
                company);
        if (scopeNames.isEmpty()) {
            throw new ForbiddenException();
        }
        String label = allCompanies ? ALL_SCOPE_LABEL : scopeNames.get(0);
        List<String> permissions = permissions(session.profile());
        List<Task> tasks = permissions.contains(PERMISSION_APPROVALS)
                ? tasks(session.accountId(), corporation, company, allCompanies)
                : null;
        List<RecentOperation> operations = permissions.contains(PERMISSION_HISTORY)
                ? recentOperations(session.accountId(), corporation, company, allCompanies)
                : null;
        return new HomeResponse(operations, new Scope(company, corporation, label), tasks);
    }

    /** A missing, blank or NUL-bearing code is an invalid request (the database cannot store NUL in text). */
    private static boolean invalidCode(String code) {
        return code == null || code.isBlank() || code.indexOf('\u0000') >= 0;
    }

    private List<String> permissions(String profile) {
        return jdbc.query(
                "SELECT permission FROM sbx_saly_profile_permissions WHERE profile = ? ORDER BY id",
                (rs, row) -> rs.getString("permission"),
                profile);
    }

    private List<Task> tasks(long accountId, String corporation, String company, boolean allCompanies) {
        return jdbc.query(
                "SELECT t.task_type, SUM(t.pending_count) AS total FROM sbx_saly_pending_tasks t "
                        + "JOIN sbx_saly_companies c ON c.id = t.company_id "
                        + "JOIN sbx_saly_corporations k ON k.id = c.corporation_id "
                        + "JOIN sbx_saly_account_companies ac ON ac.company_id = c.id AND ac.account_id = ? "
                        + "WHERE k.code = ? AND (? OR c.code = ?) AND t.pending_count > 0 "
                        + "GROUP BY t.task_type ORDER BY t.task_type DESC",
                (rs, row) -> new Task(
                        (int) rs.getLong("total"),
                        TASK_LABELS.get(rs.getString("task_type")),
                        rs.getString("task_type")),
                accountId,
                corporation,
                allCompanies,
                company);
    }

    private List<RecentOperation> recentOperations(
            long accountId, String corporation, String company, boolean allCompanies) {
        return jdbc.query(
                "SELECT c.code AS company_code, c.name AS company_name, o.label, o.operation_date, o.status "
                        + "FROM sbx_saly_operations o "
                        + "JOIN sbx_saly_companies c ON c.id = o.company_id "
                        + "JOIN sbx_saly_corporations k ON k.id = c.corporation_id "
                        + "JOIN sbx_saly_account_companies ac ON ac.company_id = c.id AND ac.account_id = ? "
                        + "WHERE k.code = ? AND (? OR c.code = ?) "
                        + "ORDER BY o.operation_date DESC, o.id DESC LIMIT " + RECENT_OPERATIONS_MAX,
                (rs, row) -> new RecentOperation(
                        rs.getString("company_code"),
                        rs.getString("company_name"),
                        rs.getString("label"),
                        rs.getDate("operation_date").toLocalDate().toString(),
                        rs.getString("status")),
                accountId,
                corporation,
                allCompanies,
                company);
    }

    private AuthorizedSession authorize(String authorization) {
        SalySessionOutcome outcome = sessions.session(authorization);
        if (outcome.rejected() != null) {
            throw new SessionRejectedException(outcome.rejected());
        }
        String token = authorization.substring("Bearer ".length());
        List<Long> accounts = jdbc.query(
                "SELECT account_id FROM sbx_saly_sessions WHERE token_hash = ? AND portal = ? AND revoked_at IS NULL",
                (rs, row) -> rs.getLong("account_id"),
                digest(token),
                PORTAL);
        if (accounts.isEmpty()) {
            throw new SessionRejectedException("INVALID");
        }
        return new AuthorizedSession(accounts.get(0), outcome.profile(), outcome.userDisplayName());
    }

    private static String digest(String token) {
        try {
            return HexFormat.of()
                    .formatHex(MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("SHA-256 unavailable", exception);
        }
    }

    private record AuthorizedSession(long accountId, String profile, String displayName) {}

    public static final class SessionRejectedException extends RuntimeException {
        private final String reason;

        SessionRejectedException(String reason) {
            super(reason, null, false, false);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public static final class ForbiddenException extends RuntimeException {
        ForbiddenException() {
            super("forbidden", null, false, false);
        }
    }

    public record Corporation(String code, String name) {}

    public record Company(
            String code, @JsonProperty("corporation_code") String corporationCode, String name) {}

    public record ContextResponse(
            List<Company> companies,
            List<Corporation> corporations,
            List<String> permissions,
            String profile,
            @JsonProperty("user_display_name") String userDisplayName) {}

    public record Scope(String company, String corporation, String label) {}

    public record Task(
            int count,
            String label,
            @JsonProperty("task_type") String taskType) {}

    public record RecentOperation(
            @JsonProperty("company_code") String companyCode,
            @JsonProperty("company_name") String companyName,
            String label,
            @JsonProperty("operation_date") String operationDate,
            String status) {}

    public record HomeResponse(
            @JsonProperty("recent_operations") List<RecentOperation> recentOperations, Scope scope, List<Task> tasks) {}
}
