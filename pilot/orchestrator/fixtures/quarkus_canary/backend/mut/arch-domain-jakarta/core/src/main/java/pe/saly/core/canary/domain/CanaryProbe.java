package pe.saly.core.canary.domain;

import jakarta.ws.rs.core.Response;

/** Mutante del canario: una clase de domain que usa jakarta.ws.rs (lo prohíbe la arquitectura). */
public final class CanaryProbe {

    private CanaryProbe() {}

    public static Response ok() {
        return Response.ok().build();
    }
}
