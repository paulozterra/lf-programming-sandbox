# Reutilizar componentes verificados
Usar los componentes citados sin modificarlos ni reimplementarlos.
Las rutas de reutilización son solo contexto protegido.
## apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java
SHA-256: aec716a5ebcaf6b451475ea50defba68b5d593bac4146bfe490eefa475d1c36a
- GET /api/saly/context
- GET /api/saly/home
- method:ErrorBody(@JsonProperty("error_code"):record
- method:SessionRejected(@JsonProperty("session_rejected"):record
- method:context(@Parameter(hidden = true):ResponseEntity<?>
- method:home(@Parameter(hidden = true):ResponseEntity<?>
- type:ErrorBody
- type:SbxSalyHomeController
- type:SessionRejected
## apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java
SHA-256: 2f65e147fc77eabf1fe035e84f3eb7d8ba1fa747a338ed520c8195d62f913e36
SHA-256 del informe T7: d460123f1cfbf45c065fc2d86f4931bb0dbd0cc57a64868eb392812455deb2f4
Cambiado por la integración atestiguada 4557c9dccf9c0b9963297aed21cef074baa846b6 (req-1673 SOL-001)
- method:Company(String code, @JsonProperty("corporation_code"):record
- method:ContextResponse(List<Company> companies, List<Corporation> corporations, List<String> permissions, String profile, @JsonProperty("user_display_name"):record
- method:Corporation(String code, String name):record
- method:HomeResponse(@JsonProperty("recent_operations"):record
- method:RecentOperation(@JsonProperty("company_code"):record
- method:Scope(String company, String corporation, String label):record
- method:Task(int count, String label, @JsonProperty("task_type"):record
- method:context(String authorization):ContextResponse
- method:home(String authorization, String corporation, String company):HomeResponse
- method:reason():String
- type:Company
- type:ContextResponse
- type:Corporation
- type:HomeResponse
- type:RecentOperation
- type:SbxSalyHomeService
- type:Scope
- type:Task
## frontend/src/app/saly-adelantos/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-adelantos
- export:SalyReferencePage
## frontend/src/app/saly-autorizaciones/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-autorizaciones
- export:SalyReferencePage
## frontend/src/app/saly-colaboradores/bajas/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-colaboradores/bajas
- export:SalyReferencePage
## frontend/src/app/saly-colaboradores/carga/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-colaboradores/carga
- export:SalyReferencePage
## frontend/src/app/saly-colaboradores/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-colaboradores
- export:SalyReferencePage
## frontend/src/app/saly-historial/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-historial
- export:SalyReferencePage
## frontend/src/app/saly-pagos/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-pagos
- export:SalyReferencePage
## frontend/src/app/saly-reportes/page.tsx
SHA-256: 37045df53a89fb462f7d4b2ecaf8c54e338cc573fbec5a675f7da8171fb3239f
- PAGE /saly-reportes
- export:SalyReferencePage
