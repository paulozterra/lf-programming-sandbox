# Informe del análisis (candidato simulado)

## Pedido literal

```text
modifica SBX-SALY-LOGIN
```

- Autor: paulozterra
- Issue: #1426
- Fecha: 2026-12-17T05:50:41Z
- Pantalla: SBX-SALY-LOGIN
- Modo: SIMULATED_ANALYSIS

## Reglas de la ficha

| Código | Título | Descripción |
| --- | --- | --- |
| SBX-SALY-LOGIN-R-A11Y-INTERACTION | Interacción accesible | Foco visible, uso con teclado, etiquetas en todos los controles y área táctil mínima de 44 px. |
| SBX-SALY-LOGIN-R-A11Y-NOT-COLOR-ONLY | Estados no solo por color | Errores y avisos llevan icono y texto además del color. |
| SBX-SALY-LOGIN-R-AUDIT-EVENTS | Auditoría del acceso | Ingresos exitosos, fallos, bloqueos, reemplazo de sesión y cierre de sesión se auditan en el servidor con identificador de correlación. |
| SBX-SALY-LOGIN-R-AUTH-CAPS-LOCK | Aviso de mayúsculas activadas | Mientras se escribe la contraseña con Bloq Mayús activo aparece una nota bajo el campo; desaparece al salir del campo. |
| SBX-SALY-LOGIN-R-AUTH-FIELD-VALIDATION | Validación de campos | Cada campo se valida al salir de él y al enviar. Si hay errores no se envía nada y el foco va al primer campo con error. |
| SBX-SALY-LOGIN-R-AUTH-GENERIC-FAILURE | Fallo genérico sin revelar la cuenta | Ante credenciales inválidas, cuenta inexistente, inactiva o sin permiso en el portal, se muestra el mismo mensaje y se tarda lo mismo; nunca se dice qué dato falló. |
| SBX-SALY-LOGIN-R-AUTH-IDENTITY-PER-PORTAL | Una identidad, sesiones por portal | El usuario usa el mismo correo y contraseña en todos los portales de Saly, pero cada portal tiene su propia sesión y sus propios permisos; entrar a uno no da acceso a otro. |
| SBX-SALY-LOGIN-R-AUTH-PASSWORD-MANAGERS | Compatible con gestores de contraseñas | Se permite pegar y autocompletar: el correo usa autocomplete=username y la contraseña autocomplete=current-password. |
| SBX-SALY-LOGIN-R-AUTH-PASSWORD-RUNTIME-ONLY | Contraseña solo durante el intento | La contraseña no se guarda en el navegador, registros, analítica ni grabaciones. Tras un intento fallido el campo se vacía. |
| SBX-SALY-LOGIN-R-AUTH-PASSWORD-TOGGLE | Mostrar u ocultar contraseña | Un botón con ojo alterna la contraseña entre visible y oculta, sin cambiar el valor; su etiqueta accesible cambia entre «Mostrar contraseña» y «Ocultar contraseña». |
| SBX-SALY-LOGIN-R-AUTH-SERVER-BOUNDARY | Autenticación en el servidor, cerrada ante fallos | El navegador nunca valida credenciales por sí mismo; ante cualquier falla del servicio no se concede acceso. |
| SBX-SALY-LOGIN-R-AUTH-SINGLE-FLIGHT | Un solo intento a la vez | Mientras hay un intento en curso, el botón muestra «Ingresando…», queda deshabilitado y se ignoran envíos repetidos. |
| SBX-SALY-LOGIN-R-AUTH-TIMEOUT | Tiempo máximo del intento | Si el servicio no responde en el tiempo de la política, se muestra el error de conexión y no se reintenta solo. |
| SBX-SALY-LOGIN-R-DATA-ACCOUNTS | Cuentas de Saly Empresas | Las cuentas que pueden entrar al portal viven en la base del sandbox (migraciones Flyway del mismo servicio). Cada cuenta guarda correo, perfil, estado y si tiene acceso al portal Empresas; la contraseña solo como hash. El correo es único sin distinguir mayúsculas. Cuentas inactivas, restringidas o sin acceso al portal se tratan como credenciales inválidas hacia afuera. No se toca el login B2B existente. |
| SBX-SALY-LOGIN-R-DATA-ATTEMPTS | Registro de intentos fallidos | Cada intento fallido se registra con la cuenta o el correo normalizado, la hora, el resultado y el correlation id; nunca la contraseña. El bloqueo temporal se calcula desde ese registro y sobrevive a reinicios. |
| SBX-SALY-LOGIN-R-DATA-SESSIONS | Sesiones por portal | La sesión emitida se registra (solo el hash del token, la cuenta, el portal, creación, último uso, vencimiento y revocación). Al autenticar se revoca la sesión activa anterior de la misma cuenta y portal en la misma transacción. Cerrar sesión revoca el registro; un token revocado o vencido se rechaza. |
| SBX-SALY-LOGIN-R-DESIGN-TOKENS | Solo tokens del sistema de diseño | Colores, tipografía y medidas salen de los tokens de la ficha; nada escrito a mano. |
| SBX-SALY-LOGIN-R-ERROR-SAFE-MESSAGE | Mensaje de error seguro | Cada error muestra título, mensaje y botón, más un código de referencia; nunca detalles técnicos. |
| SBX-SALY-LOGIN-R-ERROR-TRACE | Trazabilidad del error | El servidor registra cada error y genera un trace_code y un correlation_id; el cliente no registra ocurrencias. |
| SBX-SALY-LOGIN-R-INT-LOGIN-API | Servicio de inicio de sesión del sandbox | El formulario envía correo y contraseña a POST /api/saly/auth/login. En el contrato, email y password son obligatorios (schema_required); toda petición que no cumpla el esquema la responde el servidor como credenciales inválidas (401), nunca con un error de esquema (400 o 422). Con AUTHENTICATED la respuesta trae el session_token y su vencimiento; en los demás casos, el resultado, el identificador de correlación y, si falla, el código de error de la ficha y su trace_code. Campos vacíos o mal formados se tratan como credenciales inválidas. |
| SBX-SALY-LOGIN-R-INT-POST-LOGIN-ROUTE | Destino después del login | Tras autenticar se vuelve a la ruta interna pedida antes del login (?next=); si no hay o no es interna, se va a Inicio (/saly-inicio). Nunca a una ruta externa. Quien ya tiene sesión válida y entra al login va directo a Inicio. |
| SBX-SALY-LOGIN-R-INT-SESSION-ISSUE | Sesión emitida para todo el portal y cómo viaja | Con AUTHENTICATED el servidor emite la sesión del portal Empresas y devuelve su session_token. El navegador lo guarda en sessionStorage (clave sbx-saly-session-token) y lo envía en cada llamada protegida como Authorization: Bearer <token>; nunca en cookies, URL ni registros. Todas las pantallas protegidas de Saly aceptan esa misma sesión y la validan con el mismo servicio; si la rechazan, responden 401 con el motivo y el navegador borra el token y va a /saly-login. |
| SBX-SALY-LOGIN-R-LINKS-PENDING | Enlaces legales y soporte sin destino | Términos, Privacidad y Soporte no tienen destino oficial todavía: Soporte abre un aviso informativo y los legales no navegan. No se inventan direcciones. |
| SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES | Ningún tiempo fijo en el código | Duraciones, esperas, bloqueos y vencimientos se leen de parámetros centrales con unidad y valor seguro si faltan. |
| SBX-SALY-LOGIN-R-PRIVACY-NO-PII | Sin datos personales en telemetría | Analítica, registros y errores no reciben el correo ni la contraseña. |
| SBX-SALY-LOGIN-R-RECOVERY-ENTRY | Entrada a la recuperación | «¿Olvidaste tu contraseña?» lleva a /saly-recuperar, flujo aparte que no forma parte de esta ficha. |
| SBX-SALY-LOGIN-R-RESP-VIEWPORTS | Tres tamaños de pantalla | Móvil hasta 767 px (marca arriba, sin panel lateral), tableta de 768 a 1023 px y escritorio desde 1024 px (panel de marca a la izquierda y formulario a la derecha). |
| SBX-SALY-LOGIN-R-SECURITY-ANTIBOT | Protección anti-bot | Se aplica primero una verificación anti-bot invisible; solo ante riesgo se muestra un desafío. |
| SBX-SALY-LOGIN-R-SECURITY-LOCKOUT | Bloqueo temporal por intentos fallidos | Igual que en el login B2B: antes de verificar la contraseña, el servidor recorre en orden los fallos de credenciales ya guardados del correo posteriores al último ingreso exitoso, sin ventana de tiempo. Cada 5 fallos seguidos fijan un bloqueo hasta 15 minutos después del quinto; los fallos ocurridos durante un bloqueo no cuentan, y al terminar el bloqueo la cuenta vuelve a cero. Si en este momento hay un bloqueo vigente, responde 429 LOCKED sin verificar la contraseña, con el aviso de acceso limitado. Si no, verifica la contraseña y un fallo responde 401 y se guarda. Así, el quinto fallo todavía responde 401 y el bloqueo rige desde el intento siguiente. Los valores salen de la política, no del código; son provisionales (decisión del owner del 14/12/2026) y Análisis los puede cambiar después. |
| SBX-SALY-LOGIN-R-SESSION-SINGLE-PER-PORTAL | Una sesión activa por usuario y portal | Un login exitoso reemplaza, sin preguntar, la sesión anterior del mismo usuario en el mismo portal. Un intento fallido no la reemplaza. |
| SBX-SALY-LOGIN-R-THEME-RESOLUTION | Tema claro, oscuro o automático | El selector «Apariencia» ofrece Automático, Claro y Oscuro. Se aplica la preferencia guardada; si no hay, la del sistema; si tampoco, claro. |

