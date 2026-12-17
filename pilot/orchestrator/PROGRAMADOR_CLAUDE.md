# Ruta de continuidad: Claude como programador (diseño, 17/12/2026)

**Estado:** diseño para decisión del owner (CHG-1025). No cambia nada de la ruta: no hay código, rutina ni entorno
nuevos. Cada pieza se implementa después, en el PR que se indica en §9, con su CHG y su ensayo.

**Por qué.** El 17/12, GPT se quedó sin uso a mitad de req-1426 y el pedido estuvo frenado de 11:10 a 14:41 (Lima),
sin poder avanzar: la integración de req1426frontend4 entró a las 10:56, y el siguiente lote (req1426contrato1) quedó
registrado y listo sin que nadie lo programara. La ruta no tenía a quién pasarle el lote.

**Base.** El encargo parte de `plan-programador-dual-gpt-api-20261123.md`, que elige el programador por pedido
(`gpt` | `api`). Ese archivo no está en el Drive de LF ni en el repo con ese nombre, así que este diseño parte de lo que
hay hoy en el repo:

- solo existe el programador `gpt`, que sigue `MODO_CONTINUO.md`;
- el camino `api` (Claude por la API de Anthropic) existe en `worker-pilot.yml` (`run_live_pilot.py`, `api_lot.py`), pero
  nada lo lanza desde el 06/11, y su resultado no entra a la integración (CP3.5 solo confía en `worker-native.yml`).

Si el plan dual decía algo distinto sobre el campo de elección o el lugar donde se guarda, gana lo que diga el plan y
este documento se ajusta.

**Regla 4.** Para escribir esto no se leyó ningún examen, referencia ni oráculo, ni el contenido de `claude_meta`.

---

## 1. Cómo programaría Claude con el plan del owner

### 1.1 Lo que hace hoy GPT (y que no cambia)

1. **Toma el lote.** GPT no recibe un aviso: sondea `main`. Un lote está listo cuando su PR
   `lf/native-registration/<tarea>-<sha12>` está fusionado y existen
   `pilot/runs/<pedido>/proposal_requests/<tarea>.task-pack.json` y `<tarea>.proposal-request.json` (CP3.4,
   `native_lot_registration.export_lot`).
2. **Programa** solo con ese paquete, el contexto `.lf/worker-context/<tarea>/` y la tarea registrada.
3. **Prueba previa** sin cobro en `lf/native-precheck/<tarea>` (CHG-0963; 5 por hora y tarea).
4. **Sube el sobre** `pilot/native_proposals/<tarea>.json` a `lf/native-proposal/<tarea>`. El sobre tiene cuatro claves y
   `author: "GPT_NATIVE"`.
5. **Lo que pasa después** no depende del autor:
   - `worker-native-trigger.yml` revisa el push (`native_proposal_push_guard`) y lanza `worker-native.yml`;
   - el Worker cuenta el intento (máximo 3 por tarea, `native_run_history`) y corre T7, T8, los comandos visibles y el
     examen oculto;
   - publica en el issue del pedido `LF_NATIVE_VISIBLE_FEEDBACK` y `LF_S2_VERDICT`;
   - si pasa, siguen CP3.5, Policy C y el Train.

### 1.2 Qué pasa hoy si el autor es otro

`CLAUDE_NATIVE` hoy se rechaza. El literal `GPT_NATIVE` está fijo en el código y se exige en cuatro lugares:

- `pilot/worker_v08/native_proposal_client.py:37` (`NATIVE_AUTHOR_INVALID`). Este control solo ya frena el Worker, la
  prueba previa, la admisión de formato y la lectura del sobre de T37.
- `pilot/orchestrator/route_tool_defect.py:444` (perdón T37).
- `pilot/orchestrator/native_route_recovery.py:359` (repetición T23).
- `native_submission_contract.py:42,75`, que publica `author_literal: "GPT_NATIVE"`. Ese texto también aparece en
  `MODO_CONTINUO.md:28`, y desde ahí en el `protocolo.md` de cada paquete.

Los productores PG-08 fijados ya aceptan `CLAUDE_NATIVE`. Hoy Claude solo podría programar escribiendo `"GPT_NATIVE"`,
y eso falsea la trazabilidad: **no es aceptable**.

### 1.3 Opciones evaluadas

