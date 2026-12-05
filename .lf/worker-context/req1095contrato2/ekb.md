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
- Severidad: Medium · Frecuencia: 5 · Categoría: CI_GOVERNANCE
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

### SALY-L2A-L2C-RECOVERED-PRODUCIENDO-NOT-HANDOFF-20261129-001 — L2A/L2C rechazaban PRODUCIENDO recuperado aunque el claim nuevo estuviera vigente
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital L2C recovery
- Severidad: HIGH · Frecuencia: 1 · Categoría: QUEUE_RECOVERY
- Patrón: RECOVERED_ITEM_CLAIMED_BUT_L2A_L2C_ITEM_NOT_ELIGIBLE
- Causa raíz: Los contratos L2A/L2C no fueron actualizados junto con la recuperación fail-closed de claims vencidos.
- Prevención: L2A y L2C admiten PRODUCIENDO únicamente con claim ACTIVE vigente para el mismo order/item y sin RUN activo; sin claim siguen fail-closed.
- Validación: Pedido 11: claim 1 vencido -> claim nuevo ACTIVE -> source link verificado -> packet READY; sin claim ambos guards siguen fail-closed.

### SALY-CREATIVE-WIRE-READBACK-SCHEMA-DRIFT-20261129-001 — Readback de wire exigía business_code no emitido por el contrato real
- Autoridad: RECOMENDACION · Origen: Saly Fabrica Digital native wire readback
- Severidad: MEDIUM · Frecuencia: 1 · Categoría: CONTRACT_DRIFT
- Patrón: READBACK_ASSERTS_NON_CONTRACT_FIELD
- Causa raíz: La prueba positiva agregó una aserción no derivada del esquema real de creative_native_render_wire_v1.
- Prevención: Antes de validar claves de un JSON gobernado, derivar la lista de campos del cuerpo real de la función o de evidencia ejecutada; validar solo campos contractuales.
- Validación: Train #4867 run 46318027190: PostgreSQL registró RENDER_WIRE_FROZEN_AUTHORIZED con order_id=11, item_id=15, run_id=16, render_authorized=true y sin business_code; el fallo fue SALY11_WIRE_NOT_AUTHORIZED por esa aserción extra.

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### GOV-ADAPTER-GUARD-AUTHORITY-CONFLICT-001 — Adapter Repair Guard contradice autoridad canónica vigente de creator_asset
- Autoridad: RECOMENDACION · Origen: CREACION_ADAPTER_LF
- Severidad: ALTA · Frecuencia: 2 · Categoría: GOVERNANCE
- Patrón: AUTHORITY_DRIFT_PLUS_ACTIVE_SCOPE_CONCURRENCY
- Causa raíz: Deriva de autoridad entre contrato GitHub legado owner_skill/parent_skill y runtime/Supabase Router-bound vigente. La reparación parcial en Supabase no constituye reconciliación canónica mientras main conserve reglas contradictorias.
- Prevención: No cerrar ni promover Adapter mientras GitHub canonical contract y Supabase enforcement discrepen sobre owner_skill/parent_skill. Reconciliar mediante cambio versionado en fuente canónica y luego repetir canary/readback.
- Validación: PASS FINAL: GitHub main v0.3 alinea CREACION_ADAPTER_LF con ROUTER_BOUND_ONLY, parent_skill_required=false y base adapters/. PR #348 exact-head CI PASS (lf-contract-check, Validate LF Packs, Bootstrap). Supabase Adapter reconciliado post-last-writer a 1 GPT semántico / 16 no-GPT, Router READY_TO_EXECUTE, lifecycle 1/1.

### SALY-F1-CI-SHADOW-CHECK-20261128-001 — Confusión entre paridad PASE omitida y check obligatorio del Train
- Autoridad: RECOMENDACION · Origen: SALY Fabrica Digital F1
- Severidad: HIGH · Frecuencia: 2 · Categoría: GOVERNANCE
- Patrón: CHECK_CARRIER_IDENTITY
- Causa raíz: Se inspeccionó una lista incompleta de workflows en vez de check-runs del HEAD.
- Prevención: Leer lista de checks del Train y consultar check-runs del HEAD exacto, no reactivar el job shadow.
- Validación: #4844: PASE, admission, judge y migration-source-parity SUCCESS; job shadow SKIPPED.
[VALIDACION_SALY_F1_PR4853_CURRENTNESS_20261128] Final Train-assigned head [REDACTADO]: migration-source-parity SUCCESS, pase-merge-gate SUCCESS, PASE SUCCESS and lf-migration-merge-train SUCCESS; PR #4853 merged as [REDACTADO].

### CI-CHANGESET-MANIFEST-SCOPE-ADMISSION-001 — Canonical contract scope rejected required changeset manifest path
- Autoridad: RECOMENDACION · Origen: CHANGESET_GOVERNANCE PR-4 canonical scope admission
- Severidad: HIGH · Frecuencia: 1 · Categoría: CI / CHANGESET GOVERNANCE
- Patrón: New canonical governance surface is introduced but an older preflight scope authority still rejects the path before the new evaluator can run.
- Causa raíz: The legacy LF contract scope allowlist predated CHANGESET_GOVERNANCE and had no narrow admission rule for the new canonical manifest surface.
- Prevención: When introducing a canonical versioned governance surface, update the existing scope validator in the same solution with a narrow syntax-bound admission and negative lookalikes; never bypass the preflight.
- Validación: Exact failure must disappear on PR-4 rerun; intrinsic scope test accepts one canonical changesets/<solution_ref>.json and rejects nested, hidden, YAML and malformed lookalikes.

