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

### LF-ROUTE-PEDIDO-CI-FALLIDO — El CI de un PR generado por la ruta falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 20 · Categoría: CI_GOVERNANCE
- Patrón: ci en failure sobre lf/request, lf/native-integration o lf/generated-t7
- Causa raíz: Variable: revisar el job fallido; las causas repetidas deben catalogarse con su propio código
- Prevención: Correr localmente las pruebas del área del lote antes de entregar y revisar el CHG (número libre, render, check)
- Validación: CI del repo en verde sobre el mismo commit

### LF-ROUTE-PEDIDO-WORKER-FALLIDO — La verificación nativa de la propuesta del worker falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 20 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: LF Worker native en failure para una tarea registrada
- Causa raíz: La propuesta no cumple las pruebas o reglas del lote, o tocó rutas fuera de su alcance
- Prevención: Leer el feedback visible publicado en el pedido, revisar ekb.md y lf_rules.md del lote, y respetar write_path_patterns
- Validación: Feedback visible del worker y CI del PR de integración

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

### LF-ROUTE-PASO-CRECE-HASTA-SU-TOPE — Un paso de la ruta repite en cada corrida el trabajo de todos los pedidos ya cerrados y crece hasta pasar su tope
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: El job de preparación del cierre termina cancelado a los 12 minutos en todas sus corridas, después de semanas en que su duración subía, y un pedido completo en main sigue abierto sin aviso
- Causa raíz: El paso procesaba todo el historial del repositorio en vez de solo lo que esa corrida podía cerrar, sin medir por pedido ni avisar cuando se cortaba; el tope lo detenía pero nadie lo veía crecer
- Prevención: Procesar solo lo que la corrida puede cambiar (pedidos con el issue abierto), primero el del commit que la disparó; leer una sola vez por corrida lo que ya no cambia; no empezar trabajo nuevo pasado un presupuesto de tiempo y dejarlo para la corrida siguiente; escribir una línea por fase y por pedido con su tiempo y sus lecturas; si el paso se corta, avisar en el pedido con un código claro y reintentar una vez
- Validación: pilot/orchestrator/test_chg1114_t9_time.py y el ensayo t9-report de route-rehearsal.yml con los datos reales de req-1520 y req-1571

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

### LF-ROUTE-AVISO-ATADO-A-MINUTOS-DESDE-EL-COMMIT — El despertador de una rutina decide por minutos desde el commit y deja sin aviso los lotes que no son el primero del pedido
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: El barrido de la ruta da PROGRAMMER_WAKE_LEFT_TO_BACKUP para un lote recién registrado y la rutina arranca recién en su corrida horaria
- Causa raíz: El aviso dependía de una ventana de minutos medida desde la hora del commit del registro, más corta que el camino real hasta main, en vez de comprobar si el lote ya había sido avisado
- Prevención: Un aviso por lote e intento: comparar el último evento labeled de la etiqueta con la hora en que el lote quedó listo en main (la integración del registro, o el fin del intento fallido); si es anterior, quitar la etiqueta, comprobar que se quitó y volver a ponerla; si la quita falla, la reintenta el barrido siguiente
- Validación: pilot/orchestrator/test_chg1154_wake_on_ready.py con las horas reales del 22/12/2026

### LF-ROUTE-BRANCH-CONFLICT — Conflicto o diff inválido al preparar Train
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: Bloqueo BRANCH_CONFLICT
- Causa raíz: La mezcla con main puede dejar conflictos o whitespace inválido detectado por git diff --check
- Prevención: Regenerar artefactos derivados con generador limpio y comprobar diff antes de Train; preservar registros existentes
- Validación: Pruebas de regeneración y git diff --check

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