## Etapas A1–A9

| Etapa | Estado | Significado |
| --- | --- | --- |
| A1 | VALID_OUTPUT | La entrada del pedido produjo una salida estructurada válida |
| A2 | NEED_MORE_EVIDENCE | Falta evidencia suficiente para considerar acreditada la información |
| A3 | SOURCE_READBACK_PROCESSED_UNATTESTED | Se procesó la ficha fuente, sin acreditar autoridad de producción |
| A4 | IMPACT_UNKNOWN | Modificación de una pantalla implementada: impacto proyectado sobre sus archivos atestiguados; quedan huecos solo de evidencia sin atestiguar (no autoridad ni efecto real) |
| A5 | UNRESOLVED | Las decisiones de gobierno o autoridad siguen sin resolverse |
| A6 | CANDIDATE_ONLY | Las obligaciones WHAT son candidatas, no aprobaciones productivas |
| A7 | CANDIDATE_ONLY | Los frentes y su alcance son candidatos, no autorizaciones |
| A8 | CANDIDATE_ONLY | La comprobación de cobertura permanece en estado candidato |
| A9 | SIMULATED_PACKAGE_CANDIDATE | Se produjo un paquete de implementación simulado |

## Clasificación

| Campo | Valor |
| --- | --- |
| authority_state | UNKNOWN |
| change_type | MODIFY |
| depth | L3 |
| depth_reason_predicates | ["materiality_level=HIGH"] |
| implementation_state | EXISTING |
| target_granularity | SCREEN |