### GOV-CARD-DEPTH-ORDER-001 — CREACION_CARD_LF tiene depth gates después de contract_judge/close
- Autoridad: RECOMENDACION · Origen: CREACION_CARD_LF source/runtime parity and closure ordering
- Severidad: HIGH · Frecuencia: 1 · Categoría: GOVERNANCE_CONTRACT
- Patrón: GIT_FIRST_STEPS_END_AT_30 + SUPABASE_REQUIRED_DEPTH_31_39 + CONTRACT_JUDGE_28_REQUIRES_ALL_REQUIRED_STEPS_PASS
- Causa raíz: Drift entre fuente GIT_FIRST_YAML y extensiones Supabase de junio: los depth gates fueron anexados después del cierre sin reconciliar el procedimiento Git ni la semántica all_required_steps_pass del contract judge.
- Prevención: Antes de ejecutar Card Factory, reconciliar lista y orden completo de required steps entre Git y Supabase. Los depth gates deben ejecutarse antes del contract judge/close; el judge debe validar required pre-judge steps y el receipt final debe exigir todos los required steps completos. Validar source parity y canary limpio antes de fan-out.
- Validación: CONFIRMED: Git blob [REDACTADO] contiene sólo 15-30. Supabase readback muestra 31-39 required con source SUPABASE-DEPTH-GATE-20260601-001 / SUPABASE-EXAMPLES-DEPTH-20260601-001. Clean canary LF-CARD-CANARY2-CAMPANAS-20260831-001 pasó 1-26 y quedó bloqueado antes de contract_judge; receipt_allowed=false. Source-first fix abierto en PR #361 HEAD [REDACTADO]; Validate LF Packs PASS, lf-contract-check/bootstrap aún in_progress al checkpoint.

### GOV-PROFILE-AGG-JUDGE-SOURCE-DRIFT-001 — Aggregate judge Perfil omitía fail_if canónico close_without_operation_execution
- Autoridad: RECOMENDACION · Origen: -
- Severidad: ALTA · Frecuencia: 1 · Categoría: GOVERNANCE
- Patrón: -
- Causa raíz: Deriva de materialización entre fuente GitHub y registry Supabase.
- Prevención: Antes de promover aggregate judge comparar SHA y pass_if/fail_if contra fuente autora GitHub.
- Validación: PASS: fail_if sincronizado con judge_contrato_perfil_lf.yaml SHA [REDACTADO]; status ACTIVE_ENFORCEMENT.

### LEARNING-BINDING-CLUSTER-MISMATCH-001 — Consumer binding incluyó KB fuera del cluster canónico de la capability
- Autoridad: RECOMENDACION · Origen: LF Aprendizaje Autonomo consumer READ_ONLY binding validation
- Severidad: High · Frecuencia: 1 · Categoría: LEARNING_QUALITY
- Patrón: selected_evidence_refs exactos pueden quedar stale frente a receipts de clasificación posteriores aunque la elegibilidad compuesta KB siga PASS.
- Causa raíz: El binding estático fue construido desde afinidad temática previa sin revalidar la membresía canónica más reciente por KB contra el catálogo dinámico de capability.
- Prevención: Antes de aceptar o versionar un consumer binding, exigir para cada source_learning_id: predicate COMPETENCIA+GROUNDED+consumer_ready, último receipt de taxonomy vigente, lifecycle/eligibility permitidos y cluster intersection con el capability binding. Autoridad debe reducirse eliminando mismatches; no ampliar clusters para hacer pasar refs.
- Validación: PR410 repair: EDUCACION_CREDITICIA excluyó 07999589...,3118e5f0...,663f9684...; NEGOCIACION_DEUDA excluyó f67ffccd.... Source validator validate_product_director_learning_exact_binding_v1.py y CI existente deben demostrar 13/13 exact cluster match.

### LF-NUCLEO-LEGACY-RULES-NOT-EVALUABLE-20261121-001 — Ninguna de las 586 reglas legadas es evaluable por la puerta del núcleo
- Autoridad: RECOMENDACION · Origen: Núcleo de reglas, acople reversible, 2026-11-21
- Severidad: HIGH · Frecuencia: 1 · Categoría: GOVERNANCE
- Patrón: LEGACY_RULES_TEXT_ONLY
- Causa raíz: Las reglas se registraron como texto con metadatos en valor_config, sin un contrato que exigiera condición, pruebas ni autoridad.
- Prevención: Migrar con una ruta explícita: mapear las 167 etiquetas de origen a autoridades, estructurar condición, efecto y pruebas por familia, derivar el alcance común de las reglas de varias pantallas, y que cada regla pase la misma puerta que una nueva.
- Validación: Corrida de sombra del PR #4488 en producción: 586 evaluadas, 0 sin explicar, brechas SIN_ESTRUCTURA 586, SIN_PRUEBAS 586, SIN_AUTORIDAD_REGISTRADA 586, ALCANCE_POR_DERIVAR 252.

### LF-ROUTE-CI-TEST-NOT-LISTED — Pruebas nuevas que el CI no ejecuta
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Un PR integra con pruebas que nunca se ejecutaron
- Causa raíz: El CI usa listas explícitas y nadie verificó que el archivo nuevo estuviera incluido
- Prevención: Agregar cada archivo de prueba nuevo a su paso del CI y comprobarlo en el log del PR
- Validación: El log del CI del PR muestra la prueba nueva ejecutada
