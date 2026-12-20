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
- Severidad: Medium · Frecuencia: 20 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: LF Worker native en failure para una tarea registrada
- Causa raíz: La propuesta no cumple las pruebas o reglas del lote, o tocó rutas fuera de su alcance
- Prevención: Leer el feedback visible publicado en el pedido, revisar ekb.md y lf_rules.md del lote, y respetar write_path_patterns
- Validación: Feedback visible del worker y CI del PR de integración

### LF-ROUTE-PEDIDO-CI-FALLIDO — El CI de un PR generado por la ruta falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 13 · Categoría: CI_GOVERNANCE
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

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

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

### LF-ROUTE-PEDIDO-T7-FALLIDO — Admisión T7 fallida
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 9 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: Bloqueo PEDIDO_T7_FALLIDO
- Causa raíz: La admisión no pudo producir un plan válido; el código específico requiere diagnóstico
- Prevención: Revisar evidencia de A9, reutilización y selección antes de reintentar
- Validación: Pruebas sintéticas T7 y CI exacto del plan

### LF-ROUTE-ANALISIS-SENALES-NO-DERIVABLES — Modificar una pantalla existente bloquea el análisis
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Un pedido sobre una pantalla ya implementada se detiene en análisis
- Causa raíz: La ruta se construyó y probó solo para pantallas nuevas
- Prevención: MODIFY con evidencia positiva atestiguada, as-is en A3, admisión F2 estricta y alcance de modificación en A7/A9
- Validación: Simulación T7 de modifica sobre dos pantallas distintas

### LF-ROUTE-BRANCH-CONFLICT — Conflicto o diff inválido al preparar Train
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: Bloqueo BRANCH_CONFLICT
- Causa raíz: La mezcla con main puede dejar conflictos o whitespace inválido detectado por git diff --check
- Prevención: Regenerar artefactos derivados con generador limpio y comprobar diff antes de Train; preservar registros existentes
- Validación: Pruebas de regeneración y git diff --check

### LF-ROUTE-CI-TEST-NOT-LISTED — Pruebas nuevas que el CI no ejecuta
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Un PR integra con pruebas que nunca se ejecutaron
- Causa raíz: El CI usa listas explícitas y nadie verificó que el archivo nuevo estuviera incluido
- Prevención: Agregar cada archivo de prueba nuevo a su paso del CI y comprobarlo en el log del PR
- Validación: El log del CI del PR muestra la prueba nueva ejecutada

### LF-ROUTE-DATA-VISIBLE-NO-DB-CONN — El comando visible de DATA no recibe conexión a la base
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: El lote DATA falla en el comando visible con error de conexión
- Causa raíz: El puente del Worker no derivaba las variables PG desde DB_*
- Prevención: Derivar las variables PG desde las DB_* validadas en el puente
- Validación: Ensayo T40 de un lote DATA

### LF-ROUTE-EXAM-REFERENCE-OUT-OF-SCOPE — La referencia de un examen incluye archivos de otros lotes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: EXAMINER
- Patrón: El ensayo T40 pasa o falla por archivos fuera de los write_paths del lote
- Causa raíz: La referencia se armó copiando la solución completa del pedido
- Prevención: La referencia contiene solo los write_paths de su lote y se ensaya sobre la base real del registro
- Validación: publish_exam rechaza EXAM_REFERENCE_OUT_OF_SCOPE

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### PROFILE-FORMALIZATION-CURRENT-HEAD-PRODUCER-GAP-001 — Transportar readback de perfil en el HEAD final del Train antes de formalizar
- Autoridad: RECOMENDACION · Origen: Primera formalización integral 007, tras #6167, #6168; análisis estático de la ruta vigente.
- Severidad: Medium · Frecuencia: 1 · Categoría: GOVERNANCE
- Patrón: Profile formalization requires proof bound to the final Train head, but the Train recorder currently transports only the migration head, without profile subtree evidence
- Causa raíz: private.lf_profile_formalization_apply_v1 toma manifest.head_sha y exige PROFILE_SOURCE_CURRENTNESS con binding del árbol y entrypoint; train_execution_manifest(ctx) solo lleva producer, train_run_id, pr, head_sha (y una excepción owner-backfill). El Train sincroniza/retimestamp antes de begin.
- Prevención: Reutilizar productor y ledger L6 en el Train vigente: leer GitHub en el HEAD final después de sincronizar/retimestamp, verificar SHA de árbol/entrypoint y transportar evidencia exacta antes del apply. No incrustar el SHA futuro dentro de la propia migración ni declarar un recibo VERIFIED a partir de la fuente esperada. Cambios de infraestructura por CONTROL_SYSTEM según plan.
- Validación: Inspección de pg_proc de lf_profile_formalization_apply_v1 y lf_record_independent_review_step_v3; búsqueda exacta en repo PROFILE_SOURCE_CURRENTNESS solo encontró soporte SQL y test. Workflow .github/workflows/lf-migration-merge-train.yml líneas 467-500, 644-677 y recorder train_execution_manifest líneas 425-443. Ledger sin recibos de ese tipo al revisar. No se ha ejecutado un apply de formalización.