## Desconocidos

- {"code": "SIMULATED_SANDBOX_ONLY_NO_PRODUCTION_AUTHORITY", "source_ref": "fixture://SBX-SALY-LOGIN"}

## Decisiones pendientes

- Ninguno consignado

## Requisitos y frentes por área

### DATA

Requisitos:

- REQ-SBX-SALY-LOGIN-R-DATA-ACCOUNTS: Las cuentas que pueden entrar al portal viven en la base del sandbox (migraciones Flyway del mismo servicio). Cada cuenta guarda correo, perfil, estado y si tiene acceso al portal Empresas; la contraseña solo como hash. El correo es único sin distinguir mayúsculas. Cuentas inactivas, restringidas o sin acceso al portal se tratan como credenciales inválidas hacia afuera. No se toca el login B2B existente.
- REQ-SBX-SALY-LOGIN-R-DATA-ATTEMPTS: Cada intento fallido se registra con la cuenta o el correo normalizado, la hora, el resultado y el correlation id; nunca la contraseña. El bloqueo temporal se calcula desde ese registro y sobrevive a reinicios.
- REQ-SBX-SALY-LOGIN-R-DATA-SESSIONS: La sesión emitida se registra (solo el hash del token, la cuenta, el portal, creación, último uso, vencimiento y revocación). Al autenticar se revoca la sesión activa anterior de la misma cuenta y portal en la misma transacción. Cerrar sesión revoca el registro; un token revocado o vencido se rechaza.

