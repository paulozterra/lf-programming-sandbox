# Auditor de la ruta — cómo atender un issue `audit-request`

Instructivo genérico (cualquier proyecto) para el auditor declarado en
`pilot/audit/projects/<proyecto>.json` (`audit.auditor`). El auditor **nunca** es
el constructor del pedido. Para `lf` el auditor es `CLAUDE_ROUTINE`: una tarea programada
de Claude (suscripción del owner) que cada 4 horas revisa si hay issues `audit-request`
abiertos y, si no hay, termina sin hacer nada. Una sesión que no puede ejecutar reproductores
(p. ej. un chat sin entorno) no sirve como auditor: sin ejecución no hay `CONFIRMED`. La skill se usa desde el repositorio de su dueño, en el
commit fijado: no se copia ni se modifica.

## 0. Preparar la copia del repositorio (Windows)
La auditoría compara bytes exactos con `base_commit`. En Windows, git convierte LF a CRLF al
extraer los archivos y todo parece cambiado (`SCAFFOLD_CHECKOUT_EOL_CONVERTED`). Antes de
auditar, en la copia del repo:
```
git config core.autocrlf false
git config core.eol lf
git rm -r --cached -q .
git reset --hard
```
`git status` debe quedar limpio. No modifica el contenido del repo.

## 1. Tomar el pedido
1. Elegir el issue abierto `audit-request` más antiguo que **no** tenga ya un PR
   abierto con la rama `audit-<pedido>`. Uno por corrida. No auditar un pedido cuyo
   informe ya está en main (`pilot/runs/<pedido>/audit/report.json`): T48 cierra su issue.
2. Del cuerpo del issue: pedido (`<!-- audit-request:<pedido> -->`), proyecto
   (título `[AUDIT][<proyecto>]`) y la entrada JSON.
3. Rama `audit-<pedido>` desde `main`. Guardar la entrada sin cambios en
   `pilot/runs/<pedido>/audit/audit_input_v2.json`.

## 2. Preparar la skill
```
python3 -m pilot.workflow_entrypoint pilot/audit/skill_pin.py --project <proyecto> --dest /tmp/audit-skill
```
Debe responder `SKILL_VERIFIED`. Si no, detenerse y comentar el error en el issue.
Leer `SKILL.md` de la skill y seguir sus **seis fases**.

## 3. Auditar (lo que solo puede hacer el auditor)
- Leer línea por línea los `entrypoints` y `read_scope` de la entrada en `base_commit`,
  y seguir a sus dependencias (servicios reutilizados, contratos, consumidores).
- **Una tarea por regla** (`RULE:<código>`): `VERIFIED` con evidencia y motivo
  `CUMPLE` / `CUMPLE parcial` / `INCUMPLE: ver <hallazgo>`; otro estado exige motivo.
  **Veredicto por regla (CHG-1127):** el motivo empieza exactamente con `CUMPLE:`, `CUMPLE parcial:`,
  `INCUMPLE:`, `DIFERIDA:` o `NO_EVALUADA:` (nada de "CUMPLE en…" ni "CUMPLE por…"). Un `INCUMPLE` o un
  `CUMPLE parcial` tiene al menos un hallazgo con `code` `RULE:<esa regla>` o lo cita en el motivo
  (`ver F-…`), o un riesgo aceptado del owner: lo que se cumple a medias sin hallazgo no vuelve a corrección.
  Un `CUMPLE` no tiene un `DEFECT` de su misma regla. `pilot/audit/rule_verdicts.py --request <pedido>`
  arma la tabla "Reglas cumplidas" (todas las reglas del libro, también las diferidas: veredicto, regla
  oficial y versión si la ficha la declara en `analysis/official_rule_refs/`, código leído, pruebas medidas,
  examen del lote, hallazgos y a quién vuelve: un `DEFECT` a Programación, un `GOVERNANCE_GAP` a Análisis y al
  equipo funcional). `validate_report.py` muestra los avisos en `rule_verdict_warnings`; con
  `--strict-rule-verdicts` son errores (apagado hasta ensayarlo con un pedido real, regla 8).
