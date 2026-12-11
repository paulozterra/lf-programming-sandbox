# Ensayos de la ruta en el CI (CHG-0881)

Los ensayos pesados de la regla 8 (PostgreSQL, Maven, Spring, barridos, suites grandes) se corren con
`.github/workflows/route-rehearsal.yml`, en los runners de GitHub. El ensayo local solo se usa si el CI no está
disponible, y avisando.

## Cómo lanzarlo
Desde **main** (Actions → route-rehearsal → Run workflow, o
`gh workflow run route-rehearsal.yml --ref main -f ref=<rama> -f kind=<kind> ...`). El workflow toma su propia
definición de main; la rama a ensayar va en `ref`, nunca como `--ref` del dispatch.

| `kind` | Qué hace | Entradas propias |
|---|---|---|
| `t7-dry` | T7 en seco (reutilización, atomización, `plan_lots`, `generate_chain`, sin escribir en el repo) con el código y el árbol de `base` y de `ref`; diff de lotes y decisiones | `request` |
| `data-flyway` | visibles DATA con psql y `data_flyway_restart.py --undo` con arranques reales de Flyway, sobre `ref` | `undo`, `undo_ref` opcional (toma ese U de otra rama) |
| `suites-diff` | corre la lista de pruebas en `base` y en `ref` y compara fallos | `tests` |
| `registry-diff` | reconstruye el registro de implementados en el commit `base`, con el código de `base` y con el de `ref` | — |
| `sweep-dry` | barrido CP3.6 con lecturas reales y cero escrituras, con `base` y con `ref`; compara `API_CALLS` por fase y decisiones | `max_calls` (tope por lado) |
| `context-budget` | (CHG-0893) registra en seco cada lote de los pedidos dados con el código de cada lado (sin examen, sin commit, con un EKB de ensayo del tamaño real de req1226data1) y mide su contexto con `build_model_context` del Worker vendorizado sobre un commit desechable; `registered` mide además cada tarea nativa registrada en su propio commit de registro | `request` (carpetas `req-N` y/o `registered`, separadas por espacios) |
| `exam-parity` | (CHG-0897) en el entorno del examinador (`examiner_env.sh`), corre sobre el lote DATA del canario el ensayo del examinador (`publish_exam.rehearse`) y el control T40 del Worker vendorizado (`run_reference`) con el mismo oráculo y la misma referencia, para el examen canario de la base (asume base vacía) y el de la rama; dice si ambos coinciden y qué decide la regla E2 ante una falla repetida (historia sintética y la real de req1226data1). Solo exámenes sintéticos | ninguna |
| `backend-demo-login` | (CHG-0908) igual que `exam-parity`, sobre el lote BACKEND del canario y con un examen sintético propio (`fixtures/backend_demo_login`: el canario BACKEND más el inicio de sesión de la cuenta demo con su contraseña de desarrollo, AUTH_SPEC.md) que corre después de los visibles (`backend-package` ejecuta las pruebas del servidor sobre la misma base). El orden de las pruebas de surefire se fija (`reversealphabetical`, `.mvn/maven.config` en un commit del ensayo) en ambos lados, para que la clase que siembra la base primero no dependa del sistema de archivos del runner. Dice qué dan el examinador y el Worker en cada lado | ninguna |
| `chromium-pin` | (CHG-0912) en cada lado, un job con los dos hosts de descarga de Playwright bloqueados (`/etc/hosts`), como la sesión del examinador, y con el Chromium de otra versión de Playwright en `/opt/pw-browsers`, como su imagen. Antes de bloquear instala el navegador con el comando exacto del Worker en otra carpeta (control). Corre el `examiner_env.sh` del lado y compara lo que obtuvo el examinador con el control: hashes contra `chromium_pin.json` y `browser.version`. Después corre el canario FRONTEND en ese entorno | ninguna |

