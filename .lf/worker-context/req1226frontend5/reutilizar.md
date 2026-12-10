# Reutilizar componentes verificados
Usar los componentes citados sin modificarlos ni reimplementarlos.
Las rutas de reutilización son solo contexto protegido.
## apps/time-service/src/main/java/lf/sandbox/time/auth/AuthController.java
SHA-256: b1605cf98e2ab40334bd0062a153b689f6e18cf46fa9a91190f3eb4bd7fa9b66
SHA-256 del informe T7: 23407d645a3b03b8dc87d36aaa09c99f855978e3c60ee35788000814c4a2a1f1
Cambiado por la integración atestiguada 5b28cc55b4c5380340a6515489325423c2640f10 (req-1226 SOL-002)
- GET /api/auth/session
- POST /api/auth/login
- POST /api/auth/logout
- method:B2bLoginFailure(String outcome, String correlation_id, String error_code, String trace_code):record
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
## frontend/src/app/home/page.tsx
SHA-256: 480e3ed5e6c7c8634984890de54ba144021a5267707d7a96d368154658a58d9c
- PAGE /home
- export:HomePage
## frontend/src/lib/sbx-rem-list.ts
SHA-256: 7da9814a82e2ad124b938c7fd28db9159f2e93ea84eb4f90dc72d8e747a4ca78
- export:Reminder
- export:ReminderPriority
- export:listReminders
