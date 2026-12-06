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

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

### LF-ROUTE-MODIFY-RETAINED-BEHAVIOR-UNPROTECTED — Modificar frontend existente sin pruebas que protejan lo conservado
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: La cadena bloquea REUTILIZACION_INDETERMINADA sobre un archivo de frontend
- Causa raíz: Solo existía protección por pruebas Java y el frontend no tenía pruebas
- Prevención: Suite visible declarativa con verificación por mutación y lote de caracterización antes de modificar
- Validación: Simulación T7 crea el lote de caracterización y la cadena protege su suite

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### GOV-023 — UI Architect podía obtener PASS con output mode y rúbrica incompatibles con su contrato canónico
- Autoridad: RECOMENDACION · Origen: PRODUCT_GAMIFICATION_PROFILE_QUALITY_PR248_MERGED_20260827
- Severidad: ALTA · Frecuencia: 18 · Categoría: QUALITY_GOVERNANCE
- Patrón: Falso PASS cross-artifact: una salida puede parecer buena semánticamente y recibir score máximo aunque use un modo o taxonomía que el propio profile no reconoce.
- Causa raíz: No existía un gate determinista que reconciliara output mode, schema, rubric, score keys, evidence_by_criterion y judge. El mini-judge evaluaba contenido útil pero no la consistencia contractual de los artefactos que definían el profile.
- Prevención: Todo profile con scoring debe tener un validator determinista que valide output mode permitido, schema correspondiente, conjunto exacto de criterios de la rúbrica, evidencia por criterio y compatibilidad del verdict. El mini-judge debe ejecutar ese gate antes de emitir PASS. Convertir el run histórico en regresión negativa permanente.
[ENRIQUECIDO_UI_REMEDIATION_20260827] Además de validar claves/rangos/suma, ligar verdict al umbral de rúbrica: PASS requiere total>=20, layout_precision>0 y handoff_quality>0; evidence_by_criterion debe demostrar el criterio con referencias concretas, no aceptar tokens nominales como PASS/ok. Para existing-screen, exigir evidencia de ejecutabilidad semántica: decision debe nombrar una transformación concreta; implementation_change debe contener objeto/operación/ubicación o estado; acceptance_criteria debe expresar una condición observable y específica. Añadir adversariales de generic-long-text que eviten una simple denylist léxica.
[ENRIQUECIDO_UI_V4_20260827] El validator determinista debe ser total sobre inputs malformados: nunca asumir component_tree/listas antes de type-check; devolver errores estructurados en vez de excepción. Además, no usar el validator estructural como autoridad semántica final: una decisión puede estar perfectamente ligada a component_id/operation/check y aun elegir la transformación equivocada. El mini-judge debe comprobar explícitamente issue evidence -> selected decision -> issue resolved/preserved hierarchy, y los holdouts deben incluir decisiones estructuralmente válidas pero semánticamente dañinas.
[UI_SEMANTIC_AUTHORITY_20260827] Para acciones COPY/RISK/STATE con cambio de significado, el mini-judge debe verificar semantic_authority: el desired state/copy debe estar soportado por input/upstream o ser una reducción conservadora de una claim no respaldada. Una estructura válida no autoriza inventar estados de negocio. El judge debe rechazar cualquier claim nuevo de pago/cierre/eligibilidad/urgencia sin s
- Validación: El artefacto histórico sandbox_runs/ui_architect/home_ruta_claridad_001/worker_output.json debe ser rechazado por el validator endurecido. AFTER debe usar PRODUCTION_UI_SPEC, canonical component tree, las cinco claves exactas de rúbrica y evidence_by_criterion no vacía; checkout Router/direct deben mantener acciones normalizadas equivalentes.
[NEGATIVOS_UI_20260827] Sobre PR238 HEAD [REDACTADO], validate_ui_architect_output.py actualmente ACEPTA tres negativos que deben REJECT: (1) self_verdict=PASS con score total=0/25 y evidence_by_criterion="ok"; (2) score 25/25 con evidence_by_criterion="PASS" sin sustento; (3) remediation_actions con frases genéricas largas como "Ajustar colores, espacios y distribución general" que evitan la denylist. El fix no puede considerarse cerrado hasta que los tres fallen y los positivos comportamentales sigan pasando.
[REGRESION_UI_V4_20260827] Matriz local: 4 positivos frescos PASS (Ruta de Claridad, checkout directo, checkout Router, holdout marketplace real); negativos histórico, BEFORE directo, BEFORE Router, PASS 0/25, evidencia nominal, acciones genéricas, component ref inexistente y category/operation mismatch REJECT sin crash. Un negativo adicional semántico —remover payment_summary y conservar la franja duplicada— sigue siendo aceptado por el validator estructural V4. Debe ser rechazado por judge semántico; por tanto no cerrar UI sólo con validator.
[NEG_UI_HOLDOUT_CLAIM_20260827] Holdout real mockup_marketplace_deuda_b2c.png expone Pago registrado y Tu constancia ya está disponible. Mutación adversarial estructuralmente válida: REPLACE_COPY payment_status -> Deuda cancelada. Validator V4 local la acepta (0 structural errors), pero debe FAIL semánticamente porque payment registered != debt settlement/closure y no existe autoridad upstream para ese nuevo estado. Este caso debe permanecer como holdout semántico.
[REGRESION_PR248] Mantener negativos permanentes: contexto/no-empty URI no autoriza clai

