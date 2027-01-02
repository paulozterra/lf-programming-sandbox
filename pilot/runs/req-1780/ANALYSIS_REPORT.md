# Informe del análisis (candidato simulado)

## Pedido literal

```text
modifica SBX-SALY-HOME
```

- Autor: paulozterra
- Issue: #1780
- Fecha: 2027-01-02T17:37:40Z
- Pantalla: SBX-SALY-HOME
- Modo: SIMULATED_ANALYSIS

## Reglas de la ficha

| Código | Título | Descripción |
| --- | --- | --- |
| SBX-SALY-HOME-R-A11Y-INTERACTION | Interacción accesible | Foco visible, teclado, etiquetas, área táctil de 44 px en móvil (en tableta y escritorio, la del prototipo); al navegar el foco va al título de la página. |
| SBX-SALY-HOME-R-ATTENTION-SECTION | Sección «Requieren atención» | Si el usuario puede consultar autorizaciones, se listan los pendientes del alcance sumados por tipo, con su cantidad. Con permiso de revisión se describe la acción; sin él se aclara que es solo seguimiento. Cada tarjeta y el enlace «Ver autorizaciones» llevan a Autorizaciones. En tableta y móvil es un panel plegable que empieza abierto y su encabezado muestra la suma de pendientes si cargó, hay permiso y es mayor que cero. |
| SBX-SALY-HOME-R-CONTEXT-SELECTION | Selección de corporación y empresa | Desde 901 px la barra superior tiene dos selectores: Corporación y Empresa; hasta 900 px, un botón en una segunda fila abre «Seleccionar contexto» y nada se aplica hasta «Aplicar selección». Solo listan lo autorizado; Empresa incluye «Todas las empresas». Al cambiar, se descartan los datos del alcance anterior, se recalcula el menú y se vuelve a Inicio. |
| SBX-SALY-HOME-R-DATA-PORTAL-SEED | Datos del portal para el sandbox | Corporaciones, empresas, permisos por cuenta y empresa, pendientes y operaciones recientes viven en tablas del sandbox con datos ficticios (los de test_data). Inicio solo lee; no hay operaciones reales. |
| SBX-SALY-HOME-R-DESIGN-TOKENS | Solo tokens | Tipografía, colores y medidas por tokens. |
| SBX-SALY-HOME-R-ERROR-SAFE-MESSAGE | Mensaje de error seguro | Los errores muestran título, mensaje, botón y código de referencia; nunca detalles técnicos. |
| SBX-SALY-HOME-R-HOME-OPERATIONAL | Inicio operativo | Inicio muestra lo que requiere atención y accesos a operaciones; no muestra indicadores, montos, saldos ni gráficos sin fuente definida. Lo que solo está en el prototipo (notificaciones, etiqueta «Nuevo», tarjeta de novedad, avisos emergentes, detalle de una operación, «Vista de demostración» y su pie) no se construye ni se examina. |
| SBX-SALY-HOME-R-INT-CONTEXT-API | Contexto autorizado del usuario | Después de validar la sesión se pide GET /api/saly/context con el token: nombre y perfil del usuario, corporaciones y empresas autorizadas, y permisos efectivos. El servidor decide; el navegador no amplía permisos. |
| SBX-SALY-HOME-R-INT-HOME-API | Datos de Inicio por alcance | Pendientes y operaciones recientes se piden a GET /api/saly/home?corporation=<código>&company=<código o all> con el token. El servidor valida el alcance: si no está autorizado responde 403. Los pendientes vienen sumados por tipo; sin permiso approvals el campo tasks viene null. Las operaciones vienen ya ordenadas de la más nueva a la más antigua, máximo 3; sin permiso history el campo recent_operations viene null. |
| SBX-SALY-HOME-R-INT-SESSION-REQUIRED | Inicio exige la sesión del login de Saly | Inicio solo se muestra con una sesión válida emitida por el login de Saly (SBX-SALY-LOGIN-R-INT-SESSION-ISSUE). Al entrar lee el token de sessionStorage (sbx-saly-session-token) y lo envía como Authorization: Bearer <token> en cada llamada. Sin token, va directo a /saly-login. Si una llamada responde 401, borra el token y muestra el aviso que corresponde al motivo: MISSING, INVALID, EXPIRED, REPLACED o LOGGED_OUT muestran SBX-SALY-HOME-E-SESSION-EXPIRED. No se muestran datos antes de validar la sesión. |
| SBX-SALY-HOME-R-LOGOUT | Cerrar sesión | Desde «Mi perfil», «Cerrar sesión» invalida en el servidor con la operación del login que el Home reutiliza (POST /api/saly/auth/logout) solo la sesión del portal actual y lleva a /saly-login. «Cerrar todas las sesiones» y «Cambiar contraseña» se muestran como vista de referencia. |
| SBX-SALY-HOME-R-MAKER-CHECKER | Preparar y autorizar | Quien prepara (MAKER) ejecuta las operaciones autorizadas; quien autoriza (CHECKER) aprueba solo cuando el contrato de la operación lo exige. Los perfiles de esta ficha son datos de prueba. |
| SBX-SALY-HOME-R-NAV-BY-PERMISSION | Menú lateral según permisos | El menú muestra, en este orden y solo si el usuario tiene permiso: Inicio, Colaboradores, Gestión de adelantos, Autorizaciones, Pagos y conciliación, Reportes. El ítem actual queda marcado. |
| SBX-SALY-HOME-R-PLACEHOLDER-MODULES | Módulos no construidos | Los destinos del menú y de los accesos que aún no existen muestran una página «Vista de referencia» con un enlace según la sesión: con sesión, «Ir a Inicio»; sin sesión, «Volver al inicio de sesión». Nunca enlazan a la misma página y no ejecutan operaciones. |
| SBX-SALY-HOME-R-QUICK-ACCESS | Accesos rápidos | Se muestran como tarjetas solo las funciones habilitadas: Colaboradores, Nueva carga, Bajas, Autorizaciones, Pagos, Reportes. En móvil, con más de 4 habilitados, se ven los 4 primeros y «Ver todos los accesos». |
| SBX-SALY-HOME-R-RECENT-OPERATIONS | Operaciones recientes | Con permiso de historial se muestra una tabla de las 3 operaciones más recientes del alcance, de la más nueva a la más antigua, con Empresa, Operación, Fecha y Estado, y el enlace «Ver historial». En tableta y móvil es un panel plegable: abierto en tableta, cerrado en móvil. |
| SBX-SALY-HOME-R-RESP-VIEWPORTS | Tamaños de pantalla | Móvil hasta 767 px, tableta de 768 a 1023 px y escritorio desde 1024 px (los mismos del login). Hasta 900 px el menú es un cajón; en móvil la tabla de operaciones se muestra como lista con etiquetas. |
| SBX-SALY-HOME-R-SECTION-STATES | Carga, error y vacío por sección | Cada sección muestra «Consultando…» mientras carga; si falla, un aviso de error con «Reintentar» (un error nunca se muestra como cero); si no hay datos, un mensaje de vacío. |
| SBX-SALY-HOME-R-SIDEBAR-COLLAPSE | Menú contraíble | En escritorio el menú se puede contraer y expandir y la preferencia se recuerda. En pantallas de hasta 900 px el menú se abre como cajón con un botón y se cierra con Escape o tocando fuera. |
| SBX-SALY-HOME-R-SUPPORT-PENDING | Soporte sin canal oficial | «Contáctenos» abre un aviso: el canal oficial de soporte todavía no está definido y no se envía ningún dato. En móvil, el botón fijo «Soporte por WhatsApp» abre el mismo aviso. |
| SBX-SALY-HOME-R-THEME-RESOLUTION | Tema claro, oscuro o automático | Selector de tema (Automático, Claro, Oscuro) en la barra superior desde 768 px y en «Mi perfil» en todos los tamaños, sincronizados; preferencia guardada, luego sistema, luego claro. |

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