| Opción | Cómo se entera del lote | Ventajas | Problemas |
|---|---|---|---|
| **A. Rutina por evento con etiqueta en el issue del pedido** (recomendada) | CP3.6 pone `lf-lot-ready` en el issue del pedido cuando un lote asignado a Claude queda listo, y la vuelve a poner cuando se publica el veredicto de un intento | Una sola escritura por evento; el estado sale de `main` y de los comentarios que ya existen (es idempotente); igual que `exam-retry` | Una etiqueta del issue sirve para varios lotes: el lote se reclama con un comentario (como CHG-1022) |
| B. Un issue por lote (`PROGRAM_REQUEST: <tarea>`), como `exam-request` | Un issue nuevo por lote | Reclamo por lote limpio e historia separada | Un issue más por lote (2 o 3 escrituras), otro tipo de issue para la cola, el vigilante y el cierre |
| C. Rutina programada que sondea, como GPT | Corrida cada hora, sin cambiar la ruta | No cambia nada en la ruta | Hasta 1 h de espera por intento: con 3 intentos, unas 3 h por lote, que es lo que se quiere evitar |
| D. Claude por la API en Actions (`worker-pilot.yml`, `api_lot.py`) | Workflow | Ya existe | Es la opción `api`, no el plan del owner; cobra por token, solo acepta CONTRATO/INFRA y su resultado no entra a CP3.5 |
| E. Sesión manual de Claude Code que sigue `MODO_CONTINUO.md` | El owner la abre | No hay que construir nada | Necesita un humano; sirve de parche, no de ruta |

**Recomiendo A, con un respaldo cada hora (C) como el del examinador.** Además, la opción E sirve de **respaldo manual
inmediato** en cuanto entre la primera pieza (§9, PR 1), porque esa pieza permite que el autor del sobre diga la verdad.

### 1.4 La rutina "Programador LF" (opción A)

**Disparo**
- La etiqueta `lf-lot-ready` en el issue del pedido.
- Una corrida cada hora de respaldo, con un máximo de 2 lotes por corrida.

**En cada corrida**
1. **Pedido vivo.** `request_lifecycle.py --request <pedido>` antes de cualquier efecto, igual que el examinador.
2. **Cola.** Con un programa nuevo, `programmer_queue.py`: lotes del pedido asignados a `claude` (§3) que estén listos, no
   bloqueados (`blocked_lot`), sin una corrida del Worker en curso y sin una propuesta pendiente de veredicto. Se calcula
   desde `main` con git, sin API, más los comentarios del issue ya leídos.
3. **Reclamo.** Un comentario con `LF_PROGRAMMER_CLAIM:<tarea>:<intento>` y la comprobación de CHG-1022, generalizada:
   gana el primero.
4. **Programar.** Igual que el paso 1.1:
   - contexto, prueba previa y formato;
   - sobre con `author: "CLAUDE_NATIVE"`;
   - commit con una identidad git propia, `LF Programador Claude <programador-claude@lf-sandbox.invalid>`, distinta de
     la del examinador (`noreply@anthropic.com`);
   - push a `lf/native-proposal/<tarea>`.
5. **Se retira** sin esperar el resultado. El Worker publica el veredicto y CP3.6 vuelve a poner `lf-lot-ready`: eso
   despierta otra corrida, que corrige solo con el feedback visible (`LF_NATIVE_VISIBLE_FEEDBACK`, `LF_S2_VERDICT`,
   `LF_NATIVE_FORMAT_FIX`).

   Esto evita tener una sesión esperando entre 15 y 40 minutos, que es lo que más gasta del plan.
6. **Si se queda sin uso del plan a mitad de un lote**, no sube nada parcial: lo que no se subió no cuenta. La siguiente
   corrida lo retoma.

**Instrucciones**
- Un documento nuevo, `pilot/orchestrator/PROGRAMADOR_AUTOMATICO.md`, que remite a `MODO_CONTINUO.md` para el bucle por
  lote. Solo agrega el disparo, el reclamo, la identidad y la parte "Nunca" de §2.
- `MODO_CONTINUO.md` sigue siendo la fuente para cualquier constructor. Solo cambia la frase del autor: "el autor es el
  que indica `submission.author_literal` del proposal-request".

**Qué no toca:** el Worker y sus intentos, el examen, T40, CP3.5, Policy C, el Train ni `vendor/`. La rutina nunca
etiqueta, nunca abre PR y nunca fusiona.

