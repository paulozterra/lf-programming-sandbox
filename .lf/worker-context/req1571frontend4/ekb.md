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
- Severidad: Medium · Frecuencia: 18 · Categoría: CI_GOVERNANCE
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

### LF-ROUTE-COMPUERTA-VISUAL-SIN-SESION — La compuerta visual no puede medir una pantalla que exige sesión y da cientos de elementos ausentes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Suite visual de una pantalla con regla de sesión (on_missing_token en la ficha) donde casi todos los casos fallan con visible: no visible o count: 0, y la URL final es la del login
- Causa raíz: La compuerta cargaba cada página antes de cualquier preparación y el formato de la suite no podía declarar lo que la pantalla necesita antes de cargarse (sesión simulada y respuestas de su API)
- Prevención: La especificación declara una precondición derivada de la ficha (clave de sesión, operaciones, forma de cada respuesta, valores de sus datos de prueba y la guarda: a dónde va sin sesión); la suite la lleva una vez, la compuerta la aplica antes de cargar cada caso y la limpia después, comprueba la guarda y, si la página igual se va, falla con BROWSER_PAGE_REDIRECTED en vez de cientos de ausencias. El control de fichas avisa si una pantalla con sesión no tiene precondición
- Validación: pilot/ux/test_chg1079_session_gate.py; ensayo route-rehearsal de CHG-1079

