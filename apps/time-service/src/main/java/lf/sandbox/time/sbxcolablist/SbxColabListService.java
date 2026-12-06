package lf.sandbox.time.sbxcolablist;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.math.RoundingMode;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;
import lf.sandbox.time.sbxb2blogin.SbxB2bLoginService;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class SbxColabListService {
    private final JdbcTemplate jdbc;
    private final SbxB2bLoginService sessions;

    public SbxColabListService(JdbcTemplate jdbc, SbxB2bLoginService sessions) {
        this.jdbc = jdbc;
        this.sessions = sessions;
    }

    @Transactional
    public CollaboratorListResponse listCollaborators(String authorization) {
        long companyId = requireCompanyId(authorization);
        List<CollaboratorResponse> items = jdbc.query(
                "SELECT id, document_number, full_name, status, monthly_salary FROM sbx_collaborators "
                        + "WHERE company_id = ? ORDER BY full_name ASC, id ASC",
                SbxColabListService::toResponse,
                companyId);
        return new CollaboratorListResponse(items);
    }

    @Transactional(noRollbackFor = NotFoundException.class)
    public CollaboratorResponse getCollaborator(String authorization, String id) {
        long companyId = requireCompanyId(authorization);
        final long collaboratorId;
        try {
            collaboratorId = Long.parseLong(id);
        } catch (NumberFormatException exception) {
            throw new NotFoundException();
        }
        List<CollaboratorResponse> items = jdbc.query(
                "SELECT id, document_number, full_name, status, monthly_salary FROM sbx_collaborators "
                        + "WHERE company_id = ? AND id = ?",
                SbxColabListService::toResponse,
                companyId,
                collaboratorId);
        if (items.isEmpty()) {
            throw new NotFoundException();
        }
        return items.get(0);
    }

    private long requireCompanyId(String authorization) {
        String email = sessions.checkB2bSession(authorization).orElseThrow(UnauthenticatedException::new);
        List<Long> companyIds = jdbc.query(
                "SELECT c.id FROM sbx_b2b_accounts a JOIN sbx_companies c ON a.company_code = c.code "
                        + "WHERE a.email = ? AND a.status = 'ACTIVE'",
                (rs, row) -> rs.getLong(1),
                email);
        if (companyIds.size() != 1) {
            throw new UnauthenticatedException();
        }
        return companyIds.get(0);
    }

    private static CollaboratorResponse toResponse(ResultSet rs, int row) throws SQLException {
        String amount = rs.getBigDecimal("monthly_salary")
                .setScale(2, RoundingMode.UNNECESSARY)
                .toPlainString();
        return new CollaboratorResponse(
                rs.getLong("id"),
                rs.getString("document_number"),
                rs.getString("full_name"),
                rs.getString("status"),
                new MonthlySalaryResponse(amount, "PEN"));
    }

    public record CollaboratorListResponse(List<CollaboratorResponse> items) {}

    public record CollaboratorResponse(
            long id,
            @JsonProperty("document_number") String documentNumber,
            @JsonProperty("full_name") String fullName,
            String status,
            @JsonProperty("monthly_salary") MonthlySalaryResponse monthlySalary) {}

    public record MonthlySalaryResponse(String amount, String currency) {}

    public static final class UnauthenticatedException extends RuntimeException {}

    public static final class NotFoundException extends RuntimeException {}
}
