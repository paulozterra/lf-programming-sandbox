# Errores conocidos (EKB) para este lote

Consultado por la ruta antes de implementar (T56, F4.6). Revisa cada uno: si tu cambio puede repetirlo, aplica la prevención y deja la validación como prueba.

Autoridad: lo obligatorio de este lote está en su ficha (pantalla.json, reglas_negocio.json), su contrato y lf_rules.md. Aquí cada entrada dice su autoridad: RECOMENDACION orienta y no reemplaza a la ficha ni al contrato; OBLIGATORIA solo para una regla de prevención promovida por el owner o una STD activa.

El detalle de la consulta (códigos pedidos, filas omitidas y por qué) está en ekb_manifest.json, junto a este archivo.

## Errores de la ruta aplicables a este lote (por código del catálogo)

### LF-ROUTE-PEDIDO-WORKER-FALLIDO — La verificación nativa de la propuesta del worker falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 20 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: LF Worker native en failure para una tarea registrada
- Causa raíz: La propuesta no cumple las pruebas o reglas del lote, o tocó rutas fuera de su alcance
- Prevención: Leer el feedback visible publicado en el pedido, revisar ekb.md y lf_rules.md del lote, y respetar write_path_patterns
- Validación: Feedback visible del worker y CI del PR de integración

### LF-ROUTE-PEDIDO-CI-FALLIDO — El CI de un PR generado por la ruta falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 14 · Categoría: CI_GOVERNANCE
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