### LF-ROUTE-MEDIDA-DE-TIEMPO-SOBRE-PAGINA-SIMPLE — El tiempo de la compuerta visual se midió sobre una página simple y la suite real no cupo en su tope
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Una suite visual que pasa en la medida de la ruta pero en la sesión del examinador o del programador queda con casos sin ejecutar por tiempo (EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite con casos sin ejecutar)
- Causa raíz: La medida no representaba la suite real: menos elementos, sin pasos ni sesión, otro costo por llamada al navegador y elementos con un estilo en línea que los de una página real no tienen
- Prevención: El tiempo de la compuerta se mide sobre una página que tiene de verdad los elementos, estados y sesión de la suite real (pilot/ux/suite_page.py la construye desde la suite, sin estilo en línea), con el costo por llamada del entorno más lento conocido (11 ms) y en el CI; el objetivo es la mitad del tope
- Validación: pilot/ux/test_chg1080_gate_speed.py (test_home_suite_with_mutation_fits_half_the_cap); ensayo route-rehearsal de CHG-1080

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### LF-ROUTE-CHECKS-SOLO-PRIMERA-PAGINA — Un vigilante del CI lee solo la primera página de checks y da un verde falso
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Informe de CI verde que no nombra el workflow ci ni el job de estándares, en un commit con más de 100 checks; después el Train frena con CHECK_FAILED
- Causa raíz: La lectura de la API no paginaba (30 por página por defecto, 100 como máximo) ni comprobaba que estuvieran todos los workflows esperados con su conclusión
- Prevención: Leer todas las páginas (per_page=100 y page=N hasta una página vacía; no confiar en una paginación automática) y, por cada workflow esperado, exigir su corrida sobre el commit exacto con conclusión success. El informe nombra el workflow ci y el job de estándares
- Validación: Informe del vigilante con la corrida del workflow ci sobre el head exacto y el job de estándares en success (PR #1558)

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

### LF-ROUTE-EXAMEN-SIN-SERVICIO-DE-OTRA-PANTALLA — El examen no podía simular un servicio que la pantalla llama pero que está en el contrato de otra pantalla
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Un examen de una pantalla que llama a un servicio de otra pantalla (sesión, cierre de sesión) bloqueado con EXAM_CASE_CONTRADICTS_CONTRACT:...:OPERACION_INEXISTENTE, o con casi todas sus reglas marcadas como no examinables
- Causa raíz: El control del examen solo conocía el contrato del lote; la ficha ya nombraba la operación de la otra pantalla y un contrato versionado la servía, pero el control no los miraba
- Prevención: Una operación que el contrato del lote no sirve se puede simular solo si una regla de la ficha del pedido la nombra tal cual y exactamente un contrato versionado la sirve; la respuesta se valida contra ese contrato con el mismo rigor. Ningún contrato o varios: OPERACION_SIN_CONTRATO u OPERACION_EN_VARIOS_CONTRATOS. publish_exam y la T40 aplican la misma regla
- Validación: pilot/worker_v08/test_chg1081_foreign_operation.py; ensayos route-rehearsal de CHG-1081 (exam-contract y suites-diff)

### LF-ROUTE-LOTE-CONTEXTO-EXCEDE — Un lote no cabe en el contexto del programador y la cadena se frena al registrarlo
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Un lote FRONTEND con especificación visual mide más de 200 000 bytes (CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE o CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES) y la cadena se detiene en el registro del lote
- Causa raíz: La planificación no medía el contexto que cada lote iba a necesitar; el tamaño se conocía recién al armar el contexto del programador, cuando ya no quedaba forma de repartir
- Prevención: Medir cada lote con la misma función de CP3.4 en T7, y otra vez en CP3.6 con sus dependencias integradas. Si no cabe, partirlo por componente (nunca por cantidad de archivos ni truncando material) o llevar pantalla.json y especificacion_visual.json por referencia exacta (ruta y sha256). Las reglas propias del lote nunca van por referencia. Si nada cabe, REPARTO_INSUFICIENTE y decide el owner
- Validación: test_chg1046_context_fit.py, test_chg1047_lot_split.py, test_chg1048_context_split_cp36.py y test_chg1049_context_references.py; ensayo context-split de route-rehearsal.yml (PR #1545, #1559, #1562 y #1563)

### LF-ROUTE-MODIFY-RETAINED-BEHAVIOR-UNPROTECTED — Modificar frontend existente sin pruebas que protejan lo conservado
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: La cadena bloquea REUTILIZACION_INDETERMINADA sobre un archivo de frontend
- Causa raíz: Solo existía protección por pruebas Java y el frontend no tenía pruebas
- Prevención: Suite visible declarativa con verificación por mutación y lote de caracterización antes de modificar
- Validación: Simulación T7 crea el lote de caracterización y la cadena protege su suite

### LF-ROUTE-TOPE-DE-PARCHE-FIJO-EXCEDE-PANTALLA — El tope fijo del parche de 60 000 bytes no alcanza para una pantalla completa con su suite visual
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: La T40 o el Worker fallan con PROPOSAL_INVALID: proposal patch exceeds max_patch_bytes (o PATCH_REJECTED: cumulative patch exceeds max_patch_bytes) en un lote cuyo alcance no se puede reducir, después de que publish_exam o la prueba previa lo dieran por bueno
- Causa raíz: Un tope único fijado para lotes pequeños se aplicaba a todos los tipos de lote, y ninguna etapa anterior al Worker comparaba el parche con el tope del lote
- Prevención: El tope sale de una sola regla por tipo de lote (generate_chain.patch_limit: 120 000 para FRONTEND con suite visual, 60 000 para el resto), la usan el plan, la regeneración T26 y el registro simulado de publish_exam y la T40; publish_exam, la T40, la prueba previa y la corrida nativa rechazan antes con PARCHE_EXCEDE_TOPE:<bytes>:<tope> sin cobrar intento, y el ensayo reference-lot corre un parche de entre 60 000 y 120 000 bytes por todos los comandos visibles
- Validación: pilot/worker_v08/test_chg1203_patch_limit.py (regla, rechazo temprano, regeneración de req-1571 que solo cambia el tope del lote visual) y el autoensayo reference-lot-patch-size de route-rehearsal.yml

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

### LF-ROUTE-COMPUERTA-VISUAL-SIN-SESION — La compuerta visual no puede medir una pantalla que exige sesión y da cientos de elementos ausentes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Suite visual de una pantalla con regla de sesión (on_missing_token en la ficha) donde casi todos los casos fallan con visible: no visible o count: 0, y la URL final es la del login
- Causa raíz: La compuerta cargaba cada página antes de cualquier preparación y el formato de la suite no podía declarar lo que la pantalla necesita antes de cargarse (sesión simulada y respuestas de su API)
- Prevención: La especificación declara una precondición derivada de la ficha (clave de sesión, operaciones, forma de cada respuesta, valores de sus datos de prueba y la guarda: a dónde va sin sesión); la suite la lleva una vez, la compuerta la aplica antes de cargar cada caso y la limpia después, comprueba la guarda y, si la página igual se va, falla con BROWSER_PAGE_REDIRECTED en vez de cientos de ausencias. El control de fichas avisa si una pantalla con sesión no tiene precondición
- Validación: pilot/ux/test_chg1079_session_gate.py; ensayo route-rehearsal de CHG-1079

### LF-ROUTE-MEDIDA-DE-TIEMPO-SOBRE-PAGINA-SIMPLE — El tiempo de la compuerta visual se midió sobre una página simple y la suite real no cupo en su tope
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Una suite visual que pasa en la medida de la ruta pero en la sesión del examinador o del programador queda con casos sin ejecutar por tiempo (EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite con casos sin ejecutar)
- Causa raíz: La medida no representaba la suite real: menos elementos, sin pasos ni sesión, otro costo por llamada al navegador y elementos con un estilo en línea que los de una página real no tienen
- Prevención: El tiempo de la compuerta se mide sobre una página que tiene de verdad los elementos, estados y sesión de la suite real (pilot/ux/suite_page.py la construye desde la suite, sin estilo en línea), con el costo por llamada del entorno más lento conocido (11 ms) y en el CI; el objetivo es la mitad del tope
- Validación: pilot/ux/test_chg1080_gate_speed.py (test_home_suite_with_mutation_fits_half_the_cap); ensayo route-rehearsal de CHG-1080

### HARNESS-SALY-MODULE-001 — Reanudar Producto con las fuentes del módulo SALY en la misma ejecución
- Autoridad: RECOMENDACION · Origen: Harness · GATE2 y recuperación del mismo paso · #6045
- Severidad: Medium · Frecuencia: 1 · Categoría: CONTRATO
- Patrón: BLOCK_PRODUCT_CHANNEL_CONTEXT_NOT_RESOLVED
- Causa raíz: La ruta de Producto para SALY distinguía pedidos gráficos y delegaba todos los otros ámbitos a LF.
- Prevención: Resolver negocio, tipo y familias del handoff sellado antes de buscar pantallas. Verificar inventario, versiones únicas y huellas. Ante deriva registrar el fallo, reparar la fuente y revalidar el mismo paso sin sustituir pines, ejecución, plazo ni presupuesto.
- Validación: En E6FDA4B8 comprobar 524 BLOCK, 525 OFFERED, 526 DISPATCHED y 534 STEP_REVALIDATED en context_admission. Confirmar despacho 9065 DONE y cierre 11/11. Las candidatas no otorgan autoridad de efecto.

### NATIVE-CONNECTOR-CLONE-001 — Lectura inicial del repositorio por conector nativo
- Autoridad: RECOMENDACION · Origen: Frente 2 SALY Trabajadores. Análisis documental mediante proceso gobernado.
- Severidad: Low · Frecuencia: 1 · Categoría: OPERACION
- Patrón: NATIVE_CONNECTOR_CLONE_001
- Causa raíz: Se inició Git de red sin terminar de revisar las instrucciones del transporte nativo.
- Prevención: Leer AGENTS.md y CLAUDE.md mediante el conector GitHub antes de iniciar el trabajo. Evitar Git de red local.
- Validación: Verificar el contenido leído en la revisión exacta y PASE del commit.

### PROFILE-ROUTER-TASK-SCOPE — Enviar al Router solo el pedido del perfil y su negocio
- Autoridad: RECOMENDACION · Origen: F10 · Decisión del dueño 21/12/2026 22:47 Lima · ingreso al Router
- Severidad: Low · Frecuencia: 1 · Categoría: BUENA_PRACTICA
- Patrón: PROFILE-ROUTER-TASK-SCOPE
- Causa raíz: Se entregó la coordinación completa al campo literal de la tarea. La referencia de LF coincidió también en SALY.
- Prevención: Separar antes de Stage 1 la tarea literal autorizada de cada perfil y negocio, con alcance, restricciones y fuentes. Mantener auditorías, cola de PR y seguimiento fuera del pedido. Si el alcance no se puede separar, resolverlo antes del alta. No reescribir recibos ni duplicar corridas abiertas.
- Validación: Comparar pedido, negocio, objetivo, hash y relevo autorizados. Comprobar que el pedido de otro negocio no activa su referencia y que compartir huella por sí solo no justifica deprecar una ejecución.

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### GOV-001 — Capacidad operativa asumida o negada sin preflight
- Autoridad: RECOMENDACION · Origen: ACT-0046 / S30-B budget hardening / preflight de capacidad y rutas GitHub
- Severidad: High · Frecuencia: 18 · Categoría: Gobernanza
- Patrón: Antes de una afirmación sobre acceso aparece una conclusión de “puedo/no puedo”, pero no existe discovery de herramientas ni una llamada mínima exitosa o un error literal del sistema objetivo.
- Causa raíz: Se trató la capacidad operativa como una suposición derivada del contexto conversacional en lugar de una propiedad que debe comprobarse mediante discovery y una operación mínima real en la sesión actual.
- Prevención: Ejecutar capability preflight al inicio de todo trabajo operativo: descubrir herramientas, leer el recurso objetivo y verificar las acciones necesarias. No asumir ni disponibilidad ni ausencia por historial, prompt o sesión previa.
- Validación: La traza muestra discovery y readback reales de cada sistema objetivo antes de comunicar capacidad. Si existe escritura requerida, la acción aparece disponible o se conserva el error literal de permisos; no se repite un bloqueo sin nueva evidencia.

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

### CI-FAST-DEEP-FEEDBACK-LOOP-001 — Checks profundos en el critical feedback loop degradan iteración sin mejorar el first-bad-hop
- Autoridad: RECOMENDACION · Origen: main post-merge #908 S30 self-governance overbroad trigger
- Severidad: High · Frecuencia: 15 · Categoría: CI_OPERATIONAL_EFFICIENCY
- Patrón: FAST_DEEP_GATE_SEPARATION
- Causa raíz: El mismo workflow mezcla detección temprana, reproducibilidad profunda e integración extensa sin selección suficiente por superficie de cambio.
- Prevención: Separar Fast Gate y Deep Gate sin relajar controles. Fast por commit/PR solo cuando la evidencia rápida es suficiente para el first-bad-hop. Deep conserva bootstrap/rebuild, PostgreSQL disposable, apply/readback/rollback, runtime/visual y auditorías finales según superficie. Regla enriquecida S28: la clasificación por paths NO puede autorizar FAST por sí sola cuando la familia tiene currentness/runtime material. Para perfiles, FAST exige contexto de aseguramiento derivado por servidor/resolver confiable y sin señales de riesgo; ausencia de contexto o cualquier señal de riesgo, incluso desconocida, fuerza DEEP. Los flags del caller nunca autorizan currentness. No duplicar el resolver: reutilizar la autoridad existente GITHUB_PUBLIC_API_EXACT_REF_V1/runtime server-side. Refuerzo S28-010: currentness GitHub exacto y runtime binding son evidencias distintas. Un profile-only no puede entrar a FAST si el receipt runtime server-derived no está materializado; una bound_revision contenida en una fila bloqueada por trust-context faltante no se eleva a autoridad. Si falta receipt, emitir RUNTIME_BOUND_REVISION_UNAVAILABLE y forzar DEEP. Reutilizar el canal Supabase ya existente en lf-contract-check; no crear puente ni credencial paralela. Refuerzo S28 gold: no etiquetar un DEEP como desperdicio o false-DEEP sólo porque la superficie parezca pequeña. FAST debe tener evidencia positiva de boundary seguro. Card/Skill sin receipt/lifecycle/currentness suficientes permanecen DEEP; optimizar sólo después de demostrar equivalencia de decisión y evidencia.
[S28_PROD_SLICE_20260904] Producción habilitada sólo para PRs estrictamente docs/**: feedback-tier-router puede devolver FAST y omitir los dos jobs profundos de LF Bootstrap Reproducibility. Cualquier superficie no-docs, mixta, workflow, schema, runtime, migration, profile sin receipt, card, skill, adapter, unknown o non-PR permanece DEEP/fail-closed. No usar esta excepción como precedencia para ampliar FAST sin benchmark propio.\n[
- Validación: Benchmark same-HEAD y fire-test representativo. Gate duro: false_fast=0, false_close=0, unknown/final/risk=>DEEP, evidencia obligatoria preservada. Incluir adversarial explícito SOURCE_RUNTIME_MISMATCH sobre una superficie aparentemente FAST. Evidencia S28: primera matriz 84 casos encontró E12 false FAST con clasificador path-only; reparación sandbox agregó server-derived assurance context y regresión completa 84/84 quedó sin false FAST. Antes de promoción, materializar la fuente server-derived en el workflow/carril real y probar canario real; no aceptar señales autoafirmadas por caller. Validación S28-010 real: push profile-only profiles/quality_pack/SKILL.md resolvió GitHub currentness pero quedó DEEP por RUNTIME_BOUND_REVISION_UNAVAILABLE; push docs-only y su eliminación quedaron FAST; el canario profile fue revertido al blob original y el docs canary eliminado. En lf_operation_execution_steps no existen aún receipts GITHUB_PUBLIC_API_EXACT_REF_V1/server_trust_context materializados. Próximo gate: cuando Profile Creator produzca receipt válido, consumirlo por el canal Supabase existente y repetir profile-current FAST / stale-mismatch DEEP con false_fast=0. Validación S28 gold 20260904: A07 card-only y A08 skill-only fueron re-clasificados en el gold de FAST a DEEP usando EKB vigente PROFILE-CARD-RUNTIME-MATERIALIZATION-GAP-001 y GOV-SKILL-DETERMINISTIC-FIRST-REPLICATION-001. Run 33920522057: Lot A 24/24, false_fast=0, false_deep=0, decision_mismatch=0; A-E completos PASS. El clasificador no fue relajado.
[S28_PROD_SLICE_EVIDENCE] PR508 HEAD [REDACTADO] pasó lf-contract-check, Validate LF Packs, schema-bootstrap-probe y v7-runtime-apply-rollback; merge Main [REDACTADO]. Canary PR509 docs-only: router SUCCESS/FAST DOCS_EKB_ONLY_PRODUCTION_SLICE; schema-bootstrap-probe SKIPPED; v7-runtime-apply-rollback SKIPPED; lf-contract-check y pack validators siguieron disparándose. Canary cerrado sin merge y rama resete

### ARC-006 — Evidencia externa monotónica no se invalidaba con degradaciones posteriores
- Autoridad: RECOMENDACION · Origen: CURRENT_CHAT_INPUT_GOVERNANCE_PR179_LIVE_DRIFT_20260819
- Severidad: High · Frecuencia: 5 · Categoría: Arquitectura
- Patrón: EXISTS de success en historial append-only sin orden por autoridad/frescura ni condición de revocación.
- Causa raíz: La regla de verdad fue "alguna vez tuvo éxito" en vez de "la observación autoritativa más reciente es válida para el SHA vigente".
- Prevención: Resolver evidencia por observación vigente y autoritativa ligada a SHA; fallos posteriores, stale o cambio de SHA deben degradar el estado.
- Validación: Insertar secuencias lógicas success→failure, success→stale y success de SHA viejo→nuevo SHA; el estado efectivo final debe degradarse.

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