| `reuse-attested` | (CHG-0913) con el código de cada lado, en un clon desechable (nunca en el repo): un pedido sintético de dos lotes (`req-990013`) donde el lote 1 cambia un archivo que el lote 2 reutiliza; registro (`register_task_context`, sin escribir) y compuerta del Worker (`native_run._reuse_gate`, la misma del control T40) del lote 2 con el cambio atestiguado en el registro de implementados, sin atestiguar, atestiguado por otro pedido y con el archivo en el alcance de escritura. Después, en lectura sobre el árbol del lado, el lote real `req1226frontend5`. `tree_clean` confirma que no se escribió nada | ninguna |
| `ficha-readiness` | (CHG-0915) con el código de cada lado, en un clon desechable (nunca en el repo): la ficha del login con la extensión "ficha lista para programar" declarada y respaldada, salvo un botón sin comportamiento (Acceder), y un pedido sintético (`req-990014`) por la T7 del lado. Comprueba que la revisión no bloquea (`t7_blocked_by_ficha`), que deja `ficha_gaps.json`, el informe y el aviso del issue con la brecha exacta, y que la brecha llega al task-pack (`no_definido.json`) y al brief del examinador ("no lo examines"). Después vuelve el vocabulario ilegible y pasa `req-990015`: la T7 sigue y el aviso dice `FICHA_REVISION_NO_DISPONIBLE`. `tree_clean` confirma que no se escribió nada | ninguna |
| `exam-derivation` | (CHG-0916) con el código de cada lado, en un clon desechable y solo en lectura: casos sintéticos sobre el lote de `req1226frontend5` (ficha fijada de req-1226 y sus brechas calculadas), por `publish_exam.check_derivation` (antes de construir la referencia) y por el control T40 (`exam_rehearsal.derivation_failure`) sobre un paquete de referencia V3 sintético en una carpeta temporal: sin derivación, derivado de una brecha, solo de una regla con brecha, contradicción con un valor que la ficha define y bien derivado; además un paquete V2 (legado) que pasa con su nota. Ningún examen, referencia ni holdout real. `tree_clean` confirma que no se escribió nada | ninguna |
| `t7-remark` | (CHG-0922) como `t7-dry`, pero antes vuelve a marcar el registro de implementados guardado con el código de cada lado (`registry_remark.py`: quita todos los `superseded_by` y aplica el `mark_superseded` del lado, sin API, en el clon desechable). Es el registro que escribiría la sincronización gobernada con ese código. Hechos `remark_marks_added`, `remark_marks_removed` y `remark_other_changes` (solo marcas; nunca otro campo), además de los de `t7-dry` | `request` |
| `audit-ficha-brecha` | (CHG-0917) con el código de cada lado, en un repositorio git desechable: hallazgos de auditoría sintéticos sobre una copia de la ficha del login (sin la acción de sus errores y luego con ella) por la política de hallazgos de T7 (`reuse_assessment.collect_findings`/`finding_policy`) y por `validate_report.ficha_checks`: un hallazgo `[FICHA_BRECHA]` (GOVERNANCE_GAP) se informa sin reabrir; el mismo síntoma como DEFECT sigue reabriendo (CHG-0788); un cierre `FICHA_BRECHA` del owner (registro V3) cierra mientras la brecha existe y deja de cerrar cuando la ficha la define; el validador marca un DEFECT que descansa en una brecha; los informes publicados no cambian. Ningún informe, examen ni referencia real se modifica. `tree_clean` confirma que no se escribió nada | ninguna |
| `exam-withdrawal` | (CHG-0919) con el código de cada lado, en un repositorio git desechable con una tarea, hashes y un archivo sintéticos en lugar del cifrado: el retiro de un examen que el owner declaró no derivable (`pilot/registry/exam_withdrawals.json`). La causa `OWNER_UNDERIVABLE:<CHG>` queda registrada en E2 y no gasta el presupuesto de retiros por ensayo; CP3.6 la ve solo mientras ese examen está publicado; política C la acepta solo con la fila del owner y la causa exactas; `forgive` no escribe el registro T32 hasta que el registro del lote se ancle al examen nuevo, y T32 perdona las corridas cobradas solo entonces. Ningún examen, referencia ni holdout real. Además (CHG-0924), en solo lectura sobre el estado real de cada lado, el bucle CP3.6 de `req-1226` con las llamadas a GitHub sustituidas: `real_frontend5_retire` son las causas E2 que abriría para el lote ya registrado `req1226frontend5` y `real_frontend5_admission` dice si siguió hasta admisión. CHG-0925: en el clon desechable del estado real se simula el E2 (git rm de los tres archivos del examen, sin leerlos): `real_frontend5_after_e2` y `real_frontend5_exam_requested` dicen si el barrido pide el examen nuevo con la clave del owner; luego, con un cifrado y una metadata sintéticos (no son un examen), `real_frontend5_reanchor` describe el borrador de re-anclaje (rutas, claves del registro que cambian, corridas que perdona T32) y el veredicto de Política C. CHG-0927: `real_frontend5_e2_t40_selection` son las tareas que la selección de T40 elegiría para ese E2 simulado (solo la selección; no se ensaya nada). `tree_clean` confirma que no se escribió nada | ninguna |

`base` es un SHA de main (vacío: main actual). `notes` va al resumen.

## Resultado
Cada caso deja el artefacto `rehearsal-<kind>-<ref>-<run>.json` (esquema `LF_ROUTE_REHEARSAL_V1`: casos, ambos lados,
diff, expectativas y veredicto) y un resumen en el job. Un resultado esperado de falla (por ejemplo, un U con el bug)
se registra y el job queda verde: el ensayo registra, no juzga. Solo falla por entradas rechazadas
(`REHEARSAL_*`, antes de correr nada) o si falta un lado. El constructor enlaza la corrida en el comentario del PR.

## Seguridad
- Todo el workflow tiene permisos de solo lectura; no escribe en el repo, issues ni PR.
- El código de `ref` corre sin secretos; sus lecturas usan el `GITHUB_TOKEN` de solo lectura.
- Solo el lado `base` de `sweep-dry`, lanzado desde main, usa la App de solo lectura (su commit está en main).
- Las entradas llegan a la herramienta por variables de entorno y se validan con patrones estrictos; ramas de forks y
  commits fuera de las ramas del repo se rechazan.
- Sin exámenes ni oráculos (`pilot/holdouts/`), sin nube (regla 5).
- `sweep-dry` cuenta cada llamada y se corta en `max_calls`; antes comprueba que quede cuota (`max_calls` + 200).
  El `GITHUB_TOKEN` comparte 1 000 llamadas por hora con todo el repo: un lado `ref` grande puede dejar sin cuota
  a otros workflows.

## Autoprueba
Un PR que cambia `route-rehearsal.yml` o `pilot/rehearsal/**` corre los casos conocidos de
`self_test_cases.json` con el mismo workflow y exige sus expectativas. En un PR no hay App, así que el lado `base`
de `sweep-dry` queda `SKIPPED_NO_READER_APP`.
