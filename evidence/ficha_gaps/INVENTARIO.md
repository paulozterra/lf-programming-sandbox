# Inventario de brechas de las fichas (CHG-0920)

Generado con `python3 pilot/metrics/ficha_gaps_inventory.py --write` (control "ficha lista para programar", CHG-0915, vocabulario `SBX_FICHA_READINESS_VOCAB_V1`), en seco y sin corregir nada. Es para que el owner decida qué debe definir cada ficha; una brecha no bloquea ningún pedido. Lo que la ficha no define viaja como "no definido" al constructor y al examinador.

Total: **83** brechas.

| Ficha | Pantalla | Brechas |
|---|---|---|
| `analysis/fixtures/sbx_auth_login` | SBX-AUTH-LOGIN | 14 |
| `analysis/fixtures/sbx_b2b_login` | SBX-B2B-LOGIN | 25 |
| `analysis/fixtures/sbx_colab_list` | SBX-COLAB-LIST | 15 |
| `analysis/fixtures/sbx_rem_list` | SBX-REM-LIST | 14 |
| `analysis/fixtures/sbx_saly_home` | SBX-SALY-HOME | 14 |
| `analysis/fixtures/sbx_saly_login` | SBX-SALY-LOGIN | 1 |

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
| `SBX-B2B-E-CREDENTIALS` | No pudimos iniciar sesión · Revisar datos | qué es la acción sugerida (botón o enlace) y qué hace | `ficha:errors/SBX-B2B-E-CREDENTIALS/action` | SBX-B2B-R-AUTH-GENERIC, SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE |
| `SBX-B2B-E-NETWORK` | Conexión interrumpida · Reintentar | qué es la acción sugerida (botón o enlace) y qué hace | `ficha:errors/SBX-B2B-E-NETWORK/action` | SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-AUTH-TIMEOUT, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE |
| `SBX-B2B-E-RATE` | Demasiadas solicitudes · Reintentar después | qué es la acción sugerida (botón o enlace) y qué hace | `ficha:errors/SBX-B2B-E-RATE/action` | SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE, SBX-B2B-R-RATE-LIMIT |
| `SBX-B2B-E-UNEXPECTED` | No pudimos completar la operación · Contactar soporte | qué es la acción sugerida (botón o enlace) y qué hace | `ficha:errors/SBX-B2B-E-UNEXPECTED/action` | SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE |
| `SBX-B2B-EL-PASSWORD-VISIBILITY` | PASSWORD_VISIBILITY_ACTION | qué es (botón o enlace) y qué hace | `ficha:elements/SBX-B2B-EL-PASSWORD-VISIBILITY/interaction` | — |
| `SBX-B2B-EL-PRIVACY` | LEGAL_LINK Política de privacidad | qué es (botón o enlace) y qué hace | `ficha:elements/SBX-B2B-EL-PRIVACY/interaction` | — |
| `SBX-B2B-EL-RECOVERY-LINK` | INLINE_LINK ¿Olvidaste tu contraseña? | qué es (botón o enlace) y qué hace | `ficha:elements/SBX-B2B-EL-RECOVERY-LINK/interaction` | — |
| `SBX-B2B-EL-SUBMIT` | PRIMARY_CTA Acceder | qué es (botón o enlace) y qué hace | `ficha:elements/SBX-B2B-EL-SUBMIT/interaction` | — |
| `SBX-B2B-EL-SUPPORT` | SUPPORT_LINK Contáctanos | qué es (botón o enlace) y qué hace | `ficha:elements/SBX-B2B-EL-SUPPORT/interaction` | — |
| `SBX-B2B-EL-TERMS` | LEGAL_LINK Términos y condiciones | qué es (botón o enlace) y qué hace | `ficha:elements/SBX-B2B-EL-TERMS/interaction` | — |
| `SBX-B2B-R-DATA-SESSIONS#logout_endpoint` | — | qué campos son obligatorios en el cuerpo o query, o si la petición no tiene ninguno de los dos | `ficha:rules/SBX-B2B-R-DATA-SESSIONS/config/logout_endpoint/request` | SBX-B2B-R-DATA-SESSIONS |
| `SBX-B2B-R-DATA-SESSIONS#session_endpoint` | — | qué campos son obligatorios en el cuerpo o query, o si la petición no tiene ninguno de los dos | `ficha:rules/SBX-B2B-R-DATA-SESSIONS/config/session_endpoint/request` | SBX-B2B-R-DATA-SESSIONS |
| `SBX-B2B-R-INT-EMAIL-LOGIN#root` | — | qué campos son obligatorios en el cuerpo o query, o si la petición no tiene ninguno de los dos | `ficha:rules/SBX-B2B-R-INT-EMAIL-LOGIN/config/request` | SBX-B2B-R-INT-EMAIL-LOGIN |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado EMPTY | `ficha:visible_states/EMPTY` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado FIELD_ERROR | `ficha:visible_states/FIELD_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado GENERAL_ERROR | `ficha:visible_states/GENERAL_ERROR` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado LOCKED | `ficha:visible_states/LOCKED` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado PROCESSING | `ficha:visible_states/PROCESSING` | — |
| `estados_visibles` | — | qué se ve y qué se anuncia en el estado SUCCESS | `ficha:visible_states/SUCCESS` | — |
| `presentacion_error` | — | cómo se agrupan los errores (un bloque o varios) | `ficha:error_presentation/grouping` | SBX-B2B-R-AUTH-GENERIC, SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-AUTH-TIMEOUT, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE, SBX-B2B-R-RATE-LIMIT |
| `presentacion_error` | — | cómo se anuncia el error | `ficha:error_presentation/announce` | SBX-B2B-R-AUTH-GENERIC, SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-AUTH-TIMEOUT, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE, SBX-B2B-R-RATE-LIMIT |
| `presentacion_error` | — | qué error se muestra ante un código desconocido | `ficha:error_presentation/unknown_code_error` | SBX-B2B-R-AUTH-GENERIC, SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-AUTH-TIMEOUT, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE, SBX-B2B-R-RATE-LIMIT |
| `presentacion_error` | — | si el error mueve el foco | `ficha:error_presentation/focus` | SBX-B2B-R-AUTH-GENERIC, SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-AUTH-TIMEOUT, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE, SBX-B2B-R-RATE-LIMIT |
| `presentacion_error` | — | cuánto dura el bloque de error | `ficha:error_presentation/persistence` | SBX-B2B-R-AUTH-GENERIC, SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-AUTH-TIMEOUT, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE, SBX-B2B-R-RATE-LIMIT |
| `presentacion_error` | — | qué identificador se muestra como referencia | `ficha:error_presentation/reference_source` | SBX-B2B-R-AUTH-GENERIC, SBX-B2B-R-AUTH-OUTCOMES, SBX-B2B-R-AUTH-TIMEOUT, SBX-B2B-R-ERROR-CODE, SBX-B2B-R-ERROR-SAFE-MESSAGE, SBX-B2B-R-ERROR-TRACE, SBX-B2B-R-RATE-LIMIT |

## `analysis/fixtures/sbx_colab_list` (SBX-COLAB-LIST)

| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |
|---|---|---|---|---|
| `SBX-COLAB-R-LIST-OWN-COMPANY#root` | — | qué campos son obligatorios en el cuerpo o query, o si la petición no tiene ninguno de los dos | `ficha:rules/SBX-COLAB-R-LIST-OWN-COMPANY/config/request` | SBX-COLAB-R-LIST-OWN-COMPANY |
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

