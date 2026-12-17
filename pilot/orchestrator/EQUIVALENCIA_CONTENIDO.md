# Reutilizar lo que ya cumple aunque cambie la huella (CHG-1019)

**Decisión del owner (16/12/2026):** se busca una solución general, no una excepción para una regla.

Cuando cambia la huella de una regla (CHG-0978), pero lo que ya está en main cumple con el contenido nuevo, la ruta lo
demuestra y lo reutiliza en vez de pedir código nuevo. Si no lo puede demostrar, el lote sale como hoy.

**Estado:** CHG-1019 lo dejó en SOMBRA. CHG-1020 trae el modo OBLIGATORIO: se activa al integrarse, con el sí del
owner después de la corrida de `route-rehearsal.yml`.

## El caso que lo motivó

El pedido `modifica SBX-SALY-LOGIN` con la ficha v6.4 (#1423, CHG-1051) planifica 6 lotes. Uno de ellos es el lote
DATA, que lleva solo `SBX-SALY-LOGIN-R-DATA-ACCOUNTS`.

- La huella DATA de esa regla cubre solo su `schema`. La registró el lote DATA de req-1306 (merge 54a34c8e, huella
  `322f9b5b…`).
- Al reconstruir ese contenido desde el `analysis.json` de req-1306 en su merge, se obtiene exactamente esa huella. La
  diferencia con la huella actual (`b416f06b…`) es **una sola hoja**: `/schema/seed[3]/password_hash_source` (la
  cuenta inactiva declara ahora la misma fuente de hash que las otras tres).
- La V3 siembra las cuatro cuentas con el mismo hash bcrypt de arranque. El esquema ya cumple, pero CHG-0795 pide una
  V4 nueva.

## Opciones evaluadas

| Opción | Qué haría | Por qué sí o por qué no |
|---|---|---|
| Extender la caracterización (CHG-0960/0709) como verificación | GPT escribe pruebas del comportamiento actual contra la regla nueva; si pasan, la regla queda reutilizada | No evita el costo: sigue siendo un lote de GPT con su intento, su examen y su T40. Solo existe para BACKEND (JUnit de endpoints) y FRONTEND (navegador); no cubre una semilla de base de datos. Queda como **verificador futuro**: una suite de caracterización **ya integrada** que pruebe la hoja que cambió serviría de evidencia, sin lote nuevo. |
| **Comprobación mecánica** (elegida) | Se calcula la diferencia exacta entre el contenido registrado y el nuevo. Un verificador del catálogo demuestra cada hoja contra el árbol de main | Determinista, sin GPT, cuesta segundos y no gasta intentos. Es general: la diferencia sale de la huella, que vale para cualquier área, y el catálogo crece verificador por verificador. Lo que ningún verificador demuestra sale como hoy. |
| Constancia en el registro de implementados | Se anota que la huella nueva es equivalente, con su evidencia, para que los pedidos siguientes no repitan la prueba | Sola no demuestra nada: necesita una prueba que la respalde. Se adopta como **complemento** en el modo obligatorio, para que los pedidos siguientes no vuelvan a abrir el lote. |

## El mecanismo

1. **Diferencia exacta.**
   - El contenido que implementó la entrada del registro se reconstruye desde el `analysis.json` del pedido que la
     implementó, en su commit de merge (`rule_fingerprint.content`).
   - Tiene que dar exactamente la huella registrada. Si no, no se demuestra nada: `DELTA_NO_REPRODUCIBLE` o
     `DELTA_SIN_HUELLA_REGISTRADA`.
   - La diferencia es la lista de hojas agregadas, retiradas o cambiadas.
2. **Un verificador para toda la diferencia.**
   - Un verificador la toma solo si todas las hojas están a su alcance, y tiene que demostrar cada una.
   - Si ningún verificador la toma, el resultado es `SIN_VERIFICADOR`.
   - Si una hoja no se demuestra, es `NO_VERIFICADA` con su motivo, y el lote sale como hoy.
3. **Catálogo v1: `DATA_SEED`.** Alcance DATA; todas las hojas bajo `/schema/seed`; la tabla y las columnas no cambian.
   - Las migraciones de main se aplican en orden Flyway sobre una base desechable del PostgreSQL que T7 ya levanta (el
     del selector, `SELECTOR_EXP_TEST_DSN`). Al terminar, la base se borra.
   - (a) Cada fila de la semilla nueva coincide con exactamente una fila de la tabla en las claves que son columnas.
   - (b) Una clave que no es columna (por ejemplo `password_hash_source`) y que una fila declara ahora se cumple como la
     cumplen sus pares: las filas que ya la declaraban con el mismo valor en el contenido registrado, que se verificó al
     registrarlo.
   - Toda columna cuyo valor es igual en todos los pares tiene que tener ese mismo valor en la fila nueva.
   - Sin pares, el resultado es `SIN_PARES`. Si se retira una clave, es `SEMILLA_CLAVE_RETIRADA`.
4. **Lotes evitables.** Un lote de implementación se evita si todos sus requisitos quedan `VERIFICADA`; con él se van
   sus lotes de caracterización.
   - Solo cuentan los requisitos que se reprograman por un cambio de contenido (evidencia
     `registered_rule_content_changed` o `schema_module`).
   - Un hallazgo abierto (`open_audit_finding`) nunca se evita.

## Modo sombra (CHG-1019)

- T7, solo para un pedido nuevo y antes de sus frenos (`_write_scope` y la etapa UX), imprime:
  - `T7_CONTENT_EQUIVALENCE:SHADOW:<regla>:<área>:VERIFICADA:<verificador>` o `…:NO_VERIFICADA:<motivo>`;
  - `T7_CONTENT_EQUIVALENCE:SHADOW:LOTE_EVITABLE:<lote>:<área>`;
  - `API_CALLS:T7_CONTENT_EQUIVALENCE:0`.
- No escribe ningún archivo del pedido y nunca detiene T7: un error se reduce a `…:SHADOW:ERROR:<tipo>`.

## Modo obligatorio (CHG-1020; se activa al integrar, con el sí del owner después del ensayo)

El modo vive en `pilot/orchestrator/content_equivalence_v1.json` (`"mode": "ENFORCED"` o `"SHADOW"`).

1. **Recibo de un pedido nuevo.**
   - `write_assessment` prueba ahora (con la base de datos) y aplica `apply`: la fila `VERIFICADA` pasa a
     `REUSE_AS_IS` con la evidencia `registered_rule_content_equivalent`. La evidencia lleva la diferencia, el
     verificador, las pruebas, la lista de migraciones y su sha256.
   - El recibo suma la política `rule_equivalence: {version, base_commit}`.
   - El lote cuyo único requisito queda reutilizado no se planifica. Con él se va su caracterización, y los lotes que
     dependían de él dejan de hacerlo.
   - T7 imprime `T7_CONTENT_EQUIVALENCE:ENFORCED:<regla>:<área>:<resultado>:<verificador|motivo>`,
     `…:ENFORCED:REUSADA:<requisito>:<área>` y `API_CALLS:T7_CONTENT_EQUIVALENCE:0`.
2. **Reproducciones (T7 sobre un recibo guardado, PG-06 `reproduce_sources`).**
   - Un recibo con la política se reproduce con **su propio veredicto, sin base de datos**: se vuelven a calcular por
     git las huellas registrada y actual, el merge, la diferencia y si el verificador la toma, y el sha256 de las
     migraciones en el `base_commit` de la política.
   - Cualquier diferencia es `REUTILIZACION_INDETERMINADA:EQUIVALENCIA_DRIFT` en T7 y `REUSE_SOURCE_REPLAY_DRIFT` en
     PG-06.
   - Un recibo sin la política (todos los de hoy) se reproduce como está, sea cual sea el modo.
   - PG-06 suma `content_equivalence.py` a los productores que exige iguales a los de la fuente, después de
     `reuse_assessment.py`.
3. **Libro (CHG-0944/0937/0911).** La regla queda `CUBIERTA:REUSO_EQUIVALENCIA_DEMOSTRADA`, con el verificador, el
   merge y la huella nueva. En el cierre, al no tener lote, conserva ese estado.
4. **Sin constancia en el registro (cambio frente a la propuesta).**
   - Cada pedido nuevo vuelve a demostrar contra el main de ese momento: cuesta segundos, ninguna llamada a la API, y es
     más fuerte que una constancia, porque una V4 posterior que rompa la semilla se detecta.
   - Por eso no se toca el registro de implementados ni la Policy C.
5. **Frenos.** Ninguno cambia. Un hallazgo abierto (`open_audit_finding`) nunca se reutiliza.
6. **Volver a sombra.** Un PR con `"mode": "SHADOW"` y su CHG:
   - los pedidos nuevos se planifican como hoy, solo con el informe en sombra;
   - los recibos ya escritos con la política se siguen reproduciendo con su veredicto;
   - un pedido ya planificado así conserva su plan. Si hiciera falta el lote, se pide con un pedido correctivo, que en
     sombra lo planifica como hoy.
   - Una configuración ilegible o inválida cuenta como SHADOW (`T7_CONTENT_EQUIVALENCE:CONFIG_INVALIDA:SHADOW`). Sin
     base de datos en T7, el resultado es `NO_VERIFICADA:EQUIVALENCIA_SIN_BASE` y el lote sale como hoy.

## Ensayo (local, PostgreSQL en el 5440, un caso a la vez)

- **Positivo** (`modifica SBX-SALY-LOGIN` sobre main + #1423):
  - En sombra: los mismos 6 lotes de hoy y `DATA-ACCOUNTS:DATA:VERIFICADA:DATA_SEED`. SOL-003 (DATA) es evitable.
  - En el modo obligatorio simulado (solo en el ensayo):
    - 5 lotes, con los mismos identificadores, requisitos, áreas y rutas de escritura;
    - las plantillas son iguales, salvo el número de tarea en `task_id`;
    - `depends_on` de SOL-002 y de su caracterización pierde SOL-003;
    - el libro da `CUBIERTA:REUSO_EQUIVALENCIA_DEMOSTRADA`.
- **Negativo** (la misma ficha, pero la cuenta inactiva con otro nombre en un árbol desechable: la V3 no lo cumple):
  - los 6 lotes de hoy;
  - DATA queda `NO_VERIFICADA:SEMILLA_FILA_NO_CUMPLE:3`;
  - la proyección BACKEND queda `NO_VERIFICADA:SIN_VERIFICADOR`;
  - ningún lote es evitable.
- **Regla 8** (los 18 pedidos como pedidos nuevos, con main+control frente a esta rama):
  - Coinciden el código de salida, la salida, los bloqueos y los archivos.
  - Los 1.639 lugares que difieren son exactamente los mismos que entre dos controles triviales: son huellas atadas al
    commit.
  - Los cuatro pedidos del login informan SOL-003 evitable; req-175, 180 y 186 informan `SBX-R-LOG:BACKEND:SIN_VERIFICADOR`.