- Revisar también cómo Análisis asignó cada regla a los lotes (`lots.json`).
- **Foco: reglas no examinables (CHG-0911).** Si el resultado de un criterio lleva
  `FOCO_AUDITORIA:NO_EXAMINABLE:<motivo>`, el examen oculto del lote no la probó
  (el examinador la declaró no examinable: `REQUIERE_FALLA_INYECTADA`,
  `REQUIERE_CONFIGURACION_ALTERNATIVA`, `SOLO_NAVEGADOR_REAL` o `TIEMPO_REAL`). Esa regla
  se audita leyendo el código y, si se puede, con un reproductor que fuerce esa condición;
  ninguna prueba la cubrió antes. La lista sale del libro de reglas que CHAIN_COMPLETE guardó
  en `state.json` (`rule_ledger.audit_focus`) y aparece en el H_REPORT.
- **Foco: defectos heredados sin probar (CHG-1240).** Con el motivo
  `DEFECTO_HEREDADO_SIN_PROBAR:<pedido>:F-…`, el pedido cerró sin que un caso de su examen probara
  la corrección de ese defecto. Se repite el reproductor de su informe y se anota el resultado en
  `finding_verifications.json` (§3.5). La lista completa, con el estado de cada uno, está en
  `state.json` (`rule_ledger.inherited_defects`) y en el H_REPORT. En modo `ENFORCED` (el del recibo
  de T7) el pedido no cierra mientras quede alguno sin probar ni aceptar por el owner en
  `finding_closures.json`; en `SHADOW` solo se muestra. Un defecto nuevo o leve nunca impide cerrar.
- **Un hallazgo es `CONFIRMED` solo con un reproductor ejecutado** (prueba positiva
  que muestra el defecto y negativa de control). Sin ejecución: `HYPOTHESIS`.
  Medir lo que se pueda medir (tiempos, estados, textos), no suponerlo.
- Reproductores y sus salidas JSON en `pilot/runs/<pedido>/audit/evidence/`.
  Los códigos concretos del caso van en un JSON de argumentos, nunca en un `.py`
  bajo `pilot/` (guarda T2).
- Checklist EKB: solo códigos que existan en el EKB del proyecto (el CI lo comprueba
  en vivo); `NOT_APPLICABLE` con motivo.
- No ejecutar código ajeno sin leerlo, no usar credenciales, no tocar producción.

## 3.1 Fase de seguridad del pedido
Parte de la misma auditoría, con el mismo criterio de evidencia. **Alcance:** solo el código del
pedido: `entrypoints` y `read_scope` de `audit_input_v2.json` en `base_commit`, y lo que esos
archivos invocan cuando hace falta para juzgar un ítem (p. ej. el servicio que hashea la
contraseña). **Fuera de alcance:** la ruta (workflows, Train, tokens de la ruta, exámenes); eso
va en la revisión periódica `lf-security-review`.

Checklist mínimo: una tarea por ítem en `draft.json` → `tasks`, con estas claves. Cada tarea
`SEC:` lleva su propio `description` (el scaffold solo lo completa para las `RULE:`; sin él la
skill rechaza el informe):