## `analysis/fixtures/sbx_saly_home` (SBX-SALY-HOME)

| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |
|---|---|---|---|---|
| `SBX-SALY-HOME-EL-COMPANY-SELECTOR` | CONTEXT_SELECTOR Empresa | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-COMPANY-SELECTOR/role` | — |
| `SBX-SALY-HOME-EL-CORPORATION-SELECTOR` | CONTEXT_SELECTOR Corporación | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-CORPORATION-SELECTOR/role` | — |
| `SBX-SALY-HOME-EL-LAYOUT` | APP_SHELL | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-LAYOUT/role` | — |
| `SBX-SALY-HOME-EL-NAV-ADVANCES` | NAV_ITEM Gestión de adelantos | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-NAV-ADVANCES/role` | — |
| `SBX-SALY-HOME-EL-NAV-APPROVALS` | NAV_ITEM Autorizaciones | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-NAV-APPROVALS/role` | — |
| `SBX-SALY-HOME-EL-NAV-HOME` | NAV_ITEM Inicio | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-NAV-HOME/role` | — |
| `SBX-SALY-HOME-EL-NAV-PAYMENTS` | NAV_ITEM Pagos y conciliación | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-NAV-PAYMENTS/role` | — |
| `SBX-SALY-HOME-EL-NAV-PEOPLE` | NAV_ITEM Colaboradores | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-NAV-PEOPLE/role` | — |
| `SBX-SALY-HOME-EL-NAV-REPORTS` | NAV_ITEM Reportes | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-NAV-REPORTS/role` | — |
| `SBX-SALY-HOME-EL-PROFILE-DIALOG` | PROFILE_DIALOG Mi perfil | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-PROFILE-DIALOG/role` | — |
| `SBX-SALY-HOME-EL-RECENT-TABLE` | DATA_TABLE Operaciones recientes | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-RECENT-TABLE/role` | — |
| `SBX-SALY-HOME-EL-SIDEBAR` | NAV_CONTAINER ESPACIO DE TRABAJO | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-SIDEBAR/role` | — |
| `SBX-SALY-HOME-EL-THEME-SELECTOR` | THEME_SELECTOR Tema visual | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-HOME-EL-THEME-SELECTOR/role` | — |
| `SBX-SALY-HOME-R-LOGOUT#root` | — | qué campos son obligatorios en el cuerpo o query, o si la petición no tiene ninguno de los dos | `ficha:rules/SBX-SALY-HOME-R-LOGOUT/config/request` | SBX-SALY-HOME-R-LOGOUT |

## `analysis/fixtures/sbx_saly_login` (SBX-SALY-LOGIN)

| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |
|---|---|---|---|---|
| `SBX-SALY-LOGIN-EL-THEME-SELECTOR` | THEME_SELECTOR Apariencia | qué tipo de elemento es (su rol aún no está en el vocabulario) | `ficha:elements/SBX-SALY-LOGIN-EL-THEME-SELECTOR/role` | — |
