# Programador automático (CHG-1031)

Procedimiento que sigue la rutina **"Programador LF"**: una sesión de Claude privada, fuera de este repo, que programa
los lotes que **el owner** asignó a Claude con la etiqueta `lf-programmer-claude` (diseño CHG-1025,
`PROGRAMADOR_CLAUDE.md`). GPT sigue siendo el programador por defecto; esta rutina es el respaldo por lote.

- **Disparo:** la etiqueta `lf-lot-ready` en el issue del pedido (la pone CP3.6 cuando un lote de Claude queda listo) y
  una corrida cada hora de respaldo.
- **El bucle por lote es el de [`MODO_CONTINUO.md`](MODO_CONTINUO.md)** (paquete, prueba previa, formato, sobre,
  feedback). Este documento solo agrega el disparo, la cola, el reclamo, la identidad y la lista "Nunca".
- **Independiente del examinador:** su entorno no tiene la clave de los exámenes ni la de los prototipos, su clon no
  tiene las rutas del examen y nunca lee el trabajo del examinador (lista «Nunca»).

## 0. Entorno (antes de todo)

```bash
mkdir -p /tmp/lf-programmer
curl -fsSL https://raw.githubusercontent.com/paulozterra/lf-programming-sandbox/main/pilot/orchestrator/programmer_env.sh \
  -o /tmp/lf-programmer/env.sh
bash /tmp/lf-programmer/env.sh clone /tmp/lf-programmer/main   # comprueba las claves ANTES de clonar
cd /tmp/lf-programmer/main                                     # termina en PROGRAMMER_ENV_READY
```

- **Sin claves.** Si el entorno tiene `PILOT_HOLDOUT_AGE_KEY` o `PILOT_PROTOTYPE_AGE_KEY`, el script termina con
  `PROGRAMMER_ENV_HAS_SECRET:<variable>` sin imprimir el valor. Terminar la corrida y no programar nada: el entorno
  está mal configurado (guía del owner, `RUTINA_PROGRAMADOR.md`).
- **Clon sin el examen.** Historial completo de `main`, sin `pilot/holdouts/` ni `pilot/runs/*/claude_meta/` en el
  disco y sin ramas `exam/*` ni `lf/exam/*`. Nunca hacer `git fetch` de esas ramas ni `git show` de esas rutas.
- **Identidad git propia:** `LF Programador Claude <programador-claude@lf-sandbox.invalid>` (la pone el script), distinta
  de la del examinador. La identidad de GitHub es hoy, provisionalmente, la del owner
  (`PROGRAMMER_IDENTITY_PROVISIONAL:owner`, decisión del owner 3, deuda P3); el autor del sobre (`CLAUDE_NATIVE`), la
  rama y la etiqueta del lote distinguen al programador del examinador.
- **Herramientas del área.** Para el chequeo local del área (Maven, Node, PostgreSQL) se puede usar
  `bash pilot/orchestrator/examiner_env.sh` (solo instala herramientas; no usa ninguna clave). La prueba previa de la
  ruta es la que vale.

## 1. ¿Hay trabajo?

```bash
python3 pilot/orchestrator/programmer_queue.py [--request <req>] > /tmp/lf-programmer/queue.json
```

Con `--request` en una corrida de evento (el pedido del issue etiquetado); sin él en la corrida horaria.

- `pending` vacío → terminar sin hacer nada más ("sin lotes para Claude"). Es el caso normal y cuesta casi nada.
- `quota.exhausted` → por cada entrada de `notices`, publicar su `body` tal cual en el issue indicado
  (`PROGRAMADOR_SIN_CUOTA`, una vez por día) y terminar. El tope diario y el de lotes a la vez están en
  `programmer_v1.json` (decisión del owner P7: 12 intentos por día, 2 lotes a la vez, el examen siempre primero).
- `exam_first.pending_exams > 0` → hay exámenes por escribir: el examen va primero. Terminar; la corrida siguiente
  retoma.
