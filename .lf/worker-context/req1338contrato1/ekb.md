# Errores conocidos (EKB) para este lote

Consultado por la ruta antes de implementar (T56, F4.6). Revisa cada uno: si tu cambio puede repetirlo, aplica la prevención y deja la validación como prueba.

Autoridad: lo obligatorio de este lote está en su ficha (pantalla.json, reglas_negocio.json), su contrato y lf_rules.md. Aquí cada entrada dice su autoridad: RECOMENDACION orienta y no reemplaza a la ficha ni al contrato; OBLIGATORIA solo para una regla de prevención promovida por el owner o una STD activa.

El detalle de la consulta (códigos pedidos, filas omitidas y por qué) está en ekb_manifest.json, junto a este archivo.

## Errores de la ruta aplicables a este lote (por código del catálogo)

### LF-ROUTE-CONTRACT-LIVE-OPERATION-MISSING — Operación contractual ausente en runtime
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: Bloqueo CONTRACT_LIVE_OPERATION_MISSING
- Causa raíz: La comparación viva encuentra una operación declarada que no está publicada; puede existir una dependencia BACKEND aún pendiente
- Prevención: Acreditar operación y responsable; exigir comparación al integrar el responsable, sin omitir operaciones existentes
- Validación: Comparación viva y pruebas de operación ausente con y sin responsable acreditado

### LF-ROUTE-PEDIDO-WORKER-FALLIDO — La verificación nativa de la propuesta del worker falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 19 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: LF Worker native en failure para una tarea registrada
- Causa raíz: La propuesta no cumple las pruebas o reglas del lote, o tocó rutas fuera de su alcance
- Prevención: Leer el feedback visible publicado en el pedido, revisar ekb.md y lf_rules.md del lote, y respetar write_path_patterns
- Validación: Feedback visible del worker y CI del PR de integración

### LF-ROUTE-PEDIDO-CI-FALLIDO — El CI de un PR generado por la ruta falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 12 · Categoría: CI_GOVERNANCE
- Patrón: ci en failure sobre lf/request, lf/native-integration o lf/generated-t7
- Causa raíz: Variable: revisar el job fallido; las causas repetidas deben catalogarse con su propio código
- Prevención: Correr localmente las pruebas del área del lote antes de entregar y revisar el CHG (número libre, render, check)
- Validación: CI del repo en verde sobre el mismo commit

### LF-ROUTE-GENERATED-FILE-HYGIENE — Archivo generado con espacios sobrantes bloquea el Train
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Low · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: El Train rechaza el PR por git diff --check
- Causa raíz: El generador no normalizaba el final del archivo
- Prevención: Generador limpio y Train revisando solo lo que cambia el PR
- Validación: git diff --check dentro de la prueba del generador

## Errores de la ruta por texto (source_context LF_ROUTE*)

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

### LF-ROUTE-EXAM-TRACE-RULE-UNKNOWN — Trazas de examen sin resolución vinculada a la fuente del pedido
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: EXAMINER
- Patrón: EXAM_TRACE_RULE_UNKNOWN y rules_without_text; identificadores canónicos distintos de la regla fuente, o coincidencias en otra ficha.
- Causa raíz: El brief y el publicador usaban búsquedas diferentes y no vinculadas a la fuente persistida del pedido.
- Prevención: Resolver ambos con la identidad de A9, el pin de la ficha, evidencia explícita y estados válido, inexistente, inválido y ambiguo. No usar fallback textual ni legacy para una fuente de segunda pantalla. Acreditar además el hash histórico de A9 contra los bytes legacy o contra la evidencia del normalizador existente; un repin posterior no sustituye esa huella. Bloquear brief y publicación si cualquier obligación del lote no resuelve VALID, aunque las trazas sean de contrato, pedido, entorno o STD. Los requisitos derivados por área deben acreditar su padre A9 y evidencia coincidente.
- Validación: PR 835 CHG-0586; pruebas sintéticas de colisiones, elusión textual, fallback legacy, alcance y evidencia en pilot/orchestrator/test_t58_auto_examiner.py. Regresiones de repin consistente y de fuentes no relacionadas; readback de artefactos públicos históricos.

### LF-ROUTE-REGISTRY-RULES-ON-NON-IMPLEMENTING — El registro atribuye reglas a lotes que no implementan
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Reglas no implementadas aparecen como reutilizables
- Causa raíz: Los requirement_ids de un lote habilitador se trataban como implementados
- Prevención: INFRA y CONTRATO no registran reglas; INFRA y DATA sin API
- Validación: Prueba de atribución por área del registro

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

