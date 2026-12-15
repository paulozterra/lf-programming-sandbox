package lf.sandbox.time.sbxsalylogin;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.enums.SecuritySchemeType;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.security.SecurityRequirement;
import io.swagger.v3.oas.annotations.security.SecurityScheme;
import java.time.Clock;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

@RestController
@SecurityScheme(name = "bearerAuth", type = SecuritySchemeType.HTTP, scheme = "bearer")
public class SbxSalyLoginController {
    private static final Logger LOGGER = LoggerFactory.getLogger(SbxSalyLoginController.class);
    private static final Pattern EMAIL_PATTERN =
            Pattern.compile("^[^@\\s.]+(?:\\.[^@\\s.]+)*@[^@\\s.]+(?:\\.[^@\\s.]+)+$");

    private final SbxSalyLoginService service;
    private final Clock clock;

    public SbxSalyLoginController(SbxSalyLoginService service, Clock clock) {
        this.service = service;
        this.clock = clock;
    }

    @Operation(
            operationId = "salyLogin",
            security = {})
    @ApiResponse(responseCode = "200", content = @Content(schema = @Schema(implementation = SalyLoginSuccess.class)))
    @ApiResponse(responseCode = "401", content = @Content(schema = @Schema(implementation = SalyLoginFailure.class)))
    @ApiResponse(responseCode = "429", content = @Content(schema = @Schema(implementation = SalyLoginFailure.class)))
    @ApiResponse(responseCode = "503", content = @Content(schema = @Schema(implementation = SalyLoginFailure.class)))
    @ApiResponse(responseCode = "500", content = @Content(schema = @Schema(implementation = SalyLoginFailure.class)))
    @PostMapping(value = "/api/saly/auth/login", consumes = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<?> login(@RequestBody(required = false) Map<String, Object> body) {
        String correlationId = UUID.randomUUID().toString();
        if (body == null
                || !(body.get("email") instanceof String email)
                || !(body.get("password") instanceof String password)
                || email.isBlank()
                || password.isEmpty()
                || email.strip().length() > 254
                || !EMAIL_PATTERN.matcher(email.strip()).matches()) {
            return loginError(401, "INVALID_CREDENTIALS", "SBX-SALY-LOGIN-E-CREDENTIALS", correlationId, 0);
        }
        try {
            var result = service.login(email, password, correlationId);
            if ("AUTHENTICATED".equals(result.outcome())) {
                return ResponseEntity.ok(new SalyLoginSuccess(
                        "AUTHENTICATED", result.token(), result.expiresAt().toString(), correlationId));
            }
            if ("LOCKED".equals(result.outcome())) {
                return loginError(429, "LOCKED", "SBX-SALY-LOGIN-E-LOCKED", correlationId, result.retryAfterSeconds());
            }
            return loginError(401, "INVALID_CREDENTIALS", "SBX-SALY-LOGIN-E-CREDENTIALS", correlationId, 0);
        } catch (DataAccessResourceFailureException exception) {
            return loginError(503, "SERVICE_UNAVAILABLE", "SBX-SALY-LOGIN-E-NETWORK", correlationId, 0);
        } catch (RuntimeException exception) {
            return loginError(500, "UNEXPECTED", "SBX-SALY-LOGIN-E-UNEXPECTED", correlationId, 0);
        }
    }

    @Operation(operationId = "salySession", security = @SecurityRequirement(name = "bearerAuth"))
    @ApiResponse(responseCode = "200", content = @Content(schema = @Schema(implementation = SalySessionSuccess.class)))
    @ApiResponse(responseCode = "401", content = @Content(schema = @Schema(implementation = SalySessionFailure.class)))
    @GetMapping("/api/saly/auth/session")
    public ResponseEntity<?> session(@RequestHeader(name = "Authorization", required = false) String authorization) {
        String correlationId = UUID.randomUUID().toString();
        try {
            var result = service.session(authorization);
            if (result.rejected() != null) {
                String traceCode = trace(correlationId, "SESSION_REJECTED");
                return ResponseEntity.status(401)
                        .body(new SalySessionFailure(result.rejected(), traceCode, correlationId));
            }
            return ResponseEntity.ok(new SalySessionSuccess(
                    result.expiresAt().toString(), "SALY_EMPRESAS", result.profile(), result.userDisplayName()));
        } catch (RuntimeException exception) {
            // Fail closed without exposing persistence details or authentication material.
            String traceCode = trace(correlationId, "SESSION_UNAVAILABLE");
            return ResponseEntity.status(401).body(new SalySessionFailure("INVALID", traceCode, correlationId));
        }
    }

    @Operation(operationId = "salyLogout", security = @SecurityRequirement(name = "bearerAuth"))
    @ApiResponse(responseCode = "204", description = "Idempotent logout", content = @Content)
    @PostMapping("/api/saly/auth/logout")
    public ResponseEntity<Void> logout(@RequestHeader(name = "Authorization", required = false) String authorization) {
        String correlationId = UUID.randomUUID().toString();
        try {
            service.logout(authorization, correlationId);
        } catch (RuntimeException exception) {
            trace(correlationId, "LOGOUT_UNAVAILABLE");
        }
        return ResponseEntity.noContent().build();
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    public ResponseEntity<?> invalidBody() {
        return loginError(
                401,
                "INVALID_CREDENTIALS",
                "SBX-SALY-LOGIN-E-CREDENTIALS",
                UUID.randomUUID().toString(),
                0);
    }

    private ResponseEntity<SalyLoginFailure> loginError(
            int status, String outcome, String errorCode, String correlationId, long retryAfterSeconds) {
        String traceCode = trace(correlationId, errorCode);
        ResponseEntity.BodyBuilder builder = ResponseEntity.status(status);
        if (status == 429) {
            builder.header(HttpHeaders.RETRY_AFTER, Long.toString(retryAfterSeconds));
        }
        return builder.body(new SalyLoginFailure(outcome, errorCode, traceCode, correlationId));
    }

    private String trace(String correlationId, String errorCode) {
        String date = LocalDate.ofInstant(clock.instant(), ZoneOffset.UTC).format(DateTimeFormatter.BASIC_ISO_DATE);
        String suffix = UUID.randomUUID().toString().substring(0, 8).toUpperCase(Locale.ROOT);
        String traceCode = "SBX-" + date + "-" + suffix;
        LOGGER.warn("trace_code={} correlation_id={} error_code={}", traceCode, correlationId, errorCode);
        return traceCode;
    }

    public record SalyLoginSuccess(
            String outcome,

            @com.fasterxml.jackson.annotation.JsonProperty("session_token")
            String sessionToken,

            @com.fasterxml.jackson.annotation.JsonProperty("expires_at")
            String expiresAt,

            @com.fasterxml.jackson.annotation.JsonProperty("correlation_id")
            String correlationId) {}

    public record SalyLoginFailure(
            String outcome,

            @com.fasterxml.jackson.annotation.JsonProperty("error_code")
            String errorCode,

            @com.fasterxml.jackson.annotation.JsonProperty("trace_code")
            String traceCode,

            @com.fasterxml.jackson.annotation.JsonProperty("correlation_id")
            String correlationId) {}

    public record SalySessionSuccess(
            @com.fasterxml.jackson.annotation.JsonProperty("expires_at")
            String expiresAt,

            String portal,
            String profile,

            @com.fasterxml.jackson.annotation.JsonProperty("user_display_name")
            String userDisplayName) {}

    public record SalySessionFailure(
            @com.fasterxml.jackson.annotation.JsonProperty("session_rejected")
            String sessionRejected,

            @com.fasterxml.jackson.annotation.JsonProperty("trace_code")
            String traceCode,

            @com.fasterxml.jackson.annotation.JsonProperty("correlation_id")
            String correlationId) {}
}
