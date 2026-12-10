package lf.sandbox.time.auth;

import java.security.SecureRandom;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Base64;
import java.util.HashMap;
import java.util.Map;
import java.util.Optional;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Service;

@Service
public class AuthService {

    private static final int TOKEN_BYTES = 32;

    private final AuthUser user;
    private final BCryptPasswordEncoder passwordEncoder;
    private final Clock clock;
    private final int maxFailedAttempts;
    private final int lockMinutes;
    private final int sessionMinutes;
    private final SecureRandom random = new SecureRandom();
    private final Map<String, Session> sessions = new HashMap<>();

    private int consecutiveFailures;
    private Instant lockedUntil;

    public AuthService(
            AuthUser user,
            BCryptPasswordEncoder passwordEncoder,
            Clock clock,
            @Value("${app.auth.failed-attempts:5}") int maxFailedAttempts,
            @Value("${app.auth.lock-minutes:15}") int lockMinutes,
            @Value("${app.auth.session-minutes:30}") int sessionMinutes) {
        if (maxFailedAttempts <= 0 || lockMinutes <= 0 || sessionMinutes <= 0) {
            throw new IllegalArgumentException("Invalid authentication policy");
        }
        this.user = user;
        this.passwordEncoder = passwordEncoder;
        this.clock = clock;
        this.maxFailedAttempts = maxFailedAttempts;
        this.lockMinutes = lockMinutes;
        this.sessionMinutes = sessionMinutes;
    }

    public synchronized Optional<LoginResult> login(String username, String password) {
        if (password == null || password.isBlank()) {
            return Optional.empty();
        }
        return loginWithOutcome(username, password).login();
    }

    public synchronized LoginAttempt loginWithOutcome(String username, String password) {
        if (username == null || username.isBlank() || password == null || password.isEmpty()) {
            return new LoginAttempt(Optional.empty(), 0);
        }

        Instant now = clock.instant();
        boolean valid = passwordEncoder.matches(password, user.passwordBcrypt());
        if (!user.username().equals(username)) {
            return new LoginAttempt(Optional.empty(), 0);
        }
        if (lockedUntil != null) {
            if (now.isBefore(lockedUntil)) {
                long seconds = Math.max(1, (Duration.between(now, lockedUntil).toMillis() + 999) / 1000);
                return new LoginAttempt(Optional.empty(), seconds);
            }
            lockedUntil = null;
            consecutiveFailures = 0;
        }

        if (!valid) {
            consecutiveFailures++;
            if (consecutiveFailures >= maxFailedAttempts) {
                lockedUntil = now.plus(lockMinutes, ChronoUnit.MINUTES);
            }
            return new LoginAttempt(Optional.empty(), 0);
        }

        consecutiveFailures = 0;
        byte[] randomBytes = new byte[TOKEN_BYTES];
        random.nextBytes(randomBytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(randomBytes);
        Instant expiresAt = now.plus(sessionMinutes, ChronoUnit.MINUTES);
        sessions.put(token, new Session(user.username(), expiresAt));
        return new LoginAttempt(Optional.of(new LoginResult(token, expiresAt)), 0);
    }

    public synchronized Optional<String> session(String authorization) {
        if (authorization == null || !authorization.startsWith("Bearer ")) {
            return Optional.empty();
        }
        String token = authorization.substring("Bearer ".length());
        if (token.isBlank()) {
            return Optional.empty();
        }

        Session stored = sessions.get(token);
        if (stored == null) {
            return Optional.empty();
        }
        if (!clock.instant().isBefore(stored.expiresAt())) {
            sessions.remove(token);
            return Optional.empty();
        }
        return Optional.of(stored.username());
    }

    public record LoginAttempt(Optional<LoginResult> login, long retryAfterSeconds) {}

    public record LoginResult(String token, Instant expiresAt) {}

    private record Session(String username, Instant expiresAt) {}
}