### SALY-CREATIVE-CLOSURE-WITHOUT-MATERIAL-ARTIFACT-20261130-001 — Cierre TERMINADO con evidencia de imagen escrita por migración sin artefacto real
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: CRITICAL · Frecuencia: 1 · Categoría: QA_EVIDENCE
- Patrón: EVIDENCE_AUTHORED_NOT_OBSERVED
- Causa raíz: La skill creative_factory no tiene un ejecutor determinista: es un documento de 1074 líneas con versiones apiladas y contradictorias, y registra cada paso operativo por PR/Merge Train. El ejecutor confundió registrar evidencia con producir el artefacto.
- Prevención: RECORD_DELIVERY solo debe aceptar un artefacto observado (bytes subidos y hash recalculado por el sistema), nunca un SHA o artifact_ref escrito en una migración. Antes de reportar un cierre consultar saly.creative_closure_invalidations_v1.
- Validación: Readback: saly.creative_closure_invalidations_v1 con 2 filas (runs 21 y 22).

### LF-ROUTE-PEDIDO-T7-FALLIDO — Admisión T7 fallida
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 9 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: Bloqueo PEDIDO_T7_FALLIDO
- Causa raíz: La admisión no pudo producir un plan válido; el código específico requiere diagnóstico
- Prevención: Revisar evidencia de A9, reutilización y selección antes de reintentar
- Validación: Pruebas sintéticas T7 y CI exacto del plan

### SOURCE-JS-STRING-REPLACE-DOLLAR-SQL-20261128-001 — String.replace de JavaScript puede corromper SQL cuando el reemplazo contiene secuencias dollar
- Autoridad: RECOMENDACION · Origen: Retimestamp-safe SQL suffix on the exact governed data migration
- Severidad: HIGH · Frecuencia: 3 · Categoría: SOURCE_CONTROL_TOOLING
- Patrón: Transformación programática de SQL con replacement strings no literales que contienen dollar, backreferences u otros tokens especiales.
- Causa raíz: Semántica de replacement string de JavaScript aplicada a SQL con caracteres dollar; faltó readback estructural antes de escribir el primer parche.
- Prevención: Para transformar SQL desde JavaScript usar callback de reemplazo, por ejemplo replace(old,()=>replacement), o construcción AST. Antes de escribir exigir invariantes estructurales: una función esperada, pares de dollar-tags, un COMMIT y anclas críticas únicas. Hacer readback exacto del archivo antes de confiar en CI.
- Validación: En PR #4857 la migración se reconstruyó desde el HEAD limpio [REDACTADO] usando callback de reemplazo. Invariantes: compiler=1, function tags=2, qa tags=2, COMMIT=1, semantic interpretation=1, context call=1. HEAD final [REDACTADO] pasó PASE y PG17; PR merge [REDACTADO].

### LF-SANDBOX-OIDC-EMPTY-READBACK-20261210-001 — Solicitud OIDC de descubrimiento modular rechazada por consulta de componentes vacía
- Autoridad: RECOMENDACION · Origen: LF Sandbox V2 / LF_COMPONENT_READBACK_V1
- Severidad: HIGH · Frecuencia: 2 · Categoría: TRANSPORT
- Patrón: OIDC_COMPONENT_READBACK_EMPTY_QUERY
- Causa raíz: La solicitud contenía components=[] y no incluía dependency_checks, comparisons, CHECKPOINT ni PINNED_REVISION. El contrato vigente component_readback_contract.mjs rechaza esa combinación como INVALID_REQUEST: empty query. La respuesta HTTP no expuso el detalle en el log; el cambio focal a la consulta válida produjo HTTP 200 con verified=true.
- Prevención: Antes de enviar, validar la consulta con el contrato canónico: incluir componentes o consultas permitidas, o CHECKPOINT/PINNED_REVISION con execution_id según corresponda. No rotar OIDC ni ampliar ACL por un HTTP 400 contractual. Capturar fallo, reproducir, contrastar fuente exacta, corregir solo el input y verificar el readback; no confundir HTTP 200 con selección de oferta ni autorización de efectos.
- Validación: Negativos reales: run 48584610177 y run 48639409099, HTTP 400 verified=false. Positivo focal #5730: run 48639768384 job 149485801112, HTTP 200 verified=true, 4524.77 ms. La selección exacta requiere el contenido del recibo; no se acredita por esta entrada EKB.

