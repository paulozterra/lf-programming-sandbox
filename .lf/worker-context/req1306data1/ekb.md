# Errores conocidos (EKB) para este lote

Consultado por la ruta antes de implementar (T56, F4.6). Revisa cada uno: si tu cambio puede repetirlo, aplica la prevención y deja la validación como prueba.

Autoridad: lo obligatorio de este lote está en su ficha (pantalla.json, reglas_negocio.json), su contrato y lf_rules.md. Aquí cada entrada dice su autoridad: RECOMENDACION orienta y no reemplaza a la ficha ni al contrato; OBLIGATORIA solo para una regla de prevención promovida por el owner o una STD activa.

El detalle de la consulta (códigos pedidos, filas omitidas y por qué) está en ekb_manifest.json, junto a este archivo.

## Errores de la ruta aplicables a este lote (por código del catálogo)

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

### SALY-CREATIVE-EKB-DETECTABILITY-CONSTRAINT-20261129-001 — Registro EKB usó detectability fuera del dominio permitido
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: HIGH · Frecuencia: 1 · Categoría: EKB_SCHEMA
- Patrón: EKB_SEVERITY_VALUE_REUSED_AS_DETECTABILITY
- Causa raíz: Se confundió severidad con detectabilidad del EKB.
- Prevención: Para transversal.error_knowledge separar severidad de detectabilidad; reutilizar valores ya validados, p.ej. detectability=PROCESS_DEPENDENT, y hacer readback de constraints si el dominio no está conocido.
- Validación: PR #4870 Train 1965 rechazó la fila; rollback completo; RUN 18/claim 13 quedaron sin cambios.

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

### SALY-CREATIVE-CLOSURE-WITHOUT-MATERIAL-ARTIFACT-20261130-001 — Cierre TERMINADO con evidencia de imagen escrita por migración sin artefacto real
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: CRITICAL · Frecuencia: 1 · Categoría: QA_EVIDENCE
- Patrón: EVIDENCE_AUTHORED_NOT_OBSERVED
- Causa raíz: La skill creative_factory no tiene un ejecutor determinista: es un documento de 1074 líneas con versiones apiladas y contradictorias, y registra cada paso operativo por PR/Merge Train. El ejecutor confundió registrar evidencia con producir el artefacto.
- Prevención: RECORD_DELIVERY solo debe aceptar un artefacto observado (bytes subidos y hash recalculado por el sistema), nunca un SHA o artifact_ref escrito en una migración. Antes de reportar un cierre consultar saly.creative_closure_invalidations_v1.
- Validación: Readback: saly.creative_closure_invalidations_v1 con 2 filas (runs 21 y 22).

### SALY-F1-FIXTURE-COVERAGE-20261128-001 — Fixture reducido no equivale a regresión histórica completa
- Autoridad: RECOMENDACION · Origen: SALY Fabrica Digital F1
- Severidad: HIGH · Frecuencia: 2 · Categoría: TESTING
- Patrón: FIXTURE_SCOPE_OVERCLAIM
- Causa raíz: Cobertura del fixture no representa todo el universo.
- Prevención: Declarar denominador y diferencias; usar datos de catálogo reales representativos, sin datos personales; comparar base/candidata con triggers activos.
- Validación: O01 L2A/L2C/L3B y wire iguales salvo ids generados; casos históricos, PG17 y matriz pendientes.
[VALIDACION_PR4857_F3A_REAL_FIXTURE_20261128] Exact HEAD [REDACTADO]: compiler executed twice on the real-data fixture; both prompts were 118792 bytes with SHA256=[REDACTADO]. Independent controls F3A-01..10 passed; one-byte, amount and term mutants failed their target controls. Production migration 20261128173000; order 23 remained EN_PROCESO, item 27 PRODUCIENDO, creative run count for order 23 remained 0.

### SALY-F1-SEMANTIC-HASH-DOMAIN-20261128-001 — Hash semantic_qa original_request_sha256 no equivale al hash de un literal aislado
- Autoridad: RECOMENDACION · Origen: SALY Fabrica Digital F1
- Severidad: HIGH · Frecuencia: 2 · Categoría: TESTING
- Patrón: SEMANTIC_QA_HASH_DOMAIN_CONFUSION
- Causa raíz: Riesgo de comparar hashes SHA-256 sintacticamente validos que tienen preimagenes y dominios semanticos diferentes.
- Prevención: Antes de persistir semantic_qa, reconstruir la preimagen exacta que consume creative_assert_dual_qa_l3c: (semantic_qa.original_messages)::text en jsonb; comparar ese digest con original_request_sha256. No sustituirlo por literal_request, original_literal_request ni scope_json.
- Validación: PR #4847 HEAD [REDACTADO]: PG17 exact migration rollback emitio PR3_ITEM27_POSITIVE|PASS y PR3_ITEM27_NEGATIVE|PASS; el negativo bloqueo LF_SEM_ORIGINAL_MESSAGES_HASH_DRIFT.
[VALIDACION_PR4847_PRODUCTION_20261128] Checks persisted exactly: LF_SEM_OFFER_INTENT, LF_SEM_AMOUNT_MEANING, LF_SEM_TRANSFER_MEANING, LF_SEM_LETTER_CONDITION, LF_SEM_SCOPE_AND_ACTION. Ledger name=lf_saly_creative_lf_item27_semantic_qa_v1 version=20261128170449.

