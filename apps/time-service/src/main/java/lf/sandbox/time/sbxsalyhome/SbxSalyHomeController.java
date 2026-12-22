package lf.sandbox.time.sbxsalyhome;

import com.fasterxml.jackson.annotation.JsonProperty;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.enums.SecuritySchemeType;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.security.SecurityRequirement;
import io.swagger.v3.oas.annotations.security.SecurityScheme;
import java.net.ConnectException;
import java.sql.SQLException;
import java.sql.SQLNonTransientConnectionException;
import java.sql.SQLRecoverableException;
import java.sql.SQLTransientConnectionException;
import java.time.Clock;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import lf.sandbox.time.sbxsalyhome.SbxSalyHomeService.ContextResponse;
import lf.sandbox.time.sbxsalyhome.SbxSalyHomeService.ForbiddenException;
import lf.sandbox.time.sbxsalyhome.SbxSalyHomeService.HomeResponse;
import lf.sandbox.time.sbxsalyhome.SbxSalyHomeService.SessionRejectedException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.RecoverableDataAccessException;
import org.springframework.dao.TransientDataAccessResourceException;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.TransactionException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@SecurityScheme(name = "bearerAuth", type = SecuritySchemeType.HTTP, scheme = "bearer")
public class SbxSalyHomeController {
    private static final Logger LOGGER = LoggerFactory.getLogger(SbxSalyHomeController.class);

    private final SbxSalyHomeService service;
    private final Clock clock;

    public SbxSalyHomeController(SbxSalyHomeService service, Clock clock) {
        this.service = service;
        this.clock = clock;
    }

    @Operation(operationId = "salyContext", security = @SecurityRequirement(name = "bearerAuth"))
    @ApiResponse(responseCode = "200", content = @Content(schema = @Schema(implementation = ContextResponse.class)))
    @ApiResponse(responseCode = "401", content = @Content(schema = @Schema(implementation = SessionRejected.class)))
    @ApiResponse(responseCode = "500", content = @Content(schema = @Schema(implementation = ErrorBody.class)))
    @GetMapping("/api/saly/context")
    public ResponseEntity<?> context(
            @Parameter(hidden = true) @RequestHeader(name = "Authorization", required = false) String authorization) {
        String correlationId = UUID.randomUUID().toString();
        try {
            return ResponseEntity.ok(service.context(authorization));
        } catch (SessionRejectedException rejected) {
            return rejected(rejected, correlationId);
        } catch (RuntimeException exception) {
            return error(500, "SBX-SALY-HOME-E-UNEXPECTED", correlationId);
        }
    }

    @Operation(operationId = "salyHome", security = @SecurityRequirement(name = "bearerAuth"))
    @ApiResponse(responseCode = "200", content = @Content(schema = @Schema(implementation = HomeResponse.class)))
    @ApiResponse(responseCode = "401", content = @Content(schema = @Schema(implementation = SessionRejected.class)))
    @ApiResponse(responseCode = "403", content = @Content(schema = @Schema(implementation = ErrorBody.class)))
    @ApiResponse(responseCode = "500", content = @Content(schema = @Schema(implementation = ErrorBody.class)))
    @ApiResponse(responseCode = "503", content = @Content(schema = @Schema(implementation = ErrorBody.class)))
    @GetMapping("/api/saly/home")
    public ResponseEntity<?> home(
            @Parameter(hidden = true) @RequestHeader(name = "Authorization", required = false) String authorization,
            @Parameter(required = true) @RequestParam(name = "corporation", required = false) String corporation,
            @Parameter(required = true) @RequestParam(name = "company", required = false) String company) {
        String correlationId = UUID.randomUUID().toString();
        try {
            return ResponseEntity.ok(service.home(authorization, corporation, company));
        } catch (SessionRejectedException rejected) {
            return rejected(rejected, correlationId);
        } catch (ForbiddenException forbidden) {
            // The contract declares neither 400 nor 422: an invalid or unauthorized request is a 403.
            return error(403, "SBX-SALY-HOME-E-FORBIDDEN", correlationId);
        } catch (RuntimeException exception) {
            if (databaseUnavailable(exception)) {
                return error(503, "SBX-SALY-HOME-E-LOAD", correlationId);
            }
            return error(500, "SBX-SALY-HOME-E-UNEXPECTED", correlationId);
        }
    }

    /** The failure, or any of its causes, is a connection or transaction failure of the database. */
    static boolean databaseUnavailable(Throwable failure) {
        Set<Throwable> seen = Collections.newSetFromMap(new IdentityHashMap<>());
        for (Throwable current = failure; current != null && seen.add(current); current = current.getCause()) {
            if (current instanceof DataAccessResourceFailureException
                    || current instanceof TransientDataAccessResourceException
                    || current instanceof RecoverableDataAccessException
                    || current instanceof TransactionException
                    || current instanceof SQLTransientConnectionException
                    || current instanceof SQLRecoverableException
                    || current instanceof SQLNonTransientConnectionException
                    || current instanceof ConnectException) {
                return true;
            }
            if (current instanceof SQLException sql && connectionState(sql.getSQLState())) {
                return true;
            }
        }
        return false;
    }

    private static boolean connectionState(String sqlState) {
        // 08xxx: connection exception; 57P01-57P03: the server is shutting down or cannot accept connections.
        return sqlState != null
                && (sqlState.startsWith("08")
                        || "57P01".equals(sqlState)
                        || "57P02".equals(sqlState)
                        || "57P03".equals(sqlState));
    }

    private ResponseEntity<SessionRejected> rejected(SessionRejectedException rejected, String correlationId) {
        String traceCode = trace(correlationId, "SBX-SALY-HOME-E-SESSION-EXPIRED");
        return ResponseEntity.status(401).body(new SessionRejected(rejected.reason(), traceCode, correlationId));
    }

    private ResponseEntity<ErrorBody> error(int status, String errorCode, String correlationId) {
        return ResponseEntity.status(status)
                .body(new ErrorBody(errorCode, trace(correlationId, errorCode), correlationId));
    }

    private String trace(String correlationId, String errorCode) {
        String date = LocalDate.ofInstant(clock.instant(), ZoneOffset.UTC).format(DateTimeFormatter.BASIC_ISO_DATE);
        String suffix = UUID.randomUUID().toString().substring(0, 8).toUpperCase(Locale.ROOT);
        String traceCode = "SBX-" + date + "-" + suffix;
        LOGGER.warn("trace_code={} correlation_id={} error_code={}", traceCode, correlationId, errorCode);
        return traceCode;
    }

    public record SessionRejected(
            @JsonProperty("session_rejected") String sessionRejected,
            @JsonProperty("trace_code") String traceCode,
            @JsonProperty("correlation_id") String correlationId) {}

    public record ErrorBody(
            @JsonProperty("error_code") String errorCode,
            @JsonProperty("trace_code") String traceCode,
            @JsonProperty("correlation_id") String correlationId) {}
}