### IG-M101-SUPABASE-PUBLIC-DEFAULT-RPC-GRANTS-001 — Supabase public schema default EXECUTE grants must be explicitly revoked for new facades
- Autoridad: RECOMENDACION · Origen: M10.1 CP4 role-restricted public facade, sandbox source migration
- Severidad: HIGH · Frecuencia: 1 · Categoría: IG_SECURITY_FACADE
- Patrón: Schema-level default grants can silently expose a SECURITY INVOKER wrapper even when its runtime authority is intended to remain restricted.
- Causa raíz: postgres pg_default_acl for public functions grants EXECUTE directly to anon, authenticated and service_role. Revoking PUBLIC alone does not remove those explicit default privileges.
- Prevención: For each new public facade, query pg_default_acl first; REVOKE specifically from anon and authenticated, and service_role for owner-only dependencies. Verify has_function_privilege across roles in a ROLLBACK transaction, keep SECURITY INVOKER and reuse original function, then Git PR merge, exact migration ledger and DB readback. Do not add SECURITY DEFINER to bypass privilege errors.
- Validación: Initial source rollback failed M101_NEW_FACADE_PUBLIC_ROLE_EXPOSURE. Corrected in PR #2301 and verified: anon/authenticated EXECUTE=false on both new facades; service_role only worker_spec=true, currentness=false. Positive and negative router behavior parity in rollback, no residues. PR#2301 merged main [REDACTADO]; migration 20261012153000 exact Git blob [REDACTADO]. CP4 DONE, no production/runtime activation.

### IG-VALIDATOR-HANDOFF-PRODUCER-NOT-WIRED-001 — Validator Edge promotion blocked: verified Curator handoff producer not wired
- Autoridad: RECOMENDACION · Origen: -
- Severidad: HIGH · Frecuencia: 1 · Categoría: INPUT_GOVERNANCE_REFACTOR
- Patrón: -
- Causa raíz: Edge Curator v12 calls materialize but does not invoke fn_input_governance_curator_handoff_receipt_v1; no SQL producer references, and zero EVIDENCE_VERIFICATION receipts for input_governance_curator_handoff. New Validator requires receipt before first validation chunk.
- Prevención: Do not deploy the deadline Validator/Agent until an actual Curator→handoff receipt→EVIDENCE_VERIFIER VERIFIED→Validator consumer run is proven end-to-end with rollback and fail-closed negative cases. Repair producer at its canonical owner; do not bypass handoff or invent receipt. Preserve deployment backups and use selective sandbox verification.
- Validación: 2026-10-08: deployed Validator v15 and Agent v14 from GitHub, exact-source sandbox resume 8/8 PASS; preflight detected 0 verified handoff receipts and Curator v12 no producer call. Rolled back to original Edge code (Validator deployed v16, Agent deployed v15), verified exact backup parity and verify_jwt. RPC bridge PR #2002 reverted by PR #2004 and migration rollback applied. M8.8 remains 6/7 pending real post-deploy verification. [IG_M88_UPSTREAM_REPAIRED_20261008] PR #2005 merged [REDACTADO]; migration applied, canonical materialize readback producer/consumer guards true; rollback E2E 47/47 families, 5 continuations + COMPLETED sixth, VERIFIED handoff each, 0 residue. PR #2006 merged [REDACTADO]; service_role-only RPC adapters restored. Edge Agent v16 and Validator v17 deployed exact source with verify_jwt; anon HTTP 403. Authenticated Edge E2E and 30-day performance margin remain unproven, hence checkpoint CHUNK_MARGIN_READBACK PENDING.

### LF-NUCLEO-M1-C03-BACKEND-GUARD-20261123-001 — Regla de recibo bloquea backend sin intento de emisión
- Autoridad: RECOMENDACION · Origen: -
- Severidad: HIGH · Frecuencia: 1 · Categoría: NUCLEO_REGLAS
- Patrón: RECIBO_EMISION_GUARD_AUSENTE
- Causa raíz: Guard de evento omitido para regla BACKEND
- Prevención: Exigir hecho booleano de intento y probar no-emisión con backend inválido; no inferir persistencia de incidencia sin binding.
- Validación: V2 por REVISION canónica; siete casos sintéticos y mutante sin guard; PG17/rollback.

