# Rutina UX (CHG-1000)

Procedimiento de la tarea programada **"Revisor UX LF"**: una sesión de Claude privada, fuera de este repo, que el
owner crea cuando esto esté en main. Corre cada hora como respaldo y, cuando se conecte, al abrirse un issue
`ux-request` o `ux-review`. Sigue el patrón del examinador (`pilot/orchestrator/EXAMINADOR_AUTOMATICO.md`), con
tres diferencias:

- **Descifra.** Es la única que descifra prototipos (`pilot/prototypes/`). Lo hace con la clave de su entorno privado
  (`PILOT_PROTOTYPE_AGE_KEY`).
- **No lee exámenes.** Nunca abre `pilot/holdouts/`, ni referencias ni oráculos (regla 4). Tampoco tiene la clave de
  los exámenes.
- **No copia nada del prototipo.** Ni el prototipo, ni sus textos, ni sus capturas entran al repo (regla 3). Todo lo
  que está en claro vive solo en `/tmp/ux/` y se borra al terminar. **Única excepción (CHG-1053, owner 17/12/2026):**
  el archivo de una imagen que la especificación declara y que no está ya en el repo (2.4). Va tal cual,
  en su PR, y ese PR lo integra solo el owner.
- **Dos agregados del owner (CHG-1062, 17/12/2026):**
  - **Fuentes:** nunca se sacan del prototipo. Una fuente se declara desde su distribución oficial, con
    `pilot.ux.official_fonts` (2.4.1). Hoy, Inter 4.1 (OFL).
  - **Maquetas:** la rutina guarda capturas PNG del prototipo en la ficha, solo como referencia visual (2.5.1). Nunca
    el HTML, los textos como archivo, las fuentes ni otros activos.

## 0. ¿Hay trabajo?

```bash
git clone https://github.com/paulozterra/lf-programming-sandbox main   # historial completo, nunca --depth
test "$(git -C main rev-parse --is-shallow-repository)" = false || exit 1
cd main
gh issue list --state open --label ux-request --json number,title,labels,body > /tmp/ux-queue.json
gh issue list --state open --label ux-review --json number,title,labels,body >> /tmp/ux-queue.json
```

- **Sin issues:** terminar sin hacer nada más ("sin trabajo UX"). Es el caso normal.
- **Issues que no se tocan:** los que tienen `ux-working` (en curso) o `ux-blocked` (esperan al owner).
- **Validar cada issue según su etiqueta (CHG-1072)**, del más antiguo al más nuevo, antes de usarlo:

  ```bash
  python3 -m pilot.ux.ux_issue --number <n> --mark
  ```

  El formato de los dos tipos vive solo en `pilot/ux/ux_stage_v1.json`: `issue` para `ux-request` (lo abre T7, con
  las líneas entre comillas invertidas) y `review_issue` para `ux-review` (lo abre T48, `UX_REVIEW: <ficha>
  (<pedido>)`, con las líneas sin comillas). El validador nunca se adivina a mano. Imprime una línea:
  - `UX_ISSUE_OK:<tipo>:<pedido>:<ficha>` (salida 0): se trabaja (sección 2 para `ux-request`, 3 para `ux-review`).
  - `UX_REQUEST_SATISFIED:<ficha>:<huella>` (salida 3): la especificación de esa ficha ya está en main, completa y
    para la misma huella del prototipo. **Regla de cierre de una `ux-request`:** con `--mark` el validador comenta
    el código una vez y cierra el issue. No se deriva de nuevo.
  - `UX_ISSUE_UNVERIFIED:<motivo>` (salida 1; motivos `STATE`, `AUTHOR`, `LABEL`, `TITLE`, `BODY`, `MISMATCH`,
    `LEDGER`, `DUPLICATE`): con `--mark` el validador comenta el código una vez y pone `ux-blocked`. **Nunca se
    termina en silencio:** el owner ve por qué la rutina no lo tomó.
  - `UX_ISSUE_GITHUB_FAILED` (salida 2): no se escribe nada; la próxima corrida lo reintenta y el vigilante
    (`UX_RUTINA_SIN_RESPUESTA`) avisa si sigue sin respuesta.
- **Tope:** como máximo 2 issues trabajados (`UX_ISSUE_OK`) por corrida. Los que se cierran o se bloquean al validar
  no cuentan.

## 0.1 Entorno

`age` fijado (CHG-1005): **v1.3.2**, el mismo tarball que ya fija el CI, con sha256
`cbe24006683f8eb669266162894b9a522a1af52f2665fbc63a4bb032ed26ac10` (`pilot/ux/age_pin.json`). La clave de los
prototipos es post-cuántica (`age1pq1…`, ML-KEM-768 + X25519) y solo la leen `age` 1.3.0 o más nuevos. Si el
entorno ya trae un `age` 1.3 o más nuevo (por ejemplo 1.4.0), sirve: `age-check` lo comprueba.

