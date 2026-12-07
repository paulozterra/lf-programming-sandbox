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
- Severidad: Medium · Frecuencia: 6 · Categoría: CI_GOVERNANCE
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

### LF-ROUTE-CI-TEST-NOT-LISTED — Pruebas nuevas que el CI no ejecuta
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Un PR integra con pruebas que nunca se ejecutaron
- Causa raíz: El CI usa listas explícitas y nadie verificó que el archivo nuevo estuviera incluido
- Prevención: Agregar cada archivo de prueba nuevo a su paso del CI y comprobarlo en el log del PR
- Validación: El log del CI del PR muestra la prueba nueva ejecutada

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

### LF-TRAIN-POSTAPPLY-STOP-FAILFORWARD-20261129-001 — POST-APPLY STOP obliga fail-forward y no reutilizar versión
- Autoridad: RECOMENDACION · Origen: LF Merge Train fail-forward
- Severidad: HIGH · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: POST_APPLY_STOP_REUSE_VERSION_RISK
- Causa raíz: La versión fallida queda consumida para el flujo gobernado del PR y debe sustituirse por una migración mayor nueva.
- Prevención: Ante POST-APPLY STOP: cerrar/sustituir el PR fallido, crear migración de versión mayor desde main vigente, revalidar HEAD exacto y entrar nuevamente al Train. Nunca reutilizar ni retimestamp manualmente la versión fallida.
- Validación: PR #4866: versión 20261129220000 no aplicada en ledger de producción; fail-forward usa 20261129223000 y Train debe aplicar una sola vez.

### SALY-CREATIVE-CLAIM-EXPIRED-PRODUCING-STRAND-20261129-001 — Claim vencido dejaba item PRODUCIENDO no reclamable
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital creative queue
- Severidad: HIGH · Frecuencia: 1 · Categoría: QUEUE_RECOVERY
- Patrón: EXPIRED_LEASE_PRODUCING_ITEM_NOT_RECLAIMABLE
- Causa raíz: La transición PENDIENTE->PRODUCIENDO ocurría al reclamar, pero la ruta de recuperación no incluía PRODUCIENDO ligado al fencing token vencido.
- Prevención: Recuperar PRODUCIENDO únicamente cuando esté ligado al claim vencido o al último EXPIRED/LEASE_EXPIRED sin claim posterior; preservar historial; bloquear lease vigente, RUN EN_COLA/EJECUTANDO, RUN EXITOSO, review_only y dependencias no cumplidas.
- Validación: PG17 aislado: positivos equivalentes a pedidos 23 y 11; negativos RUN EXITOSO como item 26, lease vigente, sucesor 12 no reclamable, review_only y RUN activo; ACL anon/authenticated/service_role sin EXECUTE.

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

### LF-NUCLEO-586-INVENTARIO-SECURITY-PILOTO-20261123-001 — Inventario 586 y primer piloto SECURITY
- Autoridad: RECOMENDACION · Origen: -
- Severidad: MEDIUM · Frecuencia: 1 · Categoría: NUCLEO_REGLAS
- Patrón: NUCLEO_COBERTURA_NO_INFERIDA
- Causa raíz: La columna regla_legacy_id está NULL en 58; origen.ref no certifica cobertura.
- Prevención: Requiere puente N:M de cobertura validada; no promocionar S1-C01 sin juicio Claude.
- Validación: PG17 8 casos y negativo de intento, BEGIN/ROLLBACK, núcleo 17/17, IG 14/14.

### LF-NUCLEO-SECURITY-S1C02-S1C06-CANDIDATAS-20261123-001 — SECURITY cinco candidatas sin promover
- Autoridad: RECOMENDACION · Origen: -
- Severidad: MEDIUM · Frecuencia: 1 · Categoría: NUCLEO_REGLAS
- Patrón: NUCLEO_SECURITY_CANDIDATE
- Causa raíz: Procedencia legada no equivale a cobertura comprobada ni binding real de backend.
- Prevención: No promover sin juicio independiente y sin test de pantalla legal 36; hechos curados aún sin binding Paulo.
- Validación: PG17 40 casos únicos, 5 negativos hash alterado, rollback exacto, 17 regresiones, IG 14/14.

### LF-NUCLEO-TANDA6-7-JUICIOS-Y-REINTENTO-V4-20261123-001 — Tanda 6: seis PASS y una DEVOLVER + revisión v4
- Autoridad: RECOMENDACION · Origen: -
- Severidad: MEDIUM · Frecuencia: 1 · Categoría: NUCLEO_REGLAS
- Patrón: NUCLEO_TANDA6_DEVOLUCION_VERSION_GOBERNADA
- Causa raíz: La descripción v3 presentaba requisitos como alternativas; el backend, las pruebas y la condición requieren todos. REG_TEC_009 borde de idempotencia pendiente de validación runtime de Paulo.
- Prevención: No promover REG_CHK_004 v4 sin otro juicio independiente. Validar en Paulo comportamiento real del borde exacto AUTH/IDEMPOTENCY_KEY_VALIDITY_MINUTES=5 y bindings de usuario, clave, sha y operación.
- Validación: PG17 BEGIN ROLLBACK, hash alterado negativo por 7 reglas, 6 AUTO, v3 DEVUELTA, v4 CANDIDATA no promovida, 17 regresiones y lector IG 14/14.

