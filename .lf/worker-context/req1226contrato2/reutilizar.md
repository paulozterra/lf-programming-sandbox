# Reutilizar componentes verificados
Usar los componentes citados sin modificarlos ni reimplementarlos.
Las rutas de reutilización son solo contexto protegido.
## apps/time-service/src/main/java/lf/sandbox/time/auth/AuthController.java
SHA-256: 23407d645a3b03b8dc87d36aaa09c99f855978e3c60ee35788000814c4a2a1f1
- GET /api/auth/session
- POST /api/auth/login
- POST /api/auth/logout
- method:B2bLoginFailure(String outcome, String correlation_id, String error_code):record
- method:B2bLoginResponse(String outcome, String correlation_id, String token):record
- method:LoginResponse(String token, String expiresAt):record
- method:SessionResponse(String username):record
- method:invalidLoginBody():ResponseEntity<Map<String, String>>
- method:login(@RequestBody(required = false):ResponseEntity<?>
- method:logout(@RequestHeader(name = "Authorization", required = false):ResponseEntity<?>
- method:session(@RequestHeader(name = "Authorization", required = false):ResponseEntity<?>
- method:setPersisted(SbxB2bLoginService service):void
- type:AuthController
- type:B2bLoginFailure
- type:B2bLoginResponse
- type:LoginResponse
- type:SessionResponse
## apps/time-service/src/main/java/lf/sandbox/time/sbxb2blogin/SbxB2bLoginService.java
SHA-256: fdeece275923cf5f7a6fac950c37105cebd00593ec0908979166ce8ace5e13da
- method:B2bOutcome(String outcome, String token):record
- method:authenticateB2b(String email, String password, String correlationId):B2bOutcome
- method:checkB2bSession(String authorization):Optional<String>
- method:revokeB2bSession(String authorization):boolean
- method:seedDemoAccounts():void
- type:B2bOutcome
- type:SbxB2bLoginService
## frontend/src/app/home/page.tsx
SHA-256: 480e3ed5e6c7c8634984890de54ba144021a5267707d7a96d368154658a58d9c
- PAGE /home
- export:HomePage
## frontend/src/app/sbx-b2b-login/page.tsx
SHA-256: d1b81dd57959aaae70994894c9e628cabc31b667b65be756a874d71d1e12e0a2
- PAGE /sbx-b2b-login
- export:SbxB2bLoginPage
## frontend/src/app/sbx-rem-list/page.tsx
SHA-256: 86ad1e64a4fcc973c98a7643c6d627ad43795c3f1f37353ce674eca388d9a27a
- PAGE /sbx-rem-list
- export:SbxRemListPage
## frontend/src/lib/sbx-b2b-login.ts
SHA-256: fe84de95f69d69404abd9bca24bbf058f9ef3f9a922247d24bd52478176cad0a
- export:ErrorCode
- export:HOME_ROUTE
- export:LOGIN_ROUTE
- export:REMINDERS_ROUTE
- export:Result
- export:SESSION_KEY
- export:authenticate
- export:errorCatalog
- export:returnPath
- export:sessionIsValid
- export:tokens
## frontend/src/lib/sbx-rem-list.ts
SHA-256: 7da9814a82e2ad124b938c7fd28db9159f2e93ea84eb4f90dc72d8e747a4ca78
- export:Reminder
- export:ReminderPriority
- export:listReminders