```bash
bash pilot/orchestrator/examiner_env.sh   # Chromium fijado (CHG-0912) y lf-python con Playwright 1.56
if ! python3 -m pilot.ux.prototype_store age-check >/dev/null 2>&1; then   # UX_ENV_NOT_READY:age
  url=$(python3 -c "import json;print(json.load(open('pilot/ux/age_pin.json'))['url'])")
  sum=$(python3 -c "import json;print(json.load(open('pilot/ux/age_pin.json'))['sha256'])")
  curl --fail --location --silent --show-error "$url" --output /tmp/ux-age.tar.gz
  printf '%s  %s\n' "$sum" /tmp/ux-age.tar.gz | sha256sum --check --status || exit 1   # UX_ENV_NOT_READY:age-sha
  mkdir -p /tmp/ux-age && tar -xzf /tmp/ux-age.tar.gz -C /tmp/ux-age && export PATH="/tmp/ux-age/age:$PATH"
fi
python3 -m pilot.ux.prototype_store age-check || exit 1   # imprime AGE_OK <versión>; si no, UX_ENV_NOT_READY:age
python3 -c "import PIL" 2>/dev/null || python3 -m pip install --no-input --only-binary=:all: Pillow==13.0.0
python3 -c "import PIL" || exit 1   # UX_ENV_NOT_READY:pillow (CHG-1054: asset_match compara activos por contenido)
lf-python -c "import PIL" 2>/dev/null || echo "UX_ENV_PARTIAL:pillow"   # sin Pillow no se comparan capturas
test -n "$PILOT_PROTOTYPE_AGE_KEY" || exit 1   # UX_ENV_NOT_READY:prototype-key
```

- **La clave nunca se imprime**, ni se escribe en el repo, ni se pasa en la línea de comandos. `prototype_store.py`
  la lee de la variable, la escribe en un archivo temporal `0600` y la borra al terminar.
- **Si falta algo:** comentar el código en el issue (por ejemplo `UX_ENV_NOT_READY:prototype-key`), ponerle
  `ux-blocked` y terminar. No instalar versiones a mano: solo el `age` fijado de arriba, con su sha256.
- **`PROTOTYPE_AGE_TOO_OLD`** (de `decrypt` o `register`): el `age` del entorno es anterior a 1.3.0 y no lee la clave
  post-cuántica. Se comenta `UX_ENV_NOT_READY:age` y se pone `ux-blocked`.

## 1. Reclamar

1. Antes de cada efecto (etiquetar, comentar, publicar, abrir un PR), correr
   `python3 pilot/orchestrator/request_lifecycle.py --request <req>`:
   - **`ux-request`:** si devuelve `REQUEST_SUSPENDED`, `REQUEST_CLOSED` o `REQUEST_STATE_UNRESOLVED`, terminar sin
     publicar nada (como hasta ahora).
   - **`ux-review` (CHG-1072):** la revisión llega siempre con el pedido ya cerrado, así que `REQUEST_CLOSED` es el
     estado esperado y se sigue. Solo `REQUEST_SUSPENDED` o `REQUEST_STATE_UNRESOLVED` la detienen, sin publicar
     nada; el vigilante avisa si la revisión queda más de 6 h sin respuesta.
2. Poner `ux-working` y comentar "Rutina UX: derivando la especificación visual" (o "revisando el resultado").

## 2. Solicitud `ux-request`: derivar la especificación visual

### 2.0 Fuente del prototipo (CHG-1082)

El bloque `visual.prototype` de la ficha dice la fuente en `bundle`:
- `SBX_PROTOTYPE_BUNDLE_V1` (o sin `bundle`): prototipo HTML. Todo sigue como en 2.1 a 2.6.
- `SBX_FIGMA_SNAPSHOT_V1`: diseño de Figma tomado por el navegador (decisión del owner del 28/12/2026: sin plan de
  pago, ni API ni MCP). La carpeta descifrada tiene `figma_snapshot.json` y un PNG por tamaño de pantalla × tema ×
  estado (`frames/<PANTALLA>-<TEMA>-<ESTADO>[-<VARIANTE>].png`), cada uno del ancho de su pantalla. Se comprueba con
  `python3 -m pilot.ux.figma_snapshot check --folder /tmp/ux/<fixture>/clear` (`FIGMA_SNAPSHOT_OK`).
  - Son píxeles, no una página: `measure.py` y `mockups.py` no aplican, y no hay estilos calculados que medir.
  - **Especificación desde la ficha (decisión del owner del 31/12/2026):** en lugar de 2.2 a 2.5,
    `python3 -m pilot.ux.ficha_spec --ficha analysis/fixtures/<fixture> --date <hoy> --out /tmp/ux/<fixture>/visual_spec.json`
    (`VISUAL_SPEC_DRAFT_OK`). Cada elemento cuyo token resuelve la ficha (`component_token`: colores claro y oscuro,
    tipografía, radios) recibe criterios `GATE` en los tres tamaños y los dos temas; la especificación lleva
    `derived.source = "FICHA_TOKENS"`. Tamaños, posiciones, composición y sombras no están en la ficha: se revisan
    contra la imagen de Figma en la `ux-review` (3), sin frenar el pedido. Sigue en 2.6 sin maquetas (los PNG de Figma
    no entran sin cifrar).
  - Si `ficha_spec` da `FICHA_SPEC_NO_TOKENED_ELEMENTS` o la especificación no está completa, la rutina comenta el
    código en la `ux-request`, pone `ux-blocked` y el owner decide.
  - Nunca se pegan en issues, PR ni logs el enlace del archivo, la versión, los nombres de las capas ni las imágenes.

### 2.1 Descifrar (privado)

```bash
python3 -m pilot.ux.prototype_store decrypt --fixture <fixture> --target /tmp/ux/<fixture>/clear
```