### MINI-JUDGE-STEP-SCOPE-OVERCONSTRAINT-001 — Judge general reutilizado en todos los steps exigía evidencia de cierre en pasos tempranos
- Autoridad: RECOMENDACION · Origen: -
- Severidad: HIGH · Frecuencia: 3 · Categoría: Governance/Judges
- Patrón: General judge con pass_if global -> init_execution necesitaría assertions de readback/cierre. Patrón maduro ACTUALIZACION_PERFIL_LF usa judge estructural general sin pass_if global y judge especializado en pre_write.
- Causa raíz: Un judge global con assertions de fase final sobre steps tempranos fuerza evidencia futura o RETURN_TO_ROUTER aunque el step local sea correcto.
- Prevención: Mantener judge general estructural con required_evidence_keys por step y pass_if/fail_if vacíos. Llevar checks semánticos/currentness a judges especializados del step que realmente puede observarlos.
[MUTATION_PREFLIGHT_FULL_STEP_CONTRACT_20260908] Antes del primer write de una operación gobernada, el preflight debe resolver para TODOS los steps que se pretende ejecutar: step_id, required_evidence_keys, clean/blocked/return result vocabulary y binding/judge ACTIVE_ENFORCEMENT. Leer solo triggers o un subconjunto temprano de steps no es suficiente. Construir los envelopes posteriores únicamente desde esa matriz pre-cargada.
[SEMANTIC_TOKEN_VS_STATE_OVERCONSTRAINT_20260909] Un guard semántico no debe prohibir lexicalmente el nombre de un estado cuando el mismo texto puede aparecer en una regla negativa de seguridad. Para invariantes como no-prebound current_page, inspeccionar ubicaciones ejecutables/estado (keys, bound values, desired_value assignments), no substring global. Mantener adversariales que muten el estado y la ejecución con valores literales.
- Validación: Readback observado: JUDGE-ACTUALIZACION-ESTRATEGIA-LF-v0.1 pass_if=[]/fail_if=[]; prewrite judge conserva 9 pass_if y 8 fail_if. Luego prewrite canary positivo 7/7 PASS.
[OBSERVED_S26_PROFILE_UPDATE_20260908] En EXEC-ACTUALIZACION-PERFIL-UI-ARCHITECT-S26-UPSTREAM-BINDING-20260908-002 el primer batch de steps 70-110 fue rechazado atómicamente por LF_PROD_ENFORCEMENT_BLOCK porque deterministic_validation omitía required_evidence key malformed_input_result. Cero rows 70-110 quedaron persistidos. Tras leer bindings 70-110 completos, el batch corregido persistió 70/80/90/100/110 como STEP_PASS_WITH_EVIDENCE. Prevención: inventario completo de step contracts debe formar parte del preflight, no descubrirse durante post-write persistence.
[PR602_CURRENT_PAGE_FALSE_POSITIVE_20260909] Run 34306102952: V5 8/8 pasó pero boundary suite falló porque el test encontró la palabra current_page dentro de prose de control. Operación separada reemplazó el ban léxico por assertions de state_map.pagination y execution.desired_value; mutaciones current_page=1 en ambos lugares son rechazadas. Run 34306282803: UI_COMPOSER_BOUNDARY_TESTS_PASS 11/11.

