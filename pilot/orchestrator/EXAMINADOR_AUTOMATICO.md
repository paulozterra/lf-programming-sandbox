# Examinador automático (T58)

Procedimiento que sigue la tarea programada **"Examinador LF"** (una sesión de Claude que corre cada hora, privada, fuera de este repo). Sustituye el aviso manual "ya se abrió el `exam-request`".

El examinador es **independiente del constructor**: el constructor (GPT u otro) nunca ve este trabajo; solo el cifrado y su metadata llegan al repo (regla 4 de `CLAUDE.md`). El texto plano del examen, la referencia y los mutantes viven solo en la carpeta temporal de la sesión.

## 0. ¿Hay trabajo?

```bash
git clone https://github.com/paulozterra/lf-programming-sandbox main   # historial completo, nunca --depth
test "$(git -C main rev-parse --is-shallow-repository)" = false || exit 1   # EXAMINER_CLONE_SHALLOW
cd main && python3 pilot/orchestrator/examiner_queue.py > /tmp/queue.json
```

El clon debe tener historial completo: `lot_recovery.py` (CHG-0634) exige un repositorio no superficial y, con `--depth 1`, la cola clasifica como `stale` pedidos vigentes (caso #890, `req652backend22`).

- `pending` vacío → terminar sin hacer nada más (respuesta de una línea: "sin exámenes pendientes"). Es el caso normal y debe costar casi nada.
- `stale`: solicitudes de tareas ya no planificadas o de pedidos cerrados. **Nunca** se examinan. Se informan en el resumen final, no se tocan.
- `in_flight` (PR `exam/<task>` abierto o etiqueta `examiner-working`) y `blocked` (`examiner-blocked`): no se tocan.
- **Excepción (CHG-1026):** una solicitud con `exam-retry` cuyo PR `exam/<task>` sigue abierto aparece en `pending` con `"exam_pr_open": true`: la T40 de ese PR falló. Se corrige **en la misma rama** (§5), no se abre otro PR.
- **Reclamo vencido (CHG-1045):** una tarea `examiner-working` cuyo reclamo no dio señal de vida en más de 90 minutos, y cuyo vencimiento ya anunció la ruta (`EXAMINADOR_RECLAMO_VENCIDO`), aparece en `pending` con `"claim_expired": true`, `"expired_claim"` (el reclamo vencido) y `"rounds_spent"` (vueltas ya gastadas). Se retoma como dice §1.1. Si además trae `"exam_pr_open": true`, se sigue **en la misma rama** `exam/<task>`.
- `claim_expired_limit` (CHG-1045): el reclamo venció otra vez después de dos retomas automáticas en la vuelta (`EXAMINADOR_RECLAMO_VENCIDO_TOPE`). **No se toca**: decide el owner, como con `examiner-blocked`. Se informa en el resumen (§7).
- Como máximo **2 tareas por corrida**, en el orden de la cola (las demás quedan para la hora siguiente).

## 0.1 Entorno del examinador (obligatorio, antes de escribir nada)

Con trabajo pendiente, el **primer paso** es preparar el entorno con el script versionado (CHG-0755), desde el clon de main:

```bash
bash pilot/orchestrator/examiner_env.sh    # idempotente; termina en EXAMINER_ENV_READY
. /tmp/lf-examiner.env                      # DB_URL/DB_USERNAME/DB_PASSWORD de la base desechable local y JAVA_HOME (Java 21, CHG-0775)
```

- **Qué hace.** Reproduce los pasos de `worker-native.yml` para que `publish_exam.py`, que ejecuta el examen con el ejecutor del vendor (PATH fijo `/usr/local/bin:/usr/bin:/bin`, `HOME` vacío y sin variables heredadas), encuentre lo mismo que el Worker:
  - el runtime de Python fijado y `lf-python`;
  - `java`/`javac`/`jar` (Java 21) y `mvn`, con el espejo de T57;
  - `node`/`npm` (Node 22), `psql` y `pg_isready`;
  - PostgreSQL `pilot/pilot@127.0.0.1:5432/pilot`;
  - Chromium de Playwright.
  Termina con el mismo smoke test del Worker.
- **Si falla.** Sale con `EXAMINER_ENV_NOT_READY:<lo que falta>` y no instala versiones por su cuenta. Si falta Java 21, Node 22 o PostgreSQL, hay que arreglar el entorno.
- **Chromium fijado (CHG-0912).** Solo mide pantallas el build que instala la versión fijada de Playwright, el mismo que descarga el Worker. `pilot/orchestrator/chromium_pin.json` guarda su revisión, el sha256 del archivo y el de cada archivo extraído.
  - El script lo toma, en orden, de lo ya instalado (si es ese build), del CDN de Playwright (como el Worker) y, si la red de la sesión lo bloquea, de la copia del mismo archivo guardada como asset de release de este repositorio (`lf-chromium-headless-shell-<revisión>`), verificada byte a byte.
  - Si nada de eso funciona, sale con `EXAMINER_ENV_PARTIAL:chromium-pinned-build:<código>` (código de salida 3). El Chromium de la imagen queda enlazado solo para lotes **sin navegador** (DATA, BACKEND): se pueden examinar. Un lote FRONTEND, o cualquiera que corra `playwright_gate.py`, lo bloquea `publish_exam.py` con `EXAM_ENV_NOT_READY:chromium-pinned-build`: fallo de entorno (no cuenta como vuelta; §4.1), con el código en el issue.
  - Si falta la copia de una revisión nueva (`CHROMIUM_PIN_MIRROR_MISSING`), la publica el workflow `chromium-pin-mirror.yml`; no se baja ni se enlaza otro navegador a mano.
- **`sitecustomize`/`usercustomize` ajenos.** Se **neutralizan** dentro del runtime y el smoke test lo verifica.
- **Con el script en verde.** Ejecutar `publish_exam.py` siempre con `--python /usr/local/bin/lf-python`.
- **Comprobación opcional.** Si hay dudas sobre el entorno, `python3 pilot/orchestrator/exam_canary.py --area <backend|frontend>` ensaya un examen real del área de punta a punta, sin publicar nada. Debe terminar en `EXAM_READY_TO_PUBLISH`.

**Prohibido arreglar el entorno a mano sin añadirlo al script.** Nada de enlaces sueltos, `settings.xml` editados a mano ni `sitecustomize` propios. Si falta algo que el script no cubre, se **informa en el issue `exam-request`** (qué faltaba y el código) para incorporarlo al script, y la tarea queda pendiente.

## 1. Reclamar la tarea

D22: desde un checkout de main vigente, con `GITHUB_REPOSITORY` apuntando al repositorio y `GH_TOKEN` autorizado para lectura, ejecutar `python3 pilot/orchestrator/request_lifecycle.py --request <req>` antes de reclamar, etiquetar, comentar, publicar archivos, abrir PR o despachar CI. Repetir justo antes de cada efecto, incluso tras una espera. Si devuelve `REQUEST_SUSPENDED`, `REQUEST_CLOSED` o `REQUEST_STATE_UNRESOLVED` (con o sin sufijo `:<CAUSA>`, p. ej. `REQUEST_STATE_UNRESOLVED:GITHUB_5XX`), terminar sin publicación ni reintento. Una reserva ya existente no autoriza continuar; el owner debe coordinar su drenaje. La rutina externa debe adoptar este procedimiento antes de acreditar SUSPENDED.

Poner la etiqueta `examiner-working` al issue (evita que otra corrida la tome), quitar `exam-retry` si la tiene y comentar: "Examinador automático: escribiendo el examen", con la marca de señal de vida `<!-- LF_EXAMINER_LIVENESS_V1 -->` en la línea siguiente (CHG-1045, §1.1).

**Comprobar el reclamo (CHG-1022, obligatorio, antes del brief).** La etiqueta no basta: la rutina de evento arranca una corrida por cada etiqueta, y dos corridas que leyeron la cola a la vez reclaman la misma tarea (caso #1431, 17/12: dos comentarios "escribiendo el examen", a las 06:19:00 y a las 06:19:34). Por eso el comentario se publica con `gh api` para obtener su id y, con ese id, se ejecuta la comprobación:

```bash
cid=$(gh api repos/paulozterra/lf-programming-sandbox/issues/<n>/comments -f body="$(printf 'Examinador automático: escribiendo el examen\n<!-- LF_EXAMINER_LIVENESS_V1 -->')" --jq .id)
python3 pilot/orchestrator/examiner_claim.py --issue <n> --comment-id "$cid" --task <task>
```

Espera 10 s, lee una vez los comentarios del issue (1 llamada) y responde:

Con `--task <task>` (CHG-1232), la misma lectura da también `spent`: lo que la tarea ya gastó en ejecuciones, controles previos y fallos de entorno (§4.1). **Es la única cuenta que vale**, también tras una T40 fallida: publicar un examen no la borra. Solo vuelve a cero con «tarea bloqueada» (de la examinadora o de la ruta) o con un examen retirado (E2).

Con `CLAIM_WON`, antes de escribir nada:

```bash
python3 pilot/orchestrator/exam_rounds.py --task <task> --execution <n> --preflight <n> --environment <n>   # los tres números de spent
```

- `"next": "RETRY"`: publicar `comment`; es la señal de vida de la vuelta que empieza (§1.1).
- `"next": "BLOCK"`: no queda nada por gastar. No escribir el examen; ir a §6 con `comment`.

- `CLAIM_WON` (código 0): este reclamo fue el primero de la vuelta actual. Seguir con §2.
- `CLAIM_LOST:<id>` (código 3): otra corrida reclamó antes (comentario `<id>`). **Dejar la tarea**: no tocar etiquetas, no comentar, no escribir el examen. No cuenta entre las 2 tareas de la corrida; se puede seguir con la siguiente `pending` de la cola ya leída, con su propio reclamo y su propia comprobación.
- `CLAIM_UNVERIFIED:<causa>` (código 2): no se pudo comprobar (lectura fallida, comentario propio ausente). Repetir la comprobación una sola vez; si sigue igual, dejar la tarea sin tocar etiquetas y anotarlo en el resumen (§7). La corrida horaria la retoma.

La vuelta actual empieza después del último comentario terminal de la tarea: "Examinador automático: tarea bloqueada", "Examinador automático: examen publicado" (§5) o "Examen retirado (E2)" de la ruta. Solo compiten los reclamos de la misma cuenta dentro de esa vuelta y de los 30 minutos anteriores, y gana el más antiguo.

### 1.1 Señal de vida y reclamo vencido (CHG-1045)

El reclamo vence: si la sesión que reclamó muere (corte de la sesión, límite, error del entorno), la tarea ya no queda `examiner-working` para siempre. Para que la ruta distinga una sesión viva de una muerta, la sesión da **señal de vida**, sin contenido del examen:

- **El reclamo** lleva la marca `<!-- LF_EXAMINER_LIVENESS_V1 -->` (§1). Es la primera señal. Guardar `cid` toda la sesión.
- **Al empezar cada vuelta** `k` (1, 2 o 3) de la tarea, antes de escribir o corregir nada, comentar el `comment` que da `exam_rounds.py` (§1 y §4.1; es el texto de `examiner_claim.alive_body`) y, justo después, comprobar que el reclamo sigue siendo propio:

  ```bash
  body='<comment de exam_rounds.py, tal cual>'
  gh api repos/paulozterra/lf-programming-sandbox/issues/<n>/comments -f body="$body" --jq .id
  python3 pilot/orchestrator/examiner_claim.py --issue <n> --comment-id "$cid" --still-holds --task <task>
  ```

- **Si un paso se alarga** (doctor, ensayo, espera de la T40), repetir el comentario de la misma vuelta `k` para que no pasen más de **45 minutos** entre dos señales.
- **Antes de publicar (§5) y antes de bloquear (§6)**, volver a correr `--still-holds`.

`--still-holds` hace 1 lectura, sin espera, y responde:

- `HOLD` (código 0): seguir.
- `LOST:<causa>` (código 3): la ruta anunció que el reclamo venció (`EXPIRED`), otra corrida lo tiene (`RETAKEN`) o la vuelta se cerró (`CLOSED`). **Dejar la tarea**: no publicar, no empujar, no tocar etiquetas, no comentar. Anotarlo en el resumen (§7).
- `UNVERIFIED:GITHUB_READ` (código 2): repetir una vez; si sigue igual, terminar la tarea sin publicar. Si la sesión ya no puede dar señal, el reclamo vence solo y otra corrida lo retoma.

**Vencimiento.** Un reclamo con la marca vence si pasan más de **90 minutos** sin señal (el reclamo, un comentario de señal de vida o un reclamo nuevo de la misma cuenta). El vigilante de la ruta (`request-failure-watchdog.yml`, cada 10 minutos, `examiner_claim_watchdog.py`) lo anuncia una sola vez en el issue con `EXAMINADOR_RECLAMO_VENCIDO`, sin contenido, y pone `exam-retry`, que despierta la rutina de evento. Ese aviso no es terminal: la vuelta y sus vueltas gastadas siguen. Hasta el aviso, la cola sigue mostrando la tarea en `in_flight`: el aviso es el corte que hace que la sesión anterior, si seguía viva, se retire en su próxima comprobación. Un reclamo **sin** la marca (publicado antes de CHG-1045) nunca vence.

**Retomar un reclamo vencido** (`"claim_expired": true` en la cola):

1. Reclamar como en §1, con la marca y la comprobación `CLAIM_WON`. La etiqueta `examiner-working` ya está; se quita `exam-retry`.
2. Seguir con lo que diga `exam_rounds.py` a partir de `spent` (§1). La cola muestra los mismos números (`rounds_spent`, `preflight_spent`, `environment_spent`; si no vienen, 0). La vuelta interrumpida no cuenta: de ella no hay resultado. Las vueltas gastadas se saben por los comentarios de señal de vida del issue; si la sesión anterior no dio ninguna, `rounds_spent` es 0.
3. Lo que escribió la sesión anterior se perdió con ella: el examen se escribe de nuevo desde §2. Si hay PR `exam/<task>` abierto (`"exam_pr_open": true`), se corrige en esa rama, como en §5.

**Tope.** Tras dos retomas automáticas en la misma vuelta, un tercer vencimiento lo anuncia la ruta con `EXAMINADOR_RECLAMO_VENCIDO_TOPE`, sin `exam-retry`. La tarea pasa a `claim_expired_limit` y decide el owner: quitar `examiner-working` y poner `exam-retry`, como con `examiner-blocked`. Esa decisión reinicia la cuenta de retomas.

Disparo: la rutina de evento reacciona a un issue `exam-request` **abierto** (examen nuevo) y a un issue **etiquetado** `exam-retry` (reintento). La ruta pone `exam-retry` cuando se integra un retiro E2 y cuando falla la T40 del PR `exam/<task>` (CHG-1026); el owner la pone al desbloquear un `examiner-blocked`. La corrida horaria es solo respaldo.

**T40 del PR del examen fallida (CHG-1026).** Si el issue tiene un comentario "Ensayo T40 del examen fallido (CHG-1026)", la ruta ya quitó `ready-to-merge` del PR y el comentario trae el código (`REHEARSAL_FAIL:<código>`) y el comando visible que falló con su motivo fijo (`EXIT_NONZERO`, `TIMEOUT`, `OUTPUT_LIMIT_EXCEEDED`, `COMMAND_START_FAILED`). Nunca trae salida ni contenido. La T40 es del examen propio: el mismo dato se lee con `examiner_t40_wait.py` (§5). Para ver el detalle, repetir la verificación previa en la sesión con la referencia corregida y `--show-visible-failure` (§4): `publish_exam.py` corre los visibles con el mismo entorno y el mismo límite de salida que el Worker, así que reproduce la falla. Ese detalle es solo de la sesión: nunca va a un issue, un PR ni un commit. GPT y el coordinador no lo ven. Se corrige en la misma rama y cuenta dentro de las 3 vueltas. A la tercera falla de la T40, o a la segunda seguida con la misma causa, la ruta deja la tarea `examiner-blocked` y avisa en el pedido: decide el owner.

**T40 caída por infraestructura (CHG-1042).** Si la T40 del PR `exam/<task>` falla en un paso anterior a «Rehearse this authorized task with the original Worker» (checkouts, preparación del entorno o la consulta del ciclo de vida del pedido), la examinadora no tiene nada que corregir: la ruta relanza una vez los jobs fallidos de esa corrida (`rerun-failed-jobs`), no quita `ready-to-merge`, no pone `exam-retry` y no cuenta la vuelta. Deja una línea `Relanzamiento automático del ensayo T40 por infraestructura` en el issue del pedido. Si el relanzamiento vuelve a fallar, la ruta hace lo mismo que hoy (lo de arriba si hay veredicto; si no lo hay, nada). Lo mismo vale para el borrador de registro: no se retira el examen ni se gasta su presupuesto.

Si el issue tiene un comentario "Examen retirado (E2)", el examen anterior se retiró porque su referencia no pasó el ensayo T40, y el comentario trae el código. Si el código es de un comando visible, corregir la referencia para que lo pase (por ejemplo, implementar todas las operaciones del contrato asociadas a las reglas del lote). Si es `HIDDEN_ORACLE_FAILED`, la referencia pasó los visibles y falló el examen oculto en el Worker: revisar el punto de partida del examen (la base que dejan los visibles, ver «Lote DATA» en §3) antes que la referencia. Si un lote vuelve a fallar por la misma causa, la ruta no retira el examen otra vez: se detiene con `EXAM_REHEARSAL_LOOP_STOPPED` y avisa en el issue del pedido (CHG-0897).

Si el comentario dice "Examen retirado (E2) por decisión del owner" (`OWNER_UNDERIVABLE:<CHG>`, CHG-0919), el owner declaró que el examen anterior no era derivable de la ficha. El examen nuevo sigue §3 al pie de la letra: cada caso cita la ficha fijada del pedido y lo que la ficha no define (sección "No definido en la ficha" del brief) no se examina. Ese retiro no gasta el presupuesto de retiros por ensayo.

## 2. Brief (sin explorar el repo)

```bash
python3 pilot/orchestrator/examiner_brief.py --request <req> --task <task> \
  --write-paths '<json>' --requirement-ids '<json>' --issue <n> --out /tmp/examiner/<task>
```

`brief.md` trae el objetivo del lote, las reglas de la ficha que el lote carga (con su `config`), las pruebas visibles, los archivos de contexto (contrato, esqueleto) y el contenido actual de las rutas de escritura (pedidos MODIFY). Leer solo lo que el brief no cubra (p. ej. una dependencia ya integrada que el lote consume).

## 3. Escribir examen, referencia y mutantes (en `/tmp/examiner/<task>/`)

- `exam.py` (**convención LF S2 v2**, CHG-0729; obligatoria para todo examen nuevo): script Python autocontenido que corre en la raíz del candidato, como **un solo comando** (preparación → casos → limpieza). **No** define `fail`: `publish_exam.py` inyecta un preámbulo fijo que define `fail("CODIGO…")`, `lf_cleanup(fn)` y `lf_popen(...)`. Si el examen declara `LF_API_RESPONSES`, el preámbulo define también `lf_api_route(...)` (CHG-0931, ver abajo).
  - Cada `fail("CODIGO")` es una exigencia observable (build, arranque, HTTP, SQL, Playwright…); el texto tras el código es libre. Sin `assert`.
  - El preámbulo asigna a cada código un código de salida **privado** en 64–125 (códigos ordenados, 64 + índice). Si el cuerpo termina, sale con 0; una excepción no capturada o un código desconocido salen con 1 ("no determinado"); un kill o una señal dan un código negativo (también "no determinado").
  - **Casos independientes con `lf_case` (CHG-1034, decisión del owner del 18/12/2026; obligatorio en todo examen nuevo).** Cada regla del lote se examina en su propio caso: `@lf_case` sobre una función (`def caso_…():`) la corre ahí mismo. Un `fail("CODIGO")` dentro de un caso termina **solo ese caso** y el examen sigue con el siguiente, así el veredicto S2 nombra **todas** las reglas incumplidas del intento, no solo la primera.
    - La preparación (build, arranque, base) va fuera de los casos: un `fail` ahí, como antes, termina el examen.
    - El código de salida sigue siendo el **primer** fallo en el orden de ejecución, el mismo que daría el examen secuencial: mutantes, T40, derivación y cobertura de reglas lo leen igual. Al final, ya cerrados los procesos de `lf_popen`, el preámbulo escribe como **última** línea de stderr `LF_S2_FAILS:<códigos>`, con todos los fallos en orden. Nunca se publica: el Worker solo extrae los números, los traduce con el mapa privado y descarta el texto.
    - Una excepción o un código desconocido, también dentro de un caso, dan 1 ("no determinado") para todo el examen. Un código `env:` dentro de un caso termina ese caso: si es el primer fallo, el intento queda NO_DETERMINADA como siempre; si es posterior, no se nombra (no es una obligación).
    - `publish_exam.py` verifica en cada mutante que la lista sea válida y empiece por su código de salida (`EXAM_CASES_SIGNAL_INVALID:<mutante>`). Un examen nuevo con dos o más obligaciones y sin `lf_case` se publica igual, con la nota `EXAM_NOTE:SIN_CASOS` en stderr (primer paso: nota, no bloqueo; el veredicto solo podría nombrar la primera regla).
    - `lf_case` es un nombre reservado (`EXAM_V2_LINT_FAIL_REDEFINED`). Un examen sin `lf_case` conserva su oráculo byte a byte.
  - Limpieza: registrar con `lf_cleanup(fn)` (backend, archivos, base) y arrancar procesos con `lf_popen(...)`; el preámbulo los cierra en `finally`, también ante `fail` o excepción. Ante un timeout el Worker mata el grupo de procesos completo. La base desechable se reinicia antes de cada ejecución del Worker, pero **el examen oculto no arranca con la base vacía**: corre justo después de los comandos visibles, sobre la base que ellos dejan (CHG-0897). `publish_exam.py` reproduce ese estado: guarda la base que dejan los visibles en el preflight y cada caso (referencia, mutantes, sonda de timeout) arranca de una copia. En BACKEND, `backend-package` corre las pruebas automáticas del servidor en su propio esquema (`sbx_tests`, CHG-0908): lo que siembran (por ejemplo la cuenta demo con un hash de prueba) no llega al esquema de la aplicación, que solo tiene lo que escriben la aplicación y sus migraciones (y `backend-start-openapi`, que arranca la aplicación).
  - **El examen recibe una copia limpia, sin dependencias (CHG-1232).** Ni `node_modules` ni `target` llegan al examen, aunque los comandos visibles los hayan instalado antes: de ellos solo queda la base de datos. Pasa igual en `publish_exam.py`, en la T40 y en el Worker. Un examen que pasa en una carpeta ya instalada y falla en `publish_exam.py` suele ser esto. **Nunca enlazar** `node_modules` a otra carpeta: Next.js lo rechaza, abre el puerto y se cae.
  - **Arranque común de la pantalla (CHG-1232; obligatorio en todo examen FRONTEND nuevo que abra la aplicación por su cuenta).** El examen no escribe su propio arranque. El preámbulo define `lf_start_screen()` cuando el cuerpo lo nombra:

    ```python
    base = lf_start_screen()          # con el backend real: lf_start_screen(backend=True)
    if base is None:
        fail("ENV_PANTALLA la aplicación no arrancó")   # traza: env:SERVICIO_NO_ARRANCA …
    ```

    - Usa los comandos del perfil del proyecto (`npm ci` si faltan las dependencias, están enlazadas o no sirven; `npm run dev` y su puerto), espera hasta 90 s por servicio, reintenta una vez y devuelve la URL base solo cuando el servicio **contestó una petición**: un puerto abierto no basta. Una página de error también es una respuesta: juzgarla es del examen. Si no arranca, devuelve `None` y deja una causa cerrada para el aviso.
    - Si la pantalla arrancó y se cae después, durante un caso, el aviso agrega `PANTALLA_CAIDA`. No cambia la clase: sigue contando como ejecución, porque puede ser culpa de la referencia.
    - Todo cabe en `seconds` (240 por defecto). Debe quedar por debajo del `--timeout` del examen (300 por defecto): si no, el Worker corta antes y la causa se pierde. Con `backend=True` suele hacer falta un `--timeout` mayor.
    - `lf_stop_screen()` cierra el árbol de procesos completo y comprueba que el puerto quedó libre; devuelve `False` si no lo logra. Al terminar el examen se llama sola. Para reiniciar la aplicación basta con volver a llamar `lf_start_screen()`.
    - **Dos tropiezos comprobados que evita:** `next build` seguido de `next start` nunca arranca (el proyecto usa `output: export`), y cerrar `npm` con `kill()` o `lf_popen` deja a Next.js vivo en el puerto, así que el segundo arranque falla.
    - Un examen FRONTEND nuevo que lanza procesos de cualquier forma (`lf_popen`, `subprocess`, `os.system`…) y no llama a `lf_start_screen()` se publica igual, con la nota `EXAM_NOTE:SIN_ARRANQUE_COMUN` en stderr (primer paso: nota, no bloqueo). Si sale, cambiar el arranque antes de publicar; si se publica con ella, anotarla en el resumen (§7). Llamar a `playwright_gate.py` con `subprocess.run` sigue valiendo y no da la nota: la compuerta ya trae su arranque.
    - Los comandos del perfil quedan dentro del oráculo: si el perfil cambia, es una versión nueva del examen. Un examen que no nombra estas funciones conserva su oráculo byte a byte.
  - **Causa de un código `env:` (CHG-1232).** La traza de un código `env:` empieza con una palabra del catálogo `ENV_CAUSES` (`exam_convention_v2.py`): por ejemplo `env:NAVEGADOR_NO_DISPONIBLE …`, `env:COMPILACION_FALLIDA …`, `env:BASE_NO_DISPONIBLE …`. Es lo único de la traza que puede salir en un aviso. Sin ella, el aviso dice `CAUSA_NO_DECLARADA`. Un código `env:` es solo para la preparación: nunca para algo que la pantalla o el servicio debe cumplir.
  - **El candidato se examina solo por interfaces externas** (HTTP, SQL, un subproceso cuyo código de salida nunca se propaga). **Nunca** importar ni ejecutar código del candidato en el intérprete del examen: nada de imports del workspace ni relativos, `importlib`, `runpy`, `sys.path`, `exec`/`eval` de archivos del candidato. Ese intérprete es el que emite la señal funcional.
  - El preámbulo, antes de cualquier otro import, quita el directorio de trabajo (el workspace del candidato) de `sys.path` (un `re.py` o `json.py` del candidato nunca sustituye la librería estándar), instala una guardia que rechaza cualquier módulo fuera de la instalación del intérprete (`ImportError` → salida 1, no determinado) y convierte en 1 un código reservado si se llegó a cargar código del workspace.
  - Lint AST (`EXAM_V2_LINT_*`), **disciplina del examinador, no un sandbox de Python**: rechaza `sys.exit`, `os._exit`, `exit`, `quit`, `SystemExit`, `os.exec*`, redefinir `fail`/`lf_cleanup`/`lf_popen` o nombres `_lf_*`, resolución dinámica (`getattr`/`setattr`/`vars`/`globals`/`locals`, atributos `__dunder__`), `exec`/`eval`/`compile`/`__import__`, la maquinaria de import (`importlib`, `runpy`, `pkgutil`, `ctypes`, `inspect`, `operator`…), imports relativos o con `*`, `sys.path`/`sys.modules`/`sys.meta_path`, y `except:` o `except BaseException` (tragarían `fail`). Donde la garantía no puede establecerse, el resultado es NO_DETERMINADA.
  - Debe caber en el límite del Worker (≈ 240 KB troceado, ya con el preámbulo).
- `trace.json`: `{CODIGO: "rule:<CODE>" | "contract:<ruta>" | "request:<req> <decisión>" | "env:<build/arranque>"}`. Un `rule:` solo puede citar una regla **del lote** (sus `REQ-<CODE>`) o un estándar `STD-*`; si no, `publish_exam.py` bloquea con `EXAM_TRACE_RULE_NOT_IN_LOT`. Nunca exigir lo que ninguna regla del lote pide.
  - **Derivación por caso (CHG-0916, obligatoria para todo examen nuevo).** Cada código es un objeto: `{"trace": "<lo de arriba>", "derived_from": [...], "expects": {...}}`.
    - `derived_from`: de dónde sale el caso, con citas exactas: `ficha:<ruta>` (la ruta de la ficha del pedido, por ejemplo `ficha:errors/SBX-B2B-E-NETWORK/message`; las listas se recorren por su código, nunca por índice), `rule:<CODE>`, `contract:<ruta pública>` o `contract:<archivo>#<puntero>` (CHG-0931), `request:<req> <decisión>` o `env:<sonda>` (solo para un código `env:`).
    - `expects` (opcional): el valor que el caso da por sentado en una ruta de la ficha, por ejemplo `{"ficha:errors/SBX-B2B-E-NETWORK/action/behavior": "RESUBMIT_ONCE"}`. Si la ruta citada tiene `NO_FUNCTIONAL_DESTINATION` (un enlace sin destino funcional), `expects` es obligatorio.
    - **Regla del brief: un caso sin cita exacta de la ficha no se escribe.** Lo que la sección "No definido en la ficha: no lo examines" del brief lista no se examina ni sirve de derivación: lo decide el constructor.
    - `publish_exam.py` bloquea, antes de construir la referencia, con `EXAM_CASE_UNDERIVABLE:<CODIGO>:<motivo>`: `SIN_DERIVACION`, `CITA_INVALIDA`, `RUTA_INEXISTENTE` (la ficha, la regla o el archivo no existen), `CITA_NO_EXACTA` (una sección entera, no un valor), `BRECHA_ANOTADA` (una ruta anotada en `ficha_gaps.json`), `REGLA_CON_BRECHA` (solo reglas, y una se apoya en una brecha del área: hay que citar la ruta exacta de la ficha) o `SIN_EXPECTS_SIN_DESTINO`; y con `EXAM_CASE_CONTRADICTS_FICHA:<CODIGO>:<ruta>` cuando `expects` no es lo que la ficha define.
    - La derivación viaja **solo** cifrada, dentro de la referencia `LF_EXAM_REFERENCE_V3` (V2 más `derivation`, indexada por código de salida). `claude_meta` no cambia. El ensayo T40 la vuelve a validar por su cuenta con el código de main y solo informa `exit=<n>` y el motivo.
    - **Límite asumido:** el validador no lee el código del examen para saber qué afirma de verdad cada caso; confía en la derivación que declara el examinador. Por eso la regla del brief es explícita. Los mutantes, el control de la referencia y la revisión del owner siguen como hoy.
  - **El examen cumple el contrato del pedido (CHG-0931, convención v3: todo examen que se publique desde ahora).**
    - **Respuestas simuladas.** Toda respuesta de la API que el examen simula se declara como dato, un literal a nivel de módulo: `LF_API_RESPONSES = {"<nombre>": {"operation": "GET /ruta/{id}", "status": 401, "body": {...}}}` (`body` opcional; sin `body`, la respuesta va vacía). Se sirve **solo** con `lf_api_route(page_o_context, "<nombre>")`, que el preámbulo define cuando el examen declara respuestas: toma la URL y el método de `operation` y no deja pasar otro método. `publish_exam.py` incrusta la declaración en el oráculo, así que lo validado es exactamente lo que se sirve. Un examen sin declaración conserva el preámbulo de siempre, byte a byte.
    - **Chromium del examen.** Un examen que abre Chromium en su propio proceso (para servir respuestas con `lf_api_route`) usa el build fijado del Worker, como `playwright_gate.py`: `os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "/tmp/lf-playwright-browsers"` antes de lanzarlo. El examen corre con `HOME` vacío; sin esa variable, Playwright no encuentra navegador. El canario FRONTEND lo hace así.
    - El lint v3 rechaza cualquier otra forma de simular (`EXAM_V3_LINT_API_SIMULATION_UNDECLARED`): `.fulfill(`, `route_from_har`, `route_web_socket`, servidores propios (`http.server`, `socketserver`, `wsgiref`, `aiohttp`, `flask`…, `bind`, `listen`, `serve_forever`), usar `lf_api_route` sin declaración o redefinirlo. También la simulación escrita como texto (un archivo de prueba que el examen escribe y corre aparte): un literal de texto que contiene `.fulfill(`, `.route(` o `route_from_har` da el mismo código. Solo aplica a exámenes nuevos: un examen ya publicado (`--add-reference`) no pasa por este lint. Una declaración que no es un literal puro, se toca después o no tiene la forma de arriba da `EXAM_API_RESPONSES_NOT_LITERAL`. Es disciplina del examinador, no un sandbox, como el lint v2.
    - `publish_exam.py`, justo después de la derivación, valida cada respuesta declarada contra el contrato del lote (`contract_context_ref` de `lots.json`) con `openapi-schema-validator` (`OAS30ReadValidator`, el del runtime fijado) para su operación y su código HTTP: `required`, `additionalProperties`, `pattern`, `enum`, tipos, `maxLength`, `nullable`… Bloquea con `EXAM_CASE_CONTRADICTS_CONTRACT:<MÉTODO>:<ruta>:<status>:<motivo>`, con motivo `OPERACION_INEXISTENTE`, `STATUS_INEXISTENTE` o `CUERPO_FUERA_DE_ESQUEMA`. Si el lote nombra un contrato que no está: `EXAM_CONTRACT_UNRESOLVED`. Si el intérprete fijado no puede validar: `EXAM_CONTRACT_VALIDATOR_UNAVAILABLE`.
    - **Una operación de otra pantalla (CHG-1081).** La pantalla puede llamar a un servicio que no está en el contrato de su lote, por ejemplo la sesión que sirve el contrato del login. El examen puede simularlo con una entrada más de `LF_API_RESPONSES`, escrita igual que las demás (`"operation": "<MÉTODO> <ruta>"`, `status`, `body`), solo si se cumplen las tres condiciones:
      1. una regla de la ficha del pedido nombra esa operación tal cual (`<MÉTODO> <ruta>`), por ejemplo en `first_call` o en `protected_operations`;
      2. exactamente un contrato versionado de `contracts/*.openapi.yaml` la sirve;
      3. la respuesta cumple ese contrato, con la misma validación que las operaciones del lote.

      Todo lo demás sigue bloqueado: una operación que ninguna regla nombra da `OPERACION_INEXISTENTE`, como antes; una que la ficha nombra pero ningún contrato sirve da `OPERACION_SIN_CONTRATO`; y una que sirven dos contratos o más da `OPERACION_EN_VARIOS_CONTRATOS`. Un caso puede citar ese otro contrato como cualquier contrato: `contract:contracts/<otro>.openapi.yaml#<puntero>`. La T40 aplica la misma regla y solo imprime el motivo.
    - **Un lote sin contrato en el plan (CHG-1249).** Pasa cuando `lots.json` no trae `contract_context_ref`: un pedido de una sola parte creado hasta el 31/12/2026, o uno cuyo módulo no tiene contrato propio (CHG-1321: en los demás, T7 lo nombra o detiene el pedido antes del examen). Entonces todas las operaciones del examen siguen las tres condiciones de arriba, también las de la propia pantalla. Si la ficha no nombra ninguna operación, sigue dando `EXAM_CONTRACT_UNRESOLVED`.
    - **Valor concreto con cita.** Un caso puede citar una parte exacta del contrato, `contract:<archivo>#<puntero JSON>` (un valor, una lista de valores o un esquema), y `expects` puede nombrarla: un valor debe ser igual; un valor para un esquema debe validar contra él. Si no: `EXAM_CASE_CONTRADICTS_CONTRACT:<CODIGO>:<archivo>#<puntero>`. Una parte inexistente o una sección entera dan `RUTA_INEXISTENTE` o `CITA_NO_EXACTA`. `contract:<archivo>` sin puntero sigue valiendo como antes.
    - **En un lote FRONTEND, un caso que cita solo reglas (o el pedido) no es derivable:** `EXAM_CASE_UNDERIVABLE:<CODIGO>:SOLO_REGLA`. Hay que citar la parte de la ficha (`ficha:`) o del contrato (`contract:…#…`) que define lo que el caso exige. BACKEND y DATA no cambian.
    - **T40.** Repite el control por su cuenta, con el código de main, sobre el oráculo descifrado y el contrato de la base. Su salida es pública: solo da códigos cerrados, nunca el caso, el código de salida, la ruta, el método ni el status. Primer paso (este cambio): son **notas** que no hacen fallar el ensayo: ` api=SIN_SIMULACION|CONFORME|NO_EXTRAIBLE|EXAM_CASE_CONTRADICTS_CONTRACT:<motivo>|EXAM_CONTRACT_UNRESOLVED|EXAM_CONTRACT_VALIDATOR_UNAVAILABLE` y, en FRONTEND, ` cita=EXAM_CASE_UNDERIVABLE:SOLO_REGLA`. Un examen v3 ya publicado sin declaración se lee de forma estática y de mejor esfuerzo (llamadas `fulfill` con valores literales): lo que no se puede leer queda como `NO_EXTRAIBLE`, nunca como fallo. También queda `NO_EXTRAIBLE` (no `SIN_SIMULACION`) un examen publicado que simula como texto en un archivo que corre aparte: sí simula, aunque no se pueda leer. Una referencia V1/V2 (legado) no lleva nota. El paso a fallo (`REHEARSAL_FAIL:EXAM_CASE_CONTRADICTS_CONTRACT:<motivo>` y `REHEARSAL_FAIL:EXAM_CASE_UNDERIVABLE:SOLO_REGLA`) es un cambio aparte, después del ensayo con los exámenes reales en el T40. Una contradicción de `expects` con el contrato sí falla ya en el T40 (`EXAM_CASE_CONTRADICTS_CONTRACT:VALOR_DISTINTO`, sin caso): solo la puede tener un examen publicado desde este cambio.
  - De la traza sale el mapa privado `signal` (`{"<código de salida>": obligación | null}`), cifrado dentro de la referencia `LF_EXAM_REFERENCE_V2` y ligado al oráculo por `holdout_sha256`. **El propio oráculo compromete el mapa** (`_LF_SIGNAL_SHA256`, digest del mapa en el preámbulo): una referencia cuyo mapa no coincide no da señal, y otra traza produce otro oráculo, es decir, una versión nueva del examen (`EXAM_CHANGED_USE_NEW_VERSION_PR` con `--add-reference`). El mapa nunca se publica. Obligación pública: `REQ-<CODE>` (regla del lote), un `STD-*` **del contexto entregado** al constructor (`EXAM_SIGNAL_STD_NOT_DELIVERED` si no), `CONTRACT:<ruta pública>` (`EXAM_SIGNAL_CONTRACT_NOT_PUBLIC` si no) o `REQUEST`. `env:` siempre es `null` (nunca da señal).
  - **Cada regla del lote tiene un caso o se declara no examinable (libro de reglas, corte 2; decisión del owner, 16/12/2026; todo examen nuevo).**
    - Una regla del lote (`requirement_ids` y, si el lote reescribe archivos de reglas reutilizadas, `reexamined_requirement_ids` (CHG-1112); o `characterized_requirement_ids` en una caracterización; el brief las lista) queda **cubierta** si al menos un caso la nombra: su `trace` es `rule:<CODE>` o su `derived_from` cita `rule:<CODE>`.
    - Lo que de verdad no se puede observar en el examen se **declara no examinable** en `not_examinable.json`, con un motivo del catálogo cerrado (el brief lo muestra) y, si hace falta, una nota breve privada:
      `{"schema_version": "LF_EXAM_NOT_EXAMINABLE_V1", "rules": {"REQ-<CODE>": {"reason": "REQUIERE_FALLA_INYECTADA", "note": "…"}}}`.
      Motivos: `REQUIERE_FALLA_INYECTADA` (p. ej., la base caída), `REQUIERE_CONFIGURACION_ALTERNATIVA` (p. ej., el coste del hash), `SOLO_NAVEGADOR_REAL`, `TIEMPO_REAL`. Agregar `--not-examinable <ruta>` al comando de §4. Sin archivo, todas las reglas necesitan un caso.
    - `publish_exam.py` bloquea antes de construir la referencia con `EXAM_RULE_WITHOUT_CASE:<REQ,...>` (una regla sin caso ni declaración: escribir el caso o declararla), `EXAM_RULE_COVERAGE_REASON_INVALID:<REQ>` (motivo fuera del catálogo), `EXAM_RULE_COVERAGE_NOT_IN_LOT:<REQ>`, `EXAM_RULE_COVERAGE_CONTRADICTION:<REQ>` (declarada y a la vez con un caso) o `EXAM_RULE_COVERAGE_INVALID` (forma del archivo). Cuentan como vuelta.
    - La declaración viaja **sellada** dentro de la referencia `LF_EXAM_REFERENCE_V4` (V3 más `rule_coverage`: qué códigos de salida cubren cada regla y las declaradas con su motivo y nota). `claude_meta` publica solo su huella (`rule_coverage_sha256`) y la lista `not_examinable` (`requirement_id` y `reason`), sin casos ni notas. El ensayo T40 la recalcula con el código de main desde la señal y la derivación selladas y la compara con la huella y la lista públicas (`EXAM_RULE_COVERAGE_*`).
    - Las reglas no examinables no desaparecen: el libro de reglas las marca con su motivo, el H_REPORT las muestra y la auditoría las recibe como foco.
    - **Cada defecto heredado de una auditoría tiene su propio caso, o el motivo de no poder probarlo (CHG-1239).** El brief los lista con lo que pasa, lo esperado y la prueba del auditor. Una regla cubierta por otro caso no cubre su defecto.
      - El caso agrega `defect:<pedido>:F-…` a su `derived_from`, además de su cita normal de la ficha o del contrato. Con solo esa cita da `EXAM_CASE_UNDERIVABLE:<CODIGO>:SIN_DERIVACION`; un defecto que no es del lote, `RUTA_INEXISTENTE`.
      - El caso debe fallar con el defecto presente: incluir como mutante el archivo del lote tal como está hoy en main. `publish_exam.py` no lo comprueba por defecto.
      - Lo que no se puede probar va en `defects_not_examinable.json`, con `--defects-not-examinable <ruta>`: `{"schema_version": "LF_EXAM_DEFECTS_NOT_EXAMINABLE_V1", "defects": {"<pedido>:F-…": {"reason": "…", "note": "…"}}}`. Motivos: los de las reglas y `SOLO_LECTURA_DE_CODIGO`.
      - Sin caso ni motivo: en modo `SHADOW` (el del recibo de T7) se publica con la nota `EXAM_NOTE:DEFECTO_SIN_CASO:<ids>`; en `ENFORCED` se bloquea con `EXAM_DEFECT_WITHOUT_CASE:<ids>`.
      - `claude_meta` publica por defecto `CASO`, `NO_EXAMINABLE` con su motivo o `SIN_CASO`, nunca qué caso. El T40 lo recalcula desde la derivación sellada: nota ` defectos=<con caso o motivo>/<total>`; en `ENFORCED`, falla.
    - Un examen ya publicado sin declaración (referencia V1, V2 o V3) sigue valiendo como hasta ahora; `--add-reference` no la pide ni la acepta (`EXAM_RULE_COVERAGE_ONLY_FOR_NEW_EXAM`).
  - Divulgación autorizada (owner, 01/12; ampliada por el owner el 18/12, CHG-1034): **todas** las obligaciones que el examen encontró incumplidas en la misma evaluación acreditada (oculto FAIL con la referencia PASS en el mismo job), cada una con las mismas condiciones que la primera (mapa ligado, obligación pública entregada al constructor, censo limpio, revalidación en la proyección); ante cualquier duda sobre cualquiera de ellas, NO_DETERMINADA para todas. Un examen sin `lf_case` sigue dando como mucho una. Nunca casos, datos, códigos internos, códigos de salida, el mapa ni salidas. Riesgo aceptado por el owner: la divulgación por intento es mayor, aunque igual al total que antes se acumulaba en varios intentos.
  - **Riesgo residual aceptado (B1)** (decisión del owner, 01/12/2026 09:18 Lima, opción a; `FUNCTIONAL_OBLIGATION_POLICY = "ENABLED"`). Es una **excepción de gobernanza del owner, no una corrección técnica**: B1 queda como **riesgo aceptado y no cerrado**, una deuda de seguridad expresa. La excepción vale **para V2**; hay que volver a evaluarla antes de usar la señal funcional más allá de V2.
    - el código candidato corre en el job del Worker con el usuario del runner y con `sudo`, sin sandbox, así que en el peor caso puede falsear su propia pista;
    - la pista es solo informativa: no cambia el cobro, el dictamen S1, el historial de intentos ni la integración;
    - el riesgo es previo a S2 y afecta también a S1 y a T22;
    - los controles de R1 (mapa precargado, invalidación, censo de procesos, vínculo con el recibo S1, revalidación en la proyección) dejan NO_DETERMINADA ante toda duda **detectada**; una duda detectada no equivale a toda duda posible: no son una frontera frente a un candidato adversarial;
    - pendiente de seguridad para después de V2: el endurecimiento (b), con un usuario sin privilegios ni `sudo` para los comandos del vendor y la proyección y la publicación en un job separado sin acceso del candidato, junto con el permiso `issues: write` del token del job del Worker.
  - Dos políticas distintas (O4): la **señal funcional** (S2.A) solo existe para exámenes de esta convención; el **dictamen automático** (S2.B) se publica para toda evaluación nueva, también con examen legado (desde el recibo S1, sin obligación).
  - Resumen terminal del lote (`LF_S2_LOT_VERDICT`, solo esta convención): es **COMPLETO** cuando todos los runs de su universo tienen dictamen canónico. El universo **no** es el ledger de intentos cobrados: son los runs del Worker de **esa misma tarea** (desde el inicio de S2) que produjeron una proyección `native-s2-signal` acreditada o un recibo S1 reconciliado, **cobrados o no**. AGOTADO suma además sus intentos consumidos e INTEGRADO su run de integración; el sucesor solo cuenta los suyos. Se recalcula en cada sweep (nunca se reutiliza un COMPLETO previo): si aparecen runs nuevos se reabre por PATCH; si el universo acreditado contradice el resumen, `CONFLICT` sin escribir. Si el universo no se puede acreditar (listado de runs que no llega al inicio de S2, un run de la tarea en curso, artefactos o jobs ilegibles, proyección sin productor acreditado, artefactos que existen pero están expirados, duplicados o son de otro run sin otra evidencia válida, o un recibo S1 contradicho por el listado de jobs; solo un run sin ningún artefacto `native-s2-signal` ni `native-exam-control` queda fuera), el resumen queda PARCIAL (`UNIVERSE_UNRESOLVED`) y un COMPLETO existente no se reescribe ni se confirma.
- `ref/`: implementación de referencia, **solo** con archivos de las rutas de escritura del lote (`EXAM_REFERENCE_OUT_OF_SCOPE` si no). En BACKEND, formatear el Java de la referencia con `mvn -f <pom> spotless:apply` antes de copiarlo: el registro agrega `std-be-05-spotless-check` (STD-BE-05) y `publish_exam.py` lo corre en el preflight.
- `mut/<nombre>/`: al menos 3 mutantes plausibles (el error que cometería un constructor real), cada uno dentro de las rutas del lote, y cada uno debe hacer fallar el examen **por una exigencia funcional, tal como lo vería el Worker**: `publish_exam.py` ejecuta referencia y mutantes con el ejecutor de aceptación original del vendor (`run_acceptance_command`: entorno mínimo, timeout, `max_output_bytes` sobre stdout+stderr, kill del grupo) y exige a la vez `status FAIL`, `reason EXIT_NONZERO` y un código 64–125 cuya obligación no sea `null`. Un mutante que falla por timeout, exceso de salida, excepción, arranque o un código `env:` no cuenta (`EXAM_MUTANTS_NOT_FUNCTIONAL`).
- Para BACKEND/DATA usar el PostgreSQL desechable que deja `examiner_env.sh` (§0.1: `pilot/pilot@127.0.0.1:5432/pilot`, variables `DB_URL`/`DB_USERNAME`/`DB_PASSWORD` de `/tmp/lf-examiner.env`), como hace el Worker. Dentro del examen y de los comandos visibles, `psql` recibe `PGHOST`/`PGPORT`/`PGDATABASE`/`PGUSER`/`PGPASSWORD` derivados de esas `DB_*` (puente del Worker, `worker_db_env`; CHG-0793 para el preflight).

### Lote DATA (CHG-0793)

El lote escribe una migración Flyway `V<n>__<módulo>.sql` en `migrations_root` y su rollback `U<n>__<módulo>.sql` en la carpeta hermana `db/rollback/`.

- Visibles de un lote planificado sin el índice de esquema (todos los anteriores a CHG-0795): `data-classpath-migrations` (`infra_validate.py --check-data`: nombres y pares V/U) y `data-migration-visible` (`psql -X -v ON_ERROR_STOP=1 -f <V del lote>`). `publish_exam.py` los corre en el preflight con las variables `PG*` del Worker; el doctor exige `psql` (`AREA_TOOLS["DATA"]`).
- Lotes planificados con el índice de esquema (`data_visible: "V2"` en el lote, CHG-0795): los visibles son tres.
  - `data-classpath-migrations` corre `infra_validate.py --objects --check-data`. Además de nombres y pares, rechaza que la `V` del lote vuelva a crear un objeto de una migración anterior (`T3_DATA_OBJECT_RECREATED`).
  - `data-migration-visible` y `data-rollback-visible` corren `psql -X -v ON_ERROR_STOP=1 -1`, en una sola transacción. Primero un guard que aborta fuera de la base desechable del job (`pilot`/`lf_ci`, rol `pilot`, por TCP). Después un reset de `public` (`DROP SCHEMA IF EXISTS public CASCADE`, `CREATE SCHEMA public`). Luego las migraciones previas fijadas al planificar (`data_prior_migrations`, en orden de versión) y la `V` del lote. El de rollback sigue con `-f U<n>` y otra vez `-f V<n>`.
  - Cada visible es autosuficiente: no depende del orden ni del estado que deja el anterior.
  - El examen aplica las mismas migraciones previas antes de la del lote y prueba que `U<n>` revierte solo lo del lote y que `V<n>` se reaplica.
  - Si el lote es un `EXTEND` de un módulo con esquema (`evidence.kind: schema_module` en `reuse_assessment.json`), las migraciones integradas del módulo son de solo lectura: el examen comprueba que el lote las extiende y no las recrea.
- Lotes planificados desde CHG-0871 (`data_visible: "V3"`): los tres visibles de "V2" más dos controles de Flyway real (STD-DB-08).
  - `data-classpath-migrations` agrega `--flyway-history`: el `U<n>` del lote (solo el del lote) debe terminar quitando del historial de Flyway la fila de su propia versión, con guard `to_regclass('flyway_schema_history')` (`T3_DATA_ROLLBACK_FLYWAY_HISTORY_MISSING`/`_INVALID`).
  - `data-flyway-restart-visible` (`data_flyway_restart.py --undo U<n>`) arranca el servicio real con Flyway hasta `V<n>`, aplica `U<n>` con psql y vuelve a arrancar: Flyway tiene que reaplicar `V<n>` y dejar el mismo esquema. El doctor exige `java` y `mvn` también en DATA.
- Lote DATA reabierto por un hallazgo sobre un rollback (CHG-0873, `data_lot_migration` en el lote): un DEFECT abierto de una regla del pedido sobre un `U<n>` integrado reabre la regla como `EXTEND` que escribe **solo** ese `U<n>`. La `V<n>` integrada es contexto de solo lectura (Flyway valida su checksum) y figura como `data_lot_migration`.
  - Los visibles son los de "V3" con esa `V<n>` como migración del lote: `data-migration-visible` aplica las previas y `V<n>`; `data-rollback-visible` sigue con `U<n>` y otra vez `V<n>`; `data-flyway-restart-visible --undo U<n>` y el lint `--flyway-history` corren sobre ese `U<n>`, que es el propio del lote.
  - El examen prueba lo que pide el hallazgo (en `reuse_assessment.json`, contexto del lote) y la regla: que `U<n>` revierte todo lo de `V<n>`, deja el historial sin su versión y que `V<n>` se reaplica. No exige objetos nuevos.
  - Un hallazgo sobre una `V<n>` integrada no abre lote: T7 se detiene con `REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE` (la corrección hacia adelante con una `V` nueva queda pendiente de decisión del owner), salvo que el owner lo haya aceptado como riesgo vigente en `finding_closures.json` (`ACCEPTED_RISK`, CHG-0888): entonces no reabre ni bloquea y figura en `finding_policy.accepted_risks`.
- `exam.py` usa solo `psql`, sin mvn: el arranque real con Flyway lo cubre `data-flyway-restart-visible` (lotes "V3") y, para todos los `U` integrados, el paso CHG-0871 del job `backend` del CI (`U1` figura como deuda conocida en `data_rollback_debt.json`; `U2` se corrigió por la ruta en req-1201, #1212). Desde CHG-0890 una entrada de deuda vigente (esquema V2, con `rule_codes`) cuenta en T7 como hallazgo DATA abierto sobre su `U<n>` (`rollback-debt:F-<U>-<código>`): un pedido con alguna de esas reglas abre un lote DATA que escribe solo ese `U<n>`, con los visibles "V3" de arriba; el detalle de la deuda está en `finding_policy.rollback_debts` de `reuse_assessment.json`. Para comprobar el paso de historial con psql, el examen crea una tabla `flyway_schema_history` mínima (`version`, `success`) con la fila de la versión del lote y otra ajena, aplica `U<n>` y comprueba que solo quedó la ajena. El caso no empieza con la base vacía: empieza con la que dejan los visibles. En un lote "V3", Flyway ya aplicó las migraciones del lote y existe su `flyway_schema_history` real. Por eso el examen primero deja la base en el punto de partida que necesita (por ejemplo `DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public`, como hacen los visibles y el canario DATA). Un examen que crea objetos que ya existen falla en el Worker con `HIDDEN_ORACLE_FAILED`, aunque pase con una base vacía (req-1226, CHG-0897). Si el lote depende de migraciones ya integradas, el examen las aplica primero, en orden de versión, y después la del lote.
- Qué se prueba, siempre trazado a una regla del lote o al contrato del archivo:
  - la migración aplica y crea las tablas, columnas, índices y constraints que pide la regla (`information_schema`, `pg_indexes`);
  - cada constraint rechaza lo que la regla prohíbe. Un insert válido debe pasar antes, para que el rechazo sea por la constraint y no por otra causa;
  - una consulta que la regla necesita responde;
  - el rollback `U` del lote quita sus objetos y la `V` se puede volver a aplicar.
- **Nunca** exigir datos semilla que ninguna regla del lote pide o que no se pueden producir desde una migración (examen DATA v1 de req-391; `EXAM_TRACE_RULE_NOT_IN_LOT`, CHG-0404). Datos de prueba ficticios (`@example.test`); los hashes se construyen en SQL (`'$2b$10$' || repeat('a', 53)`), nunca un hash ni una credencial literal.
- Mutantes típicos: quitar una constraint, quitar el índice, un rollback parcial (sin un `DROP`), un rollback sin el paso de historial de Flyway, una columna con otro tipo o nulabilidad.
- Referencia viva: el canario DATA (`fixtures/exam_canary/data/`, `req-990003`).
- Credenciales ficticias del sandbox (p. ej. el usuario demo): leerlas de las variables `SBX_FIXTURE_*` (`os.environ`), declaradas en `pilot/config/fixture_credentials.json`. **Nunca** escribirlas literales en el examen ni en el argv: el Worker rechaza secretos probables. El Worker y `publish_exam.py` exponen esas variables. Si hace falta una credencial ficticia que no está declarada, bloquear con `EXAM_FIXTURE_CREDENTIAL_UNDECLARED` (decide el owner).

### Lote de caracterización (`lot_kind: CHARACTERIZATION` en el brief)

El lote no implementa nada: GPT debe **describir el comportamiento actual** de `characterized_file_content` como casos JSON de la suite visible (`frontend/visible-tests/`), con `covers` igual a sus `requirement_ids`.

- `exam.py`: corre `playwright_gate.py --suite <carpeta> --mutation-check` y `characterization_covers.py --suite-file <archivo> --requires <ids>` contra el candidato, **más** casos propios del examinador para las reglas de más riesgo (que el candidato no ve): así se detecta una suite que cubre las reglas solo de nombre. Cada `fail` traza a `rule:<CODE>` de esas reglas.
- `ref/`: solo el archivo JSON del lote, con casos que pasan contra `main` sin cambios.
- `mut/` (mínimo 3): `covers` incompleto; un caso solo de visibilidad o de texto trivial; un caso de CSS o caja con un valor que no corresponde al código actual. Todos dentro del único archivo del lote.
- **Pantalla con especificación visual (CHG-1075).** Si el objetivo dice que la pantalla tiene especificación visual, `characterization-covers` corre con `--sin-visual`: ningún caso usa `css` ni `box` (`CARACTERIZACION_VISUAL_FIJADA:<casos>`). La referencia fija solo comportamiento (`selector`, `text`, `title`, `count`, `viewport`); un caso de CSS o caja sigue siendo un buen mutante.

### Lote FRONTEND con suite visual (CHG-1075)

El brief lo dice en la sección «Lote visual» (`visual_spec` en `brief.json`) y deja `especificacion_visual.json` junto a `brief.md`: es el mismo archivo que recibe el programador en `.lf/worker-context/<tarea>/`. Pasa cuando la plantilla corre `frontend-visual-suite`, la suite visual de la ficha.

- **La referencia implementa la especificación visual** dentro de las rutas de escritura, aunque las reglas del lote ya se cumplan en main. Lleva la composición, la escala, los componentes y sus estados, con un gancho `data-sbx-el` en cada elemento, y usa los valores tal cual. Un activo sin `APPROVED` no se usa: va su fallback. La referencia tiene que pasar todos los comandos visibles: la suite visual es uno, y un caso visible con `pending_lot` de esta tarea es obligatorio para ella. Una referencia vacía (`EXAM_REFERENCE_EMPTY`) o main tal cual (`EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite`) no sirven. En ese caso `publish_exam.py` agrega en stderr, solo en la sesión, `EXAM_HINT_LOTE_VISUAL`, que dice qué hacer.
- **Ver qué criterio falla:** `--show-visible-failure` (§4) muestra en la sesión la salida de la suite que falla. Esa salida trae cada caso con su id, tamaño de pantalla y tema, selector, propiedad, valor esperado y valor observado (`BROWSER_CASE_FAILED`). Un caso que la suite no alcanzó a correr dentro de su tope de tiempo sale como «sin ejecutar por tiempo». Ese detalle nunca va a un issue, un PR ni un commit.
- **Estados, partes y bordes (CHG-1077).** La suite visual también lleva los estados de la pantalla: cada caso con
  `setup` llega a su estado con pasos fijos (un `mock` determinista de la API del contrato, el llenado, el clic, la
  espera), y mide la anatomía de los componentes con ganchos `data-sbx-part="<elemento>:<PARTE>"` (velo, ícono, ×,
  título, mensaje, enlace y botón del diálogo), la fuente, la foto de fondo y los bordes de cada tamaño de pantalla
  (nada se sale de la ventana). La referencia pone esos ganchos y cumple esos casos igual que los demás; en
  `especificacion_visual.json` (forma completa, `LF_LOT_VISUAL_SPEC_FULL_V1`) cada caso va tal cual está en la suite,
  con sus pasos (`setup`). Si el lote no cabe, la ruta lo parte por componente o manda `pantalla.json` y
  `especificacion_visual.json` por referencia (CHG-1047/1049): se leen igual, completos.
- **Pantalla que exige sesión (CHG-1079).** Si `especificacion_visual.json` trae `suite.precondition` (copia de `spec.precondition`), la compuerta escribe antes de cada caso la sesión ficticia y responde la API local que la pantalla llama al cargar, y comprueba una vez que sin sesión va a su destino (`guard`). La referencia **conserva la regla de sesión**: si la página se muestra sin sesión, falla `BROWSER_PRECONDITION_GUARD_FAILED`; si con la precondición igual se va, falla `BROWSER_PAGE_REDIRECTED` (una línea por página, no cientos de elementos ausentes). Un caso del examen para esa pantalla que tenga que verla con sesión lleva la misma clave `precondition` en su archivo (mismo formato); sin ella, la pantalla se va al login.
- **El examen oculto no examina lo visual** (fila 12 del mapa de CHG-1000): lo mide la suite visible y lo revisa la revisión UX. Los casos del examen, sus citas y sus mutantes siguen saliendo de las reglas del lote, como en cualquier lote. Solo cambia lo que tiene que cumplir la referencia.
- **El prototipo no existe para el examinador.** Solo la especificación derivada; nada del prototipo se copia, se describe ni se busca.
- **Tiempo.** Con `--mutation-check`, la suite visual del login de Saly son 92 casos. Desde CHG-1076 la compuerta comprueba cada mutación en la página que el caso acaba de cargar y la deshace, en vez de cargarla otra vez: unas 100 navegaciones en lugar de 647. Medido con la misma configuración: 58 s en la sesión de CHG-1076 (antes, 216 s); el tope interno de la suite es de 300 s y el del comando, de 420 s. Con CHG-1077 son 178 casos (estados, anatomía del diálogo, bordes): 80 a 81 s y 132 navegaciones con una página que los cumple, en la misma sesión lenta. Si la suite visual informa casos «sin ejecutar por tiempo» con una referencia que pasa todos los casos que alcanzó a correr, es el tope de la compuerta, no la referencia: se dice así en el comentario del bloqueo (§6). La referencia de un lote visual cabe en `EXAM_TIME_BUDGET_EXCEEDED` (2 × referencia ≤ 35 min): los visibles del lote suman unos 8 a 10 minutos.
- **Tiempo desde CHG-1080.** La suite visual del Home son 294 casos (126 con pasos y la sesión simulada de la ficha). Con 11 ms por llamada al navegador, como en la sesión del examinador, la compuerta anterior no cabía en sus 300 s (unos 330 s; 220 casos sin ejecutar en la medida local). Desde CHG-1080 la compuerta mide en la página, en una sola llamada por caso, lo que la página puede medir: el caso y todas sus mutaciones. Solo si el resultado deja alguna duda usa el camino anterior, en la misma página o en una página nueva. Medido con una página que tiene los elementos, estados y sesión del Home, sin estilo en línea: 104,9 s en local con 11 ms por llamada, y en el CI entre 75 y 90 s con esa latencia y entre 30 y 45 s sin ella (objetivo: 150 s, la mitad del tope). Si aun así una corrida no termina, la compuerta se detiene sola con `BROWSER_SUITE_STALLED:<caso>` al pasar el tope y 120 s de gracia: nunca queda colgada. La red fuera de los dos puertos de la app (otros puertos locales, redirecciones hacia afuera, WebSocket) sigue bloqueada.
- **Suite visible en grupos (CHG-1246).** `frontend/visible-tests` acumula los casos de todos los pedidos. Se corre en
  grupos de hasta 300 casos, uno por comando (`frontend-visible-suite`, `frontend-visible-suite-2`…, con
  `--group <n>/<total>`), cada uno con su arranque y sus 300 s. Con más de 150 casos la plantilla
  trae siempre los 4 grupos. Un grupo sin casos termina enseguida con `BROWSER_SUITE_NO_CASES`. Si aun así no caben,
  la compuerta dice `BROWSER_SUITE_TOO_MANY_CASES:<casos>:<tope>`: es de la ruta, no de la referencia (§6).
- **Texto que llega tarde (CHG-1246).** La compuerta espera hasta 3 s a que aparezca el texto de un caso; el valor sigue
  siendo el del caso. Una página que se recarga para mutar también espera, y el caso debe pasar ahí antes de mutarlo.
- **Vueltas.** Desde CHG-1075, un `EXAM_REFERENCE_EMPTY` o un `EXAM_REFERENCE_FAILS_VISIBLE` en un lote visual **cuenta como vuelta**, como en cualquier lote: la instrucción y la pista ya existen. Las vueltas de #1540 no se recuperan con código: las devuelve el `exam-retry` del owner (§6).
- **Parte de un lote repartido (CHG-1047, CHG-1048).** Un lote que no cabía en su contexto se reparte por componente: `<lote>P<i>`, una tarea y un examen por parte. El objetivo de la plantilla dice «parte i de k». La parte examina **solo las reglas de su plantilla** (las otras son de otras partes y no se citan), y su especificación es la de sus componentes (las otras regiones solo se nombran). Su suite visual corre los casos de los elementos de las partes 1..i (`--elements`); la última parte corre la suite entera. La referencia de la parte i parte de main con las partes anteriores ya integradas y comparte con ellas los archivos del lote (`page.tsx`): implementa lo suyo sin quitar lo que ya está. Si el issue tiene «Examen retirado (E2)» con `LOT_SPLIT:<parte>`, el lote se repartió después de publicar el examen, que era del lote entero: escribir el de la parte con su plantilla actual. Ese retiro no gasta el presupuesto de retiros por ensayo.
- **Lote con referencias exactas (CHG-1049).** Si ningún reparto cabe, el plan marca el lote (`context_references` en `lots.json`) y el programador recibe `pantalla.json` o `especificacion_visual.json` por referencia: el archivo queda tal cual en `.lf/worker-context/<tarea>/referencias/` y en su contexto va `referencias_indice.json` (ruta y sha256; se llamaba `referencias.json` hasta CHG-1202). El brief lo dice con `by_reference` en «Lote visual» y trae la especificación entera, sin el tope de 48 KB del contexto. Nada más cambia: mismas reglas, misma tarea, mismo examen; un examen ya publicado no se retira.
- **Compuerta por referencia (CHG-1229).** En un lote de caracterización FRONTEND que no cabe, el programador recibe `pilot/worker_v08/playwright_gate.py` por ruta y sha256 (`referencias_repositorio.json` en su contexto) en vez de su texto. El archivo no se mueve ni cambia. Para el examinador nada cambia: el brief lo sigue nombrando, se lee del repositorio y el examen lo corre igual.
- **Orden de las rutas (CHG-1202).** El Worker compara dos listas del repositorio (git, ordenada como texto, y el recorrido de carpetas, ordenado por partes) y exige que coincidan en orden. Un archivo o carpeta cuyo nombre empieza con el de una carpeta vecina seguido de un carácter que ordena antes que `/` (espacio, `-`, `.`, entre otros: `saly-x.tsx` junto a `saly/`) las desordena y el Worker rechaza la tarea con `TRACKED_SOURCE_UNIVERSE_MISMATCH missing=[] extra=[]`. La compuerta de la referencia lo rechaza antes con `REFERENCE_PATH_ORDER:ORDEN_RUTAS_INCOMPATIBLE:<archivo>:<carpeta>/`: renombra en tu referencia (usa `_`). Si lo da el registro simulado (`SPEC_UNRESOLVED:ORDEN_RUTAS_INCOMPATIBLE`), es de la ruta, no de tu examen: no lo corrijas en la referencia y bloquea con ese código (§6).
- **Tope del parche (CHG-1203).** La referencia, como la propuesta del programador, debe caber en `max_patch_bytes` del lote, en bytes UTF-8 del parche: 120 000 para un lote FRONTEND con `frontend-visual-suite` y 60 000 para los demás (la plantilla de un lote pendiente puede traer un valor anterior: vale el que escribe el registro, que es el de la compuerta). Mídelo antes de publicar. La compuerta de la referencia lo rechaza con `EXAM_REFERENCE_GATE:REFERENCE_PATCH_SIZE:PARCHE_EXCEDE_TOPE:<bytes>:<tope>` y cuenta como vuelta: achica la referencia (sin comentarios ni cambios que el lote no pide). Si la referencia mínima no cabe, es de la ruta: bloquea con ese código (§6).

## 4. Validar y cifrar

```bash
git clone https://github.com/paulozterra/lf-programming-sandbox /tmp/examiner/<task>/main   # historial completo
python3 pilot/orchestrator/publish_exam.py --task <task> --request <req> \
  --script /tmp/examiner/<task>/exam.py --trace /tmp/examiner/<task>/trace.json \
  --family <area en minúsculas> --version v1 --worktree /tmp/examiner/<task>/main \
  --reference /tmp/examiner/<task>/ref --mutants /tmp/examiner/<task>/mut \
  --python /usr/local/bin/lf-python --derived-from "ficha <fixture> (<códigos>)" \
  [--defects-not-examinable /tmp/examiner/<task>/defects_not_examinable.json] \
  [--not-examinable /tmp/examiner/<task>/not_examinable.json]   # cada uno, solo si se declara algo (§3)
```

**Lote cuyo producto vive en otro repositorio (CHG-1146).** No se clona `main`: el espacio de trabajo es el código del producto más los archivos de la ruta que recibe el Worker. Se arma antes que el brief, con el mismo comando para cualquier pedido:

```bash
python3 pilot/orchestrator/composite_lot.py exam --request <req> --task <task> --output /tmp/examiner/<task>/main
```

- Si responde `{"remote": false}`, el lote es de este repositorio y no se creó nada: se sigue con el `git clone` de arriba.
- Si responde con `composite`, esa carpeta es el `--worktree` de `publish_exam.py` y el `--workspace` de `examiner_brief.py`. No se edita: la referencia y los mutantes van aparte, como siempre.
- `publish_exam.py` no confía en la carpeta: la compone otra vez y se detiene con `EXAM_COMPOSITE_BASE_DRIFT` si no coincide. Los códigos `EXAM_COMPOSITE_*` son del entorno (§4.1): se borra la carpeta y se arma de nuevo.
- El examen publica en su metadata los commits con los que se escribió (`composite`). El T40 compone lo mismo a partir de ellos, y comprueba las dependencias en la historia del producto.

Antes de ejecutar cualquier caso, un "doctor" comprueba con el PATH fijo del vendor:
- el `argv[0]` de cada comando visible;
- `lf-python`;
- la cadena del área (`java`/`mvn` o `node`/`npm`);
- `git`;
- el runtime del intérprete `--python`;
- la base desechable.

Si falta algo, el doctor devuelve `EXAM_ENV_NOT_READY:<qué>` sin ejecutar nada. **Ese bloqueo no cuenta como vuelta**: se arregla el entorno con `examiner_env.sh` (o se informa lo que falta, ver §0.1) y se repite. Desde CHG-1232 cuenta en su propio tope, el de fallos de entorno (§4.1).

**Dependencias integradas (CHG-1010).** Antes del doctor y de construir nada, `publish_exam.py` comprueba que cada lote del que depende el lote de la tarea esté integrado en la base del `--worktree`, por su tarea, su variante de registro o su sucesor.
- `EXAM_DEPENDENCY_NOT_INTEGRATED:<lotes>`: la dependencia todavía no está en main. **No cuenta como vuelta.** No se escribe ni se publica nada; se deja la tarea pendiente y se reintenta cuando la dependencia esté integrada (normalmente CP3.6 no pide el examen antes).
- `EXAM_DEPENDENCY_UNVERIFIED:HISTORY`: el clon no tiene historial completo (§0). Se vuelve a clonar.

El T40 de la rama `exam/<tarea>` repite el control con la base de la rama: `REHEARSAL_FAIL:EXAM_DEPENDENCY_NOT_INTEGRATED:<lotes>`.

Los rechazos del examen incluyen el motivo del ejecutor, sin ninguna salida del oráculo:
- `EXAM_REFERENCE_DOES_NOT_PASS:<reason>:<código>`;
- `EXAM_MUTANTS_NOT_FUNCTIONAL:<mutante>=<reason>:<código>,...`.

Por ejemplo, `EXIT_NONZERO:1` es una excepción del examen; un 64–125 es el `fail` de ese índice; `TIMEOUT:none` es un timeout.

Exige que la referencia pase los comandos visibles del lote (`EXAM_REFERENCE_FAILS_VISIBLE:<comando>`; `EXAM_REFERENCE_FAILS_VISIBLE:<comando>:OUTPUT_LIMIT_EXCEEDED` si su salida pasa el `max_output_bytes` del comando, que el Worker corta igual), referencia PASS en el examen, todos los mutantes con fallo funcional, limpieza acreditada tras cada ejecución y tras un timeout forzado que **debe** producirse (`EXAM_TIMEOUT_PROBE_NOT_TRIGGERED` si no): el publicador es *subreaper* de los procesos del examen, así que cualquier descendiente vivo, cambie o no su sesión o su entorno, bloquea (`EXAM_CLEANUP_LEAK`). También el presupuesto de tiempo (`EXAM_TIME_BUDGET_EXCEEDED`: visibles + oculto de la propuesta y control de referencia caben en los 35 min del paso del Worker) y el cifrado verificado. El ensayo T40 vuelve a medir el tiempo con el Worker original (`REHEARSAL_PASS time_budget=<n>/35min`). El presupuesto es una **estimación** (2 × el tiempo de la referencia), no el peor caso de una propuesta (O1). Si bloquea: leer el código, corregir y repetir, según §4.1. **Máximo 3 vueltas** de ejecución por tarea.

### 4.1 Qué gasta cada bloqueo (CHG-1232)

Un bloqueo antes de ejecutar el examen, o por el entorno, no gasta una vuelta. Cada clase tiene su tope, por tarea y desde el último bloqueo o retiro (E2); publicar un examen no lo reinicia:

| Clase | Qué es | Tope |
|---|---|---|
| `EXECUTION` | Se ejecutaron los comandos visibles o el examen, y falló el contenido. Es la vuelta de siempre | 3 |
| `PREFLIGHT` | Un control anterior a toda ejecución: lint, traza, derivación, contrato, cobertura de reglas, alcance, controles de la referencia | 6 |
| `ENVIRONMENT` | Falta una herramienta, no arrancó la aplicación o el navegador, falló la base o un código `env:` de la referencia | 3 |
| `WAIT` | No depende del examinador: dependencia sin integrar, pedido cerrado, registro que no se puede simular | No gasta; la tarea queda pendiente, como hasta ahora |

Donde esta guía dice que un código «cuenta como vuelta», se cuenta en la clase que imprime `publish_exam.py`. **Ningún control se relaja:** el examen se publica solo si los pasa todos, y la referencia tiene que pasar igual que antes.

1. Al bloquear, `publish_exam.py` imprime en stderr `EXAM_ROUND:<clase>:<código público>`. Si terminó sin esa línea (un error inesperado), se usa `EXAM_ROUND:EXECUTION:EXAM_CODE_UNREADABLE`.
2. Con esa línea y lo gastado hasta ahí:

   ```bash
   python3 pilot/orchestrator/exam_rounds.py --task <task> --result '<línea>' \
     --execution <n> --preflight <n> --environment <n>
   ```

3. Según `next`:
   - `RETRY`: publicar `comment` (es la señal de vida de §1.1, con lo gastado), comprobar `--still-holds` y repetir.
   - `LATER`: el entorno falló por segunda vez. Publicar `comment` y **terminar la tarea sin tocar etiquetas**: `examiner-working` se queda. A los 90 minutos sin señal vence el reclamo (§1.1) y la ruta la ofrece otra vez, con lo gastado. Así un corte breve no gasta el tercer intento en minutos.
   - `BLOCK`: §6, con `comment` tal cual.
   - `WAIT`: dejar la tarea pendiente, sin `examiner-working`, como hasta ahora.

Tras un `ENVIRONMENT`, volver a correr `examiner_env.sh` y repetir **sin cambiar lo que el examen exige**; solo se corrige su preparación si la causa está ahí. Tras un `PREFLIGHT`, revisar el examen entero contra §3 antes de repetir: los controles se detienen en el primer problema que encuentran.

**Paridad con el Worker (CHG-1026).** Los comandos visibles corren con el entorno del ejecutor del Worker, no con el de la sesión: `PATH` fijo, `HOME` y `TMPDIR` vacíos y propios de cada comando (sin `~/.m2`, `JAVA_HOME`, `JAVA_TOOL_OPTIONS` ni el locale de la sesión), más la base desechable y las credenciales ficticias. También aplican su `max_output_bytes`: en req1426backend2 la referencia pasó aquí y falló en la T40 porque `backend-package` (`mvn -B -q package`, límite 32.000 bytes) ya escribe unos 28.000 a 31.000 bytes en main y cada contexto de Spring Boot de prueba agrega unos 3.000. Con `--show-visible-failure`, `publish_exam.py` muestra en stderr, solo en la sesión, cómo terminó el comando visible que falla y el final de su salida.

**Controles de GPT sobre la referencia (CHG-0961).** Antes del doctor y de construir nada, la referencia pasa los mismos controles que el Worker le aplica a la propuesta, con el registro que escribirá la ruta desde la plantilla del lote, y el T40 de la rama `exam/<task>` los repite aunque la tarea aún no esté registrada: `EXAM_REFERENCE_GATE:REFERENCE_T7:<motivo>` (la referencia duplica o toca un componente que el T7 manda reutilizar: reutilizarlo en vez de reescribirlo, o no tocar el archivo reutilizado), `EXAM_REFERENCE_GATE:REFERENCE_T8:<regla>:<código>,…` (incumple un estándar STD-* del lote: corregir esa línea), `EXAM_REFERENCE_GATE:EXAM_CASE_…` (la derivación de un caso, revisada con el código del T40: corregir la cita o el caso) y `EXAM_REFERENCE_GATE:SPEC_UNRESOLVED:<código>` (no se puede simular el registro, p. ej. `--worktree` no es main: informar, no cuenta como vuelta); las tres primeras cuentan como vuelta y el examen no se publica.

`--convention v1` solo sirve con `--add-reference` para agregar la referencia a un examen **legado ya publicado** (sus bytes no cambian; su referencia queda V1 y no da señal). Los exámenes legado no se tocan.

Un examen ya publicado sin derivación por caso (legado, CHG-0916) sigue valiendo: con `--add-reference` su traza de cadenas se acepta, y el ensayo T40 lo pasa con la nota `derivation=LEGADO_SIN_DERIVACION`. `pilot/metrics/exam_derivation_report.py` los lista.

## 5. Publicar

Rama `exam/<task>` desde `main` con exactamente `pilot/holdouts/<task>.oracle.json.age`, `pilot/holdouts/<task>.reference.json.age` y `pilot/runs/<req>/claude_meta/<task>.json`. Commit `exam(<task>): examen oculto <ÁREA> (cifrado)`. PR a `main` con la etiqueta `ready-to-merge`: el ensayo T40 (`exam-rehearsal.yml`) corre la referencia con el Worker real y el Train integra. Antes de crear la rama, comprobar `--still-holds` (§1.1); con `LOST`, no publicar. Comentar en el issue "Examinador automático: examen publicado en el PR #<n>." y quitar `examiner-working`.

**Esperar la T40 (CHG-1026, obligatorio).** La sesión no termina al abrir el PR. En req-1426 el examinador terminó al publicar (#1460, 20:35) y la T40 falló a las 20:38 sin que nadie la corrigiera. Después de comentar:

```bash
python3 pilot/orchestrator/examiner_t40_wait.py --pr <n> --task <task>   # hasta 30 min, 1 lectura por minuto
```

- `T40_PASS`: terminar; el Train integra.
- `T40_FAIL:<línea>`: la línea trae solo códigos y nombres de comandos. **Primero volver a reclamar (CHG-1045):** la ruta puso `exam-retry` al fallar la T40 y eso despierta otra corrida para la misma tarea. Reclamar como en §1 (etiqueta `examiner-working`, comentario con la marca, `CLAIM_WON`); con `CLAIM_LOST`, dejar la corrección a la otra corrida. Después, seguir lo que diga `exam_rounds.py` con `spent` (§1): la T40 fallida ya está contada como una ejecución. Con `BLOCK`, §6. Con `RETRY`, comentar esa señal de vida y corregir **en la misma rama** `exam/<task>` (cuenta dentro de las 3 vueltas): reproducir con `--show-visible-failure`, corregir, volver a correr `publish_exam.py`, empujar el commit nuevo, volver a poner `ready-to-merge` en el PR (la ruta lo quitó), comentar otra vez "Examinador automático: examen publicado en el PR #<n>.", quitar `examiner-working` y esperar de nuevo.
- `T40_SUPERSEDED`: el PR tiene otro commit; esperar el de ese commit.
- `T40_PENDING`: la T40 no terminó en 30 minutos. Terminar sin más: si falla, la ruta (`exam_t40_failure.py`) quita `ready-to-merge`, comenta y pone `exam-retry`, y eso despierta otra corrida.

## 6. Si no se logra

Tras 3 vueltas de ejecución sin éxito (o al alcanzar otro tope de §4.1), y con `--still-holds` en `HOLD` (§1.1): etiqueta `examiner-blocked` en el issue, quitar `examiner-working`, y el comentario que da `exam_rounds.py` (§4.1), tal cual: trae el código público, la causa en palabras, qué tope se alcanzó y lo gastado. Lo mismo al alcanzar el tope de controles previos o el de entorno (CHG-1232). Nunca se copia al issue la salida de `publish_exam.py`: su código completo puede nombrar casos o mutantes. Es el único caso que requiere al owner, que al decidir quita `examiner-blocked` y pone `exam-retry`.

## 7. Resumen de la corrida

Una línea por tarea: `task → PR #n` (con `SIN_ARRANQUE_COMUN` si salió esa nota), `task → examiner-blocked (<código>)`, `task → entorno, se retoma sola (<código>)` (`LATER`, §4.1) o `task → reclamo perdido (<causa>)` (CHG-1045), más las listas `stale` y `claim_expired_limit` si no están vacías.

## 6.1 Retiro de un examen no derivable (decisión del owner, CHG-0919)
Cuando el owner concluye, con evidencia y sin contenido del examen en el repo, que un examen publicado exige lo que la ficha no define, el camino es gobernado y no se edita el historial a mano:
1. **Decisión.** Un PR del owner con su CHG agrega una fila a `pilot/registry/exam_withdrawals.json` (`LF_EXAM_WITHDRAWAL_V1`, solo agregar): `task`, `request`, el `holdout_sha256` de la metadata pública del examen, `cause` `EXAMEN_NO_DERIVABLE`, `decision_chg`, `approved_by` `owner`, `approved_on`, `evidence` (`t40_run` o `null`, las rutas `ficha:` de las brechas y un resumen sin contenido del examen) y `charged_runs` (de 1 a 3 corridas: `run_id`, `proposal_commit_sha` = el commit de la propuesta que corrió el Worker, `task_pack_sha256` = el del task-pack de esa corrida). `python3 pilot/orchestrator/exam_withdrawal.py check --base origin/main` valida la fila y que el registro solo crezca.
2. **Retiro.** El siguiente barrido CP3.6 ve la fila mientras ese examen siga publicado y abre el PR E2 de retiro con `LF-E2-Reason: OWNER_UNDERIVABLE:<CHG>`. Política C solo lo acepta si en main existe la fila para ese examen y esa causa. No gasta el presupuesto de retiros por ensayo. Vale también para un lote ya registrado (el caso normal: el examen ya cobró intentos); CP3.6 lo comprueba antes del filtro de variante (CHG-0924). El ensayo T40 de ese PR no ensaya la tarea cuyo examen borra (CHG-0927): solo cuando el PR tiene la forma completa de un E2, es decir, borra el oráculo, la referencia y la metadata pública y no cambia el registro.
3. **Examen nuevo.** El examinador escribe un examen derivado (§3). Para un lote sin registrar, CP3.6 lo registra con él, como tras cualquier retiro E2. Para un lote ya registrado (CHG-0925), cuyo registro sigue apuntando al examen retirado, CP3.6 pide el examen nuevo aunque la tarea esté registrada: es la única excepción a `EXAM_ALREADY_REGISTERED` y solo con la fila del owner. El issue lleva su propia clave (`:owner-<sha>`) y la regla "un caso sin cita exacta de la ficha no se escribe". Si ya hay un issue de examen abierto para la tarea, no se pide otro. El issue queda abierto hasta que entra el re-anclaje.
   **Publicación (CHG-0928).** Reemplazar el examen de un lote registrado es una sola operación gobernada. Su única autorización es la fila del owner en **main** (leída del checkout de control del T40, nunca del árbol del PR) para el examen al que apunta el registro, ya retirado de main por el E2. El T40 del PR `exam/<tarea>` ensaya el examen nuevo con el registro que escribirá el borrador de re-anclaje (`exam_withdrawal.replacement_registration`) y lo marca `reanchor=simulado`. Exige que el PR no cambie el registro y traiga el examen completo (cifrado, referencia y metadata) con otra huella. Cualquier otra diferencia de huella sigue fallando con `NATIVE_HOLDOUT_SHA_DRIFT`. La ruta no pone `exam-retry` en un issue con `examiner-blocked` ni mientras el PR `exam/<tarea>` esté abierto.
4. **Re-anclaje y devolución de intentos (CHG-0925, automático).** Publicado el examen nuevo, CP3.6 abre un borrador `lf/native-registration/reanchor-<tarea>-<sha12>` con dos archivos:
   - el registro (`native_tasks/<tarea>.json`), del que solo cambian `holdout_sha256` y `holdout_ref`, al examen publicado; `task_spec`, la plantilla y el task-pack no cambian;
   - el registro T32 `examiner_defects/<tarea>.json`, con los mismos bytes que `exam_withdrawal.py forgive --write`, generado desde la fila.

   Política C (`verify_exam_reanchor`) recalcula los dos sobre main. Compara el registro entero: mismas claves y diferencias solo en `holdout_sha256` y `holdout_ref`; cualquier otra diferencia, incluido un campo nuevo, da `EXAM_REANCHOR_UNVERIFIED:<qué>`. El ensayo T40 corre en el borrador. Si falla, se aplica el retiro por ensayo de hoy, con su cupo (el retiro del owner no lo gasta), y se vuelve al paso 3. Al integrarse, T32 deja de contar las corridas cobradas. Si ya existía un registro T32 para la tarea, se detiene con `EXAM_REANCHOR_DEFECT_RECORD_EXISTS` y decide el owner, salvo el caso de CHG-0932: un segundo o tercer retiro del owner del examen de la misma tarea. Entonces el borrador convierte el registro en una cadena de reemplazos (`LF_NATIVE_EXAMINER_DEFECT_V2`): el V1 pasa a ser el primer eslabón y la fila nueva añade el siguiente, así las corridas devueltas antes siguen devueltas. Cada eslabón tiene que ser lo que calcula una fila del owner en main, y la cadena tiene que terminar en el examen que se retira; Política C la recalcula y la compara byte a byte. Cualquier otro registro existente sigue deteniéndose para el owner, y un cuarto reemplazo se detiene con `EXAM_REPLACEMENT_LIMIT` (máximo 3 eslabones por tarea). CHG-0928: el borrador no se abre, y Política C no lo acepta, hasta que las pruebas de intento reales de las corridas que devuelve llevan el task-pack de la fila (`EXAM_REANCHOR_PROOF_MISMATCH:<corrida>`; si no se pueden leer, `EXAM_REANCHOR_PROOF_UNVERIFIED:<corrida>`). Para un lote sin registrar, `forgive` se sigue usando a mano, con su PR y su CHG.
5. Si el lote ya agotó sus intentos, se combina con `lot_recovery`, como hoy.

## Nunca

- Subir texto plano del examen, la referencia o los mutantes, ni imprimirlos en comentarios, PRs o logs.
- Examinar una tarea `stale`, o rehacer un examen ya publicado (eso es una versión nueva, flujo `examiner_defects`).
- Modificar código de la ruta, workflows o permisos desde esta tarea.
- Leer el trabajo del programador (CHG-1031, independencia del examen, diseño CHG-1025 §2): las ramas
  `lf/native-proposal/*`, `lf/native-precheck/*` y `lf/shadow-proposal/*`, sus sobres, ni los comentarios de feedback
  y del programador en los issues de pedido (`LF_NATIVE_VISIBLE_FEEDBACK`, `LF_NATIVE_PRECHECK`, `LF_S2_VERDICT`,
  `LF_NATIVE_FORMAT_FIX`, `LF_PROGRAMMER_CLAIM`). Tampoco `PROGRAMADOR_AUTOMATICO.md`: un examen se escribe sin ver
  ninguna propuesta, también al reescribirlo tras un retiro E2.