### LF-ROUTE-SERVICIO-DUPLICADO-OTRA-PANTALLA — Se planifica construir un servicio que otra pantalla ya implementa
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Plan de T7 con una obligación BACKEND BUILD_NEW cuyo método y ruta ya están en un contrato versionado y en el registro de implementados de otra pantalla
- Causa raíz: La reutilización miraba las reglas de la misma pantalla, y el cruce por endpoint dependía de un campo que las obligaciones no traen
- Prevención: En la evaluación de reutilización, una regla que declara un servicio que main ya sirve para otra pantalla pasa a REUSE_AS_IS de solo lectura (evidencia implemented_service_other_screen) cuando coinciden el contrato OpenAPI, el registro de implementados y la ficha, nunca por nombre. La dependencia declarada en la ficha sigue mandando
- Validación: test_chg1111_foreign_service.py (PR #1560)

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### LF-ROUTE-COMPUERTA-VISUAL-SIN-SESION — La compuerta visual no puede medir una pantalla que exige sesión y da cientos de elementos ausentes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Suite visual de una pantalla con regla de sesión (on_missing_token en la ficha) donde casi todos los casos fallan con visible: no visible o count: 0, y la URL final es la del login
- Causa raíz: La compuerta cargaba cada página antes de cualquier preparación y el formato de la suite no podía declarar lo que la pantalla necesita antes de cargarse (sesión simulada y respuestas de su API)
- Prevención: La especificación declara una precondición derivada de la ficha (clave de sesión, operaciones, forma de cada respuesta, valores de sus datos de prueba y la guarda: a dónde va sin sesión); la suite la lleva una vez, la compuerta la aplica antes de cargar cada caso y la limpia después, comprueba la guarda y, si la página igual se va, falla con BROWSER_PAGE_REDIRECTED en vez de cientos de ausencias. El control de fichas avisa si una pantalla con sesión no tiene precondición
- Validación: pilot/ux/test_chg1079_session_gate.py; ensayo route-rehearsal de CHG-1079

### LF-ROUTE-CONTRACT-LIVE-OPERATION-MISSING — Operación contractual ausente en runtime
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: Bloqueo CONTRACT_LIVE_OPERATION_MISSING
- Causa raíz: La comparación viva encuentra una operación declarada que no está publicada; puede existir una dependencia BACKEND aún pendiente
- Prevención: Acreditar operación y responsable; exigir comparación al integrar el responsable, sin omitir operaciones existentes
- Validación: Comparación viva y pruebas de operación ausente con y sin responsable acreditado

### LF-ROUTE-DATA-VISIBLE-NO-DB-CONN — El comando visible de DATA no recibe conexión a la base
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: El lote DATA falla en el comando visible con error de conexión
- Causa raíz: El puente del Worker no derivaba las variables PG desde DB_*
- Prevención: Derivar las variables PG desde las DB_* validadas en el puente
- Validación: Ensayo T40 de un lote DATA

### LF-ROUTE-EXAM-TRACE-RULE-NOT-IN-LOT — El examen exige algo que ninguna regla del lote pide
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: EXAMINER
- Patrón: El lote falla siempre aunque cumpla su ficha
- Causa raíz: El examinador tradujo una obligación de otro lote o de otra área como exigencia del examen
- Prevención: Cada aserción del examen se rastrea a una regla del lote o a un estándar STD
- Validación: publish_exam rechaza EXAM_TRACE_RULE_NOT_IN_LOT

### LF-ROUTE-GITHUB-READ-NO-RETRY — Lecturas de GitHub sin reintento bloquean la ruta ante fallos pasajeros
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: REQUEST_STATE_UNRESOLVED (u otro código fail-closed) en Actions mientras la misma comprobación da OPEN en local o minutos después, sin causa en el log
- Causa raíz: Cada módulo hacía sus propias llamadas gh api con check=True, sin política de reintentos ni causa tipada; fail-closed sin resiliencia convierte cualquier ruido de la API en un bloqueo de la ruta
- Prevención: Hacer toda lectura de GitHub que decide el flujo con el lector compartido y resiliente (request_lifecycle.github_issue_api desde CHG-0724): reintentos acotados solo en lecturas, respetar Retry-After y X-RateLimit-Reset, topes que quepan en el timeout del job, fail-closed al agotar el tope y causa tipada en el log (REQUEST_STATE_UNRESOLVED:<CAUSA>) sin cuerpo ni credenciales. No añadir llamadas gh api ad hoc en componentes nuevos que decidan el flujo.
- Validación: pilot/orchestrator/test_m3_github_reader.py: gh, reloj y sleep falsos con 5xx, rate limit, límite secundario, timeout, 404 sin reintento y tope agotado; regresiones de los consumidores que aceptan el sufijo de causa

### LF-ROUTE-MULTIAREA-RULE-SINGLE-LOT — Regla con obligaciones en varias áreas asignada a un solo lote
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Una regla aparece cumplida en un área y ausente en otra
- Causa raíz: El análisis asignaba cada regla a una sola área
- Prevención: obligation_areas en la regla y proyección a todos los lotes con obligación
- Validación: La plantilla de cada lote contiene sus obligaciones

### LF-ROUTE-REGISTRY-RULES-ON-NON-IMPLEMENTING — El registro atribuye reglas a lotes que no implementan
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Reglas no implementadas aparecen como reutilizables
- Causa raíz: Los requirement_ids de un lote habilitador se trataban como implementados
- Prevención: INFRA y CONTRATO no registran reglas; INFRA y DATA sin API
- Validación: Prueba de atribución por área del registro

### LF-ROUTE-EXAM-FORMAT-LATE — Errores de forma del examen detectados tras compilar
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 1 · Categoría: EXAMINER
- Patrón: publish_exam falla al final de la ejecución por un defecto de forma
- Causa raíz: No había validación barata del script antes de correr referencia y mutantes
- Prevención: Preflight de forma del examen antes de ejecutar referencia y mutantes
- Validación: EXAM_LINT_* en segundos dentro de publish_exam

### LF-ROUTE-PEDIDO-WORKFLOW-SIN-AVANCE — Un workflow de la ruta quedó colgado sin terminar
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Corrida en in_progress o queued más allá de TIMEOUT_MINUTES
- Causa raíz: Cola de runners saturada, espera de aprobación o paso bloqueado en red
- Prevención: Fijar timeout-minutes en cada job y reintentos acotados para llamadas de red
- Validación: stalled_run en pilot/request_failure_notify.py

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

### SOURCE-JS-STRING-REPLACE-DOLLAR-SQL-20261128-001 — String.replace de JavaScript puede corromper SQL cuando el reemplazo contiene secuencias dollar
- Autoridad: RECOMENDACION · Origen: Retimestamp-safe SQL suffix on the exact governed data migration
- Severidad: HIGH · Frecuencia: 3 · Categoría: SOURCE_CONTROL_TOOLING
- Patrón: Transformación programática de SQL con replacement strings no literales que contienen dollar, backreferences u otros tokens especiales.
- Causa raíz: Semántica de replacement string de JavaScript aplicada a SQL con caracteres dollar; faltó readback estructural antes de escribir el primer parche.
- Prevención: Para transformar SQL desde JavaScript usar callback de reemplazo, por ejemplo replace(old,()=>replacement), o construcción AST. Antes de escribir exigir invariantes estructurales: una función esperada, pares de dollar-tags, un COMMIT y anclas críticas únicas. Hacer readback exacto del archivo antes de confiar en CI.
- Validación: En PR #4857 la migración se reconstruyó desde el HEAD limpio [REDACTADO] usando callback de reemplazo. Invariantes: compiler=1, function tags=2, qa tags=2, COMMIT=1, semantic interpretation=1, context call=1. HEAD final [REDACTADO] pasó PASE y PG17; PR merge [REDACTADO].

### GOV-TRAIN-MIGRATION-ORDER-RECONCILIATION-001 — Train asigna versión posterior al mayor de main y ledger antes de aplicar
- Autoridad: RECOMENDACION · Origen: Verificación de preflight P5b, no prueba de aplicación ni afirmación de orden fuera del Train.
- Severidad: Medium · Frecuencia: 1 · Categoría: GOVERNANCE
- Patrón: CANDIDATE_MIGRATION_VERSION_BELOW_LIVE_FLOOR
- Causa raíz: Durante revisión concurrente, otras migraciones se aplican antes de la publicación del candidato; la versión elegida en desarrollo puede quedar por debajo del piso del ledger.
- Prevención: Comprobar versión ausente, max(main) y max(ledger); conservar SQL exacto. Si parity lo admite, dejar al Train gobernado asignar una versión estrictamente posterior al piso mediante lf_migration_assign_version.py y lf_migration_version_order_check.py; verificar nueva fuente, checks y readback. No renombrar/aplicar manualmente fuera de la ruta.
- Validación: PASE Merge Gate 50345575775, jobs 155309149394 y 155309149709 SUCCESS; ledger max observado 20261218152218, candidata ausente; workflow Train de main 6ac9d231 líneas 345–509 exige retimestamp atómico antes de aplicar, conserva el blob. Publicación P5b aún no ejecutada; confirmar asignación efectiva cuando ocurra.

### SALY-F1-FIXTURE-COVERAGE-20261128-001 — Fixture reducido no equivale a regresión histórica completa
- Autoridad: RECOMENDACION · Origen: SALY Fabrica Digital F1
- Severidad: HIGH · Frecuencia: 2 · Categoría: TESTING
- Patrón: FIXTURE_SCOPE_OVERCLAIM
- Causa raíz: Cobertura del fixture no representa todo el universo.
- Prevención: Declarar denominador y diferencias; usar datos de catálogo reales representativos, sin datos personales; comparar base/candidata con triggers activos.
- Validación: O01 L2A/L2C/L3B y wire iguales salvo ids generados; casos históricos, PG17 y matriz pendientes.
[VALIDACION_PR4857_F3A_REAL_FIXTURE_20261128] Exact HEAD [REDACTADO]: compiler executed twice on the real-data fixture; both prompts were 118792 bytes with SHA256=[REDACTADO]. Independent controls F3A-01..10 passed; one-byte, amount and term mutants failed their target controls. Production migration 20261128173000; order 23 remained EN_PROCESO, item 27 PRODUCIENDO, creative run count for order 23 remained 0.

### CI-RUNNER-BROWSER-OS-COMPATIBILITY-001 — Compatibilidad del runner y navegador fijado
- Autoridad: RECOMENDACION · Origen: SALY P5
- Severidad: HIGH · Frecuencia: 1 · Categoría: VALIDATION
- Patrón: CI_FLOATING_RUNNER_PINNED_BROWSER_DRIFT
- Causa raíz: ubuntu-latest cambio a Ubuntu 26.04; Playwright fijado no soporta esa imagen.
- Prevención: Fijar runner compatible y comprobar instalacion del navegador antes de la prueba; mantener dependencias reproducibles y no declarar PASS por instalacion parcial.
- Validación: Error: ERROR: Playwright does not support chromium on ubuntu26.04-x64. Reparacion candidata: ubuntu-24.04. Revalidacion CI pendiente.

### PROFILE-GATE2-REQUEST-BUSINESS-001 — GATE2 debe conservar el negocio del pedido al compartir perfiles
- Autoridad: RECOMENDACION · Origen: Harness #6045 · incidencias de admisión GATE2 de UX y UI para SALY P5
- Severidad: High · Frecuencia: 1 · Categoría: PROFILE_RUNTIME_GOVERNANCE
- Patrón: -
- Causa raíz: En #6427 y #6428 Stage 1 declaró LF. El lector de la vía por frase y el caller exigían LF. El relevo y el inicio conservaron ese valor. El perfil no determina el negocio.
- Prevención: Resolver el negocio desde el pedido y su objetivo en Stage 1, antes de elegir perfil. Validar el catálogo y canal vigentes. Si hay ambigüedad, aclarar el ámbito antes de admitir. Mantener separados los contextos. No cambiar pines ni sellos históricos.
- Validación: Verificar por pedido que Stage 1, Gate 2, handoff, ejecución y fuentes coincidan. Probar el mismo perfil con dos negocios, recibos independientes y 11/11. Ante sello inmutable incorrecto, usar sucesora y disposición gobernada. Comprobar attempts_used antes de afirmar agotamiento.

### DB-001 — Contrato de campos del handoff distinto al esquema real de la EKB
- Autoridad: RECOMENDACION · Origen: IG_CURATOR_VALIDATOR_REFACTOR_V2 / N-7 rebind fingerprint hotfix / R17 v3 preflight
- Severidad: Medium · Frecuencia: 247 · Categoría: SQL
- Patrón: Una consulta, DML o diseño de carga usa tablas/columnas/constraints asumidos por memoria, handoff o descripción funcional antes de inspeccionar el catálogo real; PostgreSQL falla o el mapping queda incompleto.
- Causa raíz: R2_NO_VE: se ejecutaron lecturas o DML contra nombres/contratos recordados o funcionalmente descritos sin verificar primero el catálogo desplegado. Históricamente esto apareció en la EKB; la recurrencia Cliente confirma que la clase es transversal a cualquier schema existente.
- Prevención: Antes de consultar o escribir sobre un objeto existente, inspeccionar como mínimo tipo de objeto, columnas, tipos, nullability/defaults, identity, constraints e índices relevantes; si es view, resolver también su base. Documentar el mapping y no ejecutar lógica de negocio con nombres no observados.
[S30_20260906_IDENTITY] En schema-first de tablas existentes, column_default no basta para decidir si una columna acepta valores explícitos. Inspeccionar también is_identity e identity_generation; GENERATED ALWAYS debe omitirse del INSERT salvo una operación explícita y autorizada de override.
- Validación: RECURRENCIA CONTENIDA: lectura lf_knowledge_base asumió content_hash; PostgreSQL 42703. information_schema confirmó que no existe; se releyó usando evidence_pack/evidence_event_id/updated_at. Cero DML derivado del fallo.
RECURRENCIA CONTENIDA 2026-08-31: v_lf_operation_steps_with_contracts asumió status; PostgreSQL 42703. information_schema confirmó operation_status/contract_status; cero DML derivado del fallo.
RECURRENCIA 2026-08-31 LF-AUTOLEARN-RUN-20260831-015: intento de cierre GOVERNANCE_CLOSURE asumió envelope incompleto. Trigger private.fn_enforce_lf_event_type_contract_v2 exige operational-event/v2 con execution_id=created_by_execution_id, producer, purpose, acceptance_declared=false y occurred_at válido; transacciones fallidas no persistieron. Se inspeccionó función real antes del reintento causal.
[LF_AUTOLEARN_RUN19_20260831] Tres recurrencias SELECT-only contenidas antes de DML: (1) lf_operation_policy_bindings.active inexistente; catálogo confirmó binding_status. (2) lf_operation_step_judge_bindings.binding_status inexistente; catálogo confirmó status=ACTIVE_ENFORCEMENT. (3) v_lf_fuente_operativa.metadata inexistente; catálogo confirmó columnas reales. Las tres consultas abortaron sin escrituras; se introspectó information_schema antes de reintentar.
[RECURRENCIA_RUN20_20260831] SELECT de v_lf_fuente_operativa asumió columna nombre_activo; PostgreSQL 42703. information_schema confirmó nombre_canonico. Cero DML derivado del fallo; lectura corregida y Router/source readback completado antes de mutar.
[RECURRENCIA_RUN21_20260831] Dos SELECT-only 42703 contenidos antes de DML dependiente: se asumieron lf_error_knowledge.detalle y v_lf_fuente_operativa.version/metadata. Se introspectó information_schema y se corrigió a descripcion/causa_raiz/... y version_normalizada sin efectos parciales.
[RUN22_20260831] SELECT-only asumió finished_at en lf_operation_execution; catálogo confirmó completed_at. Cero DML derivado del fallo.
[RUN23_20260831_SCHEMA] Recurrencia

### EKB-LEGACY-UNDERSCORE-CODE-REPLAY-001 — No duplicar causas históricas al registrar recurrencias por el writer canónico
- Autoridad: RECOMENDACION · Origen: Writer gobernado EKB y reintento data-only después de pre-apply STOP.
- Severidad: Medium · Frecuencia: 1 · Categoría: CI
- Patrón: Existing legacy EKB code contains underscores and is rejected by canonical hyphen-only writer before recurrence lookup
- Causa raíz: lf_write_pipeline_ekb_v1 valida codigo con regexp ^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$ antes de consultar la fila existente; el identificador legado CI_CHANGESET_COVERAGE_INCOMPLETE contiene underscores. El lote inicial no contrastó gramática del escritor con el identificador previo.
- Prevención: Antes de ensamblar un lote de recurrencias verificar gramática del writer y referencia canónica existente, sin invocarlo fuera del carrier gobernado. Aislar las lecciones compatibles; no insertar un alias duplicado ni renombrar la clave histórica sin una operación gobernada de reconciliación que preserve trazabilidad. Registrar la recurrencia CI tras resolver el identificador legado.
- Validación: R50450549141 job155667460745 ERROR 23514; verificado estado BLOCKED del Train, cero filas de schema_migrations para versión 20261219054500 y frecuencia histórica 1 intacta. El lote corregido aísla la recurrencia incompatible; reconciliación legado pendiente, no se afirma resuelta.

### HARNESS-REPAIR-CHANGESET-RECLASSIFY-001 — Recalificar el perímetro del changeset tras reparar su prueba
- Autoridad: RECOMENDACION · Origen: Aprendizaje de cambio de perímetro durante reparación, distinto del registro legado del error general CI_CHANGESET_COVERAGE_INCOMPLETE; no se altera esa fila porque su código con guiones bajos no satisface el patrón del writer.
- Severidad: Medium · Frecuencia: 1 · Categoría: CI
- Patrón: EKB data-only candidate changes scope to mixed migration plus test carrier after repair
- Causa raíz: La clasificación de la propuesta inicial no constituye una autorización inmutable para un delta que se expande durante una reparación, incluso si el efecto productivo sigue siendo solo datos.
- Prevención: Antes de cada push correctivo, volver a clasificar el diff completo desde base vigente y declarar las nuevas rutas de pruebas en el mismo manifiesto de la solución. Conservar el error general existente CI_CHANGESET_COVERAGE_INCOMPLETE sin duplicarlo ni omitir controles.
- Validación: R50358645822 job 155354559272 falló Build canonical PASE applicability: CLASSIFICATION_REQUIRED. 9882829a incluyó las cuatro rutas exactas del changeset; R50358909912 9/9 PASS y R50359508528 SUCCESS. El delta de producción permaneció solo escritura gobernada EKB.

### HARNESS-SALY-MODULE-001 — Reanudar Producto con las fuentes del módulo SALY en la misma ejecución
- Autoridad: RECOMENDACION · Origen: Harness · GATE2 y recuperación del mismo paso · #6045
- Severidad: Medium · Frecuencia: 1 · Categoría: CONTRATO
- Patrón: BLOCK_PRODUCT_CHANNEL_CONTEXT_NOT_RESOLVED
- Causa raíz: La ruta de Producto para SALY distinguía pedidos gráficos y delegaba todos los otros ámbitos a LF.
- Prevención: Resolver negocio, tipo y familias del handoff sellado antes de buscar pantallas. Verificar inventario, versiones únicas y huellas. Ante deriva registrar el fallo, reparar la fuente y revalidar el mismo paso sin sustituir pines, ejecución, plazo ni presupuesto.
- Validación: En E6FDA4B8 comprobar 524 BLOCK, 525 OFFERED, 526 DISPATCHED y 534 STEP_REVALIDATED en context_admission. Confirmar despacho 9065 DONE y cierre 11/11. Las candidatas no otorgan autoridad de efecto.

### LF-ROUTE-SERVICIO-DUPLICADO-OTRA-PANTALLA — Se planifica construir un servicio que otra pantalla ya implementa
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Plan de T7 con una obligación BACKEND BUILD_NEW cuyo método y ruta ya están en un contrato versionado y en el registro de implementados de otra pantalla
- Causa raíz: La reutilización miraba las reglas de la misma pantalla, y el cruce por endpoint dependía de un campo que las obligaciones no traen
- Prevención: En la evaluación de reutilización, una regla que declara un servicio que main ya sirve para otra pantalla pasa a REUSE_AS_IS de solo lectura (evidencia implemented_service_other_screen) cuando coinciden el contrato OpenAPI, el registro de implementados y la ficha, nunca por nombre. La dependencia declarada en la ficha sigue mandando
- Validación: test_chg1111_foreign_service.py (PR #1560)

### PROFILE-FORMALIZATION-CURRENT-HEAD-PRODUCER-GAP-001 — Transportar readback de perfil en el HEAD final del Train antes de formalizar
- Autoridad: RECOMENDACION · Origen: Primera formalización integral 007, tras #6167, #6168; análisis estático de la ruta vigente.
- Severidad: Medium · Frecuencia: 1 · Categoría: GOVERNANCE
- Patrón: Profile formalization requires proof bound to the final Train head, but the Train recorder currently transports only the migration head, without profile subtree evidence
- Causa raíz: private.lf_profile_formalization_apply_v1 toma manifest.head_sha y exige PROFILE_SOURCE_CURRENTNESS con binding del árbol y entrypoint; train_execution_manifest(ctx) solo lleva producer, train_run_id, pr, head_sha (y una excepción owner-backfill). El Train sincroniza/retimestamp antes de begin.
- Prevención: Reutilizar productor y ledger L6 en el Train vigente: leer GitHub en el HEAD final después de sincronizar/retimestamp, verificar SHA de árbol/entrypoint y transportar evidencia exacta antes del apply. No incrustar el SHA futuro dentro de la propia migración ni declarar un recibo VERIFIED a partir de la fuente esperada. Cambios de infraestructura por CONTROL_SYSTEM según plan.
- Validación: Inspección de pg_proc de lf_profile_formalization_apply_v1 y lf_record_independent_review_step_v3; búsqueda exacta en repo PROFILE_SOURCE_CURRENTNESS solo encontró soporte SQL y test. Workflow .github/workflows/lf-migration-merge-train.yml líneas 467-500, 644-677 y recorder train_execution_manifest líneas 425-443. Ledger sin recibos de ese tipo al revisar. No se ha ejecutado un apply de formalización.

### SKILL-BATCH-EXACT-TREE-REPLAY-001 — Vincular el lote a los bytes exactos de la revisión publicada
- Autoridad: RECOMENDACION · Origen: Actualizador de skills y perfil de procesos, #6216, #6227, #6234 y #6231. Prueba de rollback aislada.
- Severidad: Medium · Frecuencia: 1 · Categoría: CI
- Patrón: El evaluador devuelve UNMEASURED aunque existen recibos locales para los mismos casos.
- Causa raíz: Se calculó la identidad sobre una copia reconstruida sin comprobar su igualdad con los blobs de la revisión.
- Prevención: Obtener los bytes del commit, comparar el árbol completo antes de producir evidencia y separar las ejecuciones históricas por identidad. Conservar preimágenes y ausencia de archivos nuevos para rollback.
- Validación: Contrastar los hashes antes y después del Train. Repetir sobre la revisión exacta. Separar evaluación del validador y autorización del perfil.