### PROGRAMMING-ANALYSIS-CONTEXT-SNAPSHOT-HANDOFF-001 — Analysis must hand Programming a compact resolved context snapshot instead of forcing rediscovery
- Autoridad: RECOMENDACION · Origen: PROGRAMMING_AGENT_ANALYSIS_REMEDIATION_V1 + PROGRAMMING_AGENT_PROGRAMMING_REMEDIATION_V1
- Severidad: HIGH · Frecuencia: 2 · Categoría: GOVERNANCE
- Patrón: Downstream workers re-query canonical sources for already-resolved material facts, or receive a large undifferentiated context blob, causing context loss, duplicate reads and inconsistent interpretation.
- Causa raíz: The Analysis-to-Programming boundary previously specified what facts were required but did not require a compact frozen projection of those resolved facts with a reuse/currentness protocol.
- Prevención: A6 must prepare CANONICAL_IMPLEMENTATION_BINDINGS. A9 must compile PROGRAMMING_CONTEXT_SNAPSHOT_V1 inside ANALYSIS_IMPLEMENTATION_PACKAGE_V1. Small material stable facts travel as canonical_ref + resolved_value; large identified sources as exact_ref; dynamic/staleness-sensitive sources as exact_ref + typed_resolver; irrelevant data is omitted. PG-01 must reuse the snapshot while authority_fingerprint_sha256 remains current. Requery is allowed only for MISSING, STALE, CONTRADICTION, SOURCE_DRIFT or MATERIAL_NEW_QUESTION and must use a typed resolver when available. The snapshot must not choose component structure, framework pattern, endpoint design or internal algorithm; PG-03 retains technical strategy ownership.
- Validación: Positive: PG-01 receives current PROGRAMMING_CONTEXT_SNAPSHOT_V1 with [REDACTADO] refs/fingerprint and performs zero rediscovery while fingerprint is unchanged. Negative: removing snapshot requirement, allowing freeform requery with a typed resolver, transporting a large identified source inline by default, adding CURIOSITY as a requery trigger, or leaking chosen technical strategy must fail deterministic validation. | 2026-10-09 read-only B2B_APP_SHELL source refresh preflight, PR2071 analysis_a9_b2b_shell_refresh_readback_20261009.md: recorded context v0.9 has 9 scopes, 10 abbreviated fronts, 0 matrix. Current shell v1.0 CANDIDATO; changed state rule, target repo advanced 14 commits; session and support now exist but authenticated consumer proof missing; effective permissions still not sent; 15 relationship references are derivable but canonical A7 source/currentness evidence is missing. A9 does not invent new readiness. Full source-only three-suite regression passed on scalora-vps at head 5b8ed703. Remains ACTIVO until true canonical A7 refreshed and new A9/PG01 receipt checked. | 2026-10-09 A9 live-source REFRESH persisted through public.fn_lf_decision_context_asof_record_v1: context e5adcfbf-e53f-420d-a94a-fad553fa6e48, decision PROGRAMMING_CONTEXT:B2B_APP_SHELL:REFRESH-20261009-001, SHA [REDACTADO]; rollback rehearsal returned NEW_CONTEXT and left 0 rows. Persistent readback 9 scopes, 10 canonical fronts, 15 matrix, SHA parity true, resolver RESOLVED, exact code A9 validator PASS; 0 READY, 7 NEED_MORE_EVIDENCE, 2 BLOCKED, source-only and NOT admitted to PG01. Previous v0.9 context intact. Semantic currentness and real PG01/model E2E remain pending; do not change ACTIVO to RESUELTO. | 2026-10-09 S05/S07 LF_B2B_SHELL exact main 994bda4a: 9/9 existing node22 shell contracts PASS; 8/8 direct source behavior tests PASS with isolated mocked responses (S05 ANONYMOUS/UN

### SALY-F1-CI-SHADOW-CHECK-20261128-001 — Confusión entre paridad PASE omitida y check obligatorio del Train
- Autoridad: RECOMENDACION · Origen: SALY Fabrica Digital F1
- Severidad: HIGH · Frecuencia: 2 · Categoría: GOVERNANCE
- Patrón: CHECK_CARRIER_IDENTITY
- Causa raíz: Se inspeccionó una lista incompleta de workflows en vez de check-runs del HEAD.
- Prevención: Leer lista de checks del Train y consultar check-runs del HEAD exacto, no reactivar el job shadow.
- Validación: #4844: PASE, admission, judge y migration-source-parity SUCCESS; job shadow SKIPPED.
[VALIDACION_SALY_F1_PR4853_CURRENTNESS_20261128] Final Train-assigned head [REDACTADO]: migration-source-parity SUCCESS, pase-merge-gate SUCCESS, PASE SUCCESS and lf-migration-merge-train SUCCESS; PR #4853 merged as [REDACTADO].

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

### LF-ROUTE-CI-TEST-NOT-LISTED — Pruebas nuevas que el CI no ejecuta
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Un PR integra con pruebas que nunca se ejecutaron
- Causa raíz: El CI usa listas explícitas y nadie verificó que el archivo nuevo estuviera incluido
- Prevención: Agregar cada archivo de prueba nuevo a su paso del CI y comprobarlo en el log del PR
- Validación: El log del CI del PR muestra la prueba nueva ejecutada

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

### LF-ROUTE-MODIFY-RETAINED-BEHAVIOR-UNPROTECTED — Modificar frontend existente sin pruebas que protejan lo conservado
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: La cadena bloquea REUTILIZACION_INDETERMINADA sobre un archivo de frontend
- Causa raíz: Solo existía protección por pruebas Java y el frontend no tenía pruebas
- Prevención: Suite visible declarativa con verificación por mutación y lote de caracterización antes de modificar
- Validación: Simulación T7 crea el lote de caracterización y la cadena protege su suite
