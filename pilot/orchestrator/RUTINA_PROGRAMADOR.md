# Guía del owner: la rutina del programador Claude (CHG-1031)

Esta guía es para **el owner**. Explica cómo crear el entorno y la rutina **"Programador LF"**, y cómo entregar un lote
a Claude. El procedimiento que sigue la rutina está en [`PROGRAMADOR_AUTOMATICO.md`](PROGRAMADOR_AUTOMATICO.md); el
diseño y sus decisiones, en `PROGRAMADOR_CLAUDE.md` (CHG-1025).

**Cuándo.** Con la serie CHG-1028 a CHG-1032 integrada y req-1426 cerrado. Primero en **sombra** (CHG-1032: la rutina
programa un lote de GPT en `lf/shadow-proposal/<tarea>` y se compara sin cobrar), después un **pedido corto real**.
Mientras nadie ponga la etiqueta `lf-programmer-claude`, la ruta no cambia: todo sigue en GPT.

## 1. El entorno "LF programador" (sin claves)

En la configuración de rutinas de Claude, un entorno **nuevo y propio**, no el del examinador ni el de la rutina UX:

- **Nombre:** `LF programador`.
- **Variables:** **ninguna clave.** Nunca `PILOT_HOLDOUT_AGE_KEY` (exámenes) ni `PILOT_PROTOTYPE_AGE_KEY` (prototipos).
  La rutina lo comprueba al empezar y, si encuentra una, se detiene con `PROGRAMMER_ENV_HAS_SECRET:<variable>` sin
  imprimirla (`programmer_env.sh check`).
- **GitHub:** la misma forma de autenticación que usan hoy el examinador y la rutina UX. Es **provisional**: la
  identidad es la del owner (decisión del owner 3, 17/12/2026). Ver §5.
- **Red:** `github.com`, `api.github.com`, `raw.githubusercontent.com` y los registros de paquetes que use el chequeo
  local del área (Maven Central, npm, el CDN de Playwright), como el examinador.
- **Repositorio:** ninguno montado. La rutina clona `main` ella misma, sin las rutas del examen
  (`programmer_env.sh clone`: sin `pilot/holdouts/`, sin `pilot/runs/*/claude_meta/`, sin ramas `exam/*`).

## 2. La rutina "Programador LF"

- **Nombre:** `Programador LF`. **Entorno:** `LF programador`.
- **Modelo:** otro modelo de la familia, distinto del que usa el examinador (decisión P4).
- **Disparo de evento:** issue del repositorio `paulozterra/lf-programming-sandbox` **etiquetado** con
  `lf-lot-ready`. La etiqueta la pone CP3.6 cuando un lote asignado a Claude queda listo (después de registrarse o de
  un intento fallido); la rutina nunca etiqueta. Un aviso por lote e intento (CHG-1154): si la etiqueta ya estaba,
  CP3.6 la quita, comprueba que se fue y la vuelve a poner cuando su último evento es anterior a la integración del
  registro en main o al final del intento fallido; si la quita falla, la reintenta el barrido siguiente.
- **Respaldo:** una corrida cada hora (como el examinador).
- **Autoaprobación:** las herramientas que la rutina necesita sin preguntar: `bash`, `git`, `gh api`, `curl` a
  `raw.githubusercontent.com` y `python3`. Igual que la rutina del examinador.
- **Instrucción** (pegar tal cual):

  > Eres la rutina "Programador LF" del repositorio paulozterra/lf-programming-sandbox. Sigue al pie de la letra
  > `pilot/orchestrator/PROGRAMADOR_AUTOMATICO.md` de la rama `main` (descárgalo de raw.githubusercontent.com antes de
  > clonar). Si te despertó un issue etiquetado `lf-lot-ready`, pasa su pedido con `--request req-<número>` a la cola.
  > Empieza siempre por el entorno (§0): si el entorno tiene una clave, termina. Nunca leas exámenes
  > (`pilot/holdouts/`, `claude_meta`, `exam/*`, `exam-request`) ni el trabajo del examinador. No pongas etiquetas, no
  > abras ni fusiones PRs. Si el owner te escribe `SOMBRA <tarea>`, sigue solo el §5 (sombra). Termina con el
  > resumen de la corrida (§4).

