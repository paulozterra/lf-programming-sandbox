# Presupuesto de API de la ruta: auditoría del 15 y 16/12, medición y tubería (CHG-1011)

Encargo del owner del 16/12/2026 (17:40), punto 4 (regla de la ruta desde el 30/11, EKB
`LF-ROUTE-GITHUB-ACTIONS-API-QUOTA`) y punto 3 (tubería). Todo lo de aquí sale de leer el código de main
(0996b318) y de dos barridos en seco con lecturas reales y sin escrituras (`pilot/rehearsal/dry_sweep.py`).
No se lanzó ningún workflow.

## 1. Cuota compartida y frecuencia

- Lectura de CP3.6: token de la App de solo lectura (`LF_GH_READ_TOKEN`, `chain-lots.yml:93-107,155`;
  CHG-0739). Si la App falla, todo cae a `GH_TOKEN` (1000/h por repositorio). Las escrituras siempre usan
  `GH_TOKEN`.
- Frecuencia del barrido: el cron de `r1-reconcile` (cada 10 min) más los barridos que piden los eventos.
  Medido el 15/12 entre 14:30 y 15:15 UTC: 4 barridos en 35 min, unos **7 por hora**. Las corridas por
  evento ("CP3.6 main", al terminar el CI de main) suman de 2 a 4 por hora en horas con Train.
- Una lectura de archivo fijada a un commit (`contents?ref=<sha>`) cuesta 0 en CI cuando el commit está en
  el clon (`request_finalize.MainView.read`, `fetch-depth: 0`). Cuesta 1 llamada solo si main avanzó
  durante el barrido, como pasa siempre en el ensayo en seco.

## 2. Medición real (punto 4b)

Corridas en seco con el código de main anterior al 15/12 (7e5c6111, 14/12 22:17 Lima) y con el de hoy
(f3a9e888). Tope de 600 llamadas y 0 escrituras en cada una. Se usó mi token, no el compartido del
repositorio. Se hicieron dos corridas por lado: la segunda anota cada endpoint para separar el efecto del
código del de los datos. Las descargas de artefactos (`*.blob.core.windows.net`) las bloquea el proxy del
ensayo, así que S2/T23 pueden contar 1 o 2 llamadas menos que en CI.

| Fase | antes, 1.ª | antes, 2.ª | hoy | hoy + CHG-1011 |
|---|---:|---:|---:|---:|
| PREFLIGHT | 55 | 71 | 71 | 67 |
| T17_4_RETIRE | 1 | 1 | 1 | 1 |
| REGISTRY | 13 | 13 | 13 | 13 |
| T20_BOT_CI_RETRY | 1 | 1 | 1 | 1 |
| T20_MAIN_UPDATE | 1 | 1 | 1 | 1 |
| R1_WORKER_PENDING | 71 | 101 | 110 | 106 |
| T20_NATIVE_INFRA | 60 | 80 | 80 | 72 |
| T22_FEEDBACK | 58 | 72 | 72 | 65 |
| S2_VERDICT | 13 | 13 | 14 | 14 |
| T23_ROUTE | 3 | 3 | 3 | 3 |
| CHAIN | 27 | 41 | 45 | 42 |
| **TOTAL** | **303** | **397** | **411** | **385** |

Lectura de la tabla:

- **Código del 15 y 16/12: +14 llamadas** por barrido, comparando la 2.ª corrida de antes con la de hoy,
  hechas casi a la misma hora. Las 14 vienen de req-1364, que solo existe en el árbol de hoy: una
  verificación más de pedido cerrado (+3 `git/ref`, +2 issue, +3 `contents`) y +4 `pulls/N` en CHAIN.
  Ningún cambio de esos días agrega lecturas por corrida que no dependan de los datos.
- **La historia viva pesa más que el código: +94** entre la 1.ª y la 2.ª corrida de antes, con el mismo
  código, separadas por una hora. Son más corridas del Worker y más PR.
- El barrido de hoy **ya pasa el tope de 400** (`SWEEP_API_BUDGET_EXCEEDED:411:400`, solo un aviso).

Dónde se va el barrido de hoy (411 llamadas):

