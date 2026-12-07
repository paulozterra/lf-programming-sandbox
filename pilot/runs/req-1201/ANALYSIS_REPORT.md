# Informe del análisis (candidato simulado)

## Pedido literal

```text
modifica SBX-COLAB-LIST
```

- Autor: paulozterra
- Issue: #1201
- Fecha: 2026-12-07T20:28:32Z
- Pantalla: SBX-COLAB-LIST
- Modo: SIMULATED_ANALYSIS

## Reglas de la ficha

| Código | Título | Descripción |
| --- | --- | --- |
| SBX-COLAB-R-DATA-COLLABORATORS | Colaboradores por empresa | Cada colaborador pertenece a una empresa y guarda su documento, sus nombres, su sueldo mensual y su estado. El documento es único dentro de la empresa (puede repetirse en otra empresa). El sueldo es mayor que cero, con dos decimales y tipo exacto, nunca flotante. El estado es ACTIVO o INACTIVO. Los datos iniciales son ficticios: tres colaboradores en la primera empresa (uno INACTIVO) y dos en la segunda, con un documento repetido entre empresas. Criterios: un documento repetido en la misma empresa se rechaza y en otra empresa se acepta; un sueldo cero o negativo se rechaza; un estado distinto de ACTIVO o INACTIVO se rechaza; un colaborador sin empresa existente se rechaza; el rollback quita la tabla y la migración se puede volver a aplicar. |
| SBX-COLAB-R-DATA-COMPANIES | Empresas en el almacén persistente | Las empresas viven en el almacén persistente del sandbox con identificador, razón social y un código único. Las cuentas B2B existentes pasan a pertenecer a una empresa: el código de empresa de cada cuenta debe existir en la tabla de empresas, sin cambiar ni perder las cuentas ya guardadas. Los datos iniciales son dos empresas ficticias. Criterios: la migración crea la tabla de empresas con código único; un código repetido se rechaza; una cuenta con un código de empresa inexistente se rechaza; las cuentas existentes siguen igual tras aplicar la migración; el rollback quita lo agregado y la migración se puede volver a aplicar. |
| SBX-COLAB-R-ISOLATION | Nunca se exponen colaboradores de otra empresa | Ningún pedido devuelve colaboradores de otra empresa. El listado ignora cualquier parámetro que intente elegir la empresa (por ejemplo company_code o company_id) y usa siempre la empresa de la sesión. GET /api/v1/collaborators/{id} devuelve el colaborador solo si es de la empresa de la sesión; uno de otra empresa responde 404 con el mismo cuerpo que un identificador inexistente. Criterios: pedir el listado con company_code=SBX-EMP-002 sigue devolviendo solo SBX-EMP-001; pedir por identificador un colaborador de SBX-EMP-002 responde 404 igual que uno inexistente. |
| SBX-COLAB-R-LIST-OWN-COMPANY | Listado solo de la empresa del usuario en sesión | GET /api/v1/collaborators devuelve 200 con los colaboradores de la empresa de la cuenta en sesión, y solo de ella, ordenados por nombres y luego por identificador. Cada elemento trae id, document_number, full_name, status y monthly_salary como monto decimal en texto con dos decimales y moneda PEN. Una empresa sin colaboradores devuelve una lista vacía con 200. Criterios: la cuenta demo de SBX-EMP-001 recibe sus tres colaboradores en ese orden y ninguno de SBX-EMP-002; el sueldo llega como texto con dos decimales. |
| SBX-COLAB-R-SESSION-REQUIRED | Sin sesión válida no se listan colaboradores | Solo una sesión B2B válida (la que emite el login B2B existente y que acepta GET /api/auth/session) puede ver colaboradores. Sin token, con un token desconocido, vencido o revocado, el listado y el detalle responden 401 con el formato de error de STD-API (application/problem+json con status 401 y código SBX-COLAB-E-UNAUTHENTICATED) y sin datos. Criterios: sin cabecera Authorization responde 401 problem+json; con un token inventado responde 401; tras cerrar sesión el mismo token responde 401. |
| SBX-COLAB-R-UI-BULK-BUTTON | Botón Carga masiva sin destino funcional | La pantalla muestra un botón visible con el texto Carga masiva. En este ejercicio el botón no tiene destino funcional: activarlo no navega, no abre nada y no llama al servicio. La carga masiva real está fuera de alcance. Criterios: el botón Carga masiva es visible con sesión; al activarlo la URL y la tabla no cambian y no hay pedidos de red. |
| SBX-COLAB-R-UI-ROUTE | Ruta protegida de la pantalla | La pantalla vive en la ruta /sbx-colab-list. Sin sesión redirige al login B2B existente con /sbx-b2b-login?next=/sbx-colab-list, igual que /sbx-rem-list, y no muestra datos. La sesión es la que el login B2B guarda en sessionStorage con la clave sbx-session-token. Criterios: abrir /sbx-colab-list sin sesión termina en /sbx-b2b-login?next=/sbx-colab-list; si el servicio responde 401 también redirige. |
| SBX-COLAB-R-UI-TABLE | Tabla de colaboradores y estado vacío | Con sesión, la pantalla titulada Colaboradores de la empresa muestra una tabla con las columnas Nombres, Documento, Estado y Sueldo mensual, en el orden que devuelve el servicio. El sueldo se muestra con dos decimales y la moneda (por ejemplo S/ 2,500.00). Sin colaboradores muestra el texto No hay colaboradores registrados para tu empresa. y no muestra la tabla. Criterios: con datos se ven las cuatro columnas y una fila por colaborador; con lista vacía se ve el texto del estado vacío. |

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

