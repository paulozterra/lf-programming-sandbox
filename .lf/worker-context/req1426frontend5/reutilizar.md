# Reutilizar componentes verificados
Usar los componentes citados sin modificarlos ni reimplementarlos.
Las rutas de reutilización son solo contexto protegido.
## apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java
SHA-256: c6af6dd10899a11a4cec8e4af3af3a2928109857a5a66ca06bee9dbc6921cacb
SHA-256 del informe T7: 0262316f1310ad4b9550c3d0f73db89f1ba84da56d406c4dd6e04edee38ddcaa
Cambiado por la integración atestiguada d7e52f940ad29e2c2f75d13c3d5d16b0f8a50a6c (req-1426 SOL-002)
- GET /api/saly/auth/session
- POST /api/saly/auth/login
- POST /api/saly/auth/logout
- method:SalyLoginFailure(String outcome, @com.fasterxml.jackson.annotation.JsonProperty("error_code"):record
- method:SalyLoginSuccess(String outcome, @com.fasterxml.jackson.annotation.JsonProperty("session_token"):record
- method:SalySessionFailure(@com.fasterxml.jackson.annotation.JsonProperty("session_rejected"):record
- method:SalySessionSuccess(@com.fasterxml.jackson.annotation.JsonProperty("expires_at"):record
- method:invalidBody():ResponseEntity<?>
- method:login(@RequestBody(required = false):ResponseEntity<?>
- method:logout(@RequestHeader(name = "Authorization", required = false):ResponseEntity<Void>
- method:session(@RequestHeader(name = "Authorization", required = false):ResponseEntity<?>
- type:SalyLoginFailure
- type:SalyLoginSuccess
- type:SalySessionFailure
- type:SalySessionSuccess
- type:SbxSalyLoginController
## apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java
SHA-256: 701b5c1466a12d9a859ded48c3cf386761dfb920f6b444c75c0a0b60e572e0fe
SHA-256 del informe T7: 725a529ffbed2f1f680ca8e4f675f899fd11cbb9eaddc18bbaed2ffaaef35a16
Cambiado por la integración atestiguada d7e52f940ad29e2c2f75d13c3d5d16b0f8a50a6c (req-1426 SOL-002)
- method:SalyLoginOutcome(String outcome, String token, Instant expiresAt, long retryAfterSeconds):record
- method:SalySessionOutcome(String rejected, Instant expiresAt, String profile, String userDisplayName):record
- method:login(String suppliedEmail, String password, String correlationId):SalyLoginOutcome
- method:logout(String authorization, String correlationId):void
- method:prepareDemoAccounts():void
- method:session(String authorization):SalySessionOutcome
- type:SalyLoginOutcome
- type:SalySessionOutcome
- type:SbxSalyLoginService
## frontend/src/app/saly-inicio/page.tsx
SHA-256: 49036e5b43f084b075b2733d2165bd9347f90b5ffddb33a8bae229da13c5d34d
- PAGE /saly-inicio
- export:SalyStartPage
## frontend/src/app/saly-recuperar/page.tsx
SHA-256: a66c75fcbf98089c85e1d616a6be357b7fc9ff76f6ecb9238f92c822f489f424
- PAGE /saly-recuperar
- export:SalyRecoveryReferencePage