- {"code": "SIMULATED_SANDBOX_ONLY_NO_PRODUCTION_AUTHORITY", "source_ref": "fixture://SBX-SALY-HOME"}

## Decisiones pendientes

- Ninguno consignado

## Requisitos y frentes por área

### DATA

Requisitos:

- REQ-SBX-SALY-HOME-R-DATA-PORTAL-SEED: Corporaciones, empresas, permisos por cuenta y empresa, pendientes y operaciones recientes viven en tablas del sandbox con datos ficticios (los de test_data). Inicio solo lee; no hay operaciones reales.

Frentes:

- F3-78e99ea190b21b62: DATA_CONTRACT (CLOSED)

### BACKEND

Requisitos:

- REQ-SBX-SALY-HOME-R-ERROR-SAFE-MESSAGE: Los errores muestran título, mensaje, botón y código de referencia; nunca detalles técnicos.
- REQ-SBX-SALY-HOME-R-INT-CONTEXT-API: Después de validar la sesión se pide GET /api/saly/context con el token: nombre y perfil del usuario, corporaciones y empresas autorizadas, y permisos efectivos. El servidor decide; el navegador no amplía permisos.
- REQ-SBX-SALY-HOME-R-INT-HOME-API: Pendientes y operaciones recientes se piden a GET /api/saly/home?corporation=<código>&company=<código o all> con el token. El servidor valida el alcance: si no está autorizado responde 403. Los pendientes vienen sumados por tipo; sin permiso approvals el campo tasks viene null. Las operaciones vienen ya ordenadas de la más nueva a la más antigua, máximo 3; sin permiso history el campo recent_operations viene null.
- REQ-SBX-SALY-HOME-R-INT-SESSION-REQUIRED: Inicio solo se muestra con una sesión válida emitida por el login de Saly (SBX-SALY-LOGIN-R-INT-SESSION-ISSUE). Al entrar lee el token de sessionStorage (sbx-saly-session-token) y lo envía como Authorization: Bearer <token> en cada llamada. Sin token, va directo a /saly-login. Si una llamada responde 401, borra el token y muestra el aviso que corresponde al motivo: MISSING, INVALID, EXPIRED, REPLACED o LOGGED_OUT muestran SBX-SALY-HOME-E-SESSION-EXPIRED. No se muestran datos antes de validar la sesión.
- REQ-SBX-SALY-HOME-R-MAKER-CHECKER: Quien prepara (MAKER) ejecuta las operaciones autorizadas; quien autoriza (CHECKER) aprueba solo cuando el contrato de la operación lo exige. Los perfiles de esta ficha son datos de prueba.
- REQ-SBX-SALY-HOME-R-NAV-BY-PERMISSION: El menú muestra, en este orden y solo si el usuario tiene permiso: Inicio, Colaboradores, Gestión de adelantos, Autorizaciones, Pagos y conciliación, Reportes. El ítem actual queda marcado.
- REQ-SBX-SALY-HOME-R-SECTION-STATES: Cada sección muestra «Consultando…» mientras carga; si falla, un aviso de error con «Reintentar» (un error nunca se muestra como cero); si no hay datos, un mensaje de vacío.
- REQ-SBX-SALY-HOME-R-CONTEXT-SELECTION-BACKEND: Desde 901 px la barra superior tiene dos selectores: Corporación y Empresa; hasta 900 px, un botón en una segunda fila abre «Seleccionar contexto» y nada se aplica hasta «Aplicar selección». Solo listan lo autorizado; Empresa incluye «Todas las empresas». Al cambiar, se descartan los datos del alcance anterior, se recalcula el menú y se vuelve a Inicio.
- REQ-SBX-SALY-HOME-R-DATA-PORTAL-SEED-BACKEND: Corporaciones, empresas, permisos por cuenta y empresa, pendientes y operaciones recientes viven en tablas del sandbox con datos ficticios (los de test_data). Inicio solo lee; no hay operaciones reales.

