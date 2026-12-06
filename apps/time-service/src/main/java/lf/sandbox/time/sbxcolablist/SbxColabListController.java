package lf.sandbox.time.sbxcolablist;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.enums.SecuritySchemeType;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.security.SecurityRequirement;
import io.swagger.v3.oas.annotations.security.SecurityScheme;
import lf.sandbox.time.sbxcolablist.SbxColabListService.CollaboratorListResponse;
import lf.sandbox.time.sbxcolablist.SbxColabListService.CollaboratorResponse;
import lf.sandbox.time.sbxcolablist.SbxColabListService.NotFoundException;
import lf.sandbox.time.sbxcolablist.SbxColabListService.UnauthenticatedException;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

@RestController
@SecurityScheme(name = "bearerAuth", type = SecuritySchemeType.HTTP, scheme = "bearer")
public class SbxColabListController {
    private final SbxColabListService service;

    public SbxColabListController(SbxColabListService service) {
        this.service = service;
    }

    @Operation(operationId = "listCollaborators", security = @SecurityRequirement(name = "bearerAuth"))
    @GetMapping("/api/v1/collaborators")
    public CollaboratorListResponse listCollaborators(
            @Parameter(hidden = true) @RequestHeader(name = "Authorization", required = false) String authorization) {
        return service.listCollaborators(authorization);
    }

    @Operation(operationId = "getCollaborator", security = @SecurityRequirement(name = "bearerAuth"))
    @GetMapping("/api/v1/collaborators/{id}")
    public CollaboratorResponse getCollaborator(
            @Parameter(hidden = true) @RequestHeader(name = "Authorization", required = false) String authorization,
            @Parameter(schema = @Schema(type = "integer", format = "int64")) @PathVariable("id") String id) {
        return service.getCollaborator(authorization, id);
    }

    @ExceptionHandler(UnauthenticatedException.class)
    public ResponseEntity<ProblemResponse> unauthenticated() {
        return problem(HttpStatus.UNAUTHORIZED, "SBX-COLAB-E-UNAUTHENTICATED");
    }

    @ExceptionHandler(NotFoundException.class)
    public ResponseEntity<ProblemResponse> notFound() {
        return problem(HttpStatus.NOT_FOUND, "SBX-COLAB-E-NOT-FOUND");
    }

    private static ResponseEntity<ProblemResponse> problem(HttpStatus status, String code) {
        return ResponseEntity.status(status)
                .contentType(MediaType.APPLICATION_PROBLEM_JSON)
                .body(new ProblemResponse("about:blank", status.getReasonPhrase(), status.value(), code));
    }

    public record ProblemResponse(String type, String title, int status, String code) {}
}