Frentes:

- F3-4a238e834eb2936f: DATA_CONTRACT (CLOSED)

### BACKEND

Requisitos:

- REQ-SBX-SALY-LOGIN-R-AUDIT-EVENTS: Ingresos exitosos, fallos, bloqueos, reemplazo de sesión y cierre de sesión se auditan en el servidor con identificador de correlación.
- REQ-SBX-SALY-LOGIN-R-AUTH-GENERIC-FAILURE: Ante credenciales inválidas, cuenta inexistente, inactiva o sin permiso en el portal, se muestra el mismo mensaje y se tarda lo mismo; nunca se dice qué dato falló.
- REQ-SBX-SALY-LOGIN-R-AUTH-IDENTITY-PER-PORTAL: El usuario usa el mismo correo y contraseña en todos los portales de Saly, pero cada portal tiene su propia sesión y sus propios permisos; entrar a uno no da acceso a otro.
- REQ-SBX-SALY-LOGIN-R-AUTH-SERVER-BOUNDARY: El navegador nunca valida credenciales por sí mismo; ante cualquier falla del servicio no se concede acceso.
- REQ-SBX-SALY-LOGIN-R-ERROR-SAFE-MESSAGE: Cada error muestra título, mensaje y botón, más un código de referencia; nunca detalles técnicos.
- REQ-SBX-SALY-LOGIN-R-ERROR-TRACE: El servidor registra cada error y genera un trace_code y un correlation_id; el cliente no registra ocurrencias.
- REQ-SBX-SALY-LOGIN-R-INT-LOGIN-API: El formulario envía correo y contraseña a POST /api/saly/auth/login. En el contrato, email y password son obligatorios (schema_required); toda petición que no cumpla el esquema la responde el servidor como credenciales inválidas (401), nunca con un error de esquema (400 o 422). Con AUTHENTICATED la respuesta trae el session_token y su vencimiento; en los demás casos, el resultado, el identificador de correlación y, si falla, el código de error de la ficha y su trace_code. Campos vacíos o mal formados se tratan como credenciales inválidas.
- REQ-SBX-SALY-LOGIN-R-INT-SESSION-ISSUE: Con AUTHENTICATED el servidor emite la sesión del portal Empresas y devuelve su session_token. El navegador lo guarda en sessionStorage (clave sbx-saly-session-token) y lo envía en cada llamada protegida como Authorization: Bearer <token>; nunca en cookies, URL ni registros. Todas las pantallas protegidas de Saly aceptan esa misma sesión y la validan con el mismo servicio; si la rechazan, responden 401 con el motivo y el navegador borra el token y va a /saly-login.
- REQ-SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES: Duraciones, esperas, bloqueos y vencimientos se leen de parámetros centrales con unidad y valor seguro si faltan.
- REQ-SBX-SALY-LOGIN-R-PRIVACY-NO-PII: Analítica, registros y errores no reciben el correo ni la contraseña.
- REQ-SBX-SALY-LOGIN-R-SECURITY-ANTIBOT: Se aplica primero una verificación anti-bot invisible; solo ante riesgo se muestra un desafío.
- REQ-SBX-SALY-LOGIN-R-SECURITY-LOCKOUT: Igual que en el login B2B: antes de verificar la contraseña, el servidor recorre en orden los fallos de credenciales ya guardados del correo posteriores al último ingreso exitoso, sin ventana de tiempo. Cada 5 fallos seguidos fijan un bloqueo hasta 15 minutos después del quinto; los fallos ocurridos durante un bloqueo no cuentan, y al terminar el bloqueo la cuenta vuelve a cero. Si en este momento hay un bloqueo vigente, responde 429 LOCKED sin verificar la contraseña, con el aviso de acceso limitado. Si no, verifica la contraseña y un fallo responde 401 y se guarda. Así, el quinto fallo todavía responde 401 y el bloqueo rige desde el intento siguiente. Los valores salen de la política, no del código; son provisionales (decisión del owner del 14/12/2026) y Análisis los puede cambiar después.
- REQ-SBX-SALY-LOGIN-R-SESSION-SINGLE-PER-PORTAL: Un login exitoso reemplaza, sin preguntar, la sesión anterior del mismo usuario en el mismo portal. Un intento fallido no la reemplaza.
- REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-RUNTIME-ONLY-BACKEND: La contraseña no se guarda en el navegador, registros, analítica ni grabaciones. Tras un intento fallido el campo se vacía.
- REQ-SBX-SALY-LOGIN-R-DATA-ACCOUNTS-BACKEND: Las cuentas que pueden entrar al portal viven en la base del sandbox (migraciones Flyway del mismo servicio). Cada cuenta guarda correo, perfil, estado y si tiene acceso al portal Empresas; la contraseña solo como hash. El correo es único sin distinguir mayúsculas. Cuentas inactivas, restringidas o sin acceso al portal se tratan como credenciales inválidas hacia afuera. No se toca el login B2B existente.
- REQ-SBX-SALY-LOGIN-R-DATA-ATTEMPTS-BACKEND: Cada intento fallido se registra con la cuenta o el correo normalizado, la hora, el resultado y el correlation id; nunca la contraseña. El bloqueo temporal se calcula desde ese registro y sobrevive a reinicios.
- REQ-SBX-SALY-LOGIN-R-DATA-SESSIONS-BACKEND: La sesión emitida se registra (solo el hash del token, la cuenta, el portal, creación, último uso, vencimiento y revocación). Al autenticar se revoca la sesión activa anterior de la misma cuenta y portal en la misma transacción. Cerrar sesión revoca el registro; un token revocado o vencido se rechaza.