### LF-PE-STEP70-WRITER-DIAGNOSIS-BEFORE-INSERT-20261031-003 — Se atribuyo a tabla/ACL una falla que estaba antes de invocar el RPC
- Autoridad: RECOMENDACION · Origen: EXEC-PROFILE-GATE2-458E10677E34F812D924F11F
- Severidad: HIGH · Frecuencia: 1 · Categoría: PROFILE_RUNTIME_GOVERNANCE
- Patrón: -
- Causa raíz: Se omitio contrastar parametro por parametro y ruta por ruta un step exitoso antes de diagnosticar la falla; se mezclo permiso del conector read-only con la capacidad service_role del workflow.
- Prevención: Ante step ausente: leer EKB, contratos, ACL por rol, core_recorder y evidence_payload del ultimo paso limpio; comparar contra run terminado y migracion gobernada real; separar PRE_INSERT, RPC_REJECTED, INSERT_ERROR y READBACK_FAILED; no modificar escritor sin reproducir error SQL literal.
- Validación: Run 103C8E0 tenia 70/80 PASS via migration 20261031035000/35001. Run 458E1067 se cerro 11/11 mediante GitHub issue #3436 y Actions 41258310552 SIN cambiar RPC, columnas o Core; terminal_authority_receipt READY.

### LF-PROFILE-HANDOFF-DIRECT-42501-OLD-RUN-SUBSTITUTION-001 — Router entrega Gate2 READY pero agente intenta SQL read-only, obtiene 42501 y reutiliza run antiguo
- Autoridad: RECOMENDACION · Origen: Repeated LF Login B2B profile handoff 2026-11-01
- Severidad: HIGH · Frecuencia: 1 · Categoría: PROFILE_RUNTIME_GOVERNANCE
- Patrón: READ_ONLY_DIRECT_PROFILE_ADMISSION_AND_HISTORICAL_EXECUTION_SUBSTITUTION
- Causa raíz: El consumer ignora el inicio OIDC/Edge propio de EJECUCION_PERFIL_LF; CLAUDE.md mezclaba el contrato legacy independiente con el modo V3 CURRENT_CONTEXT_REVIEW y no explicitaba BEGIN desde el handoff.
- Prevención: Leer EKB y el runbook de perfiles. Un Gate2 GATE2_DERIVED_PENDING_GOVERNED_ADMISSION/HANDOFF_CONTEXT_TO_SELECTED_PROFILE obliga al agente a generar LF_PROFILE_NATIVE_BEGIN_REQUEST_V1 con router_context sin cambios y executor_mode GPT_NATIVE, crear Issue Github con label lf-profile-resume-governed y dejar que el workflow use GitHub OIDC->Edge->service_role->RPC canónico. No llamar el admit RPC desde supabase_read_only_user, no ampliar ACL, no mover secrets al Router, no crear dispatcher o ruta directa al perfil. Comprobar nuevo execution_id antes de afirmar recepcion; si no existe, NOT_EXECUTED, nunca reutilizar run previo. Continuar con mismo ID y evidencia real por LF_PROFILE_NATIVE_RESUME_REQUEST_V1 (screen/RAW/V3) hasta 11/11 COMPLETED READY, sin repetir autorización dentro del mismo alcance. CURRENT_CONTEXT_REVIEW es solo read_only/no_write/no_promotion, sin independencia simulada.
- Validación: Criterio canónico LF: Router ACT-0001 entrega Gate2 VALID, sin ejecutar el perfil ni transportar credenciales. El perfil inicia una ejecución distinta mediante LF_PROFILE_NATIVE_BEGIN_REQUEST_V1 en GitHub OIDC -> Edge -> RPC autorizado, con service_role exclusivamente dentro de Edge. Las etapas posteriores reutilizan el mismo execution_id y registran screen_selection, RAW real, output_validate y dictamen V3 con procedencia verificable. El cierre requiere exactamente 11/11 STEP_PASS_WITH_EVIDENCE, semantic_judge 70 y report_output 80 con trust_validation válido, ejecución COMPLETED y terminal READY en Supabase. Controles de permisos: supabase_read_only_user sin EXECUTE para admit_v2; service_role con EXECUTE. Evidencia positiva: tres ejecuciones distintas, EXEC-PROFILE-GATE2-31340B34D5B0E320E3B83C00, EXEC-PROFILE-GATE2-93CEF1403D252A61F5EC2AC8 y EXEC-PROFILE-GATE2-1B544082A880C107E66BCBD1; GitHub Actions 41293887404, 41296096617 y 41296832156. Este certificado acredita el transporte y cierre de los perfiles, no modifica reglas de negocio ni acredita producción.
