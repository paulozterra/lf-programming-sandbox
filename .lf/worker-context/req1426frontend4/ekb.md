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

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### LF-ROUTE-MODIFY-RETAINED-BEHAVIOR-UNPROTECTED — Modificar frontend existente sin pruebas que protejan lo conservado
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: La cadena bloquea REUTILIZACION_INDETERMINADA sobre un archivo de frontend
- Causa raíz: Solo existía protección por pruebas Java y el frontend no tenía pruebas
- Prevención: Suite visible declarativa con verificación por mutación y lote de caracterización antes de modificar
- Validación: Simulación T7 crea el lote de caracterización y la cadena protege su suite

### LF-ROUTE-DATA-VISIBLE-NO-DB-CONN — El comando visible de DATA no recibe conexión a la base
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: El lote DATA falla en el comando visible con error de conexión
- Causa raíz: El puente del Worker no derivaba las variables PG desde DB_*
- Prevención: Derivar las variables PG desde las DB_* validadas en el puente
- Validación: Ensayo T40 de un lote DATA

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

### LF-ROUTE-DELEGATE-WITHOUT-SIMULATION — Se delega la ejecución sin simular el registro de los lotes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 1 · Categoría: ROUTE_OPERATION
- Patrón: Cada barrido del encadenador descubre una compuerta nueva
- Causa raíz: No se simuló prepare_successor ni las validaciones visibles antes de delegar
- Prevención: Simular registro y validaciones visibles de todos los lotes en un clon antes de delegar
- Validación: Simulación local antes de cada prompt de ejecución

### LF-ROUTE-PEDIDO-FORMULARIO-INVALIDO — T9 rechaza un pedido sin decir por qué
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 1 · Categoría: ROUTE_OPERATION
- Patrón: El pedido no avanza y la corrida de T9 termina en falla sin mensaje
- Causa raíz: El workflow captura la salida de issue_intake y termina antes de imprimirla o comentar
- Prevención: T9 comenta en el issue el código del rechazo; los pedidos se abren solo con la plantilla
- Validación: Issue sin formulario recibe comentario PEDIDO_FORMULARIO_INVALIDO

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### LF-ROUTE-MODIFY-RETAINED-BEHAVIOR-UNPROTECTED — Modificar frontend existente sin pruebas que protejan lo conservado
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: La cadena bloquea REUTILIZACION_INDETERMINADA sobre un archivo de frontend
- Causa raíz: Solo existía protección por pruebas Java y el frontend no tenía pruebas
- Prevención: Suite visible declarativa con verificación por mutación y lote de caracterización antes de modificar
- Validación: Simulación T7 crea el lote de caracterización y la cadena protege su suite