## 2. Independencia entre el examen y el programador

Con esta ruta, el examen, el código y la auditoría pueden salir los tres de Claude. Hoy la independencia descansa en
cuatro cosas:

1. el examen está cifrado y su clave privada solo existe como secreto de GitHub (`PILOT_HOLDOUT_AGE_KEY`). La tienen
   T40, el Worker y `worker-pilot`; ni el examinador ni GPT la tienen;
2. el constructor solo recibe el feedback visible y como mucho una obligación pública;
3. la regla 4 y la lista "Nunca" de `MODO_CONTINUO.md`;
4. el examen se escribe antes que el código.

### 2.1 Medidas que propongo

| Medida | Qué cierra | Cómo se aplica | Riesgo que queda |
|---|---|---|---|
| **Sesión y entorno separados.** Rutina y entorno propios, sin `PILOT_HOLDOUT_AGE_KEY` ni `PILOT_PROTOTYPE_AGE_KEY`. El examinador tampoco tiene la del examen; conviene confirmar el entorno, porque `pilot/prototypes/README.md:19` y `pilot/ux/README.md:33` dicen lo contrario | Que el programador pueda descifrar el examen o la referencia | Lo crea el owner con estas reglas; la rutina comprueba al empezar que esas variables no existen y, si existen, se detiene (`PROGRAMMER_ENV_HAS_SECRET`) | Ninguno sobre el examen cifrado: sin la clave no se lee |
| **Clon sin las rutas del examen.** Checkout disperso sin `pilot/holdouts/`, `pilot/runs/*/claude_meta/` ni las ramas `exam/*` y `lf/exam/*` (`git clone --filter`, `sparse-checkout`, `fetch` solo de `main` y de `lf/native-*/<tarea>`) | Lectura accidental de `claude_meta` (cobertura por regla y lista de lo no examinable, en claro) y de los `.age` | `programmer_env.sh` lo arma y lo comprueba | Una sesión que desobedezca puede pedir esos archivos a GitHub, porque el repo es público. Lo frena la instrucción, no un permiso; ver la auditoría de la sesión |
| **Identidad de GitHub distinta** | Hoy las rutinas usan la cuenta del owner. Con la misma cuenta, el programador podría empujar `exam/*` o reclamar `exam-request`, y los filtros por autor (`examiner_claim.py:89`, `exam_policy.py:35-39`) no lo distinguen | Un token propio de la rutina, idealmente de una cuenta de máquina o de una App con permiso solo de `contents` en `lf/native-proposal/*`, `lf/native-precheck/*` y comentarios | Si el owner usa su misma cuenta, el riesgo queda en la instrucción. Pregunta P3 |
| **Instrucciones separadas.** `PROGRAMADOR_AUTOMATICO.md` y `EXAMINADOR_AUTOMATICO.md` no se leen entre sí. Cada uno agrega a su "Nunca" las ramas y comentarios del otro: el programador no lee `exam-request`, `claude_meta` ni `exam/*`; el examinador no lee `lf/native-proposal/*`, `lf/native-precheck/*` ni el feedback | Contaminación por contexto | Documentos y prueba de texto | Las dos sesiones comparten el modelo y su forma de leer la ficha (ver abajo) |
| **Modelos distintos** (por ejemplo, examinador en Opus y programador en Sonnet, o al revés) | Parte del sesgo común | La configuración de la rutina | Siguen siendo de la misma familia. Reduce el sesgo, no lo elimina |
| **El examen se escribe antes que el código y sin verlo.** Ya es así: el examen de un lote se publica antes de su registro (req-1426: examen 06:59, registro 07:13) | Que el examen se ajuste al código | Sin cambios. Un examen reescrito tras E2 o un desbloqueo se escribe sin leer las propuestas, por la regla nueva del examinador | Ninguno nuevo |
| **Auditor distinto del constructor.** Hoy el auditor es `CLAUDE_ROUTINE`, y la regla "nunca es el constructor" está solo en el texto (`AUDITOR.md`, `request_trigger.py:282`) | Que Claude audite su propio código | Para los lotes de Claude, auditor `GPT_ISOLATED_SESSION` (ya existe en `audit_config.py:25-26`), o constancia en el informe de que no es independiente | Pregunta P5 |
| **Medición** | Saber si hay sesgo común | §2.2 | — |