Frentes:

- F3-b12db00bbcf68a61: API_CONTRACT (CLOSED)

### FRONTEND

Requisitos:

- REQ-SBX-SALY-HOME-R-A11Y-INTERACTION: Foco visible, teclado, etiquetas, área táctil de 44 px en móvil (en tableta y escritorio, la del prototipo); al navegar el foco va al título de la página.
- REQ-SBX-SALY-HOME-R-ATTENTION-SECTION: Si el usuario puede consultar autorizaciones, se listan los pendientes del alcance sumados por tipo, con su cantidad. Con permiso de revisión se describe la acción; sin él se aclara que es solo seguimiento. Cada tarjeta y el enlace «Ver autorizaciones» llevan a Autorizaciones. En tableta y móvil es un panel plegable que empieza abierto y su encabezado muestra la suma de pendientes si cargó, hay permiso y es mayor que cero.
- REQ-SBX-SALY-HOME-R-CONTEXT-SELECTION: Desde 901 px la barra superior tiene dos selectores: Corporación y Empresa; hasta 900 px, un botón en una segunda fila abre «Seleccionar contexto» y nada se aplica hasta «Aplicar selección». Solo listan lo autorizado; Empresa incluye «Todas las empresas». Al cambiar, se descartan los datos del alcance anterior, se recalcula el menú y se vuelve a Inicio.
- REQ-SBX-SALY-HOME-R-DESIGN-TOKENS: Tipografía, colores y medidas por tokens.
- REQ-SBX-SALY-HOME-R-HOME-OPERATIONAL: Inicio muestra lo que requiere atención y accesos a operaciones; no muestra indicadores, montos, saldos ni gráficos sin fuente definida. Lo que solo está en el prototipo (notificaciones, etiqueta «Nuevo», tarjeta de novedad, avisos emergentes, detalle de una operación, «Vista de demostración» y su pie) no se construye ni se examina.
- REQ-SBX-SALY-HOME-R-LOGOUT: Desde «Mi perfil», «Cerrar sesión» invalida en el servidor con la operación del login que el Home reutiliza (POST /api/saly/auth/logout) solo la sesión del portal actual y lleva a /saly-login. «Cerrar todas las sesiones» y «Cambiar contraseña» se muestran como vista de referencia.
- REQ-SBX-SALY-HOME-R-PLACEHOLDER-MODULES: Los destinos del menú y de los accesos que aún no existen muestran una página «Vista de referencia» con un enlace según la sesión: con sesión, «Ir a Inicio»; sin sesión, «Volver al inicio de sesión». Nunca enlazan a la misma página y no ejecutan operaciones.
- REQ-SBX-SALY-HOME-R-QUICK-ACCESS: Se muestran como tarjetas solo las funciones habilitadas: Colaboradores, Nueva carga, Bajas, Autorizaciones, Pagos, Reportes. En móvil, con más de 4 habilitados, se ven los 4 primeros y «Ver todos los accesos».
- REQ-SBX-SALY-HOME-R-RECENT-OPERATIONS: Con permiso de historial se muestra una tabla de las 3 operaciones más recientes del alcance, de la más nueva a la más antigua, con Empresa, Operación, Fecha y Estado, y el enlace «Ver historial». En tableta y móvil es un panel plegable: abierto en tableta, cerrado en móvil.
- REQ-SBX-SALY-HOME-R-RESP-VIEWPORTS: Móvil hasta 767 px, tableta de 768 a 1023 px y escritorio desde 1024 px (los mismos del login). Hasta 900 px el menú es un cajón; en móvil la tabla de operaciones se muestra como lista con etiquetas.
- REQ-SBX-SALY-HOME-R-SIDEBAR-COLLAPSE: En escritorio el menú se puede contraer y expandir y la preferencia se recuerda. En pantallas de hasta 900 px el menú se abre como cajón con un botón y se cierra con Escape o tocando fuera.
- REQ-SBX-SALY-HOME-R-SUPPORT-PENDING: «Contáctenos» abre un aviso: el canal oficial de soporte todavía no está definido y no se envía ningún dato. En móvil, el botón fijo «Soporte por WhatsApp» abre el mismo aviso.
- REQ-SBX-SALY-HOME-R-THEME-RESOLUTION: Selector de tema (Automático, Claro, Oscuro) en la barra superior desde 768 px y en «Mi perfil» en todos los tamaños, sincronizados; preferencia guardada, luego sistema, luego claro.
- REQ-SBX-SALY-HOME-R-INT-CONTEXT-API-FRONTEND: Después de validar la sesión se pide GET /api/saly/context con el token: nombre y perfil del usuario, corporaciones y empresas autorizadas, y permisos efectivos. El servidor decide; el navegador no amplía permisos.
- REQ-SBX-SALY-HOME-R-INT-HOME-API-FRONTEND: Pendientes y operaciones recientes se piden a GET /api/saly/home?corporation=<código>&company=<código o all> con el token. El servidor valida el alcance: si no está autorizado responde 403. Los pendientes vienen sumados por tipo; sin permiso approvals el campo tasks viene null. Las operaciones vienen ya ordenadas de la más nueva a la más antigua, máximo 3; sin permiso history el campo recent_operations viene null.
- REQ-SBX-SALY-HOME-R-INT-SESSION-REQUIRED-FRONTEND: Inicio solo se muestra con una sesión válida emitida por el login de Saly (SBX-SALY-LOGIN-R-INT-SESSION-ISSUE). Al entrar lee el token de sessionStorage (sbx-saly-session-token) y lo envía como Authorization: Bearer <token> en cada llamada. Sin token, va directo a /saly-login. Si una llamada responde 401, borra el token y muestra el aviso que corresponde al motivo: MISSING, INVALID, EXPIRED, REPLACED o LOGGED_OUT muestran SBX-SALY-HOME-E-SESSION-EXPIRED. No se muestran datos antes de validar la sesión.