## 3. Entregar un lote a Claude (y devolverlo)

**Las dos etiquetas las crea el owner, una sola vez, en el repositorio** (CHG-1036); la ruta nunca crea etiquetas:
- `lf-programmer-claude`: la pone el owner en el issue del pedido. Ya existe (creada el 18/12/2026).
- `lf-lot-ready`: la pone CP3.6 cuando un lote de Claude queda listo, y despierta la rutina. Si no existe, CP3.6 no
  puede ponerla (`PROGRAMMER_WAKE_FAILED`) y la rutina solo arranca con su corrida horaria de respaldo.

1. **Poner `lf-programmer-claude`** en el issue del pedido. Solo cuenta si la pone un administrador del repositorio
   (la ruta lee el evento y el permiso de quien la puso; nunca la del bot).
2. En el siguiente **barrido de CP3.6** (después de una corrida del Worker, de un merge del Train o del despertador
   periódico; para no esperar, se puede lanzar `chain-lots.yml` con `sweep=true`), la ruta abre un borrador
   **`lf/chain-programmer/<pedido>-<sha12>`** con `pilot/runs/<pedido>/programmer_assignment.json`: los lotes aún no
   integrados pasan a Claude. Un lote con una corrida del Worker en curso cambia en el barrido siguiente.
3. **Revisar y marcar `ready-to-merge`** ese borrador; el Train lo integra. La Política C nunca lo etiqueta: la
   asignación en `main` es siempre del owner, dos veces (la etiqueta y el merge).
4. Cuando el lote está listo, CP3.6 pone `lf-lot-ready` y la rutina lo toma (reclamo `LF_PROGRAMMER_CLAIM`), programa
   con `author: "CLAUDE_NATIVE"`, hace la prueba previa y sube el intento. Se retira sin esperar el veredicto.
5. **Para devolverlo a GPT:** quitar `lf-programmer-claude`. Otro borrador del mismo tipo devuelve los lotes abiertos
   a GPT (con su historia); se integra igual.

Los intentos gastados del lote **se conservan** (máximo 3 por lote, decisión P6). Si no queda ninguno, el camino es el
de siempre: el sucesor de `lot_recovery` con la autorización del owner.

## 4. Los avisos

| Aviso | Dónde | Qué significa | Qué hacer |
|---|---|---|---|
| `LOTE_SIN_PROPUESTA` | issue del pedido | Un lote lleva 1 h listo sin push (de GPT o de Claude) | Si GPT no tiene uso, poner `lf-programmer-claude` |
| `PROGRAMADOR_SIN_RESPUESTA` | issue del pedido | Un lote de Claude lleva 2 h listo sin reclamo | Revisar que la rutina exista, esté activa y tenga su entorno |
| `PROGRAMADOR_SIN_CUOTA` | issue del pedido | La rutina llegó a los 12 intentos del día (`programmer_v1.json`) | Esperar al día siguiente o devolver el lote a GPT |
| `NATIVE_AUTHOR_MISMATCH` | issue del pedido (`LF_NATIVE_PUSH_REJECTED`) | Empujó el programador que no tiene el lote; no se cobró intento | Nada: el lote sigue con su programador |
| `PROGRAMMER_ENV_HAS_SECRET` | resumen de la rutina | El entorno tiene una clave | Quitarla del entorno `LF programador` |

Ninguno cambia de programador: eso lo decide solo el owner (decisión P2).

## 5. Deuda: identidad de GitHub propia (P3)

