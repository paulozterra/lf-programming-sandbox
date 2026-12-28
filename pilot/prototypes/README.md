# Prototipos privados de pantalla (CHG-1000)

Aquí viven, **cifrados con age**, los prototipos privados de cada pantalla, como los exámenes en `pilot/holdouts/`.
Nunca hay nada en claro en esta carpeta: el CI (`pilot/ux/prototype_store.py verify`) la rechaza.

- `<fixture>.prototype.tar.age`: un tar de la carpeta del prototipo (`index.html` en su raíz, con sus estilos,
  scripts y activos), cifrado al destinatario público `recipient.txt` (formato `SBX_PROTOTYPE_BUNDLE_V1`).
- La ficha lleva solo la referencia y la huella, en `screen_contract.json → contract.visual.prototype`:
  `{"ref", "content_sha256", "ciphertext_sha256", "bundle"}`. `content_sha256` es la huella del árbol de archivos
  (ruta y sha256 de cada uno, en orden): no cambia al volver a empaquetar o cifrar el mismo prototipo.
- Quién escribe aquí: solo el coordinador o el owner, por PR humano (`prototype_store.py register`, con la carpeta
  en claro **fuera** del repo). Ningún PR de la ruta ni de un bot toca esta carpeta: Política C la prohíbe (CHG-1001); la regla del
  repo sobre `pilot/prototypes/**` la pone el owner.
- Quién descifra: solo la rutina UX, en su carpeta temporal privada, con la clave de su entorno privado
  (`PILOT_PROTOTYPE_AGE_KEY`). Ningún workflow de este repo público tiene esa clave.
- **CHG-1082 (decisión del owner del 28/12/2026): diseño de Figma por el navegador.** Una pantalla diseñada en Figma
  entra como instantánea `SBX_FIGMA_SNAPSHOT_V1`: los PNG exportados desde el navegador y un índice
  (`figma_snapshot.json`), armados fuera del repo con `python3 -m pilot.ux.figma_snapshot build` y registrados con
  `prototype_store.py register --bundle SBX_FIGMA_SNAPSHOT_V1`, por PR humano como hoy. Mismo archivo, misma clave y
  mismas comprobaciones; el bloque de la ficha lleva `"bundle": "SBX_FIGMA_SNAPSHOT_V1"`. Nunca entran en claro el
  enlace del archivo, los nombres de las capas ni las imágenes.

## Clave: una nueva, no la de los exámenes
La rutina UX tiene que descifrar prototipos y **no** debe poder leer exámenes (regla 4); el Worker y el examinador
usan la de los exámenes y no deben ver el prototipo. (CHG-1031: el examinador no necesita la clave de los exámenes:
publica sin `--identity` y la ida y vuelta la comprueba T40 con el secreto de GitHub; si su entorno la tiene, lo revisa
el owner, decisión P9 de `PROGRAMADOR_CLAUDE.md`. El programador Claude nunca la tiene.) Por eso es otro par de claves. Lo configura **solo el owner**:

1. `age-keygen -o prototipos.key` (age 1.4 genera por defecto la clave post-cuántica) en una máquina propia; guarda la
   clave privada fuera de este repo.
2. PR con la línea `age1pq1…` pública en `pilot/prototypes/recipient.txt` (hecho en CHG-1005).
3. La clave privada, solo en el entorno privado de la rutina UX (variable `PILOT_PROTOTYPE_AGE_KEY`). No va como
   secreto de GitHub Actions.
4. Protección de rama o regla del repo que exija revisión del owner en `pilot/prototypes/**`.

## Clave post-cuántica y `age` fijado (CHG-1005, decisión del owner del 16/12/2026)
- **Destinatario:** `recipient.txt` tiene una sola línea `age1pq1…`, una clave híbrida ML-KEM-768 + X25519.
  `prototype_store.py` la valida por su prefijo y por su codificación bech32 (alfabeto y suma de control), sin longitud
  fija.
- **Las claves clásicas `age1…` (X25519) se rechazan.** Los prototipos cifrados quedan para siempre en un repo
  público: cualquiera puede guardarlos hoy e intentar descifrarlos más adelante, y ese es el caso para el que existe
  la clave híbrida. Además, `age` 1.4 ya trata a las clásicas como heredadas. `verify` exige que cada prototipo
  guardado lleve solo estrofas `mlkem768x25519`.
- **`age` fijado:** **v1.3.2**, tarball
  `https://github.com/FiloSottile/age/releases/download/v1.3.2/age-v1.3.2-linux-amd64.tar.gz`, sha256
  `cbe24006683f8eb669266162894b9a522a1af52f2665fbc63a4bb032ed26ac10` (`pilot/ux/age_pin.json`). Es el mismo que ya
  fijan los workflows del CI y del Worker, y es compatible con las claves de `age` 1.4.0 en los dos sentidos
  (comprobado el 16/12/2026).
- **Versión mínima:** las claves `age1pq1…` necesitan `age` 1.3.0 o más nuevo. `register` y `decrypt` se detienen
  con `PROTOTYPE_AGE_TOO_OLD`, que dice la versión encontrada, la mínima y el tarball fijado con su sha256, antes de
  cifrar o descifrar. `python3 -m pilot.ux.prototype_store age-check` lo comprueba sin tocar nada.
- **La clave de los exámenes no cambia** (`pilot/holdouts/recipient.txt`, `PILOT_HOLDOUT_AGE_KEY`).
