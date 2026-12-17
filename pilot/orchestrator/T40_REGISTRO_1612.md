# La T40 del registro: qué agrega y cómo sacarla del camino crítico · 16/12/2026

**Estado:** diseño. No cambia nada de la ruta. CHG-1016.

**Decisión del owner (17/12):** opción A aprobada con condiciones: nunca dos T40 completas para el mismo head, sin tocar el Train ni T52, y ensayo previo con la corrida reservada. Se implementa en su propio PR (CHG-1017). El hallazgo del `task_id` queda como hallazgo aparte (sección 5), sin cambios.

Encargo del owner (16/12, 19:11, punto 3): "una sola corrida [de `route-rehearsal.yml`] para medir qué agrega el T40 del registro y diseñar la reutilización de su recibo".

**La corrida no se gastó.**
- La medición sale de la historia real de GitHub Actions (tiempos de los pasos, públicos) y de una comparación local con git, sin ningún examen.
- Un ensayo no podría reproducir lo que más pesa, que es la espera de aprobación.
- La corrida aprobada queda disponible para ensayar la opción que el owner elija (regla 8).

## 1. Qué agrega la T40 del registro (req-1364, 15/12, UTC)

| Hecho | Hora | Fuente |
|---|---|---|
| CP3.6 crea el borrador del registro (#1375) | 15:08:49 | PR #1375 |
| `ci.yml` lanzado por CP3.6 (`workflow_dispatch`, intento 1) | 15:08:58 → 15:14:50 | run 49571978526 |
| T40 `exam-rehearsal.yml` (`pull_request`, intento 1): **`action_required`**, sin jobs | 15:09:02 | run 49571995290 |
| Policy C acepta y se etiqueta | 15:13:37 / 15:14:35 | runs 49573007377, 49573221433 |
| El Train empieza | 15:15:08 | run 49573339515 |
| El Train aprueba la T40 (T52, `approve_pending_runs`); intento 2 | 15:15:44 | `triggering_actor` = owner |
| T40 en ejecución (`select` → `rehearse_task` → `rehearse`) | 15:15:53 → 15:21:04 | jobs del run |
| — de eso, correr la referencia por el Worker | 15:17:47 → 15:20:52 (3:05) | paso 18 |
| Integrado | 15:21:24 | PR #1375 |

La T40 del registro suma 12:31 al camino crítico, repartidos así:
- **6:42 esperando aprobación.**
  - El push del borrador lo hace el bot. En un repo público, su corrida `pull_request` queda en `action_required`.
  - Solo el Train la aprueba (T52), y el Train recién empieza después de Policy C y la etiqueta.
- **5:10 de ejecución.**
  - 3:05 son la referencia.
  - El resto: contenedores, Playwright y el paso de ciclo de vida.

El CI normal no espera: CP3.6 ya lo lanza por `workflow_dispatch` al crear el borrador (`chain_lots.py`, después del push), y terminó antes de que empezara el Train.

**No es un caso aislado.** En todos los registros desde el 09/12, el primer intento de la T40 queda en `action_required` y se aprueba cuando llega el Train:

| Registro | Espera hasta la aprobación |
|---|---|
| req1364frontend2 | 6:42 |
| req1364backend1 | 6:47 |
| req1338backend2 (2 veces) | 5:29 / 6:26 |
| req1338contrato1 | 5:48 |
| req1323contrato1 | 6:24 |
| req1226frontend5 | 5:38 |
| req1226backend3 | 6:44 |
| req1226data1 | 6:17 |
| re-anclaje req1226frontend5 | 5:04 (y 41:09 una vez) |

En los demás registros, la T40 que valió fue una corrida nueva con la identidad del owner, como el fallback `dispatch_rehearsal` del Train; no hubo aprobación.

La T40 del examen no espera: la rama del examen la sube el examinador con la identidad del owner, y su T40 corre en cuanto se abre (req-1364: 14:54:08 → 15:00:17, referencia en 4:01).

## 2. ¿Ve la T40 del registro algo distinto de la del examen?

Desde CHG-0961, la T40 del examen corre la referencia sobre el registro que la ruta escribiría (`exam_reference_gate.simulated_registration`). Lo hace en el commit de main del que parte la rama del examen. La del registro la corre de nuevo sobre el registro real.

Comparé las dos entradas con el código de entonces, en worktrees desechables y sin descifrar nada:
- el árbol: `git diff` entre la base de la T40 del examen y el commit de sellado del registro;
- el registro: `simulated_registration` en esa base frente a `native_tasks/<tarea>.json` y `.lf/worker-context/<tarea>/` reales.

| Tarea | Otros archivos cambiados (fuera de `pilot/holdouts`, `pilot/runs` y el registro propio) | Diferencias del registro simulado frente al real |
|---|---|---|
| req1364frontend2 | 0 | solo el EKB: `ekb.md`, `ekb_manifest.json`, `receipt.json` y esas dos rutas en `context/protected_path_patterns` |
| req1364backend1 | 0 | ídem |
| req1364frontend22 (variante) | 0 | ídem, y además `task_id` (simulado `…REQ1364FRONTEND2`, real `…REQ1364FRONTEND22`) |
| req1338contrato1, req1338backend2, req1323contrato1 | 0 | no aplica: anteriores a CHG-0961 (su T40 de examen no simulaba el registro) |

Conclusión: la T40 del registro repite la de la T40 del examen sobre el mismo árbol. Lo único nuevo es el contexto del EKB (la simulación pasa `ekb_lookup=None`), más el `task_id` en las variantes.

Ver el hallazgo de la sección 5 sobre las variantes.

## 3. Opciones

| Opción | Qué hace | Ahorro en req-1364 | Qué toca | Riesgo / control |
|---|---|---|---|---|
| **A. Lanzar la T40 al crear el borrador** (recomendada) | CP3.6, justo después de su `gh workflow run ci.yml`, lanza también `exam-rehearsal.yml` por `workflow_dispatch` en la rama del registro, con `task=<tarea>`. Es lo que ya hacen `bot_main_update.py` (tras su push) y el fallback del Train (`dispatch_rehearsal`) | ≈5:35: la T40 termina hacia las 15:14:15, antes de que empiece el Train (15:15:08); el Train integra en cuanto ve los checks, hacia las 15:15:45 | `chain_lots.py` (los tres lugares que hoy lanzan `ci.yml` para un borrador de registro). **No toca el Train** ni la regla de aprobación T52 | La T40 corre antes de Policy C, como el CI de hoy. El control lo da `exam-rehearsal.yml`: código de main y la rama solo como datos. Con `task=<tarea>` su grupo de concurrencia es propio de la tarea, así que no cancela ni es cancelada por un `task=""` de otro PR. El Train sigue aprobando la corrida `pull_request` (no se quita nada): queda como segunda corrida y como respaldo si el `dispatch` falla |
| B. Reutilizar el recibo de la T40 del examen | La T40 del registro no corre la referencia si las entradas son las de la T40 del examen (árbol igual, registro igual salvo EKB) y esa T40 pasó en el head integrado del examen | ≈3–4 min si se decide antes de instalar; sigue esperando los 6:42 de aprobación | `exam_rehearsal.py`, `exam-rehearsal.yml` (paso previo), nuevo recibo en la T40 del examen | Afloja un control: el EKB del registro real nunca pasaría por una T40. Con A, la T40 sale del camino crítico y B ya no ahorra nada |
| C. Que CP3.6 apruebe la corrida `pull_request` | Igual que A, pero aprobando la corrida del bot | ≈ como A | Regla T52 (hoy aprueba solo el Train, con el PR etiquetado) | Cambia quién aprueba corridas con secretos: es más una protección que una optimización. Descartada |

**Recomendación: A.** Si el owner la aprueba, va en su propio PR al final de la fila, con su ensayo (regla 8):
- la corrida aprobada de `route-rehearsal.yml`;
- después, el primer registro real, comparando la hora del `dispatch` con la de inicio del Train.

### Mapa de piezas de A

| Pieza | De qué depende | Quién la usa | Qué cambia | Cómo se reconecta | Prueba o ensayo |
|---|---|---|---|---|---|
| `chain_lots.prepare_successor` y los otros borradores de registro (líneas que hoy lanzan `ci.yml` tras el push) | `require_open`, push de la rama | CP3.6 | un `gh workflow run exam-rehearsal.yml --ref <rama> -f task=<tarea>` después del de `ci.yml`, con el mismo `require_open` antes | si el `dispatch` falla, se registra y sigue: el Train aprueba la corrida `pull_request` como hoy | prueba unitaria del orden de comandos; ensayo `route-rehearsal` |
| `exam-rehearsal.yml` (`workflow_dispatch`, `inputs.task`) | código de main, rama como datos | Train (check `rehearse`) | nada | — | corrida real del primer registro |
| Train: `checks_for_head`, `rehearsal_runs_for_head`, `approve_pending_runs` | checks del head | integración | nada | ve una T40 ya hecha (el `rehearse` de id más alto) y no lanza la suya; sigue aprobando la `pull_request` | — |
| `bot_main_update` (lanza `task=""`) | — | PR etiquetados | nada | grupo de concurrencia distinto | — |
| Vigilante `PEDIDO_ESTANCADO` y E2 (`rehearsal_retire_step`) | resultado de la T40 del registro | CP3.6 | nada: la T40 falla o pasa igual, solo antes | — | ensayo `variant-path` existente |

### Presupuesto de API de A

- 1 `POST` de `dispatch` por borrador de registro, con el token de escritura de CP3.6.
- 0 lecturas nuevas.
- En el peor caso medido (4 registros por hora), son 4 llamadas por hora contra 1000 de `GH_TOKEN`.
- La corrida `pull_request` que el Train aprueba ya existe hoy.
- La T40 lanzada consume runner, no API: sus lecturas son las mismas de hoy.

## 4. Tiempo de req-1364

| Escenario | Tiempo | Cálculo |
|---|---|---|
| Medido | 54:52 | 14:26:32 → 15:21:24 |
| Con A | ≈49:15 | ≈5:35 menos |
| Con A y la opción 3a′ (aplazada por el owner) | ≈43:30 | — |

## 5. Hallazgo aparte: el `task_id` de las variantes (toca el examinador; sin cambios)

Anotado por decisión del owner (17/12). No se cambia.

- **Qué:** para una variante de registro, el registro simulado con el que la T40 del examen corre la referencia (`exam_reference_gate.simulated_registration`, CHG-0961) lleva el `task_id` de la plantilla del lote, no el de la variante.
- **Evidencia:** en `req1364frontend22`, el simulado lleva `LF-WORKER-NATIVE-REQ1364FRONTEND2` y el real `LF-WORKER-NATIVE-REQ1364FRONTEND22`. El resto del registro coincide, salvo el EKB.
- **Alcance:** solo la fidelidad de la T40 del examen en variantes. La T40 del registro corre con el registro real, así que el `task_id` correcto sí pasa por una T40 antes de integrar.
- **Quién decide:** el owner, porque toca el examinador.