### LF-ROUTE-PASO-CRECE-HASTA-SU-TOPE — Un paso de la ruta repite en cada corrida el trabajo de todos los pedidos ya cerrados y crece hasta pasar su tope
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: El job de preparación del cierre termina cancelado a los 12 minutos en todas sus corridas, después de semanas en que su duración subía, y un pedido completo en main sigue abierto sin aviso
- Causa raíz: El paso procesaba todo el historial del repositorio en vez de solo lo que esa corrida podía cerrar, sin medir por pedido ni avisar cuando se cortaba; el tope lo detenía pero nadie lo veía crecer
- Prevención: Procesar solo lo que la corrida puede cambiar (pedidos con el issue abierto), primero el del commit que la disparó; leer una sola vez por corrida lo que ya no cambia; no empezar trabajo nuevo pasado un presupuesto de tiempo y dejarlo para la corrida siguiente; escribir una línea por fase y por pedido con su tiempo y sus lecturas; si el paso se corta, avisar en el pedido con un código claro y reintentar una vez
- Validación: pilot/orchestrator/test_chg1114_t9_time.py y el ensayo t9-report de route-rehearsal.yml con los datos reales de req-1520 y req-1571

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

### SOURCE-JS-STRING-REPLACE-DOLLAR-SQL-20261128-001 — String.replace de JavaScript puede corromper SQL cuando el reemplazo contiene secuencias dollar
- Autoridad: RECOMENDACION · Origen: Retimestamp-safe SQL suffix on the exact governed data migration
- Severidad: HIGH · Frecuencia: 3 · Categoría: SOURCE_CONTROL_TOOLING
- Patrón: Transformación programática de SQL con replacement strings no literales que contienen dollar, backreferences u otros tokens especiales.
- Causa raíz: Semántica de replacement string de JavaScript aplicada a SQL con caracteres dollar; faltó readback estructural antes de escribir el primer parche.
- Prevención: Para transformar SQL desde JavaScript usar callback de reemplazo, por ejemplo replace(old,()=>replacement), o construcción AST. Antes de escribir exigir invariantes estructurales: una función esperada, pares de dollar-tags, un COMMIT y anclas críticas únicas. Hacer readback exacto del archivo antes de confiar en CI.
- Validación: En PR #4857 la migración se reconstruyó desde el HEAD limpio [REDACTADO] usando callback de reemplazo. Invariantes: compiler=1, function tags=2, qa tags=2, COMMIT=1, semantic interpretation=1, context call=1. HEAD final [REDACTADO] pasó PASE y PG17; PR merge [REDACTADO].

### PROFILE-GATE2-REQUEST-BUSINESS-001 — GATE2 debe conservar el negocio del pedido al compartir perfiles
- Autoridad: RECOMENDACION · Origen: Cierre de los dos pedidos afectados UX y UI. Segunda observación del mismo defecto. Prueba cruzada LF/SALY.
- Severidad: High · Frecuencia: 2 · Categoría: PROFILE_RUNTIME_GOVERNANCE
- Patrón: -
- Causa raíz: En #6427 y #6428 Stage 1 declaró LF. El lector de la vía por frase y el caller exigían LF. El relevo y el inicio conservaron ese valor. El perfil no determina el negocio.
- Prevención: Resolver el negocio desde el pedido y su objetivo en Stage 1, antes de elegir perfil. Validar el catálogo y canal vigentes. Si hay ambigüedad, aclarar el ámbito antes de admitir. Mantener separados los contextos. No cambiar pines ni sellos históricos.
- Validación: Verificar por pedido que Stage 1, Gate 2, handoff, ejecución y fuentes coincidan. Probar el mismo perfil con dos negocios, recibos independientes y 11/11. Ante sello inmutable incorrecto, usar sucesora y disposición gobernada. Comprobar attempts_used antes de afirmar agotamiento.