### SALY-CREATIVE-VISUAL-ENVELOPE-SCHEMA-DRIFT-20261130-001 — El renderer genérico admitía campos que el CHECK vigente rechazaba
- Autoridad: RECOMENDACION · Origen: creative-patterns-generic-sets-v1
- Severidad: - · Frecuencia: 1 · Categoría: SALY_CREATIVE
- Patrón: Extensión compatible localmente con divergencia entre capas.
- Causa raíz: El contrato de persistencia no se verificó junto al contrato de render.
- Prevención: Leer pg_constraint y el productor de spec antes de extender un envelope; probar el DDL exacto en PG17 aislado con positivos, negativos y ROLLBACK de filas históricas.
- Validación: CI PG17 run 46384354854 job 141730856479: CREATIVE_VISUAL_PG17_DDL|PASS|cases=11|rollback=PASS|legacy_rows_unchanged=2.

### SALY-CREATIVE-CLOSURE-WITHOUT-MATERIAL-ARTIFACT-20261130-001 — Cierre TERMINADO con evidencia de imagen escrita por migración sin artefacto real
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: CRITICAL · Frecuencia: 1 · Categoría: QA_EVIDENCE
- Patrón: EVIDENCE_AUTHORED_NOT_OBSERVED
- Causa raíz: La skill creative_factory no tiene un ejecutor determinista: es un documento de 1074 líneas con versiones apiladas y contradictorias, y registra cada paso operativo por PR/Merge Train. El ejecutor confundió registrar evidencia con producir el artefacto.
- Prevención: RECORD_DELIVERY solo debe aceptar un artefacto observado (bytes subidos y hash recalculado por el sistema), nunca un SHA o artifact_ref escrito en una migración. Antes de reportar un cierre consultar saly.creative_closure_invalidations_v1.
- Validación: Readback: saly.creative_closure_invalidations_v1 con 2 filas (runs 21 y 22).

### AUD-001 — Independencia atribuida a una lectura de la misma cadena ejecutora
- Autoridad: RECOMENDACION · Origen: ACT-0046 / PR653 / semantic A/B evidence boundary
- Severidad: High · Frecuencia: 8 · Categoría: Auditoría
- Patrón: Un flujo declara independencia=true o equivalente, pero la identidad que debería respaldarla no puede autenticarse o no genera una attestation verificable; la separación existe como campo/rol nominal, no como evidencia ejecutada.
- Causa raíz: R5_EROSION_PROCESO: se aceptó una marca de independencia sin exigir una identidad/canal separado que produzca una attestation operativa verificable; el sistema conservó independencia declarada aunque los principals CI dedicados estaban NOLOGIN y no existían attestations.
- Prevención: La independencia no puede ser un booleano autodeclarado. Debe derivarse de una attestation verificable producida por una identidad/canal realmente separado y ligada a ejecución/HEAD; si no existe evidencia válida, el estado debe ser NOT_VERIFIED/NOT_APPLICABLE según la ADR vigente, nunca true.
- Validación: Negativo: sin attestation válida y sin principal independiente operativo, ninguna ruta puede devolver independencia=true. Positivo: cuando la política exija independencia, debe existir attestation verificable ligada a la ejecución/HEAD y a un actor distinto; cuando la ADR la marque NOT_REQUIRED, el sistema debe representarlo explícitamente y no simular independencia.

### SQL-015 — REVOKE ejecutado fuera del plano del grantor no cambió el estado
- Autoridad: RECOMENDACION · Origen: -
- Severidad: High · Frecuencia: 5 · Categoría: Postgres/Supabase Admin
- Patrón: El grantor/owner es supabase_admin; postgres no tiene MEMBER/USAGE/SET sobre supabase_admin; REVOKE no falla pero pg_auth_members/proacl permanece igual.
- Causa raíz: La validación previa comprobó que el SQL era aceptado, pero no que el rol efectivo tuviera autoridad sobre el grant originado por supabase_admin. El éxito del statement se confundió con cambio efectivo.
- Prevención: Antes de remediar ACL o memberships, inventariar owner/grantor y medir efecto. Si el grant es administrado intencionalmente por Supabase, no exigir su borrado como proxy de seguridad: separar metadata administrativa de capacidad runtime y controlar la frontera efectiva (LOGIN/INHERIT/SET, schema Data API expuesto y wrappers invocables). No repetir REVOKE que el readback ya demostró inefectivo.
[SECURITY_ADVISOR_20260905] Antes de REVOKE masivo medir ACL efectiva por target y preservar explícitamente service_role. Un remediation de advisor debe incluir denominador pre/post y no confundir ausencia de policy con exposición cuando tampoco hay grants cliente.
- Validación: Para roles LF: NOLOGIN, NOINHERIT y NOBYPASSRLS; cualquier membership hacia un actor runtime bloquea, y una membership administrativa de postgres solo es aceptable con INHERIT=false y SET=false. Para pg_net: el control-plane PostgREST debe excluir net de db_schema y el conteo de wrappers API invocables con egress net debe ser 0. Ejecutar mutaciones negativas y readback posterior.
[REMEDIATION_20260905] Snapshot ACL previo: 37 targets, anon/auth grants efectivos en 23, service_role SELECT 37. Snapshot posterior: anon=0, authenticated=0, service_role SELECT=37. Assertions de migration abortan ante target faltante, RLS deshabilitado, policy drift, grant residual o regresión service_role.
