# Errores conocidos (EKB) para este lote

Consultado por la ruta antes de implementar (T56, F4.6). Revisa cada uno: si tu cambio puede repetirlo, aplica la prevención y deja la validación como prueba.

Autoridad: lo obligatorio de este lote está en su ficha (pantalla.json, reglas_negocio.json), su contrato y lf_rules.md. Aquí cada entrada dice su autoridad: RECOMENDACION orienta y no reemplaza a la ficha ni al contrato; OBLIGATORIA solo para una regla de prevención promovida por el owner o una STD activa.

El detalle de la consulta (códigos pedidos, filas omitidas y por qué) está en ekb_manifest.json, junto a este archivo.

## Errores de la ruta aplicables a este lote (por código del catálogo)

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

### LF-ROUTE-REGRESION-CAPACIDAD-EN-USO — Un cambio de la ruta quita o sustituye algo que funcionaba y el ejercicio se detiene por fallos que antes no existían
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Critical · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: Bloqueos nuevos en una etapa que antes pasaba, justo después de un cambio que sustituye un mecanismo por otro (ejecutor, entorno, espacio de trabajo, criterio de aceptación); los cambios se validaron solo con pruebas sintéticas
- Causa raíz: Se reemplazó un mecanismo en uso por otro sin inventariar de qué dependía el anterior (entorno heredado, git, base limpia, binarios en PATH) y sin ensayar el cambio de punta a punta con un caso real de cada área antes de usarlo en un ejercicio
- Prevención: REGLA DURA del owner (01/12/2026): lo que funciona no se quita. Un cambio que sustituya o retire un mecanismo en uso debe (1) listar explícitamente qué hacía el anterior y de qué dependía, (2) conservar cada una de esas capacidades o declararla retirada con aprobación explícita del owner, y (3) ensayarse de punta a punta con un caso real de cada área afectada (p. ej. un lote BACKEND y uno FRONTEND reales en el entorno real del examinador y del Worker) antes de integrarse o de usarse en un ejercicio. Las pruebas sintéticas y el CI verde no bastan. Ante la duda, el mecanismo nuevo se añade al lado del anterior y el anterior se retira solo cuando el nuevo pasó el ensayo real.
- Validación: Cada CHG que sustituya un mecanismo de la ruta incluye la lista de capacidades del anterior y la evidencia del ensayo real por área (runs o PR); el revisor rechaza el cambio si falta

### LF-ROUTE-MEDIDA-DE-TIEMPO-SOBRE-PAGINA-SIMPLE — El tiempo de la compuerta visual se midió sobre una página simple y la suite real no cupo en su tope
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Una suite visual que pasa en la medida de la ruta pero en la sesión del examinador o del programador queda con casos sin ejecutar por tiempo (EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite con casos sin ejecutar)
- Causa raíz: La medida no representaba la suite real: menos elementos, sin pasos ni sesión, otro costo por llamada al navegador y elementos con un estilo en línea que los de una página real no tienen
- Prevención: El tiempo de la compuerta se mide sobre una página que tiene de verdad los elementos, estados y sesión de la suite real (pilot/ux/suite_page.py la construye desde la suite, sin estilo en línea), con el costo por llamada del entorno más lento conocido (11 ms) y en el CI; el objetivo es la mitad del tope
- Validación: pilot/ux/test_chg1080_gate_speed.py (test_home_suite_with_mutation_fits_half_the_cap); ensayo route-rehearsal de CHG-1080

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

### LF-ROUTE-AVISO-ATADO-A-MINUTOS-DESDE-EL-COMMIT — El despertador de una rutina decide por minutos desde el commit y deja sin aviso los lotes que no son el primero del pedido
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: El barrido de la ruta da PROGRAMMER_WAKE_LEFT_TO_BACKUP para un lote recién registrado y la rutina arranca recién en su corrida horaria
- Causa raíz: El aviso dependía de una ventana de minutos medida desde la hora del commit del registro, más corta que el camino real hasta main, en vez de comprobar si el lote ya había sido avisado
- Prevención: Un aviso por lote e intento: comparar el último evento labeled de la etiqueta con la hora en que el lote quedó listo en main (la integración del registro, o el fin del intento fallido); si es anterior, quitar la etiqueta, comprobar que se quitó y volver a ponerla; si la quita falla, la reintenta el barrido siguiente
- Validación: pilot/orchestrator/test_chg1154_wake_on_ready.py con las horas reales del 22/12/2026