| Tarea | Qué se revisa |
|---|---|
| `SEC:AUTH-LOCKOUT` | autenticación y bloqueo por intentos (umbral, ventana, desbloqueo, por cuenta y por origen) |
| `SEC:USER-ENUM` | enumeración de usuarios: mismo estado, texto y tiempo para cuenta inexistente y clave errada |
| `SEC:PASSWORD-HASH` | hash de contraseñas (algoritmo, sal, costo; nunca en claro ni en logs) |
| `SEC:SESSION-TOKENS` | sesiones y tokens: dónde se guardan (cookie `HttpOnly`/`Secure`/`SameSite`, storage), expiración e invalidación (logout, bloqueo) |
| `SEC:REDIRECTS` | redirecciones (`next`, `returnTo`): solo rutas internas, sin open redirect |
| `SEC:SQLI-INPUT` | inyección SQL (parámetros enlazados, sin concatenar) y validación de entrada |
| `SEC:XSS-HTML` | XSS y manejo de HTML en el frontend (`dangerouslySetInnerHTML`, `innerHTML`, URLs `javascript:`) |
| `SEC:CORS-HEADERS` | CORS (orígenes, credenciales) y cabeceras de seguridad que el pedido define o cambia |
| `SEC:ERROR-LEAK` | errores que filtren información (stack, SQL, existencia de cuentas, detalles internos) |
| `SEC:SECRETS-REAL-DATA` | secretos o datos reales en el diff del pedido (regla 3 de `CLAUDE.md`) |

- Estado: `VERIFIED` con evidencia y motivo `CUMPLE` / `CUMPLE parcial` / `INCUMPLE: ver <hallazgo>`;
  `NOT_APPLICABLE` con motivo cuando el pedido no toca ese ítem.
- **Hallazgos de seguridad:** id `F-SEC-<SLUG>`, `kind` `DEFECT`; `code` = `RULE:<código>` si una
  regla del pedido lo cubre, si no `SEC:<ítem>`; el texto de `defect` empieza con `[SEGURIDAD] `.
  Si el problema ya es un hallazgo de una regla, no se duplica: la tarea `SEC:` lo cita.
- `CONFIRMED` solo con reproductor ejecutado (positivo y negativo); si no, `HYPOTHESIS`.
  Reproductores solo contra el sandbox local (Postgres local, el servicio levantado en local,
  jsdom); nunca contra otro sistema. Las cargas útiles van en el JSON de argumentos (guarda T2).
- Formato: la taxonomía de la skill (`LF_DEEP_AUDIT_TAXONOMY_V1`) no tiene clase de seguridad y
  `kind` solo admite `DEFECT` / `OPTIMIZATION` / `GOVERNANCE_GAP`. Por eso los hallazgos se marcan
  con el prefijo `F-SEC-`, el `code` y la etiqueta `[SEGURIDAD]`; la skill no se modifica. Las
  tareas `SEC:` cuentan en la cobertura del informe igual que las `RULE:`.

## 3.2 Riesgos aceptados por el owner (CHG-0888)
El owner puede aceptar un hallazgo como riesgo conocido: una fila `"resolution": "ACCEPTED_RISK"` en
`pilot/registry/finding_closures.json` (esquema `T7_FINDING_CLOSURES_V2`), con `justification`, `reopen_if`
(la condición observable que lo reabre) y `review_by` (fecha de vencimiento). Mientras está vigente en la fecha del
commit de corte del pedido, T7 lo trata como cerrado y lo deja en `reuse_assessment.json`
(`finding_policy.accepted_risks`, con `status` `VIGENTE` o `VENCIDO`). Vencido, el hallazgo vuelve a contar como
abierto (`HALLAZGO_RIESGO_ACEPTADO_VENCIDO`).
- Si el pedido toca una regla con riesgo aceptado (en `finding_closures.json` en `base_commit`, o en
  `finding_policy.accepted_risks` del pedido), la tarea `RULE:<regla>` comprueba si se cumple `reopen_if`
  en el código del pedido y en lo que este invoca. La evidencia (cumple o no cumple) va en la tarea.
- Si `reopen_if` se cumple, abrir un **hallazgo nuevo con su propio id** (`code` `RULE:<regla>`, con su reproductor,
  como cualquier `CONFIRMED`), que cite el hallazgo aceptado. No se reutiliza el id aceptado ni se edita el registro
  de cierres: el hallazgo nuevo reabre la regla por sí solo en T7.
- Si no se cumple, la tarea lo dice (`CUMPLE` o `CUMPLE parcial`, con el riesgo aceptado citado); no se abre hallazgo.