- {"code": "SIMULATED_SANDBOX_ONLY_NO_PRODUCTION_AUTHORITY", "source_ref": "fixture://SBX-COLAB-LIST"}

## Decisiones pendientes

- Ninguno consignado

## Requisitos y frentes por área

### DATA

Requisitos:

- REQ-SBX-COLAB-R-DATA-COLLABORATORS: Cada colaborador pertenece a una empresa y guarda su documento, sus nombres, su sueldo mensual y su estado. El documento es único dentro de la empresa (puede repetirse en otra empresa). El sueldo es mayor que cero, con dos decimales y tipo exacto, nunca flotante. El estado es ACTIVO o INACTIVO. Los datos iniciales son ficticios: tres colaboradores en la primera empresa (uno INACTIVO) y dos en la segunda, con un documento repetido entre empresas. Criterios: un documento repetido en la misma empresa se rechaza y en otra empresa se acepta; un sueldo cero o negativo se rechaza; un estado distinto de ACTIVO o INACTIVO se rechaza; un colaborador sin empresa existente se rechaza; el rollback quita la tabla y la migración se puede volver a aplicar.
- REQ-SBX-COLAB-R-DATA-COMPANIES: Las empresas viven en el almacén persistente del sandbox con identificador, razón social y un código único. Las cuentas B2B existentes pasan a pertenecer a una empresa: el código de empresa de cada cuenta debe existir en la tabla de empresas, sin cambiar ni perder las cuentas ya guardadas. Los datos iniciales son dos empresas ficticias. Criterios: la migración crea la tabla de empresas con código único; un código repetido se rechaza; una cuenta con un código de empresa inexistente se rechaza; las cuentas existentes siguen igual tras aplicar la migración; el rollback quita lo agregado y la migración se puede volver a aplicar.

Frentes:

- F3-d2d015c5eee2a9c8: DATA_CONTRACT (CLOSED)

### BACKEND

Requisitos:

- REQ-SBX-COLAB-R-ISOLATION: Ningún pedido devuelve colaboradores de otra empresa. El listado ignora cualquier parámetro que intente elegir la empresa (por ejemplo company_code o company_id) y usa siempre la empresa de la sesión. GET /api/v1/collaborators/{id} devuelve el colaborador solo si es de la empresa de la sesión; uno de otra empresa responde 404 con el mismo cuerpo que un identificador inexistente. Criterios: pedir el listado con company_code=SBX-EMP-002 sigue devolviendo solo SBX-EMP-001; pedir por identificador un colaborador de SBX-EMP-002 responde 404 igual que uno inexistente.
- REQ-SBX-COLAB-R-LIST-OWN-COMPANY: GET /api/v1/collaborators devuelve 200 con los colaboradores de la empresa de la cuenta en sesión, y solo de ella, ordenados por nombres y luego por identificador. Cada elemento trae id, document_number, full_name, status y monthly_salary como monto decimal en texto con dos decimales y moneda PEN. Una empresa sin colaboradores devuelve una lista vacía con 200. Criterios: la cuenta demo de SBX-EMP-001 recibe sus tres colaboradores en ese orden y ninguno de SBX-EMP-002; el sueldo llega como texto con dos decimales.
- REQ-SBX-COLAB-R-SESSION-REQUIRED: Solo una sesión B2B válida (la que emite el login B2B existente y que acepta GET /api/auth/session) puede ver colaboradores. Sin token, con un token desconocido, vencido o revocado, el listado y el detalle responden 401 con el formato de error de STD-API (application/problem+json con status 401 y código SBX-COLAB-E-UNAUTHENTICATED) y sin datos. Criterios: sin cabecera Authorization responde 401 problem+json; con un token inventado responde 401; tras cerrar sesión el mismo token responde 401.
- REQ-SBX-COLAB-R-DATA-COLLABORATORS-BACKEND: Cada colaborador pertenece a una empresa y guarda su documento, sus nombres, su sueldo mensual y su estado. El documento es único dentro de la empresa (puede repetirse en otra empresa). El sueldo es mayor que cero, con dos decimales y tipo exacto, nunca flotante. El estado es ACTIVO o INACTIVO. Los datos iniciales son ficticios: tres colaboradores en la primera empresa (uno INACTIVO) y dos en la segunda, con un documento repetido entre empresas. Criterios: un documento repetido en la misma empresa se rechaza y en otra empresa se acepta; un sueldo cero o negativo se rechaza; un estado distinto de ACTIVO o INACTIVO se rechaza; un colaborador sin empresa existente se rechaza; el rollback quita la tabla y la migración se puede volver a aplicar.
- REQ-SBX-COLAB-R-DATA-COMPANIES-BACKEND: Las empresas viven en el almacén persistente del sandbox con identificador, razón social y un código único. Las cuentas B2B existentes pasan a pertenecer a una empresa: el código de empresa de cada cuenta debe existir en la tabla de empresas, sin cambiar ni perder las cuentas ya guardadas. Los datos iniciales son dos empresas ficticias. Criterios: la migración crea la tabla de empresas con código único; un código repetido se rechaza; una cuenta con un código de empresa inexistente se rechaza; las cuentas existentes siguen igual tras aplicar la migración; el rollback quita lo agregado y la migración se puede volver a aplicar.