### 2.2 El riesgo que queda

Hay un riesgo que ninguna separación elimina: **la misma familia de modelos lee la ficha de la misma manera.** Si el
examinador y el programador interpretan igual una regla ambigua, el examen deja pasar un código que se aparta de la
ficha. Con GPT ese error se notaba como una discrepancia; con Claude puede quedar escondido.

Cómo se mide y se limita:

- **Comparar el mismo pedido.** En la fase de sombra (§5), cada lote lo programan GPT (real) y Claude (sombra). Por lote
  se compara:
  - si pasa el examen;
  - el tipo de defecto S2 (`DEFECTO_PROPUESTA` o `DEFECTO_EXAMEN`);
  - cuántos intentos necesitó;
  - lo que encuentre el auditor.

  Si Claude pasa exámenes que GPT no pasa por motivos que el auditor marca como desvíos de la ficha, es una señal de
  sesgo común.
- **Exámenes que el programador no se puede "explicar".** Se mantiene la regla de CHG-0916: cada caso sale de la ficha
  (`derived_from`), no de lo que haría un buen programador.
- **Límite de uso.** Claude programa solo como respaldo: GPT por defecto y Claude por lote. Así la mayoría del código
  sigue teniendo autor distinto del examinador.

## 3. Continuidad a mitad de un pedido

El plan dual no mezcla autores dentro de un pedido. Para que Claude sirva de respaldo hay que poder hacerlo, y propongo
estas reglas.

**Granularidad: por lote, no por pedido.** El lote es la unidad que ya tiene su propio examen, su presupuesto de
intentos, su rama y su integración. El pedido queda con autores mezclados, y eso se dice lote por lote (ver
"Trazabilidad").

**Quién decide**
- **Fase 1 (recomendada):** el owner, con una etiqueta en el issue del pedido, `lf-programmer-claude`.
  - Desde ese momento, los lotes del pedido que estén listos o se registren pasan a Claude, salvo los que tengan una
    corrida del Worker en curso; esos cambian en el siguiente borde de intento.
  - Quitar la etiqueta devuelve los lotes siguientes a GPT.
  - La ruta solo acepta la etiqueta si la puso un administrador del repo. Es la misma comprobación de
    `auto_integrate.py:817-833` para `ready-to-merge`.
  - El cambio queda escrito en `state.json` por un PR de la ruta (`programmer_assignment`, por lote, con la hora y quién
    lo pidió), para que sea reproducible (PG-06).
- **Fase 2 (después del ensayo, si el owner lo aprueba):** la ruta propone sola.
  - El vigilante detecta `LOTE_SIN_PROPUESTA` cuando un lote lleva N horas listo sin push en
    `lf/native-proposal/<tarea>` ni en `lf/native-precheck/<tarea>`. Propongo N = 1 h; GPT, cuando trabaja, sube en
    minutos.
  - Si el pedido tiene `fallback: claude` en su configuración, la ruta pone la etiqueta y lo comenta. Si no, solo avisa.

**Un solo autor por lote a la vez**
- El push guard compara el `author` del sobre con el programador asignado al lote. Si no coincide, rechaza sin cobrar
  con `NATIVE_AUTHOR_NOT_ASSIGNED`, en un comentario `LF_NATIVE_PUSH_REJECTED`.
- Así, si GPT vuelve a tener uso a mitad de un lote, no compite con Claude en la misma rama ni en los mismos intentos.

**Intentos ya gastados**
- **Se conservan:** el lote sigue con su máximo de 3 y Claude recibe los que quedan. El presupuesto mide la dificultad del
  lote frente a su examen. Si se reinicia al cambiar de autor, cambiar de programador se convierte en una forma de
  conseguir más intentos contra el mismo examen.
- Si no queda ninguno, se usa el camino que ya existe: el sucesor de `lot_recovery`, que da +1 intento con la
  autorización del owner.
- Pregunta P6.

**Trazabilidad**