| Lectura | Llamadas | Qué es |
|---|---:|---|
| `git/ref/heads/main` | 117 | Referencia viva de main: 3 por decisión de ciclo de vida (antes, entre y después de leer el issue y el control) |
| `issues/<n>` | 78 | El issue del pedido: 2 por decisión |
| `request_lifecycle_control.json?ref=main` | 46 | Control D22 vivo |
| `contents/...?ref=<sha>` | 90 | Archivos del pedido en un commit fijo (0 en CI si main no se movió) |
| `issues/<n>/events` | 23 | Historia del issue abierto |
| resto (corridas, artefactos, PR, listados) | 57 | |

**264 de 411 llamadas (64 %) son decisiones de ciclo de vida** (`request_lifecycle.request_state`).
Cada decisión cuesta de 6 a 10 llamadas. Hay unas 37 por barrido:

- **23 de los dos pedidos abiertos y BLOQUEADOS**, req-1306 (15) y req-1323 (8). Un resultado OPEN nunca se
  guarda en memoria (CHG-0877), y T20 y R1 lo usan además como autorización justo antes de lanzar el Worker
  (`native_infra_retry.py:105`, `native_pending_recovery.py:157`).
- **14 de pedidos cerrados**, una por pedido y por barrido (req-175, 180, 275, 619, 1095, 1201, 1226, 1338,
  1364, 186, 286, 391, 652, 973). Su `state.json` en main sigue en `LOTS_PLANNED`: el cierre vive en el
  issue y en H_REPORT. Por eso no se pueden descartar sin preguntar a GitHub.

En CI, con las lecturas de `contents` locales: unas **320 llamadas por barrido × 7/h ≈ 2200/h** con el token
de la App, más las corridas por evento. Si la App falla y todo cae a `GH_TOKEN` (1000/h), un barrido así
agota la cuota en menos de media hora. Ese es el modo de falla del 30/11 y el 07/12 (no lo reproduje: no
tengo acceso a los registros de cuota de esos días).

## 3. Auditoría de lo que entró el 15 y 16/12 (punto 4a)

"Antes → después" son las llamadas por corrida en el peor caso. "Corridas/h" es el peor caso.
"¿Cerrados?" indica si lee pedidos cerrados o lotes terminados sin necesidad (criterio `task_live`).

