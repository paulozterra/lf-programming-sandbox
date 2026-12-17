# Reutilizar lo que ya cumple aunque cambie la huella (CHG-1019)

**Decisión del owner (16/12/2026):** se busca una solución general, no una excepción para una regla.

Cuando cambia la huella de una regla (CHG-0978), pero lo que ya está en main cumple con el contenido nuevo, la ruta lo
demuestra y lo reutiliza en vez de pedir código nuevo. Si no lo puede demostrar, el lote sale como hoy.

**Estado:** SOMBRA. T7 calcula e informa qué lotes se evitarían; el plan, el recibo y el libro no cambian. Pasar a
OBLIGATORIO requiere el sí del owner después del ensayo.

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

## Modo sombra (este cambio)

- T7, solo para un pedido nuevo y antes de sus frenos (`_write_scope` y la etapa UX), imprime:
  - `T7_CONTENT_EQUIVALENCE:SHADOW:<regla>:<área>:VERIFICADA:<verificador>` o `…:NO_VERIFICADA:<motivo>`;
  - `T7_CONTENT_EQUIVALENCE:SHADOW:LOTE_EVITABLE:<lote>:<área>`;
  - `API_CALLS:T7_CONTENT_EQUIVALENCE:0`.
- No escribe ningún archivo del pedido y nunca detiene T7: un error se reduce a `…:SHADOW:ERROR:<tipo>`.
- `content_equivalence.apply` (el recibo como lo escribiría el modo obligatorio) y el estado del libro
  `CUBIERTA:REUSO_EQUIVALENCIA_DEMOSTRADA` existen, pero ningún recibo lleva esa evidencia: T7 no llama a `apply`.

## Modo obligatorio (propuesta; requiere el sí del owner)

1. **Recibo.**
   - Para un pedido nuevo, `write_assessment` aplica `apply`: la fila `VERIFICADA` pasa a `REUSE_AS_IS` con la
     evidencia `registered_rule_content_equivalent`, que incluye la diferencia, el verificador, las pruebas y el sha256
     de las migraciones.
   - El recibo suma la política `rule_equivalence: {version: SBX_RULE_EQUIVALENCE_V1}`. Un recibo guardado sin ella se
     reproduce como está (regla 8).
2. **Reproducciones sin base de datos (PG-06, integración automática).**
   - Se vuelve a comprobar lo que no necesita la base: la diferencia (git) y el sha256 de las migraciones del commit
     base.
   - El resultado de la base se toma del recibo guardado, como ya se hace con las otras políticas guardadas.
3. **Libro (CHG-0944/0937/0911).** La regla queda `CUBIERTA:REUSO_EQUIVALENCIA_DEMOSTRADA`, con el verificador, el
   merge y la huella nueva. En el cierre, al no tener lote, conserva ese estado. Ya está en el código y probado.
4. **Constancia.**
   - Cuando entra la PR de T7 del pedido (Policy C del registro), el escritor del registro anota en la entrada que
     cubría la regla: `equivalent_fingerprints: {regla: [{fingerprint, request, verifier, base_commit,
     migrations_sha256}]}`.
   - Los pedidos siguientes, con la misma huella nueva, reutilizan sin volver a abrir la base.
5. **Frenos.** Ninguno cambia. Si la regla tiene un hallazgo abierto, sale como hoy.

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