| Dónde | Qué se agrega |
|---|---|
| Sobre | `author` ya existe; pasa a decir la verdad (`CLAUDE_NATIVE`) |
| Recibo del Worker | `model_provider`, `requested_model` y `resolved_model` salen del autor: `claude-native:owner-subscription` en vez de `gpt-native` fijo (`native_proposal_client.py:47-48,70`) |
| Prueba del intento (`native-attempt-proof`) | Se agrega `author` en un artefacto aparte (`native-attempt-author`), para no cambiar la forma de la prueba que lee `native_attempt_guard` |
| `LF_S2_VERDICT` | La línea "Programador: GPT/Claude" en el comentario y `author` en `LF_S2_DATA` |
| `state.json` | `programmer_assignment` por lote, con su historia |
| H_REPORT | Por lote: programador, intentos por autor y cambios de programador con su hora |
| PG-37 | `executor_mode` en la evidencia del lote: `GPT_NATIVE` o `CLAUDE_NATIVE`. PG-08 ya lo admite; PG-09 C1 v2, que está fijado, rechaza `CLAUDE_NATIVE`, pero hoy está BLOQUEADO y sin autoridad |
| Auditoría | El informe recibe los lotes por autor y dice si el auditor es independiente de cada uno |
| `intervention_report` | Actor nuevo `PROGRAMADOR_CLAUDE`, por la identidad git propia, distinta del examinador `CLAUDE` |

## 4. Cuota del plan del owner

**Lo que se midió**
- Un paquete de tarea de req-1426 pesa entre 160 y 215 KB, unos 45.000 a 60.000 tokens: frontend4 160.566 B, contrato1
  214.849 B.
- El contexto del lote suma entre 63 y 135 KB más en otros pedidos.
- Los intentos por lote en la historia reciente van de 1 a 3:
  - req1426frontend4: 2;
  - req1364backend1: 1;
  - req1364frontend22: 1;
  - req1338contrato1: 1;
  - req1338backend2: 3 fallidos.

  Son unos 1,5 de promedio.
- Escribir y ensayar un examen toma unos 40 minutos de sesión (req-1364).

**Estimación por intento:** una sesión agéntica de 20 a 40 minutos.
- Lee el paquete y el código, programa, corre el chequeo del área y la prueba previa, y sube.
- Con el caché de contexto, del orden de 1,5 a 4 millones de tokens de entrada acumulada, sobre todo lectura de caché, y
  de 15.000 a 40.000 de salida.
- Esperar el veredicto no gasta, porque la sesión se retira (§1.4).

**Por pedido como req-1426** (5 lotes × 1,5 intentos ≈ 8 sesiones):
- de 2,5 a 5 horas de sesión;
- de 12 a 30 millones de tokens de entrada acumulada;
- y de 0,15 a 0,3 millones de salida.
- Comparación: el examinador gasta en el mismo pedido unas 5 sesiones de unos 40 minutos (≈ 3,3 h), y la rutina UX
  menos de 1 h.

**Un pedido programado por Claude más o menos duplica el uso de rutinas de ese pedido.** No puedo traducir esto a un
porcentaje del plan: los límites de uso del plan no están en el repo. Se mide en la fase de sombra con el uso real de
cada sesión y se fija un tope.

**Reglas de cuota que propongo**
1. **Prioridad del examen.** El examinador va primero, porque sin examen no hay registro y el lote no está listo. El
   programador solo toma lotes cuyo examen ya está publicado (ya es así), y como mucho 2 lotes a la vez.
2. **Tope diario** de intentos de Claude, por ejemplo 12, en `programmer_v1.json`. Al llegar al tope, la rutina comenta
   `PROGRAMADOR_SIN_CUOTA` y deja el lote.
3. **Las sesiones de constructor** (como esta) son las que más gastan. En un día con respaldo activo, el owner puede
   posponerlas.

**Riesgo nuevo:** si GPT y el plan de Claude se agotan el mismo día, se frenan a la vez el código y los exámenes. El
respaldo reduce el riesgo de que GPT frene la ruta, pero no lo elimina.

## 5. Regla 8 y despliegue

**Va al lado de GPT y GPT sigue por defecto.** Ningún pedido cambia si nadie pone la etiqueta. Lo que hace hoy GPT queda
igual:
- `author: "GPT_NATIVE"` sigue siendo válido;
- los paquetes y proposal-requests ya publicados no se regeneran: el contrato de envío pasa a admitir una lista de
  autores sin cambiar `is_current` para los ya publicados (§6, fila `native_submission_contract`);
- el Worker, los intentos, el examen y la integración no cambian.