## 3.3 Correcciones respaldadas por la ficha y `FICHA_BRECHA` (CHG-0917)
Una `correction` **nunca propone un comportamiento nuevo como si fuera requisito**. Cita en `expected.behavior`
(o en `correction.code`) la parte de la ficha que la respalda, con su ruta exacta `ficha:<ruta>` (por ejemplo
`ficha:errors/<código de error>/action_label`; las listas se recorren por su código), o la regla `RULE:<código>`.
Las rutas son las del control "ficha lista para programar" (CHG-0915); la sección "No definido en la ficha" del
brief y `pilot/runs/<pedido>/ficha_gaps.json` listan lo que la ficha no define.
- Si la corrección exige algo que la ficha **no define** (qué hace un botón, si es botón o enlace, qué referencia
  se muestra, qué error se usa ante un código desconocido, cómo se anuncia o cuánto dura un bloque), el hallazgo es
  una **`FICHA_BRECHA`**, no un defecto del código:
  - `id` `F-FICHA-<slug>`, `kind` `GOVERNANCE_GAP`, `code` `RULE:<regla>`;
  - `defect` empieza con `[FICHA_BRECHA] ` y cita la ruta `ficha:` que falta definir;
  - va al owner o a Análisis como brecha de la ficha. En T7 no reabre la obligación para Programación
    (`HALLAZGO_FICHA_BRECHA_NO_REABRE`). Cuando la ficha lo define, vuelve a ser una obligación examinable.
- Si el síntoma tiene respaldo en la ficha, se separa en dos hallazgos: un `DEFECT` con lo que la ficha respalda
  (por ejemplo, "la acción sugerida no es un control") y un `F-FICHA-…` con lo que no define (qué hace ese control).
- `validate_report.py` bloquea un `DEFECT` que cita una ruta anotada como brecha (`AUDIT_FINDING_FICHA_BRECHA:<id>`:
  hay que reclasificarlo) y un `F-FICHA-…` mal formado (`AUDIT_FINDING_FICHA_BRECHA_INVALID:<id>`).
- Un hallazgo ya publicado como `DEFECT` que en realidad es una brecha lo cierra **el owner** con una fila
  `"resolution": "FICHA_BRECHA"` en `pilot/registry/finding_closures.json` (esquema `T7_FINDING_CLOSURES_V3`:
  `fixture`, `ficha_path`, `justification`). Vale **mientras esa ruta siga siendo una brecha** de la ficha en el commit
  de corte del pedido; cuando la ficha la define, el hallazgo vuelve a contar (`HALLAZGO_FICHA_DEFINIDA_REABRE`).
  El auditor no edita ese registro.

## 3.3.1 Lo que falta quedó en un hallazgo posterior (CHG-1243)
Cuando una auditoría posterior confirma con otro hallazgo lo que le falta a uno anterior, **el owner** puede cerrar el
anterior con una fila `"resolution": "RECORDED_IN"` en `pilot/registry/finding_closures.json` (esquema
`T7_FINDING_CLOSURES_V4`: `recorded_in`, `justification`). No significa «corregido»: evita que el siguiente pedido
reciba el mismo defecto dos veces.
- Vale solo si `recorded_in` es un `DEFECT` `CONFIRMED` de un pedido **posterior**, de la **misma regla** y la misma
  área, en el commit de corte (`HALLAZGO_RECOGIDO_EN`). Si no, el anterior sigue abierto
  (`HALLAZGO_RECOGIDO_SIN_DESTINO_REABRE`).
- Si una auditoría de un pedido posterior al de `recorded_in` responde `SIGUE_ABIERTO` por el anterior, la fila deja de
  valer y el anterior vuelve a contar (`HALLAZGO_RECOGIDO_SIGUE_ABIERTO_REABRE`), aunque el otro se haya corregido.