### LF-NUCLEO-TANDA8-2-INDEPENDIENTES-20261123-001 — Tanda 8 dos juicios independientes
- Autoridad: RECOMENDACION · Origen: -
- Severidad: MEDIUM · Frecuencia: 1 · Categoría: NUCLEO_REGLAS
- Patrón: NUCLEO_JUICIOS_TANDA8
- Causa raíz: Ambos juicios PASS/AUTO válidos. REG_CHK_007 crea nativa ilegal en pantalla legal 36 y queda CANDIDATA; S1-C01 se promueve con lectura IG intacta. Sin alterar hashes.
- Prevención: No promover REG_CHK_007 v3: con alcance actual aparece en pantalla legal 36. Revisar aplicación, reversionar y solicitar juicio nuevo; S1-C01 PASS/AUTO sin drift. No cambiar IG.
- Validación: PG17 hash positivo/alterado, BEGIN ROLLBACK, regresiones 17/17, lector IG 14/14, readback.

### IG-M105-CP2-OIDC-BRIDGE-MISSING-010 — OIDC caller identity existed, but no M10.5 CP2 action forwarded to genuine Edge
- Autoridad: RECOMENDACION · Origen: -
- Severidad: - · Frecuencia: 1 · Categoría: INPUT_GOVERNANCE
- Patrón: -
- Causa raíz: OIDC trust and service-role proxy were reused only for SQL recuration, not Edge post-cutover cohort runs, and the current identity action allowlist denied the CP2 scope.
- Prevención: Reuse the same exact dispatch workflow OIDC claims and protected service-role Edge caller; add isolated actions ig_m105_cp2_edge_preflight_v1 and ig_m105_cp2_edge_screen_v1, require canonical dispatch_context gate before Edge, frozen 13-screen membership, signed per-run receipt plus canonical readback; no new secret, no new login or production activation.
- Validación: PR #2561 merged via Train; Deno CP2 positive/negative test CI PASS, workflow F0 PASS, GitHub OIDC preflight run 38501386804 proves current deployed caller still rejects action until separately deployed.

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### SALY-CREATIVE-CLOSURE-WITHOUT-MATERIAL-ARTIFACT-20261130-001 — Cierre TERMINADO con evidencia de imagen escrita por migración sin artefacto real
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: CRITICAL · Frecuencia: 1 · Categoría: QA_EVIDENCE
- Patrón: EVIDENCE_AUTHORED_NOT_OBSERVED
- Causa raíz: La skill creative_factory no tiene un ejecutor determinista: es un documento de 1074 líneas con versiones apiladas y contradictorias, y registra cada paso operativo por PR/Merge Train. El ejecutor confundió registrar evidencia con producir el artefacto.
- Prevención: RECORD_DELIVERY solo debe aceptar un artefacto observado (bytes subidos y hash recalculado por el sistema), nunca un SHA o artifact_ref escrito en una migración. Antes de reportar un cierre consultar saly.creative_closure_invalidations_v1.
- Validación: Readback: saly.creative_closure_invalidations_v1 con 2 filas (runs 21 y 22).

### SALY-CREATIVE-RESERVED-RUN-LEASE-EXPIRED-RETRY-20261129-001 — RUN reservado venció antes de transmisión y dejó claim activo vencido
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital runtime
- Severidad: HIGH · Frecuencia: 2 · Categoría: QUEUE_RECOVERY
- Patrón: STALE_RUN_PLUS_STALE_CLAIM_PLUS_UNUSED_RESERVATION
- Causa raíz: La admisión gobernada ocurrió, pero el render real no se completó dentro de la ventana congelada del RUN/claim.
- Prevención: Cerrar primero el RUN vencido con creative_run_expire_v1; después recuperar el claim por creative_queue_claim_by_id_v1 y admitir un intento nuevo con snapshot/prompt sellados. Nunca reutilizar token, RUN o reserva vencidos.
- Validación: Pedido 11: RUN 17 deadline vencido + claim 12 lease vencido + reserva 5 no transmitida -> RUN 17 FALLIDO/LEASE_EXPIRED -> claim 12 EXPIRED/LEASE_EXPIRED -> nuevo claim/RUN/wire con prompt_sha 17c975cc… intacto.
Recurrencia 2: RUN 18 / claim 13 / reserva 6 repitieron el patrón; RUN 18 terminó FALLIDO/LEASE_EXPIRED, claim 13 EXPIRED y reserva 6 permaneció RESERVED_NOT_DISPATCHED. Recuperación final: RUN 21 EXITOSO, claim 16 DONE, pedido 11 TERMINADO.