| CHG | Componente (disparador) | Llamadas por corrida | Corridas/h | ¿Cerrados? | Reutiliza / no regenera | API_CALLS | Evidencia |
|---|---|---|---|---|---|---|---|
| 0971 | write_scope, A9, puerta T7 (`t7-request`, cron 6/h) | 0 → 0 (local) | 6 | No | Sí (pin de reanudación T7) | No | `write_scope.py` sin API |
| 0975 | contract_ficha, contract_validate (T7) | 0 → 0 | 6 | No | Sí (el pin incluye los contratos) | No | `t7_pending_reconcile.resume_pin(contract=True)` |
| 0978 | rule_fingerprint, reuse_assessment (T7), backfill del registro | 0 → 0 (`git show` en memoria) | 6 | No | Sí (`_PACKAGES`, `rule_fingerprint.py:116`) | No | `rule_fingerprint.py:116-141` |
| Huellas | registro `rule_fingerprints` (fase REGISTRY de CP3.6) | 0 → 0 propias. La fase lista PR cerrados: 13 por corrida (anterior al 15/12) | ~7 + Train | Lista PR cerrados (anterior) | Escribe solo si cambian las entradas | Sí (REGISTRY) | `chain_lots.py:2597-2611` |
| 0960 | backend_characterization, plan_lots (T7) | 0 → 0 | 6 | No | Plan determinista | No | diff edbda5e4 sin API |
| 0944 | rule_ledger corte 1, LEDGER_CLASS (T7) | 0 → 0 (las escrituras del paquete ya existían: una por pedido bloqueado) | 6 | No | Sí (pin) | No | `decision_packet.py:89,124` |
| 0937 | cobertura por regla en publish_exam, brief | 0 → 0 | ≤2 | No | Sí | No | `publish_exam.py` |
| 0937 (ensayos) | exam_rule_coverage / variant_path (`route-rehearsal`, manual) | +3 a 5 lecturas por cada consulta de req-1364 cerrado | ≤1 | **Sí** | **No** → arreglado en CHG-1011 | Solo el caso sweep-dry | `variant_path_rehearsal.py:211`, `exam_rule_coverage_rehearsal.py:189` |
| 0911 | libro en CHAIN_COMPLETE (barrido) | 0 → 0 (local; borradores en la instantánea de PR) | ~7 | No (detrás de `request_state == OPEN`) | Recalcula local | Sí (barrido) | `chain_lots.py` closure_rule_ledger |
| 0911 | `request_finalize.closure_ledger` (`request-finalize`, push + cada 2 h) | 0 con MainView local. Si no: +2-3 `contents` por pedido | push + 0,5 | Lee los que evalúa (ya existía) | **No**: lee `state.json` dos veces y llama dos veces a `verified_report` | No | `request_finalize.py` terminal_outcome |
| 0911 | pg37_publish, auditoría | 0 → 0 | 3 + Train | No | Sí | Sí (PG37) | `pg37_publish.py:383` |
| 1002 | aviso UX desde T7 (`ux_notice`) | 0 → 3 lecturas + ≤3 escrituras por informe REQUIRED | una vez por pedido NEW | No | Parcial: lee la lista `ux-request` una vez por informe | No | `pilot/ux/ux_notice.py` |
| 1003 | vigilante `UX_RUTINA_SIN_RESPUESTA` (T9.1, cron 6/h, **GH_TOKEN**) | 0 → 1 con 0 issues UX. Con K issues en silencio y R pedidos cada uno: 2 + K·(1 + 2R) **en cada corrida, aunque ya haya avisado** | 6 | **Sí** (GET del pedido aunque esté cerrado) | **No** (vuelve a listar comentarios y PR abiertos) | No | `pilot/ux/ux_watchdog.py` |
| 1002/1004 | etapa UX en T7, libro visual (`visual_ledger.plan`) | 0 → 0 | — | No | Sí | n/a | `t7_entry.py`, `visual_ledger.py` |
| 1000/1001/1005 | spec, prototipo, ruta prohibida, clave age | 0 → 0 (la rutina UX usa su propio token) | 1 | No | — | No | `RUTINA_UX.md` |
| 1006 (#1409) | suite visual por lote | 0 → 0 | — | No | — | n/a | sin API |
| 1007 (#1410) | libro visual en CHAIN_COMPLETE, registro, pg37 | 0 → 0 | — | Estado local | Sí | n/a | |
| 1007 (#1410) | `request_finalize.closure_visual` | 0 con MainView local; si no, +1 `contents` por cada `verified_report` | 1 por cierre | No | **No** (vuelve a leer `state.json`) | No | `request_finalize.py` |
| 1007 (#1410) | issue `UX_REVIEW` desde T48 (`audit-request`: cada push a main que toca `pilot/runs/req-*`, **GH_TOKEN**) | 0 hoy. Desde el primer pedido con libro visual: ≥1 lista paginada `issues?state=all&labels=ux-review` **en cada corrida, para siempre** | 6-15 | **Sí** (`pending()` recorre todos los pedidos cerrados) | **No** (no se limita a los pedidos del push ni respeta `REQUEST`) | No | `pilot/ux/ux_review_request.py` |
| 1008 (#1411, abierto) | Policy C para `lf/ux/<ficha>` (`auto-integrate`: cron 4/h + cada CI) | +4-5 lecturas por PR UX abierto y por corrida | 10-30 | No | **No** (lee `contents` antes que los checks; repite la lista `ux-request`) | No | `pilot/auto_integrate.py` (rama #1411) |
| 1009 (#1412, abierto) | spec visual en el contexto del lote | 0 → 0 | — | No | — | n/a | sin API |

Fuera de esa ventana, pero dentro de una pieza que se tocó: **CHG-0979** (`task_activity`, 15/12) lista
todas las corridas del Worker (147 → 2 páginas) y de la precomprobación, una vez por lote FRONTEND
registrado cuyas páginas re-derivadas cambian. El listado ya se reutiliza dentro del barrido (cache de
`actions/workflows/*/runs`, CHG-0259), así que no hay exceso. Pero desde las 1000 corridas del Worker
responde siempre `WORKER_RUN_HISTORY_UNREADABLE` y deja de refrescar. No es de API: lo anoto para su dueño.

Peor caso estable de la etapa UX, con 1 PR UX en espera y 2 issues UX en silencio:

- vigilante ≈ 48/h;
- Policy C UX ≈ 150/h;
- T48 ≈ 10/h;
- **total ≈ 210/h**, que con `GH_TOKEN` es el 21 % de los 1000/h.

Con los arreglos de §4 baja a unas 40/h.

## 4. Arreglos

**En este PR (CHG-1011), sin cambiar ninguna decisión:**

1. `sweep_api_budget.read`: una lectura de archivo fijada a un commit de 40 hex se lee una vez por barrido,
   porque no puede cambiar. Lo vivo de una decisión sigue sin memoria: `git/ref/heads/main`, el issue,
   sus eventos y el control D22 en `ref=main` (`chain_lots.api`, sin cambios).
   - En el ensayo: 411 → 385.
   - En CI el ahorro aparece solo cuando main avanza durante el barrido, porque si no la lectura ya era local.
2. Las corridas por evento de CP3.6 imprimen `API_CALLS:<fase>` con una sesión que solo cuenta y no
   reutiliza nada (`budget.session(reuse=False)`). Antes solo el barrido medía. Esto es lo que necesita el
   punto 4c para medir lo que agregue la tubería.
3. Ensayos de CHG-0937: req-1364 (cerrado) se lee de verdad una sola vez por ensayo. El recibo es el
   mismo (`request_state_today` ya era `sorted(set(...))`).

**En PR propios, siguientes (las piezas ya están en main o quedan libres):**

- **CHG-1012**, etapa UX:
  - vigilante:
    - sello de "ya avisado" en el propio issue UX;
    - vida del pedido por el estado de main, sin GET de pedidos cerrados;
    - lista de PR solo si queda algún candidato;
    - `API_CALLS:UX_WATCHDOG`.
  - `ux_review_request`: solo los pedidos cuyo `state.json` cambió en el push, o el `REQUEST` pedido.
    Sin candidatos, 0 llamadas. Con `API_CALLS:UX_REVIEW`.
  - `ux_notice`: una sola lista `ux-request` por corrida.
  - `request_finalize`: pasar el `state` ya leído a `verified_report` y `closure_visual`.
  - Pasar el vigilante y T48 al token de lectura (`LF_GH_READ_TOKEN`) es un cambio de workflow:
    **lo decide el owner**.
- **Policy C UX** (#1411, abierto): leer `contents` después de los checks del head exacto y guardar la lista
  `ux-request` en la corrida. Va en #1411 o después de que entre. Toca el examinador y la integración, así
  que lo etiqueta el owner o el coordinador.

**Con decisión del owner, porque cambian cuándo se mira el estado del pedido:**

- **P1, pedidos cerrados por una sola lista.** Al inicio del barrido, una lista `issues?state=closed` con
  la etiqueta de pedido (1 o 2 llamadas) en lugar de 14 decisiones de unas 5 llamadas.
  - Ahorro: unas 65 por barrido, ~450/h.
  - Cambio visible: un pedido cerrado con una anomalía (por ejemplo, una prueba terminal inválida) pasa de
    `BLOCKED: REQUEST_STATE_UNRESOLVED` a `REQUEST_CLOSED` en el barrido. No cambia ninguna escritura, pero
    se pierde esa alarma.
- **P2, filtro por tarea dentro de una fase.** En T20, R1 y T22, decidir "¿vale la pena mirar esta tarea?"
  una vez por tarea y por fase, y no una vez por corrida. La autorización justo antes de escribir sigue en
  vivo (`native_infra_retry.py:105`, `native_pending_recovery.py:157`).
  - Ahorro: de 23 a unas 8 decisiones de pedidos abiertos, unas 130 por barrido, ~900/h.
  - Toca la frontera de autorización de CHG-0877/0809. Por la regla 8 va al lado del filtro actual hasta
    pasar un ensayo, y antes necesita el sí del owner.
- **P3, la fase REGISTRY no lista PR cerrados si no entró ninguna integración.** Hoy lista unas 13 páginas
  en cada barrido aunque no haya integraciones nuevas.
  - Ahorro: 13 por barrido, ~90/h.
  - Para saltarlo con seguridad hay que probar sin la API que no entró ninguna integración nueva y que el
    código del registro no cambió. Es una derivación de confianza: propuesta, no la hice.

Con P1 + P2 + P3, el barrido baja de unas 320 a unas 110 llamadas en CI (~770/h a 7/h).

## 5. Tubería (punto 3) con la historia real de req-1364

Horas UTC del 15/12, sacadas de las corridas de GitHub:

| Tramo | Desde → hasta | Duración | Qué se espera de verdad |
|---|---|---:|---|
| A. BACKEND integrado → issue del examen | Train #1370 14:26:40 → #1372 14:34:06 | 7:26 | **CI de main** 14:26:35 → 14:32:20 (5:45) + CP3.6 "main" 14:32:22 → issue (1:44) |
| B. Recogida del examinador | 14:34:06 → 14:36:33 | 2:27 | Rutina programada |
| C. Examinador | 14:36:33 → PR #1373 14:53:38 | 17:05 | Escribir y ensayar el examen |
| D. PR del examen | 14:53:38 → 15:01:00 | 7:22 | T40 `exam-rehearsal` 14:54:08 → 15:00:17 (6:09) + Train |
| E. Examen integrado → borrador del registro | 15:01:07 → #1375 15:08:49 | 7:42 | **CI de main** 15:01:03 → 15:06:55 (5:52) + CP3.6 "main" 15:06:59 → borrador (1:50) |
| F. PR del registro | 15:08:49 → 15:21:24 | 12:35 | T40 del registro 15:08:55 → 15:21:26 (12:31). El Train espera ese check |

**Barrido por evento.** Ya existe y no es lo que se espera. CP3.6 corre cuando termina el CI de main
(`event_kind`, `chain_lots.py:261-265`). Las corridas "CP3.6 main" de 14:32:22 y 15:06:59
salen de ese evento, y los barridos de 14:32:35 y 15:07:02 empiezan a los segundos, no con el cron. Al
cerrar el Train no corrió CP3.6 (no hay corridas entre 14:26:40 y 14:32:22).

Lo que se espera en A y E es el control **"CP3.6 no muta nada sin el CI de main en verde para ese commit
exacto"** (`main_ci_decision`, `chain_lots.py:274-310`), unos 5:50 por tramo. Un barrido más frecuente
no ahorra nada y solo gastaría API.

- **Opción 3a′ (decisión del owner):** abrir el issue del examen, que no toca main, sin esperar el CI de
  main, y dejar el control para todo lo que escribe en main (registro, integración).
  - Ahorra unos 5:45 en A.
  - El examinador ya trabaja sobre main y el T40 del examen vuelve a correr sobre main antes de publicar
    (CHG-0961 y CHG-1010), así que un main rojo se detecta antes de publicar.
  - En E no aplica: el borrador del registro va a main y necesita el control.
  - Necesita una corrida al cerrar el Train, que hoy no existe: entre 14:26:40 y 14:32:22 no corrió
    CP3.6. El Train dispararía CP3.6 por `workflow_dispatch`, solo para el pedido integrado y solo para
    abrir el examen.
  - API (4c): ≈ 25 llamadas por integración (una decisión de ciclo de vida y CHAIN de un solo plan, sin
    recuperaciones ni REGISTRY). Con hasta 4 integraciones por hora son ≤ 100/h, menos del 5 % de lo que
    ya gasta el barrido. Procesa solo el pedido integrado, como propuso el owner en 4c.

**Examen y registro en una sola pasada.** No se puede sin quitar un control. **Lo digo y no lo fuerzo.**

- El borrador del registro lo deriva CP3.6, código de main de confianza, desde el examen **ya en main**:
  `admit_registration` pide el examen si falta, y la metadata, el sha del examen y la puerta de referencia
  de CHG-0961 salen de main.
- El PR del examen es contenido del examinador y lo etiqueta el owner o el coordinador. El del registro es
  un artefacto del bot y lo etiqueta Policy C.
- Juntarlos haría que el registro saliera de una rama sin integrar y mezclaría dos autorías en un PR.
  Sería romper la procedencia de CHG-0961 y de la regla 8.

Lo que sí se puede, y propongo: **que el T40 del registro reutilice el recibo del T40 del examen** cuando
los insumos son los mismos:

- el mismo blob del examen;
- la misma referencia;
- el árbol de main con el mismo resultado de `affected_tests` para el lote.

Es la regla "no regenerar artefactos cuyos insumos no cambiaron". Ahorra la parte que repite (≈ 6 de los
12:31). Antes de construirlo, conviene medir qué agrega el T40 del registro respecto del del examen, con el
recibo del ensayo de punta a punta (`route-rehearsal.yml`, necesita el sí del owner).

**Tiempo de req-1364:**

| Escenario | Total |
|---|---:|
| Medido | 54:52 |
| Con 3a′ (examen sin esperar el CI de main) | ≈ 49:07 |
| Con 3a′ + reutilizar el recibo del T40 | ≈ 43:00 |
| Lo que pedía el encargo, con los dos tramos de espera fuera | ≈ 39:00, que no se alcanza sin quitar el control del CI en E |