- El hallazgo posterior sigue su propio camino: queda abierto hasta que se corrija o el owner lo cierre.
- El auditor no edita ese registro: si dos hallazgos se repiten, lo dice en su resumen.

## 3.4 Reparto con la revisión UX (CHG-1007)
Cuando la pantalla del pedido tiene prototipo, la rutina UX hace aparte una revisión después de integrar el FRONTEND
(issue `UX_REVIEW: <ficha> (<pedido>)`, sección "Revisión UX" del H_REPORT). El reparto es este:
- **El auditor** mira reglas, comportamiento y seguridad: los criterios `RULE:<código>` de su entrada.
- **La revisión UX** mira solo los requisitos visuales `<pantalla>-VR-*` (tamaños, estilos, composición, temas).
- El auditor no informa diferencias visuales contra el prototipo (no lo tiene ni lo ve), y la revisión UX no repite
  hallazgos de reglas. Si el auditor ve un problema visual que rompe una regla (por ejemplo, un botón que no se ve
  y por eso no se puede usar), lo informa como hallazgo de la regla.

## 3.5 Hallazgos heredados: corregidos o abiertos (CHG-1125)
Si el pedido heredó hallazgos abiertos (`pilot/runs/<pedido>/reuse_assessment.json` →
`finding_policy.open_defects`), el auditor dice de cada uno si quedó corregido. No responde los `F-UXREV-…`: son
diferencias que midió la revisión UX (3.4) y las cierra la siguiente revisión UX (CHG-1247). Escribe
`pilot/runs/<pedido>/audit/finding_verifications.json`:
```
{"schema_version": "LF_AUDIT_FINDING_VERIFICATIONS_V1", "request": "<pedido>",
 "verifications": [{"finding": "<pedido anterior>:F-…", "rule_code": "<regla>",
                    "verdict": "CORREGIDO" | "SIGUE_ABIERTO",
                    "task": "RULE:<regla>", "evidence_refs": ["EV-…"]}]}
```
- `CORREGIDO` solo si la tarea `RULE:<regla>` de este informe es `VERIFIED` con motivo `CUMPLE` (no
  `CUMPLE parcial`) y las evidencias citadas son de esa tarea; lo mismo que pide un `CONFIRMED`: medido,
  no supuesto. Si falta algo del defecto, `SIGUE_ABIERTO`; si lo que falta es otra parte de la regla, el punto
  siguiente.
- **Un defecto se cierra por separado (CHG-1237).** Si el defecto ya no se reproduce pero su regla sigue en
  `CUMPLE parcial:` o `INCUMPLE:` por otra causa, no se deja abierto: el archivo usa
  `"schema_version": "LF_AUDIT_FINDING_VERIFICATIONS_V2"` y esa fila `CORREGIDO` agrega dos campos:
  ```
  "defect_check": {"executed": true, "reproduced": false,
                   "evidence_ref": "pilot/runs/<pedido>/audit/evidence/<archivo>.json#/results/<n>",
                   "control_ref": "pilot/runs/<pedido>/audit/evidence/<archivo>.json#/results/<n>"},
  "rest_in": ["F-<hallazgo de este informe>", "<pedido anterior>:F-<heredado que sigue abierto>"]
  ```
  - `defect_check`: se repitió el reproductor de **ese** defecto sobre el código nuevo y no se reprodujo, con su
    control. Los archivos son capturas de las evidencias citadas en la fila.
  - `rest_in`: dónde queda anotado lo que le falta a la regla. Cada uno es un hallazgo `CONFIRMED` de la misma regla
    en este informe (`DEFECT` o `GOVERNANCE_GAP`), o un heredado de la misma regla que este archivo responde
    `SIGUE_ABIERTO`. Un `INCUMPLE` exige al menos un `DEFECT`. Todo hallazgo de la regla que el motivo cite va en la
    lista. Si lo que falta no tiene hallazgo, primero se escribe el hallazgo.
  - No sirve si queda parte del mismo defecto: entonces es `SIGUE_ABIERTO`.
