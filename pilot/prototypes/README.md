# Prototipos privados de pantalla (CHG-1000)

Aquí viven, **cifrados con age**, los prototipos privados de cada pantalla, como los exámenes en `pilot/holdouts/`.
Nunca hay nada en claro en esta carpeta: el CI (`pilot/ux/prototype_store.py verify`) la rechaza.

- `<fixture>.prototype.tar.age`: un tar de la carpeta del prototipo (`index.html` en su raíz, con sus estilos,
  scripts y activos), cifrado al destinatario público `recipient.txt` (formato `SBX_PROTOTYPE_BUNDLE_V1`).
- La ficha lleva solo la referencia y la huella, en `screen_contract.json → contract.visual.prototype`:
  `{"ref", "content_sha256", "ciphertext_sha256", "bundle"}`. `content_sha256` es la huella del árbol de archivos
  (ruta y sha256 de cada uno, en orden): no cambia al volver a empaquetar o cifrar el mismo prototipo.
- Quién escribe aquí: solo el coordinador o el owner, por PR humano (`prototype_store.py register`, con la carpeta
  en claro **fuera** del repo). Ningún PR de la ruta ni de un bot debe tocar esta carpeta: falta que el owner apruebe sumarla a los
  prefijos prohibidos de Política C (`auto_integrate.py` está fijado por huella con su aprobación) y la regla del repo.
- Quién descifra: solo la rutina UX, en su carpeta temporal privada, con la clave de su entorno privado
  (`PILOT_PROTOTYPE_AGE_KEY`). Ningún workflow de este repo público tiene esa clave.

## Clave: una nueva, no la de los exámenes
La rutina UX tiene que descifrar prototipos y **no** debe poder leer exámenes (regla 4); el Worker y el examinador
tienen la de los exámenes y no deben ver el prototipo. Por eso es otro par de claves. Lo configura **solo el owner**:

1. `age-keygen -o prototipos.key` en una máquina propia; guarda la clave privada fuera de este repo.
2. PR con la línea `age1…` pública en `pilot/prototypes/recipient.txt` (ver `recipient.txt.example`).
3. La clave privada, solo en el entorno privado de la rutina UX (variable `PILOT_PROTOTYPE_AGE_KEY`). No va como
   secreto de GitHub Actions.
4. Protección de rama o regla del repo que exija revisión del owner en `pilot/prototypes/**`.
