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
  el archivo de una imagen o una fuente que la especificación declara y que no está ya en el repo (2.4). Va tal cual,
  en su PR, y ese PR lo integra solo el owner.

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
- **Tope:** como máximo 2 issues por corrida, el más antiguo primero.
- **Validar el issue:** antes de usarlo, con `pilot.ux.ux_request.verify_issue`. Tiene que estar abierto, ser de
  `github-actions[bot]` y traer las líneas `- Pedido:` y `- Ficha:`.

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
   `python3 pilot/orchestrator/request_lifecycle.py --request <req>`. Si devuelve `REQUEST_SUSPENDED`,
   `REQUEST_CLOSED` o `REQUEST_STATE_UNRESOLVED`, terminar sin publicar nada.
2. Poner `ux-working` y comentar "Rutina UX: derivando la especificación visual" (o "revisando el resultado").

## 2. Solicitud `ux-request`: derivar la especificación visual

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
     sin `approval_ref`, con su `path`, su `sha256` y su `usage`. Formatos: `png`, `jpg`, `jpeg`, `webp`, `avif` o
     `woff2`, hasta 2 MB; nunca SVG (puede llevar texto o código: se rasteriza a PNG). El nombre del archivo es propio,
     nunca el del prototipo.
  3. **Regla 3.** Un activo extraído entra solo con una excepción del owner en `CLAUDE.md` que lo cubra (por ejemplo,
     la del 17/12/2026 para la foto de fondo del login de Saly). Si no la hay, igual se extrae y se agrega, pero el
     cuerpo del PR lo dice en una línea `Regla 3: <código> sin excepción en CLAUDE.md`, para que el owner decida.
  - `fallback` es opcional: solo describe qué mostrar si el archivo no carga.
  - El CI (`visual_tests --check-fichas`, chequeo requerido) exige que cada archivo declarado esté con su sha256, y
    que ningún archivo de `frontend/public/` quede sin una ficha que lo declare.
- **`excluded_elements`:** los elementos que el prototipo no muestra, con su motivo.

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
- **Al generar las pruebas visibles**, el segundo comando debe generarlas sin error.
- **Antes del PR**, se revisa a mano que los criterios tengan sentido. Las tolerancias se ajustan solo en las
  anotaciones (`tolerance_px`), nunca en los valores medidos.

### 2.6 PR en borrador

1. Rama `lf/ux/<fixture>` desde main. Solo estos archivos:
   - `analysis/fixtures/<fixture>/visual_spec.json`;
   - `analysis/fixtures/<fixture>/visual_tests.json` (CHG-1006), generado con
     `python3 -m pilot.ux.visual_tests analysis/fixtures/<fixture>/visual_spec.json --out analysis/fixtures/<fixture>/visual_tests.json`.
     Nunca se edita a mano: el CI (`visual_tests --check-fichas`) exige que sea exactamente lo que genera la
     especificación. Son las pruebas visibles que el lote FRONTEND de la pantalla ve y corre cuando la etapa es
     `ENFORCED`;
   - los archivos de los activos extraídos del prototipo (2.4, `"origin": "PROTOTYPE"`), en
     `frontend/public/brand/<marca>/`.
   - **Nunca `SOURCE_PIN.json` (CHG-1053).** Su lista de archivos es cerrada: FixtureHost rechaza cualquier otra
     entrada con `SBX_SOURCE_PIN_INVALID` y se caen el análisis y CP3.3 (pasó en el primer ensayo, #1430). La
     especificación queda fijada por su propio sha256 en la huella de reanudación de la T7
     (`decision_packet.pin_sha256`).
   - Antes del PR, correr `python3 -m pilot.ux.visual_tests --check-fichas`: debe dar `VISUAL_TESTS_FICHAS_OK`.
2. `spec_version` es la anterior + 1 (1 si es la primera).
3. Clasificar con `pilot.ux.ux_policy.classify`:
   - `AUTO`: entra sin el owner (Política C, CHG-1008: la etiqueta y lanza el Train cuando el CI está verde).
   - `OWNER_REQUIRED`: la especificación trae una imagen o una fuente nueva (extraída, con su archivo en el PR). El
     cuerpo del PR lo dice con las razones `ACTIVO_NUEVO:<tipo>:<código>`, con el origen, el sha256 y el uso de cada
     una, y lo aprueba el owner con su etiqueta.
4. Cuerpo del PR:
   - una línea exacta `- Pedido: \`<req>\`` y otra `- Ficha: \`<fixture>\`` (Política C ata el PR al issue
     `ux-request` abierto de ese pedido con `ux_request.verify_issue`; sin ellas queda `UX_REQUEST_UNVERIFIED`);
   - el issue;
   - la huella del prototipo;
   - los requisitos visuales y cuántos criterios tiene cada uno;
   - qué requisitos cambiaron respecto de la versión anterior (`visual_spec.changed_requirements`): los que no
     cambiaron se reutilizan y los que cambiaron se reprograman.
5. Comentar el enlace en el issue y quitar `ux-working`.

## 3. Solicitud `ux-review`: revisión después de integrar el FRONTEND

1. Descifrar el prototipo (2.1) y medirlo con `--shots /tmp/ux/<fixture>/shots_proto`. Las capturas son privadas.
2. Levantar el FRONTEND de main con el entorno del examinador y medirlo con una sonda de ganchos:
   - cada elemento → `[data-sbx-el="<código>"]`;
   - los mismos estados, con las acciones sobre los ganchos;
   - `--shots /tmp/ux/<fixture>/shots_result`.
3. Comparar las capturas con `pilot.ux.ux_review.capture_diff`. Sale solo un número por tamaño de pantalla, tema y
   estado.
4. `python3 -m pilot.ux.ux_review --spec … --measurements … --captures … --request <req> --task <task>
   --merge-sha <sha> --out /tmp/ux/review.json`.
5. Publicar **solo el informe de diferencias** (`review.md`) como comentario en el issue
   `UX_REVIEW: <fixture> (<req>)`, que abre T48 (`audit-request.yml`, CHG-1007) cuando el pedido cierra con libro
   visual. El H_REPORT ya lleva la sección "Revisión UX" con cada VR y la revisión pendiente; lo que falte entra como
   insumo de la siguiente versión de la ficha (una nueva solicitud `ux-request`).
6. Reparto con el auditor:
   - **El auditor** mira reglas, comportamiento y seguridad (`RULE:<código>`).
   - **La revisión UX** mira solo los requisitos visuales (`REQ-<pantalla>-VR-*`).
   - Ninguno repite los hallazgos del otro.

## 4. Limpiar y nunca

- **Al terminar**, con éxito o sin él: `rm -rf /tmp/ux /tmp/ux-queue.json`. No queda en el disco nada en claro.
- **Nunca:**
  - commitear la sonda, la medición, las capturas, el prototipo ni partes de él (salvo el archivo de un activo
    declarado, 2.4);
  - tocar `SOURCE_PIN.json` de la ficha;
  - dejar un activo sin archivo;
  - pegar textos, selectores o rutas del prototipo en issues, PR o logs (los selectores pueden contener texto);
  - leer `pilot/holdouts/`;
  - tocar `pilot/prototypes/`, secretos o protecciones;
  - integrar sus propios PR.
- **Ante una duda de regla 3** (una imagen, una fuente, un texto), el PR va como `OWNER_REQUIRED` y se explica en el
  cuerpo.