### IG-M101-SUPABASE-PUBLIC-DEFAULT-RPC-GRANTS-001 — Supabase public schema default EXECUTE grants must be explicitly revoked for new facades
- Autoridad: RECOMENDACION · Origen: M10.1 CP4 role-restricted public facade, sandbox source migration
- Severidad: HIGH · Frecuencia: 1 · Categoría: IG_SECURITY_FACADE
- Patrón: Schema-level default grants can silently expose a SECURITY INVOKER wrapper even when its runtime authority is intended to remain restricted.
- Causa raíz: postgres pg_default_acl for public functions grants EXECUTE directly to anon, authenticated and service_role. Revoking PUBLIC alone does not remove those explicit default privileges.
- Prevención: For each new public facade, query pg_default_acl first; REVOKE specifically from anon and authenticated, and service_role for owner-only dependencies. Verify has_function_privilege across roles in a ROLLBACK transaction, keep SECURITY INVOKER and reuse original function, then Git PR merge, exact migration ledger and DB readback. Do not add SECURITY DEFINER to bypass privilege errors.
- Validación: Initial source rollback failed M101_NEW_FACADE_PUBLIC_ROLE_EXPOSURE. Corrected in PR #2301 and verified: anon/authenticated EXECUTE=false on both new facades; service_role only worker_spec=true, currentness=false. Positive and negative router behavior parity in rollback, no residues. PR#2301 merged main [REDACTADO]; migration 20261012153000 exact Git blob [REDACTADO]. CP4 DONE, no production/runtime activation.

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

### LF-PROMO-42501-VERDICT-READ-20261114-001 — Lectura de veredictos con permisos minimos
- Autoridad: RECOMENDACION · Origen: 412 VIGENTE/166 CANDIDATO; reconstructed verdict, not official receipt; owner unverified
- Severidad: HIGH · Frecuencia: 1 · Categoría: RULE_GOVERNANCE
- Patrón: VERDICT_FUNCTION_NOT_CALLABLE_BY_INSPECTION
- Causa raíz: Falta EXECUTE y USAGE efectiva a la ruta invocadora pese a SECURITY DEFINER.
- Prevención: Ingenieria prepara wrapper SECURITY DEFINER read-only en public, EXECUTE solo service_role, sin grants amplios a anon/authenticated; probar PG17/18.
- Validación: pg_get_functiondef y 42501 observados; wrapper propuesto PR #3898.

### LF-PROMO-SCREEN-CRITERION-MISPLACED-20261114-001 — Umbral de cinco pantallas mal ubicado en puerta de vigencia
- Autoridad: RECOMENDACION · Origen: Owner instruction 2026-11-14. Preserve all historic rule states and policy bindings
- Severidad: HIGH · Frecuencia: 1 · Categoría: RULE_GOVERNANCE
- Patrón: SCREEN_COUNT_CIRCULAR_DEPENDENCY_AND_POLICY_SCOPE_CONFLATION
- Causa raíz: El mapeo regla-pantalla lo realiza Curator y es circular exigir cinco vinculaciones previas. La amplitud transversal y backend exige evidencia de alcance, no cantidad de pantallas.
- Prevención: Separar VIGENTE: calidad+SCOPE_EVIDENCE (1 pantalla, alcance transversal declarado, objeto backend catalogado, o REVIEW_SCOPE sin veto de flujo). Separar POLITICA: 5+ o es_transversal. Conservar paso 70 con juez del mismo contexto e identidad humana. No relabel legacy 262+8 ni cambiar V1.
- Validación: SELECT lf_ops.reglas/reglas_pantallas; pg_get_functiondef V1 MD5=92e8025b70d17e3de7da7206795ed73d; V2 source-first; PG17/18 ROLLBACK; #3854 es promocion de politicas 19/22, no habilita bypass de la ruta regla->politica.

### LF-ROUTE-AVISO-ATADO-A-MINUTOS-DESDE-EL-COMMIT — El despertador de una rutina decide por minutos desde el commit y deja sin aviso los lotes que no son el primero del pedido
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: El barrido de la ruta da PROGRAMMER_WAKE_LEFT_TO_BACKUP para un lote recién registrado y la rutina arranca recién en su corrida horaria
- Causa raíz: El aviso dependía de una ventana de minutos medida desde la hora del commit del registro, más corta que el camino real hasta main, en vez de comprobar si el lote ya había sido avisado
- Prevención: Un aviso por lote e intento: comparar el último evento labeled de la etiqueta con la hora en que el lote quedó listo en main (la integración del registro, o el fin del intento fallido); si es anterior, quitar la etiqueta, comprobar que se quitó y volver a ponerla; si la quita falla, la reintenta el barrido siguiente
- Validación: pilot/orchestrator/test_chg1154_wake_on_ready.py con las horas reales del 22/12/2026