### LF-PROFILE-HANDOFF-DIRECT-42501-OLD-RUN-SUBSTITUTION-001 — Router entrega Gate2 READY pero agente intenta SQL read-only, obtiene 42501 y reutiliza run antiguo
- Autoridad: RECOMENDACION · Origen: Repeated LF Login B2B profile handoff 2026-11-01
- Severidad: HIGH · Frecuencia: 1 · Categoría: PROFILE_RUNTIME_GOVERNANCE
- Patrón: READ_ONLY_DIRECT_PROFILE_ADMISSION_AND_HISTORICAL_EXECUTION_SUBSTITUTION
- Causa raíz: El consumer ignora el inicio OIDC/Edge propio de EJECUCION_PERFIL_LF; CLAUDE.md mezclaba el contrato legacy independiente con el modo V3 CURRENT_CONTEXT_REVIEW y no explicitaba BEGIN desde el handoff.
- Prevención: Leer EKB y el runbook de perfiles. Un Gate2 GATE2_DERIVED_PENDING_GOVERNED_ADMISSION/HANDOFF_CONTEXT_TO_SELECTED_PROFILE obliga al agente a generar LF_PROFILE_NATIVE_BEGIN_REQUEST_V1 con router_context sin cambios y executor_mode GPT_NATIVE, crear Issue Github con label lf-profile-resume-governed y dejar que el workflow use GitHub OIDC->Edge->service_role->RPC canónico. No llamar el admit RPC desde supabase_read_only_user, no ampliar ACL, no mover secrets al Router, no crear dispatcher o ruta directa al perfil. Comprobar nuevo execution_id antes de afirmar recepcion; si no existe, NOT_EXECUTED, nunca reutilizar run previo. Continuar con mismo ID y evidencia real por LF_PROFILE_NATIVE_RESUME_REQUEST_V1 (screen/RAW/V3) hasta 11/11 COMPLETED READY, sin repetir autorización dentro del mismo alcance. CURRENT_CONTEXT_REVIEW es solo read_only/no_write/no_promotion, sin independencia simulada.
- Validación: Criterio canónico LF: Router ACT-0001 entrega Gate2 VALID, sin ejecutar el perfil ni transportar credenciales. El perfil inicia una ejecución distinta mediante LF_PROFILE_NATIVE_BEGIN_REQUEST_V1 en GitHub OIDC -> Edge -> RPC autorizado, con service_role exclusivamente dentro de Edge. Las etapas posteriores reutilizan el mismo execution_id y registran screen_selection, RAW real, output_validate y dictamen V3 con procedencia verificable. El cierre requiere exactamente 11/11 STEP_PASS_WITH_EVIDENCE, semantic_judge 70 y report_output 80 con trust_validation válido, ejecución COMPLETED y terminal READY en Supabase. Controles de permisos: supabase_read_only_user sin EXECUTE para admit_v2; service_role con EXECUTE. Evidencia positiva: tres ejecuciones distintas, EXEC-PROFILE-GATE2-31340B34D5B0E320E3B83C00, EXEC-PROFILE-GATE2-93CEF1403D252A61F5EC2AC8 y EXEC-PROFILE-GATE2-1B544082A880C107E66BCBD1; GitHub Actions 41293887404, 41296096617 y 41296832156. Este certificado acredita el transporte y cierre de los perfiles, no modifica reglas de negocio ni acredita producción.

### LF-TRAIN-POSTAPPLY-STOP-FAILFORWARD-20261129-001 — POST-APPLY STOP obliga fail-forward y no reutilizar versión
- Autoridad: RECOMENDACION · Origen: LF Merge Train fail-forward
- Severidad: HIGH · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: POST_APPLY_STOP_REUSE_VERSION_RISK
- Causa raíz: La versión fallida queda consumida para el flujo gobernado del PR y debe sustituirse por una migración mayor nueva.
- Prevención: Ante POST-APPLY STOP: cerrar/sustituir el PR fallido, crear migración de versión mayor desde main vigente, revalidar HEAD exacto y entrar nuevamente al Train. Nunca reutilizar ni retimestamp manualmente la versión fallida.
- Validación: PR #4866: versión 20261129220000 no aplicada en ledger de producción; fail-forward usa 20261129223000 y Train debe aplicar una sola vez.