- `in_progress`, `waiting_verdict`, `blocked`, `passed`: no se tocan.
- `passed` (CHG-1150): el último intento del lote pasó (su rama `lf/native-integration/<tarea>-run-<id>` existe o el
  veredicto S2 del bot dice `NINGUNO`). Ya no es trabajo del programador aunque el registro de lo implementado todavía
  no lo haya sacado; no ocupa ninguno de los lotes a la vez. La regla vive en `programmer_watchdog.passed` y es la
  misma para la cola, el reclamo, el vigilante y el despertador: no se decide a mano.
- Como mucho los lotes de `pending` (ya vienen limitados), en su orden.

## 2. Reclamar el lote

Antes de cada efecto (comentar, hacer push), con `GITHUB_REPOSITORY` y `GH_TOKEN`:
`python3 pilot/orchestrator/request_lifecycle.py --request <req>`. Si devuelve `REQUEST_SUSPENDED`, `REQUEST_CLOSED` o
`REQUEST_STATE_UNRESOLVED`, terminar sin publicar nada.

```bash
body=$(python3 -c "from pilot.orchestrator.programmer_claim import body; print(body('<tarea>', <intento>))")
cid=$(gh api repos/paulozterra/lf-programming-sandbox/issues/<n>/comments -f body="$body" --jq .id)
python3 pilot/orchestrator/programmer_claim.py --issue <n> --comment-id "$cid" --task <tarea> --attempt <intento>
```

- `CLAIM_WON` (código 0): seguir con §3.
- `CLAIM_LOST:<id>` (código 3): otra corrida lo tomó. Dejar el lote: sin push ni más comentarios. Se puede seguir con
  el siguiente de `pending`.
- `CLAIM_UNVERIFIED:<causa>` (código 2): repetir una vez; si sigue igual, dejar el lote y anotarlo en el resumen.
- `CLAIM_PASSED:<señal>` (código 3, CHG-1150): el reclamo fue el primero, pero el último intento del lote ya pasó
  (misma regla que la cola). Dejar el lote: sin push ni más comentarios; anotarlo en el resumen.

## 3. Programar (el bucle de `MODO_CONTINUO.md`)

1. **Leer solo lo del lote:** el paquete `pilot/runs/<req>/proposal_requests/<tarea>.task-pack.json`, su
   `proposal-request.json`, los archivos que el paquete manda leer del repositorio con su sha256 (`referencias_indice.json`,
   `referencias_repositorio.json`: son parte del paquete) y, si el intento es 2 o 3, el feedback visible del intento anterior en el issue del pedido
   (`LF_NATIVE_VISIBLE_FEEDBACK`, `LF_S2_VERDICT`, `LF_NATIVE_FORMAT_FIX`). Si el último comentario de la ruta para
   la tarea acredita `ROUTE_DEFECT` o pide `REENVÍO REQUERIDO`, seguir esa instrucción (MODO_CONTINUO, paso 4) y no
   reprogramar.
2. **Sobre con `author: "CLAUDE_NATIVE"`**: es el que indica `submission.author_literal` del proposal-request. Un sobre
   con otro autor se rechaza sin cobrar (`NATIVE_AUTHOR_MISMATCH`).
3. **Prueba previa** en `lf/native-precheck/<tarea>` hasta que el sobre, T7, T8 y los comandos visibles estén en PASS.
4. **Push** del intento a `lf/native-proposal/<tarea>`, con la identidad git del clon.
5. **Retirarse sin esperar el veredicto.** El Worker publica el resultado; si falla y quedan intentos, CP3.6 vuelve a
   poner `lf-lot-ready` y otra corrida corrige con el feedback visible.
6. **Sin uso del plan a mitad de un lote:** no subir nada parcial. Lo que no se subió no cuenta; la corrida siguiente
   lo retoma (el reclamo vence a los 90 minutos).

## 4. Resumen de la corrida y limpieza

Una línea por lote: tarea, intento, resultado del reclamo y si hubo push. Al terminar: `rm -rf /tmp/lf-programmer`.