### GOV-038 — Una remediacion de prompt puede pasar un canario y fallar otro semanticamente equivalente
- Autoridad: RECOMENDACION · Origen: P0_FRONTEND_SHELL_REDIRECT_POSTMERGE_CANARY_PR284_20260828
- Severidad: ALTA · Frecuencia: 1 · Categoría: PROFILE_RUNTIME_QUALITY
- Patrón: Se valida la remediacion con un unico canario o con canarios de fraseo homogeneo; el PASS observado se generaliza a toda la clase de entradas equivalentes.
- Causa raíz: La correccion se implemento como FINAL SERIALIZATION GUARD al final del SKILL.md. Esa tecnica de saliencia por posicion es sensible al fraseo del input: el modelo pequeno la aplica en un fraseo y la omite en otro. No existe control determinista que obligue la serializacion en tiempo de ejecucion; el literal solo esta descrito en prosa del perfil.
- Prevención: Exigir un minimo de canarios de fraseo heterogeneo por clase semantica, con criterio all-must-pass y comparacion directo vs Router. Preferir un control determinista de serializacion en el adaptador de runtime sobre una instruccion en prosa dependiente de saliencia. Tratar la divergencia directo/Router como BLOCK_ROUTER_DIRECT_DIVERGENCE y no como varianza aceptable.
- Validación: Repetir ambos canarios sobre el SHA de cierre y comparar el RAW tras Assistant: con trim contra el literal exacto; exigir igualdad byte a byte en los dos y entre si. VALIDADO 2026-08-28: tras retirar el priming negativo (commit c613287, PR #287), los dos canarios de fraseo heterogeneo sobre [REDACTADO] devolvieron el literal exacto de cuatro segmentos: directo 3ac1cd3e-56e6-4b33-8306-18c167e0a6a8 (run 33149700468) y Router e5122ea6-4333-432e-b94a-e333144da635 (run 33149705800), ambos con input_md5 identico al del handoff. Divergencia directo/Router resuelta.

### GOV-PILOT-ADAPTER-RUNTIME-001 — Runtime queue pudo ejecutar Adapter mientras Router canónico lo bloquea
- Autoridad: RECOMENDACION · Origen: LF_SUPABASE_SANDBOX mhwmirqcgxxukpctffuv
- Severidad: HIGH · Frecuencia: 1 · Categoría: GOVERNANCE_ROUTER
- Patrón: PROFILE_RUNTIME_QUEUE_SUCCEEDED != ROUTER_AUTHORIZED cuando el runner puede materializar un adapter cuyo registry canónico sigue runtime_enabled=false.
- Causa raíz: Desalineación entre el runner de EJECUCION_PERFIL_LF, que aplica el runtime capsule del adapter, y la autoridad canónica del Router, que exige adapter_metadata.runtime_enabled=true y runtime autorizado en public.v_lf_fuente_operativa. El adapter sigue CANDIDATO/READ_ONLY/NO_HABILITADO.
- Prevención: Antes de contabilizar cualquier ejecución de perfil con adapter como evidencia de cadena, ejecutar ACT-0001/lf_router_resolve_v1 sobre target exacto y exigir READY_TO_EXECUTE. Un SUCCEEDED de queue no sustituye el gate del Router.
- Validación: Para Product Director, UI Architect y ACT-0051, public.lf_router_resolve_v1 debe retornar READY_TO_EXECUTE; el adapter debe estar autorizado en la fuente canónica. Recién después repetir ejecución y exigir receipt + RAW material + downstream authorization aplicable.

### LF-NUCLEO-MIGRATION-CANDIDATE-LEGACY-COEXISTENCE-20261121-001 — La asociación FK de una candidata migrada puede ocultar la regla legada antes de publicar
- Autoridad: RECOMENDACION · Origen: AM piloto PAYMENTS_CHECKOUT y corte seguro de lector legado
- Severidad: HIGH · Frecuencia: 1 · Categoría: RULE_GOVERNANCE
- Patrón: CANDIDATE_LEGACY_FK_PREMATURE_REPLACEMENT
- Causa raíz: La vista de compatibilidad equipara asociación de candidata con reemplazo; no separa trazabilidad de origen, identidad legada y corte operativo.
- Prevención: En una migración de prueba preservar legadas: entrar por nucleo_regla_proponer_v1, registrar origen MIGRACION con referencias exactas y juicio completo ligado al hash del paquete, sin asignar regla_legacy_id ni publicar hasta una transición de coexistencia validada. No fabricar APROBAR ni confundir pruebas deterministas con juicio semántico. Revisar duplicación visible por código y lectores antes de habilitar publicación; no cerrar puertas antiguas sin aprobación.
Corrección #4524: vista de compatibilidad conserva cada legada sin condición; las reglas de núcleo ligadas por FK, código o referencia de origen MIGRACION lf_ops.reglas quedan solo en la superficie nativa. No equivale a cutover ni autorización de publicación.
- Validación: PASE 44880886628 PG17: 10 candidatas, 10 juicios CONTEXTO_ACTUAL con siete criterios, 10 evaluaciones; 10 hashes falsos rechazados por NUCLEO_JUICIO_HASH_DISTINTO y 9 intentos de publicación rechazados por NUCLEO_PUBLICAR_SIN_PROMOCION; 17/17 regresiones y 17/17 después de rollback. Nueve DEVUELTA, REG_CHK_007 AUTO nota 97 sin publicar. La prueba existente del puente verifica ocultamiento al asignar FK. SELECT después del Train: diez candidatas, cero vigentes, cero FK, 586 legadas idénticas.
PG17 PASE 44883064124 positivo; 44883134661 negativo por AM_COEX_V6_ORIGIN_DUPLICATE; 44883228388 recertificado positivo, PUENTE 8/8 y 17/17 regresiones tras rollback.

### LF-PG-STABLE-SAME-TRANSACTION-SUITE-READBACK-001 — Readback de suite nueva falla al recalcular su revisión dentro de un filtro SQL
- Autoridad: RECOMENDACION · Origen: Adaptive Harness: creación de suite, calificación exacta, readback transaccional
- Severidad: HIGH · Frecuencia: 1 · Categoría: TESTING
- Patrón: LF_TEST_SUITE_REVISION_MISSING en lectura de catálogo recién escrito dentro de un filtro SQL
- Causa raíz: Confirmado: lookup de huella en el filtro de readback no encontró la suite dentro de la misma transacción. Hipótesis no aislada experimentalmente: evaluación anticipada por el planificador de una función STABLE con argumento constante y snapshot previo. No atribuir certeza a la hipótesis del planificador.
- Prevención: Resolver la huella desde la fila visible antes de usarla, volver a leer tras ejecutar la matriz y comparar valores escalares. Conservar checks de identidad, conteos de casos, vigencia y rollback. No cambiar volatilidad global ni relajar el gate para resolver una falla local.
- Validación: Train 48709080908 y 48709566882 fallaron; commit [REDACTADO] separó lookup y comparación. Train 48710505159 SUCCESS; merge [REDACTADO]. Readback: 15/15 PASS, revisión previa intacta, calificación vigente. La reparación está acreditada; la hipótesis exacta de snapshot sigue abierta.

### LF-ROUTE-DATA-VISIBLE-NO-DB-CONN — El comando visible de DATA no recibe conexión a la base
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: El lote DATA falla en el comando visible con error de conexión
- Causa raíz: El puente del Worker no derivaba las variables PG desde DB_*
- Prevención: Derivar las variables PG desde las DB_* validadas en el puente
- Validación: Ensayo T40 de un lote DATA

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

### PROGRAMMING-ANALYSIS-SCOPE-FRONT-CONSISTENCY-001 — Scope readiness must be bidirectionally consistent with material-front coverage
- Autoridad: RECOMENDACION · Origen: PROGRAMMING_AGENT_ANALYSIS_REMEDIATION_V1 + PROGRAMMING_AGENT_PROGRAMMING_REMEDIATION_V1
- Severidad: HIGH · Frecuencia: 1 · Categoría: GOVERNANCE
- Patrón: A REQUIRED/BLOCKED front is present in coverage while one affected scope remains READY because the front was not linked to that scope.
- Causa raíz: The Analysis boundary had both material-front coverage and scope readiness, but no required bidirectional scope-to-front matrix enforcing propagation of blocking fronts into affected scopes.
- Prevención: A9 must emit scope_front_matrix[] and material_front_refs[] per scope. Mapping is bidirectional. REQUIRED+BLOCKED blocks every bound scope; READY forbids BLOCKS effect; REUSE_AS_IS+CLOSED may preserve; NOT_APPLICABLE does not block. PARTIAL_READY and PG-01 admission require every admitted READY scope to be front-clean.
- Validación: Positive: every affected scope/front pair is represented and READY scopes have no BLOCKS effect. Negative: required blocked front omitted from an affected READY scope, one-way mapping mismatch, hidden blocking front, or PARTIAL_READY with a non-clean admitted scope. | 2026-10-09 read-only B2B_APP_SHELL source refresh preflight, PR2071 analysis_a9_b2b_shell_refresh_readback_20261009.md: recorded context v0.9 has 9 scopes, 10 abbreviated fronts, 0 matrix. Current shell v1.0 CANDIDATO; changed state rule, target repo advanced 14 commits; session and support now exist but authenticated consumer proof missing; effective permissions still not sent; 15 relationship references are derivable but canonical A7 source/currentness evidence is missing. A9 does not invent new readiness. Full source-only three-suite regression passed on scalora-vps at head 5b8ed703. Remains ACTIVO until true canonical A7 refreshed and new A9/PG01 receipt checked. | 2026-10-09 A9 live-source REFRESH persisted through public.fn_lf_decision_context_asof_record_v1: context e5adcfbf-e53f-420d-a94a-fad553fa6e48, decision PROGRAMMING_CONTEXT:B2B_APP_SHELL:REFRESH-20261009-001, SHA [REDACTADO]; rollback rehearsal returned NEW_CONTEXT and left 0 rows. Persistent readback 9 scopes, 10 canonical fronts, 15 matrix, SHA parity true, resolver RESOLVED, exact code A9 validator PASS; 0 READY, 7 NEED_MORE_EVIDENCE, 2 BLOCKED, source-only and NOT admitted to PG01. Previous v0.9 context intact. Semantic currentness and real PG01/model E2E remain pending; do not change ACTIVO to RESUELTO. | 2026-10-09 S02 LF_B2B_APP_SHELL source/currentness: LF repo HEAD 994bda4a retains data-shell-version v0.9 and historical Analysis receipt v0.9, while lf_ops.app_shells authority is v1.0 CANDIDATO. B2B-RULE-SHELL-NAV-001 10 module order labels match code 10/10; lf_ops.menu_items has 6 display_order mismatches for B2B_MENU_OFERTAS[REDACTADO]

### PROGRAMMING-B2B-ADMIN-LF-ALL-PERMISSIONS-001 — LF product super-admin must receive every current and future B2B permission
- Autoridad: RECOMENDACION · Origen: -
- Severidad: HIGH · Frecuencia: 1 · Categoría: PROGRAMMING_GOVERNANCE
- Patrón: B2B permission INSERT/UPDATE -> database invariant -> B2B_ADMIN_LF ALLOW mapping. Governance SUPER_ADMIN remains a separate authority plane.
- Causa raíz: Manual permission assignment allowed the super-admin profile to drift behind newly created B2B permissions.
- Prevención: Never rely on frontend constants or periodic manual backfill for LF product super-admin coverage. New B2B permissions must flow through lf_ops.permisos so the invariant trigger executes.
- Validación: Migration merged as [REDACTADO] and applied. Live readback: 44/44 B2B permissions mapped ALLOW to B2B_ADMIN_LF; missing=0. Transactional future-permission probe passed INSERT autogrant and lifecycle status sync, then rollback confirmed zero test residue. Supabase advisors returned no finding specific to the new function/trigger.

### PROGRAMMING-B2B-S07-GOVERNED-RUNTIME-BINDING-001 — B2B support topbar binds governed runtime channels and stays fail-closed when no rows exist
- Autoridad: RECOMENDACION · Origen: -
- Severidad: HIGH · Frecuencia: 1 · Categoría: PROGRAMMING_EXECUTION
- Patrón: LIVE SUPPORT AUTHORITY -> SERVER QUERY -> TYPED HREF MAPPING -> CLIENT ACTIONS; EMPTY AUTHORITY -> DISABLED FALLBACK.
- Causa raíz: Support UI must not couple operational destinations to frontend source and must not invent contacts when governed data is absent.
- Prevención: Keep destination values only in lf_ops.soporte_canales. Do not add contact literals to shell or support-context source. CI must run B2B shell contract tests and build on exact head.
- Validación: Product PR #9 merged successfully as [REDACTADO] after exact-head CI success on run 37717220260. Post-merge source readback confirmed governed support runtime binding and B2B shell contract tests are present on main merge commit. USER_SUPPORT has 3 ACTIVE governed channels.