Frentes:

- F3-8cfa7a4730d0b9b7: API_CONTRACT (CLOSED)

### FRONTEND

Requisitos:

- REQ-SBX-SALY-LOGIN-R-A11Y-INTERACTION: Foco visible, uso con teclado, etiquetas en todos los controles y área táctil mínima de 44 px.
- REQ-SBX-SALY-LOGIN-R-A11Y-NOT-COLOR-ONLY: Errores y avisos llevan icono y texto además del color.
- REQ-SBX-SALY-LOGIN-R-AUTH-CAPS-LOCK: Mientras se escribe la contraseña con Bloq Mayús activo aparece una nota bajo el campo; desaparece al salir del campo.
- REQ-SBX-SALY-LOGIN-R-AUTH-FIELD-VALIDATION: Cada campo se valida al salir de él y al enviar. Si hay errores no se envía nada y el foco va al primer campo con error.
- REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-MANAGERS: Se permite pegar y autocompletar: el correo usa autocomplete=username y la contraseña autocomplete=current-password.
- REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-RUNTIME-ONLY: La contraseña no se guarda en el navegador, registros, analítica ni grabaciones. Tras un intento fallido el campo se vacía.
- REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-TOGGLE: Un botón con ojo alterna la contraseña entre visible y oculta, sin cambiar el valor; su etiqueta accesible cambia entre «Mostrar contraseña» y «Ocultar contraseña».
- REQ-SBX-SALY-LOGIN-R-AUTH-SINGLE-FLIGHT: Mientras hay un intento en curso, el botón muestra «Ingresando…», queda deshabilitado y se ignoran envíos repetidos.
- REQ-SBX-SALY-LOGIN-R-AUTH-TIMEOUT: Si el servicio no responde en el tiempo de la política, se muestra el error de conexión y no se reintenta solo.
- REQ-SBX-SALY-LOGIN-R-DESIGN-TOKENS: Colores, tipografía y medidas salen de los tokens de la ficha; nada escrito a mano.
- REQ-SBX-SALY-LOGIN-R-INT-POST-LOGIN-ROUTE: Tras autenticar se vuelve a la ruta interna pedida antes del login (?next=); si no hay o no es interna, se va a Inicio (/saly-inicio). Nunca a una ruta externa. Quien ya tiene sesión válida y entra al login va directo a Inicio.
- REQ-SBX-SALY-LOGIN-R-LINKS-PENDING: Términos, Privacidad y Soporte no tienen destino oficial todavía: Soporte abre un aviso informativo y los legales no navegan. No se inventan direcciones.
- REQ-SBX-SALY-LOGIN-R-RECOVERY-ENTRY: «¿Olvidaste tu contraseña?» lleva a /saly-recuperar, flujo aparte que no forma parte de esta ficha.
- REQ-SBX-SALY-LOGIN-R-RESP-VIEWPORTS: Móvil hasta 767 px (marca arriba, sin panel lateral), tableta de 768 a 1023 px y escritorio desde 1024 px (panel de marca a la izquierda y formulario a la derecha).
- REQ-SBX-SALY-LOGIN-R-THEME-RESOLUTION: El selector «Apariencia» ofrece Automático, Claro y Oscuro. Se aplica la preferencia guardada; si no hay, la del sistema; si tampoco, claro.
- REQ-SBX-SALY-LOGIN-R-AUTH-GENERIC-FAILURE-FRONTEND: Ante credenciales inválidas, cuenta inexistente, inactiva o sin permiso en el portal, se muestra el mismo mensaje y se tarda lo mismo; nunca se dice qué dato falló.
- REQ-SBX-SALY-LOGIN-R-AUTH-SERVER-BOUNDARY-FRONTEND: El navegador nunca valida credenciales por sí mismo; ante cualquier falla del servicio no se concede acceso.
- REQ-SBX-SALY-LOGIN-R-ERROR-SAFE-MESSAGE-FRONTEND: Cada error muestra título, mensaje y botón, más un código de referencia; nunca detalles técnicos.
- REQ-SBX-SALY-LOGIN-R-ERROR-TRACE-FRONTEND: El servidor registra cada error y genera un trace_code y un correlation_id; el cliente no registra ocurrencias.
- REQ-SBX-SALY-LOGIN-R-INT-LOGIN-API-FRONTEND: El formulario envía correo y contraseña a POST /api/saly/auth/login. En el contrato, email y password son obligatorios (schema_required); toda petición que no cumpla el esquema la responde el servidor como credenciales inválidas (401), nunca con un error de esquema (400 o 422). Con AUTHENTICATED la respuesta trae el session_token y su vencimiento; en los demás casos, el resultado, el identificador de correlación y, si falla, el código de error de la ficha y su trace_code. Campos vacíos o mal formados se tratan como credenciales inválidas.
- REQ-SBX-SALY-LOGIN-R-INT-SESSION-ISSUE-FRONTEND: Con AUTHENTICATED el servidor emite la sesión del portal Empresas y devuelve su session_token. El navegador lo guarda en sessionStorage (clave sbx-saly-session-token) y lo envía en cada llamada protegida como Authorization: Bearer <token>; nunca en cookies, URL ni registros. Todas las pantallas protegidas de Saly aceptan esa misma sesión y la validan con el mismo servicio; si la rechazan, responden 401 con el motivo y el navegador borra el token y va a /saly-login.
- REQ-SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES-FRONTEND: Duraciones, esperas, bloqueos y vencimientos se leen de parámetros centrales con unidad y valor seguro si faltan.
- REQ-SBX-SALY-LOGIN-R-PRIVACY-NO-PII-FRONTEND: Analítica, registros y errores no reciben el correo ni la contraseña.