## 5. Sombra (CHG-1032): solo cuando el owner la pide

La sombra mide a Claude en un lote que **programa GPT**, sin tocar ese lote. Solo se hace en una corrida manual del
owner con el texto `SOMBRA <tarea>`; nunca por `lf-lot-ready` ni en la corrida horaria.

1. **Entorno** como siempre (§0).
2. **Condiciones** (si falta una, terminar y decirlo en el resumen):
   - el lote es de GPT: `python3 -c "from pilot.orchestrator.programmer_assignment import assigned_author;
     print(assigned_author('<tarea>'))"` da `GPT_NATIVE`;
   - el lote está registrado (`pilot/worker_v08/native_tasks/<tarea>.json` en `main`);
   - GPT ya hizo su primer push: `git ls-remote origin refs/heads/lf/native-proposal/<tarea>` no está vacío. Así la
     sombra nunca influye en el primer intento de GPT.
3. **Leer solo el paquete** (`<tarea>.task-pack.json`, `proposal-request.json` y los archivos que sus índices de referencias
   mandan leer del repositorio) y trabajar sobre
   `task_spec.base_head_sha` del registro. **Nunca** leer `lf/native-proposal/<tarea>`, `lf/native-precheck/<tarea>`,
   los comentarios del lote en el issue (feedback, veredictos, avisos) ni los commits de `main` posteriores a esa base
   que toquen las rutas del lote: es el trabajo de GPT.
4. **Sobre con `author: "CLAUDE_NATIVE"`** (aunque el `proposal-request` diga `GPT_NATIVE`: el lote sigue siendo de
   GPT). Los comandos visibles se prueban solo en el clon local; nada en `lf/native-precheck/` (comentaría en el issue
   y la ruta lo rechazaría por autor).
5. **Push solo a `lf/shadow-proposal/<tarea>`**, una rama desde `main` con un único commit que cambia solo
   `pilot/native_proposals/<tarea>.json`. Ningún workflow reacciona a esa rama ni pasa por el push guard. Si ya existe,
   un commit nuevo encima; nunca `--force`.
6. **Sin reclamo, sin comentarios y sin etiquetas.** Nada en el issue del pedido, para que GPT no lo vea.
7. **Resumen:** `SOMBRA <tarea> <sha del commit>`. Con eso el owner lanza `route-rehearsal.yml`, tipo
   `shadow-proposal` (guía del owner, §7). La sombra gasta del mismo plan que el examinador: el owner la pide en días
   con cuota.

## Nunca

- Leer, buscar o descifrar exámenes: `pilot/holdouts/`, `pilot/runs/*/claude_meta/`, las ramas `exam/*` y
  `lf/exam/*`, los issues `exam-request` ni sus comentarios (regla 4 de `CLAUDE.md`).
- Leer `EXAMINADOR_AUTOMATICO.md` ni el trabajo del examinador.
- Tener en el entorno `PILOT_HOLDOUT_AGE_KEY` o `PILOT_PROTOTYPE_AGE_KEY`.
- Programar un lote que no esté en `pending` (de GPT, bloqueado, esperando veredicto o reclamado por otra corrida),
  ni reclamar con el marcador del examinador.
- Crear, poner o quitar etiquetas (las dos de la ruta, `lf-programmer-claude` y `lf-lot-ready`, las crea el owner una
  vez: `RUTINA_PROGRAMADOR.md` §3), abrir o fusionar PRs, o empujar a otra rama que `lf/native-proposal/<tarea>` y
  `lf/native-precheck/<tarea>` del lote reclamado (o `lf/shadow-proposal/<tarea>` en una sombra pedida por el owner,
  §5).
- En una sombra: empujar a `lf/native-proposal/*` o `lf/native-precheck/*`, comentar en el issue o leer el trabajo de
  GPT del lote.
- Tocar `vendor/`, `.github/`, `pilot/sandbox_train*.py`, secretos o protecciones.
- Cambiar de programador: eso lo decide solo el owner con `lf-programmer-claude`.