Frentes:

- F3-f1037e12b7000815: API_CONTRACT (CLOSED)

### FRONTEND

Requisitos:

- REQ-SBX-COLAB-R-UI-BULK-BUTTON: La pantalla muestra un botón visible con el texto Carga masiva. En este ejercicio el botón no tiene destino funcional: activarlo no navega, no abre nada y no llama al servicio. La carga masiva real está fuera de alcance. Criterios: el botón Carga masiva es visible con sesión; al activarlo la URL y la tabla no cambian y no hay pedidos de red.
- REQ-SBX-COLAB-R-UI-ROUTE: La pantalla vive en la ruta /sbx-colab-list. Sin sesión redirige al login B2B existente con /sbx-b2b-login?next=/sbx-colab-list, igual que /sbx-rem-list, y no muestra datos. La sesión es la que el login B2B guarda en sessionStorage con la clave sbx-session-token. Criterios: abrir /sbx-colab-list sin sesión termina en /sbx-b2b-login?next=/sbx-colab-list; si el servicio responde 401 también redirige.
- REQ-SBX-COLAB-R-UI-TABLE: Con sesión, la pantalla titulada Colaboradores de la empresa muestra una tabla con las columnas Nombres, Documento, Estado y Sueldo mensual, en el orden que devuelve el servicio. El sueldo se muestra con dos decimales y la moneda (por ejemplo S/ 2,500.00). Sin colaboradores muestra el texto No hay colaboradores registrados para tu empresa. y no muestra la tabla. Criterios: con datos se ven las cuatro columnas y una fila por colaborador; con lista vacía se ve el texto del estado vacío.

Frentes:

- F3-a1988901b101cfce: UI_VISUAL (CLOSED)

## Reutilización

| Requisito | Decisión | Archivos | Motivo |
| --- | --- | --- | --- |
| REQ-SBX-COLAB-R-DATA-COLLABORATORS | EXTEND | apps/time-service/src/main/resources/db/migration/V2__sbx_colab_list.sql, apps/time-service/src/main/resources/db/rollback/U2__sbx_colab_list.sql | open_audit_finding |
| REQ-SBX-COLAB-R-DATA-COMPANIES | REUSE_AS_IS | apps/time-service/src/main/resources/db/migration/V2__sbx_colab_list.sql, apps/time-service/src/main/resources/db/rollback/U2__sbx_colab_list.sql | registered_rule |
| REQ-SBX-COLAB-R-ISOLATION | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListService.java | registered_rule |
| REQ-SBX-COLAB-R-LIST-OWN-COMPANY | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListService.java | registered_rule |
| REQ-SBX-COLAB-R-SESSION-REQUIRED | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListService.java | registered_rule |
| REQ-SBX-COLAB-R-UI-BULK-BUTTON | REUSE_AS_IS | frontend/src/app/sbx-colab-list/page.tsx, frontend/src/lib/sbx-colab-list.ts | registered_rule |
| REQ-SBX-COLAB-R-UI-ROUTE | REUSE_AS_IS | frontend/src/app/sbx-colab-list/page.tsx, frontend/src/lib/sbx-colab-list.ts | registered_rule |
| REQ-SBX-COLAB-R-UI-TABLE | REUSE_AS_IS | frontend/src/app/sbx-colab-list/page.tsx, frontend/src/lib/sbx-colab-list.ts | registered_rule |
| REQ-SBX-COLAB-R-DATA-COLLABORATORS-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListService.java | registered_rule |
| REQ-SBX-COLAB-R-DATA-COMPANIES-BACKEND | REUSE_AS_IS | apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListController.java, apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListService.java | registered_rule |

## Lotes en orden

| Lote | Área | Rutas a escribir | Dependencias |
| --- | --- | --- | --- |
| SOL-001 | DATA | apps/time-service/src/main/resources/db/rollback/U2__sbx_colab_list.sql | Ninguno consignado |

Solo evidencia fuente; no acredita autoridad productiva.