### SALY-CREATIVE-EXACT-VISUAL-QA-DETERMINISTIC-COMPOSITE-20261130-001 — QA visual exacto requiere composición determinista cuando marca, token y escala son bloqueantes
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: HIGH · Frecuencia: 1 · Categoría: VISUAL_QA_RECOVERY
- Patrón: GENERATIVE_RENDER_CANNOT_ATTEST_EXACT_BRAND_TOKEN_SCALE
- Causa raíz: El render generativo no garantizaba identidad de bytes del logo, valor exacto del token ni conversión pt→px del mockup.
- Prevención: Si QA bloquea por logo exacto/token hex/escala, usar los bytes oficiales como fuente, composición determinista y evidencia cuantitativa: SHA fuente, pixel CTA, ancho de pantalla, factor pt→px y tamaños resultantes.
- Validación: RUN 22 EXITOSO: logo asset 9 SHA 5573f050…, CTA RGB(0,130,0)=#008200, pantalla 616 px/393 pt, monto 34 pt→53 px, CTA 50 pt→78 px, labels 12 pt→19 px; QA PASS.

### SALY-CREATIVE-IDENTITY-VERSION-SCHEMA-READBACK-20261129-001 — Cierre creativo asumió columna status en identity_versions
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: HIGH · Frecuencia: 1 · Categoría: SCHEMA_READBACK
- Patrón: IDENTITY_ELEMENTS_STATUS_VS_IDENTITY_VERSIONS_APPROVAL_STATUS
- Causa raíz: Se codificó una validación de token sin leer information_schema.columns inmediatamente antes del cambio.
- Prevención: Antes de escribir gates sobre identidad, leer columnas y fila vigente: identity_elements.status=ACTIVE; identity_versions.approval_status=APPROVED y valid_to IS NULL.
- Validación: PR #4869 Train: 42703. Readback posterior confirmó e.status=ACTIVE, v.id=7, v.approval_status=APPROVED, v.valid_to IS NULL y #008200.

### SALY-CREATIVE-ORDER-SWITCH-PROMPT-CONTAMINATION-20261130-001 — Cambio de pedido reutilizó contenido del pedido anterior en llamadas nativas
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: HIGH · Frecuencia: 1 · Categoría: NATIVE_RENDER_HANDOFF
- Patrón: ORDER_SWITCH_WITHOUT_WIRE_SENTINEL_RECHECK
- Causa raíz: El operador no revalidó sentinelas order_id/item_id/prompt_sha y copy del wire inmediatamente antes de invocar el generador.
- Prevención: Antes de cada llamada nativa, leer el RUN activo y verificar al menos order_id, item_id, prompt_sha y dos sentinelas literales del prompt sellado. Si no coinciden con el pedido actual, bloquear la generación. No confiar en el contexto conversacional previo.
- Validación: Pedido 22 final: RUN 22 usa prompt 30ca33e6… y artefacto SHA 68deab28…; las salidas contaminadas no aparecen en output_evidence ni detection.

### SALY-V43-CI-PATH-COVERAGE-20261202-001 — Los cambios en el director V4.3 no disparaban su workflow de pruebas
- Autoridad: RECOMENDACION · Origen: SALY Fábrica Digital V4.3
- Severidad: HIGH · Frecuencia: 1 · Categoría: CI_EVIDENCE
- Patrón: CI_TRIGGER_PATH_INCOMPLETE
- Causa raíz: Dependencias nuevas no incluidas en el filtro de activación del workflow de pruebas.
- Prevención: Inventariar runtime, tests y carrier en paths; verificar que la corrida corresponde al HEAD y contiene las pruebas específicas antes de Train.
- Validación: PR #5048 agrega rutas; HEAD [REDACTADO] con optical 143539955186 SUCCESS y marcador ART_DIRECTOR_AND_POSTPRODUCTION_PASS.

### TRAIN-MIGRATION-TEST-PATH-BRITTLE-015 — Train-renumbered SQL migration broke tests using hardcoded timestamped filenames
- Autoridad: RECOMENDACION · Origen: Generic prevention across any LF Train-managed migration, not product-owned
- Severidad: MEDIA · Frecuencia: 2 · Categoría: TRANSVERSAL_ENGINEERING
- Patrón: Renumbering a migration during Train sync silently invalidates tests and produces repeated FAIL even when the SQL is correct.
- Causa raíz: Tests coupled source location to a mutable Train-assigned timestamp rather than the stable semantic migration identifier.
- Prevención: In every migration test that must survive Train retimestamping, locate the migration by its stable semantic suffix in supabase/migrations and assert exactly one match. Never hardcode the 14-digit migration version in a test file unless version immutability itself is under test.
- Validación: PR #2598 initial CI FAILED because previous merged SQL filename changed; tests updated to stable suffix glob with unique-match assertion; subsequent test, classification, admission, and route checks succeeded. Train #38522418887 SUCCESS; ledger 20261014062911 and final event 20883 read back.
[VALIDACION_PR4847_RETSTAMP_20261128] Corrected HEAD [REDACTADO]: pg17-disposable SUCCESS, F1 integrated T01-T15 SUCCESS, independent HOST01/HOST02/AUTH-EXEC01 harness SUCCESS, PASE/classify/migration-source-parity SUCCESS.
