# Examen del lote siguiente en paralelo: diseño y mapa de piezas (**no adoptado, 16/12**)

Estado: **no adoptado (decisión del owner, 16/12/2026 17:40)**. Ahorraba entre 5 y 14 minutos en req-1364 y exigía un lugar privado nuevo para los borradores de exámenes, que no se crea. Queda como referencia de diseño. De aquí salió CHG-1010 (los dos huecos de §3.4, que ya existían). En su lugar se acelera la tubería (barrido por evento, examen y registro en una pasada).

Estado original: **diseño, sin código**. La decisión del owner es del 16/12/2026 ("el examen del lote siguiente se escribe en paralelo, mientras el anterior está en curso").
La implementación empieza cuando la cadena UX (#1406 a #1412) esté en main, porque toca `chain_lots.py`, que está en #1410.
Este documento no cambia ningún comportamiento.

## 1. Medición con req-1364 (horas reales, UTC; Lima = UTC−5)

| Hecho | Hora | Desde el anterior |
|---|---|---|
| Registro del BACKEND `req1364backend1` integrado (#1369): su paquete de tarea queda publicado | 06:59:05 | — |
| BACKEND integrado (#1370) | 14:26:32 | **7 h 27 min** con el BACKEND en curso |
| CP3.6 abre `EXAM_REQUEST: req1364frontend2` (#1372) | 14:34:06 | 7 min 34 s (latencia del barrido tras el merge) |
| El examinador pone `examiner-working` | 14:36:33 | 2 min 27 s (la rutina de evento lo toma) |
| PR del examen `exam/req1364frontend2` (#1373) | 14:53:38 | **17 min 05 s** (casos, referencia, mutantes y `publish_exam`) |
| Examen integrado (T40 + Train) | 15:01:00 | 7 min 22 s |
| Borrador de registro del FRONTEND (#1375) | 15:08:49 | 7 min 49 s (barrido siguiente) |
| Registro integrado: GPT puede empezar el FRONTEND | 15:21:24 | 12 min 35 s (T40 del registro + Train) |

Del BACKEND integrado al paquete de tarea del FRONTEND pasaron **54 min 52 s**.
De ese tiempo, **34 min 28 s** dependen del examen (14:26:32 → 15:01:00).

**Qué ahorra el diseño pedido:** solo la parte de **escribir los casos** dentro de los 17 min 05 s del examinador.
Siguen igual:
- las dos latencias de barrido (15 min 23 s);
- la toma de la rutina (2 min 27 s);
- la referencia, los mutantes y la corrida de `publish_exam` sobre el main real;
- el T40 y el Train del examen (7 min 22 s);
- el registro (12 min 35 s).

Con datos públicos no se puede separar cuánto de los 17 min fue escribir casos. Como referencia, el examen BACKEND del mismo pedido, sin navegador, tomó 8 min 57 s de punta a punta (06:25:46 → 06:34:43).
**Estimación: entre 5 y 10 minutos de 55 (10 a 18 %), no 40.**

Palancas que darían más y quedan fuera de este encargo (decide el owner):
- **(a) Escribir antes también el borrador de la referencia**, cuando lo que escribe el lote no toca lo que escribe su dependencia. Es el caso de req-1364: el FRONTEND habla con el BACKEND solo por el contrato, que ya está en main. Así, al entrar la dependencia solo queda correr `publish_exam`. El ahorro estimado sube a unos 10–14 min.
- **(b)** Que el mismo barrido que integra el examen prepare el registro. Evitaría los 7 min 49 s de espera.

## 2. Restricción de fondo: dónde vive el examen escrito antes

Hoy el texto plano del examen, la referencia y los mutantes viven **solo en la carpeta temporal de la sesión** del examinador (EXAMINADOR_AUTOMATICO.md, encabezado y §Nunca).
La clave privada del cifrado existe solo como secreto de GitHub (`PILOT_HOLDOUT_AGE_KEY`; `publish_exam.encrypt_roundtrip`). Por eso el examinador **no puede descifrar** lo que él mismo publicó.

Los casos escritos antes tienen que sobrevivir de una corrida del examinador a otra: horas, y otra sesión. **Necesitan un lugar privado que hoy no existe.** Es decisión del owner:

| Opción | Cómo | A favor | En contra |
|---|---|---|---|
| **A (recomendada)** Repositorio privado del examinador (p. ej. `lf-examiner-drafts`) | El borrador en claro va a `<pedido>/<tarea>/` en ese repo. Se borra al publicar o al descartar. El conector de GitHub de GPT **no** tiene ese repo. | Simple. El examinador ya trabaja con git. Coincide con la regla 4 ("el oráculo vive fuera de este repo"). | El texto plano sale de la carpeta temporal: cambia la regla del examinador. Depende de que el acceso de GPT excluya ese repo (lo configura el owner). |
| B. Sellado en este repo y completado en CI | Los casos se cifran a la clave del repo. La referencia y los mutantes se ensayan en un workflow con el secreto. | El texto plano nunca sale de la sesión. | El examinador itera a ciegas a través del CI (unos 7 min por vuelta). Además hay que reescribir `publish_exam` en dos fases con la señal y la cobertura selladas por separado. Es el cambio más grande. |
| C. Misma sesión | La rutina conserva el borrador en su conversación. | Sin almacenamiento nuevo. | Frágil: un contenedor nuevo o una compactación lo pierden. No es determinista. |
| D. Sin persistencia | Antes solo se validan los casos de forma estática (derivación, contrato, cobertura); al entrar la dependencia se reescriben. | Sin riesgo nuevo. | No ahorra tiempo. |

Una clave propia del examinador no resuelve nada por sí sola, porque su clave privada necesitaría el mismo lugar privado que la opción A.

## 3. Diseño (con la opción A; B y C cambian solo el paso 3.3)

### 3.1 Pedir antes
- **Momento.** Un lote dependiente, todavía sin examen, se pide cuando **cada dependencia no integrada ya tiene su registro en main**: `native_tasks/<dep>.json` y su `proposal_requests/<dep>.task-pack.json`. Además, ninguna dependencia puede estar bloqueada o agotada.
- **Por qué ese punto y no antes:**
  - Al preparar el registro de la dependencia, `publish_pending_plan_refresh` (T26) reescribe las plantillas de **todos** los lotes pendientes. Pedir antes de eso fijaría una clave (`exam_key`, que incluye el sha256 de la plantilla) que T26 cambiaría.
  - Desde el registro de la dependencia, GPT trabaja en ella, y ese tiempo es justo el margen que se aprovecha.
- **Excepciones: se piden como hoy, al integrarse la dependencia.**
  - **Caracterización BACKEND** (CHG-0960): su examen sale del código de main que deja la dependencia, no de la ficha (`plan_lots.py:690-728`).
  - **Dependencias que escriben lo que el examen lee.** Una dependencia pendiente cuyas rutas de escritura cruzan las rutas de contexto, las de escritura o el `contract_context_ref` del lote. Ejemplo: un lote CONTRATO del que depende un BACKEND o un FRONTEND: sin el contrato en main, el brief lo omite en silencio y `check_api_contract` bloquea. La regla es por rutas, no por área, así cubre casos futuros.
- **Dónde:**
  - `request_all_lot_exams`, que hoy salta todo lote con `depends_on` (`chain_lots.py:1450`).
  - El evento TRAIN del merge del registro de la dependencia.
- **Issue.**
  - Mismo título, campos y clave que hoy.
  - Además lleva `<!-- LF_EXAM_EARLY:<tareas de las dependencias> -->` y la línea `- Etapa: anticipado (dependencias en curso: …)`.
  - Etiqueta `exam-request`, como siempre. La rutina de evento lo toma al abrirse, sin cambios.

### 3.2 Estados del issue (nuevo: "escrito, esperando dependencia")

| Estado | Señal | Quién lo pone |
|---|---|---|
| Anticipado, sin tomar | `exam-request` y marcador `LF_EXAM_EARLY` | CP3.6 |
| Escribiendo casos | `examiner-working` | Examinador |
| **Escrito, esperando dependencia** | **`exam-awaiting-dependency`** (nueva) y un comentario `<!-- LF_EXAM_EARLY_CASES:<tarea>:<sha del manifiesto> -->` con el manifiesto público | Examinador |
| Dependencia integrada: completar | Comentario `<!-- LF_EXAM_DEPENDENCY_INTEGRATED:<tarea>:<merge sha> -->`, quita `exam-awaiting-dependency` y pone `exam-retry` | CP3.6 |
| No calza: reescribir | Comentario `EXAM_EARLY_MISFIT:<código>` o `EXAM_EARLY_INPUT_CHANGED:<qué>`, más `exam-retry` | Examinador (o CP3.6 si cambió la plantilla) |
| Descartado | Comentario `<!-- LF_EXAM_EARLY_DISCARDED:<tarea>:<causa> -->` y cierre `not_planned` | CP3.6 |

- **Manifiesto.** Es público y no tiene casos ni datos: `{tarea, pedido, sha de main sobre el que se escribió, sha256 de la plantilla, de la ficha fijada y del contrato del lote, dependencias}`.
- **`exam-retry` como despertador.** Ya es el disparador de la rutina de evento. Usarlo para "completar" hace que **la rutina programada no cambie**. El examinador distingue "completar" de "reintento" por el comentario con marcador.

### 3.3 Qué escribe el examinador antes y qué después
- **Antes** (`EXAMINADOR_AUTOMATICO.md` §3 y el brief, que avisa "Etapa: anticipado"):
  - escribe `exam.py`, `trace.json` (con la derivación por caso) y `not_examinable.json`;
  - pasa un `publish_exam.py --early-cases`, que corre solo los controles que no necesitan código: lint v2/v3, traza y señal, derivación, contrato, cobertura por regla;
  - guarda el borrador en el lugar privado;
  - comenta el manifiesto, pone `exam-awaiting-dependency` y quita `examiner-working`;
  - **no** escribe referencia ni mutantes y **no** abre PR.
- **Después**, al ver `LF_EXAM_DEPENDENCY_INTEGRATED`:
  - clona main (con la dependencia ya integrada) y recupera el borrador;
  - escribe la referencia y los mutantes;
  - corre `publish_exam.py --early <manifiesto>` completo, que hace todo lo de hoy: los controles de CHG-0961, la cobertura por regla de CHG-0937, el doctor, los visibles, la referencia, los mutantes, la sonda de timeout y el presupuesto;
  - publica con el PR `exam/<tarea>`, que corre el T40 y el Train, como hoy;
  - borra el borrador del lugar privado.
- **Presupuesto:** sigue siendo de 2 tareas por corrida, en este orden:
  1. "completar" (GPT espera);
  2. pedidos normales;
  3. casos anticipados (nadie espera, y son más livianos).

### 3.4 Nada se publica antes de que la dependencia esté en main
Hoy eso solo se cumple de forma implícita: el pedido no existe hasta que la dependencia se integra. Ningún paso lo comprueba al publicar. Se agregan tres guardas, que valen para **todo** examen de un lote dependiente, anticipado o no:
- **`publish_exam`:** `EXAM_DEPENDENCY_NOT_INTEGRATED:<dep>`. Lo dispara cualquier `depends_on` sin un commit de integración CP3.5 en el worktree. No cuenta como vuelta: se espera.
- **El T40 de `exam/<tarea>`:** el mismo control, con main como base de control → `REHEARSAL_FAIL:EXAM_DEPENDENCY_NOT_INTEGRATED`.
- **`stale_exam.integration_commit`, por familia:**
  - Hoy busca el nombre exacto de la tarea, así que no ve una dependencia integrada como variante (`req1364frontend22`) ni como sucesor. Este hueco ya existe hoy.
  - Corregirlo hace que `is_stale` (E2) y la guarda nueva vean la integración real.

### 3.5 Si no calza, se reescribe
`publish_exam --early` compara el manifiesto con el main real y frena **antes de publicar**:
- **`EXAM_EARLY_INPUT_CHANGED:<PLANTILLA|FICHA|CONTRATO>`:** cambió un insumo de los casos. Esto devuelve el borrador al examinador para reescribirlo. No cuenta como vuelta.
- **`EXAM_EARLY_MISFIT:<motivo>:<código>`:** con el borrador anticipado, la referencia pasa los visibles del main real, pero el examen no pasa con ella, o un mutante deja de fallar.
  - Es la señal de que los casos supusieron otra firma, otro nombre u otra ruta dentro de lo que permite la ficha.
  - La primera vez no cuenta como vuelta. El examinador revisa lo que los casos suponen de la dependencia y los reescribe.
  - Desde la segunda, cuenta como vuelta normal (máximo 3; después, `examiner-blocked`, como hoy).

**No se gastan intentos de GPT:** sin examen publicado no hay registro, y sin registro GPT no tiene paquete de tarea.
El T40 del PR de examen repite el control del manifiesto (`REHEARSAL_FAIL:EXAM_EARLY_INPUT_CHANGED:<qué>`), así que un examen que no calza nunca llega a main.

### 3.6 Si la dependencia no se integra
CP3.6 agrega un cierre junto a `close_orphan_variant_exam_requests`. Lo aplica a un issue con `LF_EXAM_EARLY` cuya dependencia está en uno de estos casos:
- quedó en `blocked_lot_ids` del pedido (`DEPENDENCIA_BLOQUEADA` o `DEPENDENCIA_AGOTADA`);
- su plan se retiró o cambió (`PLAN_RETIRADO` o `PLANTILLA_CAMBIADA`).

El cierre comenta `LF_EXAM_EARLY_DISCARDED` con la causa y cierra como `not_planned`. El examinador borra el borrador en su corrida siguiente, porque la cola lo muestra como `stale`.

Si el pedido se cierra o se suspende, valen las piezas de hoy: `request_finalize.close_request_exam_requests` y `require_open`.

Hay que cuidar un detalle: hoy, un issue cerrado `not_planned` con la misma clave da `EXAM_REQUEST_PREVIOUSLY_DISCARDED`, y eso **impediría** pedir de nuevo si la dependencia se recupera (por ejemplo, con un sucesor del owner). Por eso `choose_exam_issue` ignora los issues cerrados con `LF_EXAM_EARLY_DISCARDED`.

### 3.7 Pedidos en curso (regla 8)
- Un archivo `pilot/orchestrator/early_exam_v1.json` fija `stage` (`SHADOW` o `ENFORCED`) y `from_request` (el primer número de pedido al que aplica).
- Los pedidos anteriores siguen el flujo de hoy, byte a byte.
- En SHADOW, CP3.6 solo informa lo que habría pedido (`EARLY_EXAM_WOULD_REQUEST`), sin escribir.

## 4. Mapa de piezas

| Pieza | Depende de (hacia atrás) | La usan (hacia adelante) | Qué cambia | Cómo se reconecta | Prueba o ensayo |
|---|---|---|---|---|---|
| `chain_lots.request_all_lot_exams` (CP3.6, LOTS_PLANNED y barrido) | `lots.json` (`depends_on`), `missing_exam`, `request_missing_exam` | barrido y plan nuevo de `process_one_plan` | deja de saltar un lote dependiente cuyas dependencias pendientes están registradas, salvo las excepciones de 3.1 | detrás de `early_exam_v1.json`, con un corte por pedido; sin la config, igual que hoy | pruebas nuevas por caso (registrada, no registrada, CONTRATO, caracterización BACKEND); `test_t49_lifecycle` y `test_t48_*` sin cambio |
| `chain_lots.admit_registration` / `request_missing_exam` / `exam_key` | plantilla en main (sha de `task_spec`), `listed_exam_requests` | `process_one_plan` (lote listo), `s2_exam_issue` | con un issue anticipado abierto y la dependencia integrada: comenta `LF_EXAM_DEPENDENCY_INTEGRATED`, quita `exam-awaiting-dependency` y pone `exam-retry`, en lugar de `EXAMEN_PENDIENTE` sin aviso | si la clave cambió: cierra el anticipado como reemplazado (`LF_EXAM_EARLY_DISCARDED:PLANTILLA_CAMBIADA`) y abre uno nuevo; nunca dos abiertos (evita `EXAM_REQUEST_DUPLICATE` en `exam_issue_lifecycle`, `exam_policy` y S2) | prueba de clave cambiada → un solo issue abierto; `test_t48_new_template_version_distinct_from_closed_issue` sin cambio |
| `chain_lots.prepare_successor` y T26 (`publish_pending_plan_refresh`, `regenerate_template`) | examen en main (`missing_exam` falso), plantillas | registro del lote | **no cambia**: corre después de publicado el examen, como hoy | el pedido anticipado se hace después del T26 de la dependencia (3.1), así su clave ya es la vigente | ensayo E2E (5.1) |
| CP3.6 TRAIN (merge del registro de la dependencia) y `train_handoff` | `exam_issue_lifecycle.close_registered` | `chain-lots.yml` | el evento TRAIN del registro de la dependencia también pide los anticipados | mismo `request_all_lot_exams`, solo lectura de los registros en main | ensayo E2E paso 1 |
| Barrido CP3.6 y `sweep_api_budget` | cuota de la API | todos los pedidos | una lectura más por lote dependiente (registro en main: es local, sin API) y el listado de issues que ya se hace | sin llamadas nuevas a la API salvo los comentarios y etiquetas de las transiciones | `sweep-dry` (`API_CALLS` por fase, base frente a rama) |
| `examiner_queue.build_queue` | issues `exam-request`, `template_matches`, `request_lifecycle` | rutina del examinador (§0) | cubetas nuevas: `awaiting_dependency` (con la etiqueta y la dependencia sin integrar: no se toca) y fase `early` o `complete` en `pending`, ordenada como en 3.3 | `template_matches` sin cambio: si cambian las rutas, queda `stale` | `test_t58_auto_examiner` y pruebas nuevas por cubeta |
| Etiquetas `exam-request`, `examiner-working`, `exam-retry`, `examiner-blocked` y la nueva `exam-awaiting-dependency` | rutina de evento (abierto o `exam-retry`) | examinador, CP3.6, `signal_exam_retry` | una etiqueta nueva; `exam-retry` despierta también el "completar" | la crea CP3.6 como hoy crea `exam-request`; `signal_exam_retry` respeta `examiner-working`, `examiner-blocked` y el PR abierto, como hoy | prueba de la transición; ensayo E2E |
| `exam_issue_lifecycle.close_registered` | merge del registro | `train_handoff` | **no cambia**: cierra el issue al registrar, también un anticipado | — | `test_t9_2_handoff` sin cambio |
| `examiner_brief` | ficha fijada, plantilla, `lots.json`, contexto de main | examinador | sección "Etapa: anticipado": dependencias en curso y la advertencia de que los archivos de contexto de una dependencia pendiente no están; con la regla de 3.1 no falta ninguno | igual que hoy en todo lo demás | prueba de brief anticipado |
| `EXAMINADOR_AUTOMATICO.md` | — | rutina del examinador | §0 (cubetas y orden), §1 (completar frente a reintento), §3 (antes y después), §4 (`--early-cases` y `--early`), §5 (borrar el borrador), §Nunca (lugar privado del borrador) | la rutina programada no cambia: lee este archivo | revisión del owner |
| `publish_exam` (CHG-0961 y CHG-0937) | worktree de main, plantilla, contrato, `exam_reference_gate`, `rule_coverage` | examinador, canario, `route-rehearsal` | `EXAM_DEPENDENCY_NOT_INTEGRATED` para todo lote dependiente; `--early-cases` (solo controles sin código) y `--early` (manifiesto: `EXAM_EARLY_INPUT_CHANGED`, `EXAM_EARLY_MISFIT`); `claude_meta` agrega `written_against` (sha de main) | con todo lo demás igual: un examen sin `--early` se publica como hoy | `test_t31_publish_exam` sin cambio; pruebas nuevas; `rule-coverage`, `reference-gate` y `variant-path` (base frente a rama) |
| T40 `exam-rehearsal` (`exam_rehearsal.py`) | base de control (main), oráculo y referencia | Train (`rehearse` obligatorio) | en `exam/<tarea>`: dependencias integradas y manifiesto sin cambios (`REHEARSAL_FAIL:EXAM_DEPENDENCY_NOT_INTEGRATED`, `…:EXAM_EARLY_INPUT_CHANGED`) | solo códigos cerrados en la salida pública, como hoy | `test_t40_train_rehearsal`; ensayo E2E |
| `exam_reference_gate` | plantilla y registro simulado sobre el worktree | `publish_exam`, T40 | **no cambia**: con la dependencia integrada simula el registro real | — | `reference-gate` |
| `stale_exam` (E2) | historia first-parent | CP3.6, Política C (`verify_exam_retire`) | `integration_commit` por familia (variante y sucesor) | `is_stale` sigue igual para lo publicado: un anticipado se publica después de la dependencia, así que nunca es stale | `test_e2_stale_exam` y caso nuevo con la variante `req1364frontend22` |
| Retiro y variantes (`exam_withdrawal`, `lot_recovery`, CHG-0982/0983/0984) | registro del lote | CP3.6 | **no cambian**: solo actúan sobre lotes registrados; un anticipado todavía no lo está | si la dependencia pasa a un sucesor del owner, el anticipado sigue esperando a la familia; con una plantilla nueva, se reemplaza (fila 2) | `exam-withdrawal`, `variant-path` (base frente a rama) |
| Caracterización FRONTEND | código de main al planificar | el lote FRONTEND que caracteriza (depende de ella) | **no cambia**: no tiene `depends_on` y se pide al planificar, como hoy; el lote que la sigue puede pedirse antes (escribe otra ruta) | — | ensayo E2E (caso 5) |
| Caracterización BACKEND (CHG-0960) | código de main que deja la dependencia | el lote que extiende | **no cambia**: excluida del pedido anticipado (3.1) | — | prueba de exclusión |
| Etapa UX (CHG-1002/1006/1009) | ficha (`visual_spec.json`, `visual_tests.json`), `ux_stage_v1.json` | `generate_chain` (visible `frontend-visual-suite`), contexto de GPT | **no cambia**: las pruebas visuales y la especificación son de la ficha, no de la dependencia; el examen oculto no examina lo visual | si el PR UX cambia la plantilla después, el anticipado se reemplaza (fila 2) | el ensayo E2E corre con la cadena UX ya en main |
| Vigilante (`request-failure-watchdog`, `PEDIDO_ESTANCADO`, `UX_RUTINA_SIN_RESPUESTA`) | merges del Train, workflows, issues `UX_REQUEST` | owner | **no cambia**: ninguno lee los issues `exam-request` ni las etiquetas del examinador | — | `retire-trigger` (base frente a rama) |
| `request_lifecycle` (`require_open`, `verify_drain`) | control de estado del pedido | CP3.6, examinador, `publish_exam` | **no cambia**: `verify_drain` solo espera `examiner-working`; un anticipado en espera no frena una suspensión | al suspender, la cola lo muestra `suspended`, como hoy | `test_request_lifecycle_suspension` sin cambio |
| `request_finalize` (cierre del pedido) | issues abiertos del pedido | H_REPORT | **no cambia**: cierra también los anticipados (`not_planned`) | — | `test_finalize_exam_requests` sin cambio |
| Libro de reglas y H_REPORT (CHG-0944/0911/0937) | lotes integrados y `claude_meta` de su tarea | cierre del pedido, `pg37` | **no cambia**: un examen descartado nunca se publica, así que no tiene `claude_meta` ni deja reglas cubiertas | — | prueba: un descartado no cambia el libro |
| `pilot/metrics/request_timeline.py` | issues `exam-request` | medición | separa "espera de dependencia" (desde `LF_EXAM_EARLY_CASES` hasta `LF_EXAM_DEPENDENCY_INTEGRATED`) de la latencia del examinador; si no, el examen parecería horas más lento | marcadores públicos | prueba con req-1364 sintético |
| Topes de 100 issues abiertos (`exam_policy`, `exam_issue_lifecycle`) | listado de una página | Política C, cierre al registrar | un anticipado como máximo por lote dependiente (hoy hay 1 abierto) | sin cambio | — |
| `MODO_CONTINUO.md` y el protocolo de GPT | registro y paquete de tarea | GPT | **no cambia**: GPT no ve exámenes y espera lo mismo; solo le llega antes | — | — |
| Rutina programada "Examinador LF" | este repo | — | **no cambia** (opción A: necesita acceso de lectura y escritura al repo privado de borradores, lo da el owner) | — | — |
| `CP3_6.md` | — | — | documenta el momento nuevo (hoy no lo documenta) | — | — |

## 5. Ensayo (regla 8)

### 5.1 De punta a punta con req-1364, con exámenes sintéticos (nunca los reales)
Es un tipo nuevo de `route-rehearsal`, `early-exam`. Se modela sobre `variant-path`: en el job del examinador, en un clon desechable, con escrituras registradas y nunca enviadas, y con los exámenes sintéticos de `fixtures/variant_path`. Casos:
1. **Pedido anticipado.** El estado real de req-1364 tal como estaba a las 06:59:05 (registro del BACKEND en main, BACKEND sin integrar). CP3.6 pide `req1364frontend2` con `LF_EXAM_EARLY`. La cola lo da como `pending/early`. `publish_exam --early-cases` pasa. La transición queda en `exam-awaiting-dependency`.
2. **Completar al entrar el BACKEND.** El estado de las 14:26:32. CP3.6 señala `LF_EXAM_DEPENDENCY_INTEGRATED`. `publish_exam --early` publica. El T40 de `exam/` pasa. El barrido siguiente prepara el registro.
3. **No calza.** Un borrador cuyo caso supone otra ruta → `EXAM_EARLY_MISFIT`. Además, la plantilla cambiada en el clon → `EXAM_EARLY_INPUT_CHANGED:PLANTILLA`, y el issue se reemplaza sin quedar dos abiertos. No se publica nada.
4. **La dependencia falla.** El BACKEND en `blocked_lot_ids` (solo en el clon) → `LF_EXAM_EARLY_DISCARDED:DEPENDENCIA_BLOQUEADA`. El libro de reglas queda igual. Un sucesor posterior vuelve a pedir el examen.
5. **Con un lote de caracterización delante.** Pedido sintético con una caracterización FRONTEND y su lote FRONTEND. Además, una caracterización BACKEND, que queda excluida.

### 5.2 Regla 8
- Los pedidos en curso siguen igual por `from_request`.
- Los 18 pedidos (req-175, 180, 186, 275, 286, 391, 619, 652, 973, 1005, 1226, 1306, 1323, 1338, 1364, 825, 1095, 1201) pasan por `t7-dry` y `sweep-dry`, base frente a rama. Debe dar la misma salida; con la config en SHADOW, solo las notas `EARLY_EXAM_WOULD_REQUEST`.
- Los recibos guardados se reproducen igual (PG-06).
- Lo pesado va con `route-rehearsal.yml`, lanzado por el owner. Si no, en local avisando (PostgreSQL en el 5440).

## 6. Orden de PRs (borradores, uno por pieza, en el orden de la cadena)
1. **CHG-1010.** Guardas sin cambiar el momento:
   - `EXAM_DEPENDENCY_NOT_INTEGRATED` en `publish_exam` y en el T40;
   - `integration_commit` por familia.

   Cierra el hueco de hoy y no cambia nada del flujo actual (se ensaya con `variant-path`, `reference-gate` y `rule-coverage`).
2. **CHG-1011.** Estado y cola:
   - marcadores;
   - etiqueta `exam-awaiting-dependency`;
   - cubetas de `examiner_queue`;
   - `choose_exam_issue` ignora los descartados anticipados;
   - `early_exam_v1.json` en SHADOW.
3. **CHG-1012** (después de la cadena UX). CP3.6:
   - pedir antes;
   - señal de dependencia integrada;
   - reemplazo por clave;
   - descarte;
   - `request_timeline`.
4. **CHG-1013.** Examinador:
   - el brief;
   - `publish_exam --early-cases` y `--early`;
   - `EXAMINADOR_AUTOMATICO.md`;
   - el lugar del borrador (según la decisión de §2).
5. **CHG-1014.** El ensayo `early-exam` y, tras él y con el sí del owner, `ENFORCED` desde el pedido siguiente.