**Sombra**
- La rutina escribe su propuesta para un lote que programa GPT y la sube a `lf/shadow-proposal/<tarea>`. Ningún workflow
  reacciona a esa rama, y el push guard la ignora.
- Se compara con una corrida de `route-rehearsal.yml` de un tipo nuevo, `shadow-proposal`. Esa corrida aplica la
  propuesta de sombra sobre la misma base y corre T7, T8, los comandos visibles y el examen:
  - con la misma clave que T40;
  - con salida cerrada: PASA o FALLA, y el tipo S2;
  - sin cobrar intentos;
  - sin comentar en el issue del pedido, para que GPT no la vea.
- Cada corrida necesita el sí del owner, como las demás de `route-rehearsal.yml`.

**Ensayo real con un pedido corto**
- Un pedido de 1 o 2 lotes (por ejemplo, un CONTRATO y un FRONTEND pequeño) con `lf-programmer-claude` desde el inicio.
- Después, un cambio a mitad de un pedido: GPT programa el primer lote y Claude el segundo, con la etiqueta.
- El ensayo verifica:
  - los recibos;
  - el H_REPORT por autor;
  - el rechazo `NATIVE_AUTHOR_NOT_ASSIGNED` si el otro autor empuja;
  - que los intentos gastados se conservan.

**Regla 8 en cada PR:**
- volver a derivar los 18 pedidos;
- reproducir los recibos guardados (PG-06);
- en las suites del Worker, el mismo resultado con `GPT_NATIVE`.

## 6. Mapa de piezas