Frentes:

- F3-9e6f8c59023475f3: UI_VISUAL (CLOSED)

## Reutilización

| Requisito | Decisión | Archivos | Motivo |
| --- | --- | --- | --- |
| REQ-SBX-SALY-LOGIN-R-A11Y-INTERACTION | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-A11Y-NOT-COLOR-ONLY | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-AUDIT-EVENTS | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-AUTH-CAPS-LOCK | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-AUTH-FIELD-VALIDATION | EXTEND | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java, frontend/src/app/saly-login/page.tsx | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-AUTH-GENERIC-FAILURE | EXTEND | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java | open_audit_finding |
| REQ-SBX-SALY-LOGIN-R-AUTH-IDENTITY-PER-PORTAL | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-MANAGERS | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-RUNTIME-ONLY | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-TOGGLE | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-AUTH-SERVER-BOUNDARY | EXTEND | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java | open_audit_finding |
| REQ-SBX-SALY-LOGIN-R-AUTH-SINGLE-FLIGHT | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-AUTH-TIMEOUT | EXTEND | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java, frontend/src/lib/sbx-saly-login.ts | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-DATA-ACCOUNTS | REUSE_AS_IS | apps/time-service/src/main/resources/db/migration/V3__sbx_saly_login.sql, apps/time-service/src/main/resources/db/rollback/U3__sbx_saly_login.sql | registered_rule_content_equivalent |
| REQ-SBX-SALY-LOGIN-R-DATA-ATTEMPTS | REUSE_AS_IS | apps/time-service/src/main/resources/db/migration/V3__sbx_saly_login.sql, apps/time-service/src/main/resources/db/rollback/U3__sbx_saly_login.sql | registered_rule |
| REQ-SBX-SALY-LOGIN-R-DATA-SESSIONS | REUSE_AS_IS | apps/time-service/src/main/resources/db/migration/V3__sbx_saly_login.sql, apps/time-service/src/main/resources/db/rollback/U3__sbx_saly_login.sql | registered_rule |
| REQ-SBX-SALY-LOGIN-R-DESIGN-TOKENS | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-ERROR-SAFE-MESSAGE | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-ERROR-TRACE | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-INT-LOGIN-API | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-INT-POST-LOGIN-ROUTE | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-INT-SESSION-ISSUE | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-LINKS-PENDING | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-PRIVACY-NO-PII | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-RECOVERY-ENTRY | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-RESP-VIEWPORTS | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-SECURITY-ANTIBOT | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-SECURITY-LOCKOUT | EXTEND | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java | open_audit_finding |
| REQ-SBX-SALY-LOGIN-R-SESSION-SINGLE-PER-PORTAL | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-THEME-RESOLUTION | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-AUTH-PASSWORD-RUNTIME-ONLY-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-DATA-ACCOUNTS-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-DATA-ATTEMPTS-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-DATA-SESSIONS-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | registered_rule |
| REQ-SBX-SALY-LOGIN-R-AUTH-GENERIC-FAILURE-FRONTEND | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-AUTH-SERVER-BOUNDARY-FRONTEND | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-ERROR-SAFE-MESSAGE-FRONTEND | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-ERROR-TRACE-FRONTEND | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-INT-LOGIN-API-FRONTEND | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-INT-SESSION-ISSUE-FRONTEND | REUSE_AS_IS | frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-login/page.tsx, frontend/src/app/saly-recuperar/page.tsx, frontend/src/lib/sbx-saly-login.ts | registered_rule |
| REQ-SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES-FRONTEND | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |
| REQ-SBX-SALY-LOGIN-R-PRIVACY-NO-PII-FRONTEND | BUILD_NEW | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | REUSE_AREA_DISTINTA:BACKEND |

## Lotes en orden

| Lote | Área | Rutas a escribir | Dependencias |
| --- | --- | --- | --- |
| SOL-Cc30c7784b9bd | CONTRATO | contracts/sbx-saly-login.openapi.yaml | Ninguno consignado |
| SOL-K248c4ac37bd7 | BACKEND | apps/time-service/src/test/java/lf/sandbox/time/sbxsalylogin/SolK248c4ac37bd7CharacterizationTest.java | SOL-Cc30c7784b9bd |
| SOL-002 | BACKEND | apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java | SOL-Cc30c7784b9bd, SOL-K248c4ac37bd7 |
| SOL-K7fe1dd495c3f | FRONTEND | frontend/visible-tests/sol-k7fe1dd495c3f.json | Ninguno consignado |
| SOL-001 | FRONTEND | frontend/src/app/saly-login/page.tsx, frontend/src/lib/sbx-saly-login.ts | SOL-002, SOL-Cc30c7784b9bd, SOL-K7fe1dd495c3f |

Solo evidencia fuente; no acredita autoridad productiva.
