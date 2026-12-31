# Reintento automático de lo que falla por infraestructura (inventario, 18/12/2026)

Encargo del owner del 18/12/2026: «una solución general para volver a correr algo que falló y no tener que decírselo».
La ruta relanza sola lo que falló por infraestructura, sin intervención y sin cobrar intentos; si vuelve a fallar, avisa
como siempre. Serie CHG-1038 a CHG-1041.

## La regla

1. **Un** relanzamiento automático, solo si el fallo fue **antes de evaluar contenido**.
2. Se clasifica por la **posición del paso** fallido, nunca por el texto del log.
3. Un **libro** impide repetirlo: el `run-name` del relanzamiento, un marcador o `run_attempt`.
4. Si vuelve a fallar, va **el aviso de siempre** (`request_failure_notify`).
5. Cada relanzamiento deja **una línea en el issue del pedido** (`infra_retry_notice`, CHG-1041), con el paso que falló,
   la corrida original y la nueva.

## Inventario

| Workflow | Qué queda quieto si falla por infraestructura | Reintento automático | Aviso del vigilante | Estado |
|---|---|---|---|---|
| `worker-native.yml` (Worker) | La propuesta queda sin veredicto y el lote, «listo» | **T21** (`native_infra_retry`), fase `T20_NATIVE_INFRA` de CP3.6: cualquier paso antes de la admisión, una vez por SHA, libro `lf-native-infra-retry-<tarea>-<sha>` (CHG-1038) | `PEDIDO_WORKER_FALLIDO`: espera el relanzamiento y avisa si este falla (CHG-1040) | **Hecho**: CHG-1038, CHG-1039, CHG-1040 y CHG-1041 |
| Despertador y vigilante del programador | Pelean con el reintento (`lf-lot-ready`, `LOTE_SIN_PROPUESTA`) | — | — | **Hecho**: CHG-1039 |
| `chain-lots.yml` (CP3.6 y su barrido) | Las recuperaciones del barrido | **T27** (`retry_attempt` hasta 2, solo `GITHUB_TRANSITORIO`) y **R1** (`r1-reconcile.yml`, cada 10 min, idempotente) | `PEDIDO_CADENA_FALLIDA` solo para `CP3.6 req-N PR N` | Cubierto por R1. Pendiente P8 |
| `ci.yml` en PR de bot (incluye el registro) | El PR queda rojo | **T20** `bot_ci_retry` (1 por HEAD, marcador `LF_T20_CI_RETRY`) y **T20_MAIN_UPDATE** `bot_main_update` (hasta 3) | `PEDIDO_CI_FALLIDO` y su agotamiento | Cubierto (se reúsa) |
| `ci.yml` en main | Frena CP3.6 | **T27.1** `train_handoff` (`rerun-failed-jobs` una vez con `run_attempt==1`) | `PEDIDO_RELEVO_FALLIDO` (`BASE_NO_VERDE`) | Cubierto para el main del Train |
| `exam-rehearsal.yml` (T40) en el registro | El examen se retira | E2 `exam-rehearsal-retire`; `exam_t40_failure` solo con línea de veredicto | — | **P1: decidido por el owner (18/12), CHG-1042 (#1504)** |
| `exam-rehearsal.yml` (T40) en `exam/*` | Check rojo; el Train se frena | `exam_t40_failure` solo con veredicto | — | **P2: decidido por el owner (18/12), CHG-1042 (#1504)** |
| `sandbox-train.yml` (Train) | El PR queda etiquetado; Política C pide revisión | GET 5xx en `sandbox_train`; `retry_transient_trains` para `TRAIN_BLOCKED` transitorios (hasta 3, `LF_TRAIN_RETRY`). CHG-1235: también si el control que falló pasó después en el mismo HEAD, o si se renovó el límite de GitHub (`API_RATE_LIMIT`, CHG-1234) | — | Cubierto para el paso del merge. Pendiente P3 |
| `train-handoff.yml` | Despacho de T7 y puerta de main | T7 por cron y CP3.6 por `workflow_run` | `PEDIDO_RELEVO_FALLIDO` | Cubierto en parte |
| `t7-request.yml` (T7) | El pedido no se admite | Se reintenta si cambió el código de la ruta (hasta 3) | `PEDIDO_T7_FALLIDO` | **Pendiente P4** |
| `request-intake.yml` (T9) | Sin PR de bot | Barrido cada 10 min, idempotente | `PEDIDO_INTAKE_FALLIDO` | Cubierto. Pendiente P5 |
| `worker-native-trigger.yml` | El Worker queda `skipped` | R1 no relanza `skipped` | — | **Pendiente P6** |
| `worker-native-precheck(-trigger).yml` | Sin comentario de prueba previa (sin cobro) | — | — | **Pendiente P7** |
| `native-verified-integration.yml` (CP3.5) | El parche PASS no llega al borrador | R1 relanza lo cancelado o no iniciado. **T24** (`native_integration_replay`), en el barrido CP3.6: relanza hasta 2 veces por corrida PASS si main avanzó antes de publicar o si falló un paso anterior a la integración; libro `CP3.5 recovery native-run-<id>` (CHG-1233) | `PEDIDO_INTEGRACION_FALLIDA`: espera el relanzamiento y avisa si se agota o si el fallo es real | **Hecho**: CHG-1233 |
| Rutina UX (tarea programada de Claude «Revisor UX LF») | Un issue con `ux-working` se salta | Su corrida horaria | `UX_RUTINA_SIN_RESPUESTA` | **Pendiente P10** |
| `auto-integrate.yml`, `request-finalize.yml`, `pg37-evidence.yml`, `request-failure-watchdog.yml` | — | Su propio cron (idempotente) | Los de siempre | Cubierto por el cron |

## Medición en la historia real (18/12/2026)

Primer paso fallido de las corridas fallidas recientes (hasta 40 por workflow; Worker y Train, hasta 100):

| Workflow | Fallas | Primer paso fallido |
|---|---|---|
| Worker | 49 | **1 de infraestructura antes de la admisión** (`Checkout trusted main control code`, 50377212738: el caso); 1 en la verificación de la corrida manual; 47 después de la admisión |
| Train | 100 | 97 en el paso del merge; 3 en el despacho posterior; **0 en el checkout** |
| `worker-native-trigger` | 40 | 40 en la validación de la propuesta (contenido) |
| Precheck | 14 | 9 en la prueba previa y 5 en la verificación del sobre (contenido) |
| T40 | 40 | 7 en el ensayo del Worker; 33 sin paso fallido (no clasificables por posición) |
| T7 | 37 | 17 en pasos de contenido; 20 sin paso fallido |
| CP3.5 | 37 | 1 en la integración; 36 sin paso fallido |
| CP3.6 | 40 | 26 en la reconciliación; 14 en la preparación del worktree |
| T9 | 12 | 10 en publicar el PR; 2 en el CI |
| Relevo del Train | 40 | 30 en la puerta de main; 10 en la espera de la siguiente etapa |

Fuera del Worker no hay ningún caso real de fallo en checkout o setup antes de evaluar contenido. Por la regla 8, no se
agrega un mecanismo nuevo sin un caso real con que ensayarlo: esos huecos quedan como pendientes con su propuesta exacta.

## Pendientes (con su razón y su propuesta)

- **P1, T40 del registro (prioridad alta).** Un T40 que falla por infraestructura no tiene línea de veredicto, y `stale_exam.retire_decision` lo
  trata como `REHEARSAL_FAIL`: retira el examen y gasta su presupuesto (`MAX_REHEARSAL_RETIRES=2`).
  Propuesta: si el primer paso fallido de `rehearse_task` es anterior a «Rehearse this authorized task with the original
  Worker», nunca `RETIRE` y hacer `rerun-failed-jobs` una vez con `run_attempt==1`.
  Razón para no hacerlo aquí: es el examinador y su presupuesto; requiere la decisión y la etiqueta del owner. No hay caso
  real en la muestra.
  **Decidido por el owner el 18/12: CHG-1042 (#1504).** `run_attempt==1` se lee como «el primer intento que corrió jobs»,
  porque el T40 de un registro suele esperar la aprobación del owner (`action_required`) y corre como intento 2. Ensayo:
  el primer caso real, que vigila el coordinador.
- **P2, T40 en `exam/*`.** `exam_t40_failure` sin veredicto no hace nada. Misma propuesta y misma razón que P1.
  **Decidido por el owner el 18/12: CHG-1042 (#1504)**, junto con P1.
- **P3, Train antes del merge.** En `retry_transient_trains`, aceptar también un primer paso fallido en el checkout, con
  el mismo libro y el mismo tope. Hay 0 casos reales en 100: sin ensayo posible (regla 8).
- **P4, T7.** Un fallo de infraestructura con el código sin cambios se queda quieto. Propuesta: en
  `t7_pending_reconcile.select`, un relanzamiento con `-f slug=req-N` si el primer paso fallido es anterior a «Resolve
  exactly the requests…». Sin caso real.
- **P5, CI del intake no despachado.** Propuesta: en `issue_intake.sweep`, despachar una vez el CI si el PR existe y no
  tiene corrida de `ci.yml`. Sin caso real.
- **P6, trigger del Worker.** Si el trigger falla en el checkout, el Worker queda `skipped` y R1 no lo relanza. Propuesta:
  un relanzamiento en `native_pending_recovery` con el libro `lf-native-pending-retry`. Toca el Worker (etiqueta del
  owner) y no hay caso real: las 40 fallas son de contenido.
- **P7, prueba previa.** No tiene camino de `workflow_dispatch`, y la verificación del sobre lee contenido desde el
  paso 2. La prueba previa no cobra, y el programador la repite al empujar. Sin caso real.
- **P8, aviso de un barrido CP3.6 fallido.** `notify_global_cp36_sweep` no reconoce `CP3.6 sweep N`. R1 ya lo relanza;
  avisar en cada pedido abierto sería ruido. Queda para el owner.
- **P9, CP3.5 con `failure`. Hecho en CHG-1233 (encargo de Paulo, 30/12/2026).** Caso real: 52630704272 (29/12/2026),
  main avanzó entre el inicio y la publicación y hubo que relanzarla a mano. Se relanza hasta 2 veces por corrida PASS si
  el primer paso fallido es anterior a «Integrate PASS artifact…», o si corrió el paso «main avanzó antes de publicar».
  Cualquier otro fallo de la integración es real y no se relanza.
- **P10, rutina UX.** Un tope de edad para `ux-working` en `ux_watchdog`. No es un workflow; va con la rutina UX.
- **P11, relanzamientos R1 y T23 del Worker.** Si el propio `pending-retry` o `route-retry` falla antes de la admisión,
  T21 no lo toma; el vigilante tampoco nombra esos títulos. Propuesta: el mismo libro por SHA. Sin caso real.
- **P12, después de la admisión (propuesta de CHG-1038).** «Determine and gate attempt…», «Resolve governed format…» y
  la descarga de Maven o npm dentro del comando visible. Requiere decisión del owner, porque ahí el intento ya puede contar.