- Solo hallazgos heredados por este pedido y de pedidos anteriores. `validate_report.py` rechaza lo demás
  (`AUDIT_FINDING_VERIFICATION_INVALID:<motivo>`).
- En T7, un `CORREGIDO` válido cierra el hallazgo sin fila del owner (`HALLAZGO_CERRADO_POR_AUDITORIA`);
  gana el veredicto del pedido más reciente. Una fila del owner en `finding_closures.json` sigue mandando.
- Al publicarse el informe, `audit-request.yml` prepara un issue `correccion-auditoria` por cada auditoría con
  defectos abiertos, con el enlace para abrir `modifica <ficha>`, y lo cierra cuando todos constan cerrados.
  El issue no arranca el pedido: lo abre el owner.

## 4. Armar y validar el informe
Escribir solo el juicio en `pilot/runs/<pedido>/audit/draft.json`
(`LF_ROUTE_AUDIT_DRAFT_V1`; ver `report_scaffold.py` y el ejemplo de `req-286`), más
`cohort_sample.json` con `{"rows": []}`. Luego:
```
python3 -m pilot.workflow_entrypoint pilot/audit/report_scaffold.py --skill-dir /tmp/audit-skill/<path> --audit-dir pilot/runs/<pedido>/audit
python3 /tmp/audit-skill/<path>/validators/validate_audit_v2.py pilot/runs/<pedido>/audit/report.json --repo-root .
python3 -m pilot.workflow_entrypoint pilot/audit/validate_report.py --project <proyecto> --skill-dir /tmp/audit-skill/<path> --report pilot/runs/<pedido>/audit/report.json
```
Las dos validaciones deben dar `PASS` / `AUDIT_REPORT_VALID`.

## 5. Entregar
- PR `[AUDIT][<proyecto>] <pedido>` con `audit_input_v2.json`, `draft.json`,
  `report.json`, `cohort_sample.json` y `evidence/`. Esperar el CI (incluye
  `audit-report`, que valida el EKB en vivo). Si pasa: etiqueta `ready-to-merge`.
- Comentar en el issue: enlace al PR y resumen en español
  `Alcance | Hallazgos (n, severidad) | Reglas cumplidas/parciales/incumplidas | Límites`.
  El bot agrega al PR la tabla "Reglas cumplidas" y al issue su resumen (CHG-1127).
- Al fusionarse el informe, `audit-request.yml` cierra el issue solo.

## 5.1 Publicar por el bot (`audit-publish.yml`) — en ensayo
**INERTE hasta el ensayo (CHG-0785):** se usa solo cuando el prompt de la tarea programada lo
indique; hasta entonces rige §5. El Train solo integra un PR de auditoría abierto por
`github-actions[bot]` (`require_audit_pr`), así que el auditor no abre el PR con su cuenta:
1. Sube la rama `audit-<pedido>` solo con archivos nuevos bajo `pilot/runs/<pedido>/audit/`
   y las dos validaciones de §4 en verde.
2. Despacha `audit-publish.yml` (`issue`, `request`, `hand_to_train`) con la API REST.
3. El workflow, con el código de main y la skill fijada, comprueba alcance, entrada idéntica a la
   del issue, issue abierto del bot, finalización del pedido (D22) y las dos validaciones; abre el
   PR como bot, despacha `ci.yml` y `audit-stage.yml` y, con `hand_to_train`, espera el CI, pone
   `ready-to-merge` y entrega al Train. Si algo no cuadra no publica y comenta el código en el issue.
4. El auditor no pone `ready-to-merge` ni abre PRs de auditoría con su cuenta.

## Límites
Modo `SHADOW`: el informe no bloquea el pedido ni autoriza efectos
(`promotion_authorized=false`). Las correcciones se proponen; se implementan en un
pedido nuevo (CHG-1125: el issue `correccion-auditoria` lo deja preparado, §3.5).
