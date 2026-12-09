# Pruebas visibles frente al contrato nuevo (CHG-0889)

Las pruebas visibles protegidas (`frontend/visible-tests/*.json`) se reutilizan como regresión en cada lote FRONTEND.
Si un pedido cambia a propósito una medida de la pantalla (por ejemplo `sbx_auth_form_max_width` de 512 a 560 px),
un caso protegido que exige el valor viejo hace fallar todos los intentos del constructor. Así pasó en V2 (req-1005).
Este detector compara los casos con el contrato **antes** de que se abra el lote.

## Dónde corre
- En T7 (`t7_entry.py`), después de planificar los lotes, solo si el plan es nuevo (sin `lots.json` previo) y tiene un
  lote FRONTEND. También corre en el ensayo `t7-dry` de `route-rehearsal.yml`.
- El contrato es el del paquete A9 del pedido: la sección `visual`, la misma que llega al lote como `pantalla.json`.
- Un plan ya guardado se reproduce como antes, sin el detector.

## El registro de vínculos
`pilot/registry/visible_contract_bindings.json` (`LF_VISIBLE_CONTRACT_BINDINGS_V1`), aprobado por el owner en cada PR.
No vive en `frontend/visible-tests/`, porque el gate de Playwright carga como suite todo `*.json` de esa carpeta.

Por pantalla (`SBX-…`), el registro declara:
- `routes`: las rutas de la pantalla;
- `entries`: una fila por caso y propiedad (`css:<propiedad>` o `box:width|height`). Cada fila es de uno de estos dos tipos:
  - `source`: el vínculo con el contrato. Solo hay tres clases:
    - `REGION_TOKEN`: el token en `region` y `path` de la composición (por viewport o no). `derive` puede ser `PX`, el
      valor en px del token, o `MAX_PX`, que además acepta el tope `max_token` de una proporción. Se usa solo para
      propiedades `max-*`.
    - `ELEMENT_TYPOGRAPHY`: un campo (`size_px`, `weight`) del token tipográfico del elemento.
    - `ELEMENT_FILLS_REGION`: el ancho de la región, solo si el contrato declara el elemento con `align: STRETCH` en
      esa región y la región no tiene padding horizontal. Si no, el caso es no derivable.
  - `unbound`: el motivo por el que el caso o la propiedad no se puede vincular.

Una fila sin `source` ni `unbound`, con claves de más, duplicada, o que nombra un caso que ya no existe, da
`VISIBLE_CONTRACT_BINDINGS_INVALIDO`.

## Resultado
- **Contradicción:** T7 se detiene con `VISIBLE_TEST_CONTRADICTS_CONTRACT`. El log trae
  `VISIBLE_TEST_CONTRADICTS_CONTRACT:<caso>:<propiedad>:<exige>:<contrato>`, con el mismo viewport y la tolerancia del
  caso (`box.tolerance_px`; en `css` la comparación es exacta). No se abre ningún lote ni se consume ningún intento.
- **No derivable:** T7 se detiene con `VISIBLE_TEST_CONTRACT_UNDERIVABLE:<caso>` y el motivo, para que decida el owner.
  Pasa con una proporción sin tope, un valor calculado, un caso sin viewport cuando el token depende de él, o un
  porcentaje. Nunca se inventa un valor.
- **Sin vínculo:** filas `unbound` y casos de las rutas de la pantalla que el registro no lista (`NO_REGISTRADO`).
  Es un aviso que **no** bloquea.
- **Sin contradicciones ni avisos**, o una pantalla sin entrada en el registro: nada cambia y no se publica nada.

T7 deja el informe en `$LF_VISIBLE_CONTRACT_REPORT_DIR`. El paso "Publish visible-test/contract report" de
`t7-request.yml` lo comenta una vez en el issue del pedido, con bloqueo o sin él, usando el marcador
`LF_VISIBLE_CONTRACT:<pedido>:<base>`.

## Resolución gobernada
- **Contradicciones:**
  `python3 -m pilot.workflow_entrypoint pilot/orchestrator/visible_contract.py resolve --request-id <pedido>` cambia
  **solo** los casos en contradicción al valor del contrato. Conserva el id, agrega o completa `derived_from` con la
  cita de `pantalla.json` y el valor anterior, y no toca los casos compatibles ni borra ninguno. El cambio va en un PR
  de la ruta con su CHG. Lo integra el owner o la recuperación gobernada, nunca el constructor del pedido. Si un plan
  pendiente cita el hash de la suite (`characterization_ref.suite_sha256`), el mismo PR lo actualiza, como en
  CHG-0761. Después, T7 se vuelve a lanzar y el lote se abre normal.
- **No derivables:** decide el owner en el registro. Puede declarar la relación en la ficha, por ejemplo
  `align: STRETCH`, o pasar la fila a `unbound` con el motivo de su decisión.

## Pruebas visibles nuevas
Toda caracterización o prueba visible nueva que genere la ruta debe agregar su vínculo al registro en el PR que la
integra. Si no puede, queda en `unbound` con el motivo. El constructor de un lote de caracterización solo escribe su
archivo de suite (`lot_preflight`). Por eso, hasta que alguien la registre, el detector la lista sola como
`NO_REGISTRADO` en los avisos del pedido siguiente que toque la pantalla. Nunca es silenciosa.

## Límites
Solo cubre medidas que se pueden traducir a tokens del contrato: anchos, altos, `max-*`, radios, tamaños de letra en
px y pesos. Quedan fuera:
- los textos;
- el orden;
- los colores;
- las animaciones;
- el comportamiento;
- la existencia o el conteo de elementos;
- las relaciones que el contrato no declara (por ejemplo, un padding igual a la suma de un token y un ícono).

Esos casos van como `unbound`.