Imprime solo `PROTOTYPE_READY`. Verifica que la huella del prototipo coincida con la de la ficha
(`PROTOTYPE_FINGERPRINT_MISMATCH` si no).

### 2.2 Sonda (privada, `/tmp/ux/<fixture>/probe.json`)

La sonda tiene el formato `SBX_UX_PROBE_V1` (docstring de `pilot/ux/measure.py`).

- **Elementos:** cada elemento VIGENTE de la ficha (`screen_contract.json → contract.context.elements`) se mapea a su
  selector en el prototipo. Si un elemento no aparece en el prototipo, va a `excluded_elements` (paso 2.4) con su
  motivo.
- **Regiones:** las del prototipo (fondo, velo, tarjeta, columnas…), con un nombre en mayúsculas.
- **Estados:** uno por cada estado visible de la ficha que el prototipo muestre (`FIELD_ERROR`, `GENERAL_ERROR`,
  `LOCKED`, `PROCESSING`…), con las acciones para llegar a él y los elementos que se miden en ese estado.
- **Tema:** `media` si el prototipo sigue `prefers-color-scheme`; si no, el atributo que lo cambia.
- **Partes (CHG-1077):** la anatomía de cada componente que tiene partes (el diálogo: `SCRIM`, `PANEL`, `ICON`,
  `TITLE`, `MESSAGE`, `CLOSE_X`, `SECONDARY_LINK`, `PRIMARY_ACTION`) va en `parts`, con su selector en el prototipo,
  como `"<elemento>:<PARTE>"`. Se miden como los elementos.
- **Estados de interacción (CHG-1077):** `HOVER` y `FOCUS` se alcanzan con las acciones `hover` y `focus` (o
  `press: Tab`); `DISABLED`, con la acción que lo produce en el prototipo.
- **Variantes de un estado (CHG-1079):** cuando un mismo estado se ve de varias formas (`OPEN`: el menú del perfil,
  el diálogo «Seleccionar contexto», el panel de operaciones recientes en móvil; `ACTIVE`: el cajón de navegación),
  la sonda lleva una entrada por variante: `{"state": "OPEN", "variant": "CONTEXT_DIALOG", "actions": [...],
  "elements": [...]}`. La variante es una etiqueta en mayúsculas (`[A-Z][A-Z0-9_]*`, hasta 32 caracteres) que no es
  el nombre de un estado, y no se repite dentro del estado. Sin variantes, la sonda sigue igual.
- **Bordes de pantalla (CHG-1077):** `edges` lleva los cortes de la ficha (`direct_rules`: el último ancho de móvil,
  el primero y el último de tableta y el primero de escritorio; por ejemplo `EDGE_767`, `EDGE_768`, `EDGE_1023` y
  `EDGE_1024`). Ahí solo cuentan las cajas: qué se sale de la ventana.

### 2.3 Medir (privado)

```bash
python3 -m pilot.ux.measure --target /tmp/ux/<fixture>/clear --probe /tmp/ux/<fixture>/probe.json \
  --out /tmp/ux/<fixture>/measurements.json [--executable <Chromium fijado>]
```

- **Qué mide:** tres tamaños de pantalla (escritorio, tableta y móvil, de `ux_stage_v1.json`), tema claro y oscuro, y
  cada estado de la sonda. Para cada uno toma la caja (posición y tamaño) y los estilos calculados: escala de texto,
  colores, radios, sombras y espacios.
- **Red:** se bloquean las peticiones externas.

### 2.4 Anotaciones (`/tmp/ux/<fixture>/annotations.json`)

Las anotaciones tienen el formato `SBX_UX_ANNOTATIONS_V1` (docstring de `pilot/ux/derive_spec.py`). Son lo que una
medida no da, y se escriben con códigos y con descripciones propias y breves:

- **Requisitos visuales:** `<SCREEN>-VR-<NOMBRE>`, con su título y sus elementos. Cada uno será un requisito del
  FRONTEND.
- **Composición:**
  - `layouts`: etiqueta de la composición por tamaño de pantalla;
  - `region_elements`: los elementos de cada región;
  - `region_hooks`: solo para la región que es un elemento de la ficha (la tarjeta, por ejemplo);
  - `region_attrs`: fondo, velo y descripción de cada región.