| Pieza | De qué depende | Quién la consume | Qué cambia | Cómo se reconecta | Prueba o ensayo |
|---|---|---|---|---|---|
| `native_submission_contract` (`author_literal`, `steps`, `is_current`) | registro CP3.4 | GPT, la rutina, T19 (`chain_lots.py:2228-2263`) | `author_literal` sale del programador asignado al lote; versión nueva del contrato solo para los proposal-requests exportados después | `is_current` acepta la versión anterior para los ya publicados, así T19 no republica todos los sobres | Prueba: publicados sin cambio; T19 no abre borradores |
| `native_proposal_client.read_proposal_envelope` (`:37`) | sobre | Worker, prueba previa, admisión y bitácora de formato, T37 | Autores admitidos {GPT_NATIVE, CLAUDE_NATIVE}, y que coincida con el asignado (si no, `NATIVE_AUTHOR_NOT_ASSIGNED`); etiquetas del recibo según el autor | Con `GPT_NATIVE` y lote de GPT, idéntico | Suites del Worker con los dos autores y con autor no asignado |
| `route_tool_defect.py:444`, `native_route_recovery.py:359` (T37, T23) | sobre | perdón y repetición | El mismo control de autor | Igual para GPT | `test_t37_route_tool_defect`, `test_t23_route_recovery` con los dos autores |
| `native_proposal_push_guard`, `worker-native-trigger.yml` | rama, tarea, sha | Worker | Comprueba el autor asignado (sin cobro); ignora `lf/shadow-proposal/*` | El workflow no cambia: solo cambia el programa que ya llama | Prueba del guard |
| `worker-native.yml` | push guard, historia, examen | CP3.5 | Nada en el workflow; artefacto nuevo `native-attempt-author` | El presupuesto sigue por tarea | Ensayo real |
| `chain_lots` (CP3.6) y recuperaciones T20, T22, T23 | `main`, ejecuciones del Worker | ruta | Pone o vuelve a poner `lf-lot-ready` en lotes asignados a Claude (después de registrar, después del veredicto); escribe `programmer_assignment` con la etiqueta del owner. T20 y T22 sin cambio; T23 con el control de autor | Sin la etiqueta del owner, no hace nada nuevo | Prueba de CP3.6 y barrido en seco con `API_CALLS:CP36_PROGRAMMER` |
| `task_pack_publication` (T18), registro CP3.4 | plantilla | GPT y la rutina | Nada. El paquete es el mismo para los dos | — | Regla 8: paquetes byte a byte |
| `MODO_CONTINUO.md` → `protocolo.md` de cada paquete | — | GPT y la rutina | Solo la frase del autor ("el que indica `submission.author_literal`") | Cambia el hash de los paquetes nuevos, no de los publicados | Regla 8 |
| `PROGRAMADOR_AUTOMATICO.md` (nuevo), `programmer_queue.py`, `programmer_claim.py` (generaliza `examiner_claim`), `programmer_env.sh` | `main`, comentarios del issue | la rutina | Nuevo | Va al lado; nada lo llama si nadie asigna Claude | Pruebas unitarias; sombra |
| S2 (`native_s2_signal`), `LF_S2_VERDICT`, feedback T22 | corrida del Worker | GPT, la rutina, `request_memory` | La línea del programador y `author` en `LF_S2_DATA` | Los marcadores no cambian | Prueba de S2 |
| PG-08 y PG-09 (productores fijados) | evidencia | PG-37 | Nada: están fijados. PG-08 ya acepta `CLAUDE_NATIVE`; PG-09 C1 v2 no, y lo declara BLOQUEADO (hoy ya lo está) | — | Constancia en el H_REPORT |
| H_REPORT, PG-37 (`pg37_evidence`), auditoría | evidencia del lote, `state.json` | owner, auditor | Programador por lote, intentos por autor y cambios; el auditor recibe la lista y declara su independencia | El H_REPORT de GPT solo agrega una columna | Prueba del H_REPORT |
| Examinador, `EXAMINADOR_AUTOMATICO.md`, `examiner_claim` | `exam-request` | examen | El "Nunca" agrega `lf/native-proposal/*`, `lf/native-precheck/*` y el feedback. El reclamo del programador usa su propio marcador, para no competir con el del examinador | El examinador no cambia de flujo | Prueba de texto del procedimiento |
| Policy C y el Train | PR del bot | integración | Nada: el PR de integración lo abre el bot y no mira el autor de la propuesta | — | Ensayo real |
| Vigilante (`request_failure_notify`, `request_stage_watchdog`) | corridas, `main` | owner | `LOTE_SIN_PROPUESTA` (fase 1: solo aviso) y `PROGRAMADOR_SIN_RESPUESTA` (lote con `lf-lot-ready` y sin reclamo en 2 h) | Solo comenta, como `UX_RUTINA_SIN_RESPUESTA` | Prueba del vigilante; barrido en seco |
| `request_lifecycle` | issue | la rutina | Nada. La rutina lo consulta antes de cada efecto | — | — |
| `intervention_report.actor()` | autor git | informe | Actor `PROGRAMADOR_CLAUDE` por su identidad propia | GPT y el examinador iguales | Prueba del informe |
| `lot_recovery` (sucesor +1) | owner | Worker | Nada | Es la salida cuando Claude recibe un lote sin intentos | — |
| `route-rehearsal.yml` | owner | owner | Tipo `shadow-proposal` (§5) | Va al lado de los tipos actuales | La propia corrida |
| Rutina y entorno (fuera del repo) | owner | — | Nuevos: los crea el owner después de aprobar | — | Comprobaciones de arranque de `programmer_env.sh` |

## 7. Presupuesto de API de GitHub

| Componente | Llamadas por corrida | Corridas por hora (peor caso) | Por hora |
|---|---|---|---|
| Rutina: comentarios del issue del pedido (1 página), reclamo (1 escritura y 1 lectura), comentario de retirada si pierde (0 o 1) | 3 a 4 | 4 eventos + 1 de respaldo | ≈ 20 |
| Rutina: estado del lote (registro, ramas, prueba previa) | 0: sale de `git fetch` | — | 0 |
| CP3.6: poner o volver a poner `lf-lot-ready` (quitar y poner) | 2 por evento | ≤ 6 eventos | ≈ 12 |
| CP3.6: escribir `programmer_assignment` (PR de la ruta) | unas 6, solo cuando el owner pone la etiqueta | ≤ 1 | ≈ 6 |
| Vigilante `LOTE_SIN_PROPUESTA` y `PROGRAMADOR_SIN_RESPUESTA` | 0 lecturas nuevas: usa lo que el barrido ya lee y `git ls-remote`; 1 comentario solo cuando avisa | cada 10 min | ≤ 6 |
| Push guard y Worker | sin cambio (las mismas por intento que GPT) | — | — |

