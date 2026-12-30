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

## Coincidencias por texto, sin filtrar (búsqueda anterior, conservada por la regla 8)

Búsqueda por texto sin filtrar por origen: puede traer errores de otros proyectos. Se conserva al lado de las anteriores hasta que el owner decida retirarla.

Sin entradas.