Hoy la rutina usa la identidad de GitHub del owner, como el examinador y la rutina UX. Mientras tanto, el programador
y el examinador se distinguen por el **autor del sobre** (`CLAUDE_NATIVE`), la **rama** (`lf/native-proposal/*`,
`lf/native-precheck/*`, frente a `exam/*`), la **etiqueta** del lote y el **autor git** de los commits
(`LF Programador Claude <programador-claude@lf-sandbox.invalid>`, actor `PROGRAMADOR_CLAUDE` en el informe de
intervención). `programmer_env.sh verify` lo dice: `PROGRAMMER_IDENTITY_PROVISIONAL:owner`.

**Qué falta para cambiar a la identidad propia** (el objetivo de P3):

1. Una **cuenta de máquina o App de GitHub** con permiso solo para empujar a `lf/native-proposal/*` y
   `lf/native-precheck/*` (y `lf/shadow-proposal/*` en la sombra) y para comentar issues. La crea el owner.
2. Su **token en el entorno `LF programador`**, en lugar del del owner.
3. Un PR que ponga su login en `github_identity.expected_login` de `pilot/orchestrator/programmer_v1.json`. Desde ahí,
   `programmer_env.sh verify` falla con `PROGRAMMER_IDENTITY_MISMATCH` si la rutina corre con otra cuenta.
4. Una regla de rama, o el permiso de la App, que impida a esa cuenta empujar `exam/*`.

## 6. Auditoría de los lotes de Claude (P5)

Provisional: los lotes de Claude los audita GPT (`GPT_ISOLATED_SESSION`). Si no se puede, el H_REPORT lo deja dicho:
"auditor no independiente" en esos lotes, nunca oculto.

## 7. La sombra (CHG-1032): medir a Claude sin cambiar de programador

La sombra es la fase antes del ensayo real (PR 6 del diseño): Claude programa un lote que **sigue siendo de GPT** y su
propuesta se mide aparte, sin cobrar intentos, sin comentar en el issue y sin integrar nada.

1. **Pedirla:** cuando GPT ya hizo su primer push del lote, lanzar a mano la rutina "Programador LF" con el texto
   `SOMBRA <tarea>`. La rutina sube su sobre (`author: "CLAUDE_NATIVE"`) a `lf/shadow-proposal/<tarea>` y termina con
   `SOMBRA <tarea> <sha>`. Ningún workflow reacciona a esa rama.
2. **Medirla:** Actions → `route-rehearsal.yml` → *Run workflow* desde `main`, con:
   - `kind`: `shadow-proposal`;
   - `ref`: `main` (el código que mide);
   - `request`: `<tarea> <sha>` (el sha completo del resumen).

   La corrida usa el entorno del examinador sin token ni secretos y da solo veredictos: sobre, T7, T8 y cada comando
   visible (`nombre:ESTADO`), `charged: false`, `hidden_exam: NOT_RUN`. También comprueba que la vía real del lote
   (asignado a GPT) rechaza ese sobre con `NATIVE_AUTHOR_MISMATCH` y que ningún workflow reacciona a la rama. Nunca
   muestra salida de comandos ni el parche.
3. **Compararla** lote a lote con el resultado real de GPT (veredicto `LF_S2_VERDICT`, intentos y H_REPORT del
   pedido): pasa o no los visibles, en qué control falla, cuántos intentos necesitó GPT.
4. **Borrar la rama** `lf/shadow-proposal/<tarea>` cuando el pedido cierre (la rutina no borra ramas).

**Pendiente de decisión del owner: el examen de la sombra.** El diseño (#1454 §5) pedía correr también el examen
oculto, con la misma clave que T40. Esta serie no lo hace: exige poner `PILOT_HOLDOUT_AGE_KEY` en un job nuevo de
`route-rehearsal.yml`, y hoy ese workflow no usa exámenes ni oráculos y su lado `ref` corre sin secretos. Opciones:
(a) un job aparte solo con `workflow_dispatch`, un entorno de GitHub con aprobación del owner, el código de `main` y
salida cerrada (PASA/FALLA y tipo S2); (b) quedarse con los visibles en la sombra y medir el examen en el ensayo real
(PR 6). Hasta que el owner decida, el hecho `exam_leg` dice `PENDIENTE_DECISION_OWNER`.