**Peor caso:** unas 45 llamadas por hora más que hoy, menos del 1 % de la cuota de 5.000 de un token y por debajo de lo
que ahorraron CHG-1012 y CHG-1013.
- La rutina usa su propio token, así que no comparte cuota con el `GITHUB_TOKEN` de los workflows.
- Cada pieza deja su línea: `API_CALLS:PROGRAMMER_ROUTINE:<n>`, `API_CALLS:CP36_PROGRAMMER:<n>` y
  `API_CALLS:WATCHDOG_PROGRAMMER:<n>`.

## 8. Preguntas para el owner

| # | Pregunta | Recomendación |
|---|---|---|
| P1 | ¿Cómo se entera la rutina de que un lote está listo: etiqueta en el issue del pedido (A), un issue por lote (B) o solo el sondeo cada hora (C)? | A, con respaldo cada hora |
| P2 | ¿Quién decide el cambio de programador: solo tú con `lf-programmer-claude`, o también la ruta después de N horas sin propuesta? | Solo tú en la fase 1. La ruta solo avisa (`LOTE_SIN_PROPUESTA`, N = 1 h). Lo automático, después del ensayo |
| P3 | ¿Con qué identidad de GitHub corre la rutina? | Una identidad propia (cuenta de máquina o App) con permiso solo en `lf/native-proposal/*`, `lf/native-precheck/*` y comentarios, no la tuya |
| P4 | ¿Modelos distintos para el examinador y el programador? | Sí: el examinador sigue como está y el programador usa otro modelo de la familia. Se mide en sombra |
| P5 | ¿Quién audita los lotes de Claude? | `GPT_ISOLATED_SESSION` para esos lotes; si no es posible, constancia de "auditor no independiente" en el informe |
| P6 | ¿Los intentos gastados por GPT cuentan para Claude? | Sí, se conservan (máximo 3 por lote). Si no queda ninguno, el sucesor +1 de `lot_recovery` |
| P7 | ¿Tope diario de intentos de Claude y prioridad del examinador? | Tope de 12 intentos por día y como mucho 2 lotes a la vez; el examen siempre primero |
| P8 | ¿El plan dual dice otra cosa sobre dónde se elige el programador? No encontré `plan-programador-dual-gpt-api-20261123.md` | Comparte el archivo o confirma que se elige por lote con tu etiqueta |
| P9 | ¿El examinador tiene hoy la clave de los exámenes en su entorno? Dos README dicen que sí y el procedimiento dice que no | Confírmalo; el diseño supone que no |
| P10 | ¿El paso 1 (que el autor del sobre diga la verdad) entra antes que lo demás, para usar ya una sesión manual de Claude como parche? | Sí |

## 9. Orden de los PR (cada uno en borrador, con su CHG de la serie 1010–1049, su mapa y su presupuesto)

1. **Autor verdadero, sin cambiar el flujo.**
   - `programmer_assignment` en `state.json`, con valor `gpt` por defecto.
   - Autores admitidos y control de "asignado" en el cliente, T23 y T37.
   - Contrato de envío versionado, la frase de `MODO_CONTINUO.md` y las etiquetas del recibo según el autor.
   - La línea del programador en S2 y en el H_REPORT, y el actor `PROGRAMADOR_CLAUDE`.
   - Regla 8: con todo en `gpt`, idéntico.
2. **La etiqueta del owner** `lf-programmer-claude`: CP3.6 la valida (administrador) y escribe la asignación por lote.
   Más el push guard con `NATIVE_AUTHOR_NOT_ASSIGNED`. Con esto ya funciona el **respaldo manual** (opción E) de punta a
   punta.
3. **El vigilante:** `LOTE_SIN_PROPUESTA` y `PROGRAMADOR_SIN_RESPUESTA`, solo avisos.
4. **La rutina en el repo:** `PROGRAMADOR_AUTOMATICO.md`, `programmer_queue.py`, `programmer_claim.py`,
   `programmer_env.sh`, el "Nunca" cruzado en `EXAMINADOR_AUTOMATICO.md` y el despertador `lf-lot-ready` en CP3.6.
   Después, **el owner crea la rutina y su entorno.**
5. **Sombra:** la rama `lf/shadow-proposal/*` y el tipo `shadow-proposal` de `route-rehearsal.yml`, con la comparación
   lote a lote de un pedido real.
6. **Ensayo real** con un pedido corto y luego un cambio a mitad de pedido; informe y decisión del owner.
7. **Opcional:** la propuesta automática después de N horas (fase 2), si el owner la aprueba con lo que se midió.