Frentes:

- F3-1228fec58d79ee7b: UI_VISUAL (CLOSED)

## Reutilización

| Requisito | Decisión | Archivos | Motivo |
| --- | --- | --- | --- |
| REQ-SBX-SALY-HOME-R-A11Y-INTERACTION | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-ATTENTION-SECTION | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-CONTEXT-SELECTION | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-DATA-PORTAL-SEED | REUSE_AS_IS | apps/time-service/src/main/resources/db/migration/V4__sbx_saly_home.sql, apps/time-service/src/main/resources/db/rollback/U4__sbx_saly_home.sql | registered_rule |
| REQ-SBX-SALY-HOME-R-DESIGN-TOKENS | EXTEND | frontend/src/app/saly-inicio/page.tsx | open_audit_finding |
| REQ-SBX-SALY-HOME-R-ERROR-SAFE-MESSAGE | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-HOME-OPERATIONAL | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-INT-CONTEXT-API | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-INT-HOME-API | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-INT-SESSION-REQUIRED | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-LOGOUT | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-MAKER-CHECKER | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-NAV-BY-PERMISSION | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-PLACEHOLDER-MODULES | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-QUICK-ACCESS | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-RECENT-OPERATIONS | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-RESP-VIEWPORTS | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-SECTION-STATES | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-SIDEBAR-COLLAPSE | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-SUPPORT-PENDING | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-THEME-RESOLUTION | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-CONTEXT-SELECTION-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-DATA-PORTAL-SEED-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxsalyhome/SbxSalyHomeService.java | registered_rule |
| REQ-SBX-SALY-HOME-R-INT-CONTEXT-API-FRONTEND | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-INT-HOME-API-FRONTEND | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |
| REQ-SBX-SALY-HOME-R-INT-SESSION-REQUIRED-FRONTEND | REUSE_AS_IS | frontend/src/app/saly-adelantos/page.tsx, frontend/src/app/saly-autorizaciones/page.tsx, frontend/src/app/saly-colaboradores/bajas/page.tsx, frontend/src/app/saly-colaboradores/carga/page.tsx, frontend/src/app/saly-colaboradores/page.tsx, frontend/src/app/saly-historial/page.tsx, frontend/src/app/saly-inicio/page.tsx, frontend/src/app/saly-pagos/page.tsx, frontend/src/app/saly-reportes/page.tsx, frontend/src/lib/sbx-saly-home.ts | registered_rule |

## Lotes en orden

| Lote | Área | Rutas a escribir | Dependencias |
| --- | --- | --- | --- |
| SOL-K04e0b0452de5 | FRONTEND | frontend/visible-tests/sol-k04e0b0452de5.json | Ninguno consignado |
| SOL-001 | FRONTEND | frontend/src/app/saly-inicio/page.tsx, frontend/src/lib/sbx-saly-home.ts | SOL-K04e0b0452de5 |

Solo evidencia fuente; no acredita autoridad productiva.
