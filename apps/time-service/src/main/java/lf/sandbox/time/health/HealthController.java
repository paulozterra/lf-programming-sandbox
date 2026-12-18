package lf.sandbox.time.health;

import io.swagger.v3.oas.annotations.Hidden;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * CHG-1102: liveness for the deployment health check (profile deploy, health_path /health).
 *
 * <p>Answers only that the process serves HTTP: no data, no version, no database or AWS
 * dependency. Hidden from the OpenAPI document, so the published contract does not change.
 */
@Hidden
@RestController
public class HealthController {

    @GetMapping("/health")
    public HealthResponse health() {
        return new HealthResponse("UP");
    }

    public record HealthResponse(String status) {}
}
