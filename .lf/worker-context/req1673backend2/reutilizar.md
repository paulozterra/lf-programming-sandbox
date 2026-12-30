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
