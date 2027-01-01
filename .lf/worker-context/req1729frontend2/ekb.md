# Errores conocidos (EKB) para este lote

Consultado por la ruta antes de implementar (T56, F4.6). Revisa cada uno: si tu cambio puede repetirlo, aplica la prevención y deja la validación como prueba.

Autoridad: lo obligatorio de este lote está en su ficha (pantalla.json, reglas_negocio.json), su contrato y lf_rules.md. Aquí cada entrada dice su autoridad: RECOMENDACION orienta y no reemplaza a la ficha ni al contrato; OBLIGATORIA solo para una regla de prevención promovida por el owner o una STD activa.

El detalle de la consulta (códigos pedidos, filas omitidas y por qué) está en ekb_manifest.json, junto a este archivo.

## Errores de la ruta aplicables a este lote (por código del catálogo)

### LF-ROUTE-PEDIDO-CI-FALLIDO — El CI de un PR generado por la ruta falló
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 21 · Categoría: CI_GOVERNANCE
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

### LF-ROUTE-COMPUERTA-VISUAL-SIN-SESION — La compuerta visual no puede medir una pantalla que exige sesión y da cientos de elementos ausentes
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: Suite visual de una pantalla con regla de sesión (on_missing_token en la ficha) donde casi todos los casos fallan con visible: no visible o count: 0, y la URL final es la del login
- Causa raíz: La compuerta cargaba cada página antes de cualquier preparación y el formato de la suite no podía declarar lo que la pantalla necesita antes de cargarse (sesión simulada y respuestas de su API)
- Prevención: La especificación declara una precondición derivada de la ficha (clave de sesión, operaciones, forma de cada respuesta, valores de sus datos de prueba y la guarda: a dónde va sin sesión); la suite la lleva una vez, la compuerta la aplica antes de cargar cada caso y la limpia después, comprueba la guarda y, si la página igual se va, falla con BROWSER_PAGE_REDIRECTED en vez de cientos de ausencias. El control de fichas avisa si una pantalla con sesión no tiene precondición
- Validación: pilot/ux/test_chg1079_session_gate.py; ensayo route-rehearsal de CHG-1079

### LF-ROUTE-TOPE-DE-PARCHE-FIJO-EXCEDE-PANTALLA — El tope fijo del parche de 60 000 bytes no alcanza para una pantalla completa con su suite visual
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: La T40 o el Worker fallan con PROPOSAL_INVALID: proposal patch exceeds max_patch_bytes (o PATCH_REJECTED: cumulative patch exceeds max_patch_bytes) en un lote cuyo alcance no se puede reducir, después de que publish_exam o la prueba previa lo dieran por bueno
- Causa raíz: Un tope único fijado para lotes pequeños se aplicaba a todos los tipos de lote, y ninguna etapa anterior al Worker comparaba el parche con el tope del lote
- Prevención: El tope sale de una sola regla por tipo de lote (generate_chain.patch_limit: 120 000 para FRONTEND con suite visual, 60 000 para el resto), la usan el plan, la regeneración T26 y el registro simulado de publish_exam y la T40; publish_exam, la T40, la prueba previa y la corrida nativa rechazan antes con PARCHE_EXCEDE_TOPE:<bytes>:<tope> sin cobrar intento, y el ensayo reference-lot corre un parche de entre 60 000 y 120 000 bytes por todos los comandos visibles
- Validación: pilot/worker_v08/test_chg1203_patch_limit.py (regla, rechazo temprano, regeneración de req-1571 que solo cambia el tope del lote visual) y el autoensayo reference-lot-patch-size de route-rehearsal.yml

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

### LF-ROUTE-ORDEN-DE-RUTAS-DISTINTO-EN-EL-WORKER — Un archivo junto a una carpeta que empieza con su mismo nombre hace que el Worker rechace la tarea por el orden de las rutas
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: El Worker o la T40 fallan con TRACKED_SOURCE_UNIVERSE_MISMATCH missing=[] extra=[] después de agregar un archivo o carpeta cuyo nombre empieza con el de una carpeta vecina seguido de un carácter que ordena antes que la barra (espacio, guion o punto, entre otros)
- Causa raíz: El código que agregó la ruta probó sus archivos sin pasar por el Worker real, cuya verificación de la copia de trabajo compara el orden de texto de git con el orden por carpetas del recorrido del disco
- Prevención: La ruta comprueba los dos órdenes del Worker (pilot/worker_v08/path_order.py) en el registro, en la prueba previa y antes de cobrar un intento, en la compuerta de la referencia del examen y en el CI de todo PR; los nombres nuevos de la ruta usan un guion bajo, que ordena igual de las dos formas, y todo cambio que agregue archivos al lote se ensaya con el Worker original
- Validación: pilot/worker_v08/test_chg1202_path_order.py predice exactamente lo que acepta y rechaza el Worker original y el CI corre path_order.py sobre el árbol del PR

### LF-ROUTE-PRUEBA-ATADA-AL-REGISTRO-VIVO — Una prueba exige que una pantalla no esté en el registro vivo de lo implementado y frena el registro de esa pantalla
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: High · Frecuencia: 1 · Categoría: CI_GOVERNANCE
- Patrón: El PR del registro de lo implementado de un pedido falla en el CI en una prueba de ficha o de clasificación (CREATE contra MODIFY) que antes pasaba, sin cambios en la ruta
- Causa raíz: La prueba llamaba a la clasificación con la raíz real del repositorio, que lee el registro de lo implementado y los análisis de los pedidos: un hecho que cambia en cuanto el pedido avanza
- Prevención: Las pruebas de clasificación usan un registro fijo de prueba en una raíz temporal: sin la pantalla da CREATE, con una entrada ATTESTED de la pantalla da MODIFY; una prueba solo afirma sobre el registro real lo que vale con cualquier estado del registro
- Validación: pilot/orchestrator/test_chg1151_home_v2.py pasa con el registro de main y con el del PR que registra la pantalla

### LF-ROUTE-SERVICIO-DUPLICADO-OTRA-PANTALLA — Se planifica construir un servicio que otra pantalla ya implementa
- Autoridad: RECOMENDACION · Origen: LF_ROUTE_SANDBOX
- Severidad: Medium · Frecuencia: 1 · Categoría: PLANNING
- Patrón: Plan de T7 con una obligación BACKEND BUILD_NEW cuyo método y ruta ya están en un contrato versionado y en el registro de implementados de otra pantalla
- Causa raíz: La reutilización miraba las reglas de la misma pantalla, y el cruce por endpoint dependía de un campo que las obligaciones no traen
- Prevención: En la evaluación de reutilización, una regla que declara un servicio que main ya sirve para otra pantalla pasa a REUSE_AS_IS de solo lectura (evidencia implemented_service_other_screen) cuando coinciden el contrato OpenAPI, el registro de implementados y la ficha, nunca por nombre. La dependencia declarada en la ficha sigue mandando
- Validación: test_chg1111_foreign_service.py (PR #1560)

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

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
