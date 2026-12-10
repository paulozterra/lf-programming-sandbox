# Inventario de brechas de las fichas (CHG-0920)

Generado con `python3 pilot/metrics/ficha_gaps_inventory.py --write` (control "ficha lista para programar", CHG-0915, vocabulario `SBX_FICHA_READINESS_VOCAB_V1`), en seco y sin corregir nada. Es para que el owner decida qué debe definir cada ficha; una brecha no bloquea ningún pedido. Lo que la ficha no define viaja como "no definido" al constructor y al examinador.

Total: **49** brechas.

| Ficha | Pantalla | Brechas |
|---|---|---|
| `analysis/fixtures/sbx_auth_login` | SBX-AUTH-LOGIN | 14 |
| `analysis/fixtures/sbx_b2b_login` | SBX-B2B-LOGIN | 7 |
| `analysis/fixtures/sbx_colab_list` | SBX-COLAB-LIST | 14 |
| `analysis/fixtures/sbx_rem_list` | SBX-REM-LIST | 14 |

## `analysis/fixtures/sbx_auth_login` (SBX-AUTH-LOGIN)

| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |
|---|---|---|---|---|
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado EMPTY | `ficha:visible_states/EMPTY` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado FIELD_ERROR | `ficha:visible_states/FIELD_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado GENERAL_ERROR | `ficha:visible_states/GENERAL_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado LOCKED | `ficha:visible_states/LOCKED` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado PROCESSING | `ficha:visible_states/PROCESSING` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado SUCCESS | `ficha:visible_states/SUCCESS` | — |
| `pantalla` | — | la lista de elementos que el usuario ve o toca | `ficha:elements` | — |
| `presentacion_error` | — | cómo se agrupan los errores (un bloque o varios) | `ficha:error_presentation/grouping` | SBX-R-ERR |
| `presentacion_error` | — | cómo se anuncia el error | `ficha:error_presentation/announce` | SBX-R-ERR |
| `presentacion_error` | — | qué error se muestra ante un código desconocido | `ficha:error_presentation/unknown_code_error` | SBX-R-ERR |
| `presentacion_error` | — | si el error mueve el foco | `ficha:error_presentation/focus` | SBX-R-ERR |
| `presentacion_error` | — | cuánto dura el bloque de error | `ficha:error_presentation/persistence` | SBX-R-ERR |
| `presentacion_error` | — | dónde va el bloque de error | `ficha:error_presentation/position` | SBX-R-ERR |
| `presentacion_error` | — | qué identificador se muestra como referencia | `ficha:error_presentation/reference_source` | SBX-R-ERR |

## `analysis/fixtures/sbx_b2b_login` (SBX-B2B-LOGIN)

| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |
|---|---|---|---|---|
| `SBX-B2B-EL-PASSWORD-VISIBILITY` | PASSWORD_VISIBILITY_ACTION | qué es (botón o enlace) y qué hace (interaccion.tipo) | `ficha:elements/SBX-B2B-EL-PASSWORD-VISIBILITY/interaction/kind` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado EMPTY | `ficha:visible_states/EMPTY` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado FIELD_ERROR | `ficha:visible_states/FIELD_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado GENERAL_ERROR | `ficha:visible_states/GENERAL_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado LOCKED | `ficha:visible_states/LOCKED` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado PROCESSING | `ficha:visible_states/PROCESSING` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado SUCCESS | `ficha:visible_states/SUCCESS` | — |

## `analysis/fixtures/sbx_colab_list` (SBX-COLAB-LIST)

| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |
|---|---|---|---|---|
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado EMPTY | `ficha:visible_states/EMPTY` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado FIELD_ERROR | `ficha:visible_states/FIELD_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado GENERAL_ERROR | `ficha:visible_states/GENERAL_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado LOCKED | `ficha:visible_states/LOCKED` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado PROCESSING | `ficha:visible_states/PROCESSING` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado SUCCESS | `ficha:visible_states/SUCCESS` | — |
| `pantalla` | — | la lista de elementos que el usuario ve o toca | `ficha:elements` | — |
| `presentacion_error` | — | cómo se agrupan los errores (un bloque o varios) | `ficha:error_presentation/grouping` | SBX-COLAB-R-ISOLATION, SBX-COLAB-R-SESSION-REQUIRED |
| `presentacion_error` | — | cómo se anuncia el error | `ficha:error_presentation/announce` | SBX-COLAB-R-ISOLATION, SBX-COLAB-R-SESSION-REQUIRED |
| `presentacion_error` | — | qué error se muestra ante un código desconocido | `ficha:error_presentation/unknown_code_error` | SBX-COLAB-R-ISOLATION, SBX-COLAB-R-SESSION-REQUIRED |
| `presentacion_error` | — | si el error mueve el foco | `ficha:error_presentation/focus` | SBX-COLAB-R-ISOLATION, SBX-COLAB-R-SESSION-REQUIRED |
| `presentacion_error` | — | cuánto dura el bloque de error | `ficha:error_presentation/persistence` | SBX-COLAB-R-ISOLATION, SBX-COLAB-R-SESSION-REQUIRED |
| `presentacion_error` | — | dónde va el bloque de error | `ficha:error_presentation/position` | SBX-COLAB-R-ISOLATION, SBX-COLAB-R-SESSION-REQUIRED |
| `presentacion_error` | — | qué identificador se muestra como referencia | `ficha:error_presentation/reference_source` | SBX-COLAB-R-ISOLATION, SBX-COLAB-R-SESSION-REQUIRED |

## `analysis/fixtures/sbx_rem_list` (SBX-REM-LIST)

| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |
|---|---|---|---|---|
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado EMPTY | `ficha:visible_states/EMPTY` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado FIELD_ERROR | `ficha:visible_states/FIELD_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado GENERAL_ERROR | `ficha:visible_states/GENERAL_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado LOCKED | `ficha:visible_states/LOCKED` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado PROCESSING | `ficha:visible_states/PROCESSING` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado SUCCESS | `ficha:visible_states/SUCCESS` | — |
| `pantalla` | — | la lista de elementos que el usuario ve o toca | `ficha:elements` | — |
| `presentacion_error` | — | cómo se agrupan los errores (un bloque o varios) | `ficha:error_presentation/grouping` | SBX-R-ERR, SBX-R-SESSION-REQUIRED |
| `presentacion_error` | — | cómo se anuncia el error | `ficha:error_presentation/announce` | SBX-R-ERR, SBX-R-SESSION-REQUIRED |
| `presentacion_error` | — | qué error se muestra ante un código desconocido | `ficha:error_presentation/unknown_code_error` | SBX-R-ERR, SBX-R-SESSION-REQUIRED |
| `presentacion_error` | — | si el error mueve el foco | `ficha:error_presentation/focus` | SBX-R-ERR, SBX-R-SESSION-REQUIRED |
| `presentacion_error` | — | cuánto dura el bloque de error | `ficha:error_presentation/persistence` | SBX-R-ERR, SBX-R-SESSION-REQUIRED |
| `presentacion_error` | — | dónde va el bloque de error | `ficha:error_presentation/position` | SBX-R-ERR, SBX-R-SESSION-REQUIRED |
| `presentacion_error` | — | qué identificador se muestra como referencia | `ficha:error_presentation/reference_source` | SBX-R-ERR, SBX-R-SESSION-REQUIRED |