- **Componentes:** la anatomía y los estados de cada componente.
- **Activos (CHG-1053, decisión del owner del 17/12/2026).** Ningún activo queda sin archivo: cada uno lleva `path`,
  `sha256` y `origin`. Para cada imagen o fuente que use el prototipo:
  1. **Reutilizar primero, comparando por contenido (CHG-1054, owner 17/12/2026).** Para cada imagen del prototipo:

     ```bash
     python3 -m pilot.ux.asset_match /tmp/ux/<fixture>/clear/<imagen> [--as-mask]
     ```

     (`--as-mask` cuando el prototipo la usa como `mask-image`: solo cuenta la forma, el alfa). La herramienta recorta
     el margen transparente, escala al tamaño del activo del repo y compara los píxeles con tolerancia contra cada
     imagen aprobada que declaran las fichas (`brand_assets` y especificaciones). No basta el sha256: en el primer
     ensayo (#1430) la máscara del logo era `sbx-saly-logo-light.png` (686 × 430) centrado con margen transparente en
     un lienzo de 1600 × 600.
     - **`REUSE`:** se declara el activo existente: su `code`, `"origin": "REPO"`, `"approval": "APPROVED"`, su
       `approval_ref` (CHG-0256 para `frontend/public/brand/`, CHG-0939 para `frontend/public/brand/saly/`), su
       `path` y su `sha256`, y el `usage` dice cómo se usa ("máscara CSS del logo del panel de marca"). El margen, el
       tamaño y la posición que tenía el archivo del prototipo van a la composición: en cada región que lo usa,
       `"assets": [{"asset": <código>, "use": "MASK" | "IMAGE" | "BACKGROUND", "element": <elemento>,
       "canvas": {"width", "height"}, "content_box": {"x", "y", "width", "height"}}]`, con los valores de
       `placement` que da la herramienta. Nunca se agrega una copia ni un código nuevo para el mismo contenido.
     - **`NEW`:** se extrae (paso 2).
     - El CI repite la comparación sobre cada activo extraído (`visual_tests --check-fichas`): un duplicado da
       `VISUAL_ASSET_DUPLICATES_REPO:<código>:<código existente>` y el PR no entra.
  2. **Si no está en el repo, extraerlo del prototipo.** Se copia tal cual desde `/tmp/ux/<fixture>/clear` a
     `frontend/public/brand/<marca>/sbx-<pantalla>-<nombre>.<ext>` (por ejemplo
     `frontend/public/brand/saly/sbx-saly-login-bg.jpg`), con `"origin": "PROTOTYPE"`, `"approval": "PENDING_OWNER"`,
     sin `approval_ref`, con su `path`, su `sha256` y su `usage`. Formatos: `png`, `jpg`, `jpeg`, `webp` o `avif`,
     hasta 2 MB; nunca SVG (puede llevar texto o código: se rasteriza a PNG). El nombre del archivo es propio,
     nunca el del prototipo. **Una fuente nunca se extrae** (CHG-1062): ver 2.4.1.
  3. **Regla 3.** Un activo extraído entra solo con una excepción del owner en `CLAUDE.md` que lo cubra (por ejemplo,
     la del 17/12/2026 para la foto de fondo del login de Saly). Si no la hay, igual se extrae y se agrega, pero el
     cuerpo del PR lo dice en una línea `Regla 3: <código> sin excepción en CLAUDE.md`, para que el owner decida.
  - `fallback` es opcional: solo describe qué mostrar si el archivo no carga.
  - El CI (`visual_tests --check-fichas`, chequeo requerido) exige que cada archivo declarado esté con su sha256, y
    que ningún archivo de `frontend/public/` quede sin una ficha que lo declare.
- **Aprobación de un activo (CHG-1077, decisión del owner del 21/12/2026).** Un activo está `APPROVED` exactamente
  cuando una excepción del owner en `CLAUDE.md` lo permite, y su `approval_ref` es el CHG de esa excepción (el que
  la excepción cita primero). Si una excepción nombra el código del activo (como la del 17/12/2026 para
  `SBX-SALY-ASSET-LOGIN-BG`, CHG-1053), el activo va `APPROVED` con ese CHG, nunca `PENDING_OWNER`. La rutina lee
  esas excepciones al derivar; si el owner agrega una después, su propio PR de la excepción pone el activo en
  `APPROVED`. El CI lo exige (`visual_tests --check-fichas`): `VISUAL_ASSET_APPROVAL_STALE` si queda
  `PENDING_OWNER` con la excepción puesta, `VISUAL_ASSET_APPROVAL_UNKNOWN` si cita un CHG que no es de una
  excepción. El archivo, con su sha256, lo sigue exigiendo `asset_problems`.
- **`excluded_elements`:** los elementos que el prototipo no muestra, con su motivo.
- **Lo que se obliga (CHG-1077, decisión del owner del 21/12/2026): cada estado o variante que la especificación
  define tiene casos GATE.** `REVIEW` queda solo para lo que de verdad no es determinista, y cada criterio REVIEW
  dice por qué (`review_reason`). Con eso, en las anotaciones:
  - `states_setup`: cómo llega la prueba a cada estado en la página integrada, con pasos que no dependen del
    prototipo (`visual_spec._validate_states`):
    - **estados de servidor** (`GENERAL_ERROR`, `NETWORK_ERROR`, `UNEXPECTED_ERROR`…): un `mock` determinista de la
      API del contrato (`{"method", "path", "status", "outcome"?, "error_code"?}`, con los códigos del contrato de la
      ficha; nunca un texto), el llenado (`fill` con `VALID_EMAIL`, `VALID_PASSWORD`, `INVALID_EMAIL` o `EMPTY`), el
      clic que envía y la espera al elemento;
    - `PROCESSING`: `hold` (la respuesta no llega), el llenado, el clic y una pausa corta;
    - `FIELD_ERROR`: enviar vacío y esperar la parte de error del campo;
    - `HOVER` y `FOCUS`: `hover` o `focus` sobre el elemento.
    Un estado medido con `states_setup` sale GATE; uno sin él sale REVIEW con su motivo en `review_reasons`.
    **Todo setup cuyo clic cambia algo que ya se ve termina con `wait` o `pause` (CHG-1079).** Si el elemento medido
    ya está visible antes del clic (un título que se vuelve a cargar, un panel que cambia de contenido), nada espera
    a que llegue lo nuevo y la prueba lee lo anterior: en un runner lento falla sin que la página esté mal. Termina
    con `wait` a un elemento que solo aparece después del cambio o, si no hay ninguno, con una `pause` de 300 ms.
    **Variantes (CHG-1079):** cada variante lleva su propia fila, con la misma etiqueta que en la sonda:
    `{"state": "OPEN", "variant": "CONTEXT_DIALOG", "setup": [...]}`. Un estado puede tener a la vez una fila sin
    variante y filas con variante. En `review_reasons`, una variante se nombra `"<ESTADO>.<VARIANTE>"`.
  - `review_reasons`: `{"<ESTADO>": "TIMING_OR_ANIMATION" | "NEEDS_REAL_BACKEND" | "PLATFORM_RENDERING" |
    "CAPTURE_ONLY"}`. Ejemplo: `LOCKED` necesita la cabecera `Retry-After`, que el mock no da: `NEEDS_REAL_BACKEND`.
  - **Anatomía** (`relations`, `veils`, `round`): qué tiene que detectar la prueba de cada componente. Para el
    diálogo, como mínimo:
    - el ícono arriba y centrado respecto del título (`relations`: `center_x` respecto del panel, `top` y
      `above` respecto del título), con su círculo (`round`) y el color de fondo (estilo medido);
    - la alineación (`text-align`) y el color del título y del mensaje (estilos medidos de cada parte);
    - el × con su posición (`center_x_right` y `center_y_top` respecto del panel);
    - la opacidad del velo (`veils`, con una tolerancia de 0,1);
    - el ancho del botón respecto del panel (`left` y `right` respecto del panel).
    `derive_spec` frena con `UX_RELATION_NOT_MEASURED` si una relación `above` no se cumple en lo medido.
  - **Bordes** (`edges`, `fit_elements`): en cada borde de la ficha, la composición y los controles principales
    (selector de tema, campos y botón) caben en la ventana: criterio `FIT`, "nada se sale de la ventana y el control
    se ve completo".
  - **Fuente:** la familia se vuelve criterio GATE (`FONT`, la primera familia de `font-family`), y la foto de fondo
    criterio `ASSET` (la región que la usa la muestra de verdad).
- **Ganchos de las partes:** la especificación declara `"hooks": {"attribute": "data-sbx-el", "part_attribute":
  "data-sbx-part"}`; cada parte medida se busca en la página integrada como
  `[data-sbx-part="<elemento>:<PARTE>"]`.

#### 2.4.0 Precondición de una pantalla que exige sesión (CHG-1079)

- **Cuándo:** si una regla de la ficha dice a dónde va la pantalla sin sesión (`on_missing_token` en su `config`;
  `visual_spec.requires_session(analysis/fixtures/<fixture>)` lo dice), la página integrada no se muestra sin
  sesión, y la compuerta visual no podría medirla. La especificación lleva entonces `precondition` (en las
  anotaciones, la clave `precondition`; `derive_spec` la copia).
- **Qué lleva**, todo tomado de la ficha y nunca del prototipo:
  - `rules`: los códigos de las reglas de la ficha de donde sale (la de sesión, y las de cada API que se responde);
  - `storage`: `[{"area": "SESSION" | "LOCAL", "key": "<clave que la ficha declara>", "value": "SBX-TEST-…"}]`;
    el valor es siempre un marcador ficticio `SBX-TEST-…`, nunca un token;
  - `responses`: `[{"method", "path", "status", "json"}]`, una por operación que la pantalla llama al cargar
    (la ficha declara `METHOD /ruta`). Las claves de `json` son las del cuerpo de respuesta de la ficha; los textos
    son valores de sus datos de prueba (`context.test_data`), una opción de una enumeración que declara, o una
    fecha. Si un valor no está en la ficha de la pantalla, sirve el de una ficha que sus reglas nombran (por
    ejemplo, la del login que emite la sesión). **Si la ficha no alcanza, no se inventa:** la solicitud queda en
    `ux-blocked` con el campo que falta;
  - `guard`: `{"redirects_to": "<la ruta de on_missing_token>"}`. La compuerta comprueba una vez por suite que, sin
    sesión, la página va ahí: la suite visual nunca pasa con una página que aflojó la regla para mostrarse.
- **Comprobación:** `visual_spec.precondition_problems` (lo corre `derive_spec`, el control de fichas del CI y la
  política del PR) rechaza una regla, clave, operación, campo o valor que la ficha no declara, y la falta de la
  precondición o de su guarda.
- **Ejemplo:** `pilot/ux/fixtures/session_precondition/home_precondition.json` (Inicio de Saly).
- **Cómo la usa la compuerta:** antes de cargar cada caso, responde las operaciones y escribe el almacenamiento;
  después lo limpia. Un estado con su propio `mock` responde por encima. Si la página igual se va, el caso falla con
  `BROWSER_PAGE_REDIRECTED` (una línea, no cientos de elementos ausentes); si la guarda no se cumple,
  `BROWSER_PRECONDITION_GUARD_FAILED`.

#### 2.4.1 Fuentes: solo la distribución oficial (CHG-1062)

Si el prototipo usa una fuente de `pilot/ux/official_fonts.json` (hoy `INTER_4_1`, Inter 4.1, licencia OFL), la
especificación la declara desde ese registro, nunca desde el archivo del prototipo:

```bash
python3 -m pilot.ux.official_fonts fetch --code INTER_4_1      # baja el zip oficial (github.com/rsms/inter),
                                                               # verifica su sha256 y escribe solo la woff2 y su
                                                               # licencia en frontend/public/fonts/inter-4.1/
python3 -m pilot.ux.official_fonts asset --code INTER_4_1 --asset SBX-FONT-INTER \
  --usage "Fuente de toda la pantalla, variable (pesos 100 a 900), con @font-face desde la carpeta pública"
```

- El segundo comando imprime la fila del activo (`"kind": "FONT"`, `"origin": "OFFICIAL"`, `"source": "INTER_4_1"`,
  `APPROVED` con `CHG-1062`, su `path` y su `sha256`), que va tal cual en `assets` de las anotaciones.
- El código del activo es `SBX-FONT-INTER` en todas las pantallas: es la misma fuente.
- Si el repo ya tiene los dos archivos con su sha256, `fetch` no hace falta y el PR no los vuelve a traer.
- **Si la fuente no está en el registro:** no se declara como activo. La escala la nombra en `family` con su respaldo
  (`system-ui, sans-serif`) y el cuerpo del PR lo dice en una línea `Fuente sin distribución oficial registrada:
  <familia>`, para que el owner decida si la agrega al registro.
- El CI exige la woff2 **y** su licencia, byte a byte las del registro; un `FONT` con otro origen no valida
  (`SPEC_ASSET_FONT_NOT_OFFICIAL`).

### 2.5 Derivar y comprobar

```bash
python3 -m pilot.ux.derive_spec --measurements /tmp/ux/<fixture>/measurements.json \
  --annotations /tmp/ux/<fixture>/annotations.json --ficha analysis/fixtures/<fixture> \
  --prototype /tmp/ux/<fixture>/clear --date <AAAA-MM-DD> --spec-version <n> \
  --ux-request "UX_REQUEST: <fixture>" --out /tmp/ux/<fixture>/visual_spec.json
python3 -m pilot.ux.visual_tests /tmp/ux/<fixture>/visual_spec.json > /dev/null
```

- **Al derivar**, el comando debe terminar en `VISUAL_SPEC_DRAFT_OK`, y para eso tienen que pasar tres comprobaciones:
  - la validación del formato;
  - la completitud frente a la ficha: tamaños de pantalla, temas, composición, escala, elementos, componentes y
    activos;
  - el control de fugas, que compara los textos libres de la especificación con los del prototipo.
- **Si derivar falla:** se corrigen las anotaciones o la sonda. Nunca se relaja el control.
- **Al generar las pruebas visibles**, el segundo comando debe generarlas sin error y sin pasar de 300 casos (CHG-1079; antes 200)
  (`VISUAL_TEST_TOO_MANY_CASES`). Si se pasa, se agrupan criterios en menos estados o temas (por ejemplo, la
  geometría del diálogo en un solo tema y solo los colores en el otro); nunca se quitan estados ni variantes. Si
  aun así no cabe, la rutina **no recorta**: deja la solicitud en `ux-blocked` con
  `UX_ROUTINE_BLOCKED:VISUAL_TEST_TOO_MANY_CASES:<casos>` y el owner decide el tope (CHG-1079).
- **Tiempo de la compuerta (CHG-1080):** una suite de hasta 300 casos con mutación cabe en la mitad del tope (150 s)
  aun con 11 ms por llamada al navegador, porque la compuerta mide cada caso y sus mutaciones en una sola llamada.
  Esa medida se hace sobre una página que tiene de verdad los elementos, estados y sesión de la suite
  (`pilot/ux/suite_page.py`), nunca sobre dos elementos simples. Un `setup` que espera un elemento debe hacerlo con
  `wait` o `pause` (como en CHG-1079): la compuerta corta cualquier espera con su tope y, si la corrida entera no
  termina, se detiene con `BROWSER_SUITE_STALLED:<caso>`.
- **Variantes en la especificación y en las pruebas (CHG-1079):** cada criterio de una variante lleva `"variant"`
  junto a su `state`; su caso se llama `ux-<ficha>-<pantalla>-<tema>-<estado>-<variante>-<elemento>` y usa el `setup`
  de su fila. En `components[].states[].variants` se listan las etiquetas de las variantes de ese estado
  (`{"state": "OPEN", "variants": ["PROFILE_MENU", "CONTEXT_DIALOG"]}`): cada una debe tener casos GATE
  (`VISUAL_SPEC_STATE_WITHOUT_GATE:<elemento>:OPEN.<VARIANTE>`). Una especificación sin variantes genera la misma
  suite que antes, byte a byte.
- **Completa (CHG-1077):** `visual_spec.completeness` también exige que cada estado de cada componente tenga casos
  GATE (`VISUAL_SPEC_STATE_WITHOUT_GATE`) y que cada REVIEW tenga su motivo (`VISUAL_SPEC_REVIEW_WITHOUT_REASON`).
  Mientras falte, la etapa UX de la T7 sigue esperando la especificación.
- **Antes del PR**, se revisa a mano que los criterios tengan sentido. Las tolerancias se ajustan solo en las
  anotaciones (`tolerance_px`), nunca en los valores medidos.

#### 2.5.1 Maquetas: capturas PNG del prototipo (CHG-1062)

Decisión del owner del 17/12/2026: la ficha guarda capturas del prototipo como referencia visual. El owner aceptó que
esto publica el diseño; el PR que las trae o las cambia entra solo con su etiqueta.

```bash
python3 -m pilot.ux.mockups capture --target /tmp/ux/<fixture>/clear --probe /tmp/ux/<fixture>/probe.json \
  --spec /tmp/ux/<fixture>/visual_spec.json --prototype-sha256 <content_sha256 de la ficha> \
  --out analysis/fixtures/<fixture>/mockups [--executable <Chromium fijado>] [--device-scale-factor 1]
```

- **Qué captura:** cada tamaño de pantalla y tema de la especificación (escritorio, tableta y móvil, claro y oscuro),
  en el estado inicial; y, si la especificación tiene un componente con estado `OPEN` (el diálogo de error), el
  mismo juego con el diálogo abierto, usando las acciones del estado de la sonda que mide ese elemento. Captura del
  tamaño de la ventana, sin animaciones, con las peticiones externas bloqueadas.
  **Variantes (CHG-1079):** además, una captura por tamaño de pantalla de cada variante, en el primer tema de la
  especificación (`desktop-light-variant-open-context-dialog.png`), con las acciones de la entrada de la sonda de ese
  estado y esa variante. Sus colores ya están en los criterios; la captura es la referencia de la composición.
- **`device_scale_factor`:** 1 por defecto (los PNG pesan la mitad que con 2). Queda anotado en el índice, y el CI
  comprueba que cada PNG mida exactamente la ventana por ese factor.
- **Índice:** `mockups/index.json` (`SBX_PROTOTYPE_MOCKUPS_V1`) lista cada PNG con su sha256, bytes, tamaño de
  pantalla, tema, estado y medidas, más la huella del prototipo. Los nombres los pone la herramienta
  (`desktop-light-default.png`, `desktop-light-dialog-open-errordialog.png`…), nunca los del prototipo.
- **Referencia en la especificación:** el comando imprime `{"index": …, "sha256": …}`. Eso va tal cual en la clave
  `mockups` de la especificación derivada, antes de generar `visual_tests.json` y de clasificar. Así, cualquier cambio de una captura
  cambia la especificación y Política C manda el PR al owner (`MAQUETAS`).
- **El CI** (`visual_tests --check-fichas`) rechaza un archivo que no esté en el índice, una entrada sin su archivo o
  con otro sha256 o tamaño, una captura que falte, una huella de prototipo vieja y unas maquetas que la
  especificación no referencie.
- **Nunca en `mockups/`:** HTML, CSS, fuentes, imágenes del prototipo ni textos como archivo. Solo los PNG que genera
  la herramienta y su índice.
- Si cambia el prototipo, se vuelven a capturar todas (la huella del índice deja de coincidir con la de la ficha).

### 2.6 PR en borrador

1. Rama `lf/ux/<fixture>` desde main. Solo estos archivos:
   - `analysis/fixtures/<fixture>/visual_spec.json`;
   - `analysis/fixtures/<fixture>/visual_tests.json` (CHG-1006), generado con
     `python3 -m pilot.ux.visual_tests analysis/fixtures/<fixture>/visual_spec.json --out analysis/fixtures/<fixture>/visual_tests.json`.
     Nunca se edita a mano: el CI (`visual_tests --check-fichas`) exige que sea exactamente lo que genera la
     especificación. Son las pruebas visibles que el lote FRONTEND de la pantalla ve y corre cuando la etapa es
     `ENFORCED`;
   - los archivos de los activos extraídos del prototipo (2.4, `"origin": "PROTOTYPE"`), en
     `frontend/public/brand/<marca>/`;
   - la fuente oficial y su licencia (2.4.1), en `frontend/public/fonts/<familia>-<versión>/`, solo si todavía no
     están en el repo;
   - las maquetas y su índice (2.5.1), en `analysis/fixtures/<fixture>/mockups/`.
   - **Nunca `SOURCE_PIN.json` (CHG-1053).** Su lista de archivos es cerrada: FixtureHost rechaza cualquier otra
     entrada con `SBX_SOURCE_PIN_INVALID` y se caen el análisis y CP3.3 (pasó en el primer ensayo, #1430). La
     especificación queda fijada por su propio sha256 en la huella de reanudación de la T7
     (`decision_packet.pin_sha256`).
   - Antes del PR, correr `python3 -m pilot.ux.visual_tests --check-fichas`: debe dar `VISUAL_TESTS_FICHAS_OK`.
2. `spec_version` es la anterior + 1 (1 si es la primera).
3. Clasificar con `pilot.ux.ux_policy.classify`:
   - `AUTO`: entra sin el owner (Política C, CHG-1008: la etiqueta y lanza el Train cuando el CI está verde).
   - `OWNER_REQUIRED`: la especificación trae una imagen o una fuente nueva (con su archivo en el PR), o trae o
     cambia las maquetas. El cuerpo del PR lo dice con las razones `ACTIVO_NUEVO:<tipo>:<código>` (con el origen,
     el sha256 y el uso de cada una) y `MAQUETAS` (con la lista del índice), y lo aprueba el owner con su etiqueta.
4. Cuerpo del PR:
   - una línea exacta `- Pedido: \`<req>\`` y otra `- Ficha: \`<fixture>\`` (Política C ata el PR al issue
     `ux-request` abierto de ese pedido con `ux_request.verify_issue`; sin ellas queda `UX_REQUEST_UNVERIFIED`);
   - el issue;
   - la huella del prototipo;
   - los requisitos visuales y cuántos criterios tiene cada uno;
   - qué requisitos cambiaron respecto de la versión anterior (`visual_spec.changed_requirements`): los que no
     cambiaron se reutilizan y los que cambiaron se reprograman.
5. Comentar el enlace en el issue y quitar `ux-working`. La solicitud queda abierta hasta que su especificación
   entra a main; la corrida siguiente la cierra al validarla (`UX_REQUEST_SATISFIED`, sección 0, CHG-1072).

## 3. Solicitud `ux-review`: revisión después de integrar el FRONTEND

1. Descifrar el prototipo (2.1) y medirlo con `--shots /tmp/ux/<fixture>/shots_proto`. Las capturas son privadas.
   **Fuente Figma (CHG-1082):** no se mide; la referencia de cada tamaño de pantalla, tema y estado es
   `figma_snapshot.review_crop(<PNG del marco>, <pantalla>)`, la parte de arriba del marco al tamaño de la ventana,
   en `/tmp/ux/<fixture>/shots_proto/<pantalla>_<tema>_<ESTADO>[.<VARIANTE>].png`.
2. Levantar el FRONTEND de main con el entorno del examinador y medirlo con una sonda de ganchos:
   - cada elemento → `[data-sbx-el="<código>"]`;
   - los mismos estados y variantes (CHG-1079: una entrada por variante, con su etiqueta), con las acciones sobre
     los ganchos;
   - `--shots /tmp/ux/<fixture>/shots_result`;
   - si la especificación tiene `precondition` (CHG-1079), `--precondition-from
     analysis/fixtures/<fixture>/visual_spec.json`: la página integrada se mide con la misma sesión ficticia que usa
     la compuerta. Nunca al medir el prototipo.
3. Comparar las capturas con `pilot.ux.ux_review.capture_diff`. Sale solo un número por tamaño de pantalla, tema y
   estado (o variante: `<pantalla>_<tema>_<ESTADO>.<VARIANTE>.png`). En el informe, la columna Estado de una variante
   dice `<ESTADO>.<VARIANTE>`.
4. `python3 -m pilot.ux.ux_review --spec … --measurements … --captures … --request <req> --task <task>
   --merge-sha <sha> --out /tmp/ux/review.json`.
5. Publicar **solo el informe de diferencias** (`review.md`) como comentario en el issue
   `UX_REVIEW: <fixture> (<req>)`, que abre T48 (`audit-request.yml`, CHG-1007) cuando el pedido cierra con libro
   visual. El H_REPORT ya lleva la sección "Revisión UX" con cada VR y la revisión pendiente.
   **Dejar el registro (CHG-1247):** lo que falte lo hereda el siguiente pedido de la pantalla, como los defectos de
   la auditoría. En un clon limpio de main:

   ```bash
   python3 -m pilot.ux.ux_review_record build --request <req> --review /tmp/ux/review.json
   python3 -m pilot.ux.ux_review_record check      # UX_REVIEW_RECORDS_OK
   ```

   Se publica en un PR en borrador desde la rama `lf/ux-review/<req>`, con un solo archivo
   (`pilot/ux/reviews/<req>.json`) y el enlace al issue de la revisión; el enlace del PR se comenta en ese issue. Se
   registra **también si no hay diferencias**: así se cierran las de la revisión anterior. Lo integra el owner con su
   etiqueta, como el informe de auditoría; la rutina nunca lo integra. Si `build` falla, comentar su código en el
   issue y dejarlo abierto con `ux-blocked`.
   Después, quitar `ux-working` y cerrar el issue (`gh issue close <n> --reason completed`): T48 nunca reabre una
   revisión ya hecha y el vigilante no avisa por un issue cerrado (CHG-1072).
6. Reparto con el auditor:
   - **El auditor** mira reglas, comportamiento y seguridad (`RULE:<código>`).
   - **La revisión UX** mira solo los requisitos visuales (`REQ-<pantalla>-VR-*`).
   - Ninguno repite los hallazgos del otro.

## 4. Limpiar y nunca

- **Al terminar**, con éxito o sin él: `rm -rf /tmp/ux /tmp/ux-queue.json`. No queda en el disco nada en claro.
- **Nunca:**
  - commitear la sonda, la medición, las capturas privadas de la medición o de la revisión, el prototipo ni partes
    de él (salvo el archivo de una imagen declarada, 2.4, y las maquetas que genera `pilot.ux.mockups`, 2.5.1);
  - commitear una fuente sacada del prototipo (solo la distribución oficial, 2.4.1);
  - tocar `SOURCE_PIN.json` de la ficha;
  - dejar un activo sin archivo;
  - pegar textos, selectores o rutas del prototipo en issues, PR o logs (los selectores pueden contener texto);
  - leer `pilot/holdouts/`;
  - tocar `pilot/prototypes/`, secretos o protecciones;
  - integrar sus propios PR.
- **Ante una duda de regla 3** (una imagen, una fuente, un texto), el PR va como `OWNER_REQUIRED` y se explica en el
  cuerpo.