### LF-ROUTE-COMPUERTA-VISUAL-SIN-SESION — La compuerta visual no puede medir una pantalla que exige sesión y da cientos de elementos ausentes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Suite visual de una pantalla con regla de sesión (on_missing_token en la ficha) donde casi todos los casos fallan con visible: no visible o count: 0, y la URL final es la del login
- Causa raíz: La compuerta cargaba cada página antes de cualquier preparación y el formato de la suite no podía declarar lo que la pantalla necesita antes de cargarse (sesión simulada y respuestas de su API)
- Prevención: La especificación declara una precondición derivada de la ficha (clave de sesión, operaciones, forma de cada respuesta, valores de sus datos de prueba y la guarda: a dónde va sin sesión); la suite la lleva una vez, la compuerta la aplica antes de cargar cada caso y la limpia después, comprueba la guarda y, si la página igual se va, falla con BROWSER_PAGE_REDIRECTED en vez de cientos de ausencias. El control de fichas avisa si una pantalla con sesión no tiene precondición
- Validación: pilot/ux/test_chg1079_session_gate.py; ensayo route-rehearsal de CHG-1079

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

### LF-ROUTE-LOTE-CONTEXTO-EXCEDE — Un lote no cabe en el contexto del programador y la cadena se frena al registrarlo
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Un lote FRONTEND con especificación visual mide más de 200 000 bytes (CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE o CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES) y la cadena se detiene en el registro del lote
- Causa raíz: La planificación no medía el contexto que cada lote iba a necesitar; el tamaño se conocía recién al armar el contexto del programador, cuando ya no quedaba forma de repartir
- Prevención: Medir cada lote con la misma función de CP3.4 en T7, y otra vez en CP3.6 con sus dependencias integradas. Si no cabe, partirlo por componente (nunca por cantidad de archivos ni truncando material) o llevar pantalla.json y especificacion_visual.json por referencia exacta (ruta y sha256). Las reglas propias del lote nunca van por referencia. Si nada cabe, REPARTO_INSUFICIENTE y decide el owner
- Validación: test_chg1046_context_fit.py, test_chg1047_lot_split.py, test_chg1048_context_split_cp36.py y test_chg1049_context_references.py; ensayo context-split de route-rehearsal.yml (PR #1545, #1559, #1562 y #1563)

### LF-ROUTE-RECLAMO-EXAMINADOR-HUERFANO — El reclamo del examinador queda huérfano sin señal de vida y el pedido se frena sin aviso
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: EXAMINER
- Patrón: Solicitud de examen marcada en trabajo durante más de una hora, sin comentarios nuevos ni PR, y la cola del examinador sin tareas disponibles
- Causa raíz: El reclamo se diseñó para resolver la carrera entre dos corridas que toman la misma solicitud, no para vencer; faltaban un latido de la sesión y una retoma
- Prevención: El examinador deja una señal de vida por vuelta; la ruta avisa a los 90 minutos sin señal y retoma la tarea sola. Un reclamo sin latido nunca bloquea un pedido de forma indefinida
- Validación: test_chg1045_claim_expiry.py (PR #1543)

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

### LF-ROUTE-MEDIDA-DE-TIEMPO-SOBRE-PAGINA-SIMPLE — El tiempo de la compuerta visual se midió sobre una página simple y la suite real no cupo en su tope
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Una suite visual que pasa en la medida de la ruta pero en la sesión del examinador o del programador queda con casos sin ejecutar por tiempo (EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite con casos sin ejecutar)
- Causa raíz: La medida no representaba la suite real: menos elementos, sin pasos ni sesión, otro costo por llamada al navegador y elementos con un estilo en línea que los de una página real no tienen
- Prevención: El tiempo de la compuerta se mide sobre una página que tiene de verdad los elementos, estados y sesión de la suite real (pilot/ux/suite_page.py la construye desde la suite, sin estilo en línea), con el costo por llamada del entorno más lento conocido (11 ms) y en el CI; el objetivo es la mitad del tope
- Validación: pilot/ux/test_chg1080_gate_speed.py (test_home_suite_with_mutation_fits_half_the_cap); ensayo route-rehearsal de CHG-1080

### LF-ROUTE-TOPE-DE-PARCHE-FIJO-EXCEDE-PANTALLA — El tope fijo del parche de 60 000 bytes no alcanza para una pantalla completa con su suite visual
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: La T40 o el Worker fallan con PROPOSAL_INVALID: proposal patch exceeds max_patch_bytes (o PATCH_REJECTED: cumulative patch exceeds max_patch_bytes) en un lote cuyo alcance no se puede reducir, después de que publish_exam o la prueba previa lo dieran por bueno
- Causa raíz: Un tope único fijado para lotes pequeños se aplicaba a todos los tipos de lote, y ninguna etapa anterior al Worker comparaba el parche con el tope del lote
- Prevención: El tope sale de una sola regla por tipo de lote (generate_chain.patch_limit: 120 000 para FRONTEND con suite visual, 60 000 para el resto), la usan el plan, la regeneración T26 y el registro simulado de publish_exam y la T40; publish_exam, la T40, la prueba previa y la corrida nativa rechazan antes con PARCHE_EXCEDE_TOPE:<bytes>:<tope> sin cobrar intento, y el ensayo reference-lot corre un parche de entre 60 000 y 120 000 bytes por todos los comandos visibles
- Validación: pilot/worker_v08/test_chg1203_patch_limit.py (regla, rechazo temprano, regeneración de req-1571 que solo cambia el tope del lote visual) y el autoensayo reference-lot-patch-size de route-rehearsal.yml

### LF-PG-STABLE-SAME-TRANSACTION-SUITE-READBACK-001 — Readback de suite nueva falla al recalcular su revisión dentro de un filtro SQL
- Autoridad: RECOMENDACION · Origen: Adaptive Harness: creación de suite, calificación exacta, readback transaccional
- Severidad: HIGH · Frecuencia: 1 · Categoría: TESTING
- Patrón: LF_TEST_SUITE_REVISION_MISSING en lectura de catálogo recién escrito dentro de un filtro SQL
- Causa raíz: Confirmado: lookup de huella en el filtro de readback no encontró la suite dentro de la misma transacción. Hipótesis no aislada experimentalmente: evaluación anticipada por el planificador de una función STABLE con argumento constante y snapshot previo. No atribuir certeza a la hipótesis del planificador.
- Prevención: Resolver la huella desde la fila visible antes de usarla, volver a leer tras ejecutar la matriz y comparar valores escalares. Conservar checks de identidad, conteos de casos, vigencia y rollback. No cambiar volatilidad global ni relajar el gate para resolver una falla local.
- Validación: Train 48709080908 y 48709566882 fallaron; commit [REDACTADO] separó lookup y comparación. Train 48710505159 SUCCESS; merge [REDACTADO]. Readback: 15/15 PASS, revisión previa intacta, calificación vigente. La reparación está acreditada; la hipótesis exacta de snapshot sigue abierta.

### LF-ROUTE-AVISO-ATADO-A-MINUTOS-DESDE-EL-COMMIT — El despertador de una rutina decide por minutos desde el commit y deja sin aviso los lotes que no son el primero del pedido
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: El barrido de la ruta da PROGRAMMER_WAKE_LEFT_TO_BACKUP para un lote recién registrado y la rutina arranca recién en su corrida horaria
- Causa raíz: El aviso dependía de una ventana de minutos medida desde la hora del commit del registro, más corta que el camino real hasta main, en vez de comprobar si el lote ya había sido avisado
- Prevención: Un aviso por lote e intento: comparar el último evento labeled de la etiqueta con la hora en que el lote quedó listo en main (la integración del registro, o el fin del intento fallido); si es anterior, quitar la etiqueta, comprobar que se quitó y volver a ponerla; si la quita falla, la reintenta el barrido siguiente
- Validación: pilot/orchestrator/test_chg1154_wake_on_ready.py con las horas reales del 22/12/2026

### LF-ROUTE-COMPUERTA-VISUAL-SIN-SESION — La compuerta visual no puede medir una pantalla que exige sesión y da cientos de elementos ausentes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Suite visual de una pantalla con regla de sesión (on_missing_token en la ficha) donde casi todos los casos fallan con visible: no visible o count: 0, y la URL final es la del login
- Causa raíz: La compuerta cargaba cada página antes de cualquier preparación y el formato de la suite no podía declarar lo que la pantalla necesita antes de cargarse (sesión simulada y respuestas de su API)
- Prevención: La especificación declara una precondición derivada de la ficha (clave de sesión, operaciones, forma de cada respuesta, valores de sus datos de prueba y la guarda: a dónde va sin sesión); la suite la lleva una vez, la compuerta la aplica antes de cargar cada caso y la limpia después, comprueba la guarda y, si la página igual se va, falla con BROWSER_PAGE_REDIRECTED en vez de cientos de ausencias. El control de fichas avisa si una pantalla con sesión no tiene precondición
- Validación: pilot/ux/test_chg1079_session_gate.py; ensayo route-rehearsal de CHG-1079

### LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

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

### LF-ROUTE-RECLAMO-EXAMINADOR-HUERFANO — El reclamo del examinador queda huérfano sin señal de vida y el pedido se frena sin aviso
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: EXAMINER
- Patrón: Solicitud de examen marcada en trabajo durante más de una hora, sin comentarios nuevos ni PR, y la cola del examinador sin tareas disponibles
- Causa raíz: El reclamo se diseñó para resolver la carrera entre dos corridas que toman la misma solicitud, no para vencer; faltaban un latido de la sesión y una retoma
- Prevención: El examinador deja una señal de vida por vuelta; la ruta avisa a los 90 minutos sin señal y retoma la tarea sola. Un reclamo sin latido nunca bloquea un pedido de forma indefinida
- Validación: test_chg1045_claim_expiry.py (PR #1543)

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
