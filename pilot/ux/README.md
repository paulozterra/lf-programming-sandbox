# Etapa UX de la ruta (CHG-1000)

**Por qué existe.** En la prueba en vivo del login de Saly (req-1364), el comportamiento salió como pedía la ficha, pero
lo visual quedó lejos del prototipo. La ficha (`screen_contract.json → visual`) trae colores, tamaños y medidas
sueltas, pero no la composición, y el lote siguió la ficha.

**Decisión del owner (16/12/2026).**
- El revisor UX con IA es una **etapa de la ruta**: corre sola y solo cuando el pedido la necesita.
- El prototipo vive **cifrado en el repo**, como los exámenes.
- El PR de la especificación visual entra sin el owner, salvo que traiga imágenes o fuentes nuevas.

## Piezas de este cambio (paralelas a los cortes 2 y 3 del libro)

| Pieza | Archivo | Qué hace |
|---|---|---|
| Formato de la especificación | `visual_spec.py` | `SBX_VISUAL_SPEC_V1`: validación, seguridad pública (regla 3), completitud frente a la ficha, requisitos FRONTEND `REQ-<pantalla>-VR-*` con huella de contenido (`SBX_VISUAL_REQ_CONTENT_V1`), y requisitos cambiados o iguales |
| Prototipo cifrado | `prototype_store.py`, `pilot/prototypes/` | `SBX_PROTOTYPE_BUNDLE_V1`: tar determinista cifrado con age a una clave **propia**; la ficha lleva solo `ref`, `content_sha256` (huella del árbol) y `ciphertext_sha256`; `verify` (CI, sin clave) y `decrypt` (solo la rutina, fuera del repo) |
| Generador de pruebas visuales | `visual_tests.py` | Cada criterio `GATE` es un caso declarativo de `playwright_gate.py` (CSS exacto; caja con tolerancia; tamaño de pantalla; tema). Los criterios `REVIEW` van a la revisión posterior |
| Gate visible | `pilot/worker_v08/playwright_gate.py` | Claves opcionales `color_scheme` y `box.x`/`box.y`; mutación de tamaño con `flex-shrink` fijo. Un caso sin ellas se comprueba igual que antes |
| Regla de aplicación | `ux_request.py`, `ux_stage_v1.json` | Decide `LEGACY`, `NOT_APPLICABLE`, `SATISFIED` o `REQUIRED`, más el issue `UX_REQUEST: <ficha>`. Modo `SHADOW`: informa, no pausa |
| PR de la rutina | `ux_policy.py` | Rama `lf/ux/<ficha>`, solo `visual_spec.json` y su entrada de `SOURCE_PIN`; integración `AUTO` u `OWNER_REQUIRED` (activo nuevo) |
| Rutina UX | `RUTINA_UX.md`, `measure.py`, `derive_spec.py` | Descifra, mide en Chromium (3 tamaños × 2 temas × estados), deriva, controla fugas y abre el PR |
| Revisión posterior | `ux_review.py` | Compara todos los criterios y las capturas (privadas) y publica solo el informe de diferencias |
| Ensayo sintético | `synthetic_rehearsal.py`, `fixtures/synthetic_saly_login/` | De punta a punta con páginas sintéticas y clave desechable |

**Nada de la ruta llama todavía a `pilot/ux`.** T7, A9, el libro, `generate_chain`, el H_REPORT y el cierre se conectan
después, sobre el main que traiga los cortes 2 y 3, con un PR por pieza y en el orden de la cadena (mapa abajo).

## La clave del prototipo

Propuesta: **una clave nueva**, no la de los exámenes.
- La rutina UX debe descifrar prototipos y no debe poder leer exámenes (regla 4).
- El Worker y el examinador, que tienen la clave de los exámenes, no deben ver el prototipo.
- La clave privada vive solo en el entorno privado de la rutina UX, nunca en GitHub Actions: ningún workflow de este
  repo público descifra prototipos.

Lo configura el owner (ver `pilot/prototypes/README.md`):
1. el par de claves;
2. `recipient.txt`;
3. la variable del entorno de la rutina;
4. una regla del repo sobre `pilot/prototypes/**`.

Política C prohíbe `pilot/prototypes/` a los PR de bot desde CHG-1001 (aprobado por el owner el 16/12/2026).

## Mapa de piezas

Columnas: de qué depende (hacia atrás), quién la consume (hacia adelante), qué cambia, cómo se reconecta, y la prueba o
el ensayo que lo demuestra. "Ahora" es este PR; "Después" es un PR posterior, sobre el main con los cortes 2 y 3.

| # | Pieza | De qué depende | Quién la consume | Qué cambia | Cómo se reconecta | Prueba o ensayo |
|---|---|---|---|---|---|---|
| 1 | Prototipo cifrado (`pilot/prototypes/`, `prototype_store`) | age; `recipient.txt` (owner); `visual.prototype` de la ficha | rutina UX; `ux_request` (huella); CI (`verify`) | **Ahora**: pieza nueva | No desconecta nada. Mientras no haya `recipient.txt`, `register` frena con `PROTOTYPE_RECIPIENT_NOT_CONFIGURED` | `test_register_verify_decrypt_roundtrip`, `test_unsafe_bundles_are_refused`, `test_live_store_holds_nothing_in_clear`; ensayo sintético, paso 1 |
| 2 | Política C (`auto_integrate.is_prohibited`) y protecciones | prefijos prohibidos | `auto-integrate.yml` | **CHG-1001**: `is_prohibited` suma `pilot/prototypes/` (aprobado por el owner; huella nueva en `test_s2_r1`). **Owner**: la regla del repo sobre `pilot/prototypes/**`. **Después**: tipo de rama `ux` (`lf/ux/<ficha>`) con `ux_policy` y `ux_request.verify_issue`, como `exam` con `exam_policy`, en un PR propio con el sí del owner | Las ramas actuales no cambian | `test_ux_pr_paths`; en el PR de Política C, `test_forbidden_paths` con el prototipo y la huella nueva aprobada |
| 3 | Mecanismo age de exámenes, `exam_policy`, `PILOT_HOLDOUT_AGE_KEY` | `pilot/holdouts/recipient.txt` | Worker, T40, examinador | Ninguno: clave aparte | — | Archivos sin tocar |
| 4 | Formato `SBX_VISUAL_SPEC_V1` (`visual_spec`) | ficha (`context.elements`, `route`, `visual.prototype`) | readiness, A9, ledger, `visual_tests`, `ux_policy`, `ux_review` | **Ahora**: pieza nueva | — | `test_derived_spec_is_valid_complete_and_public_safe`, `test_invalid_or_unsafe_specs_are_rejected`, `test_completeness_gaps` |
| 5 | Ficha: A1–A9, `fixture_normalize`, `ficha_readiness`, `ficha_gaps_notice`, `SOURCE_PIN`, `source_manifest`, pruebas atadas a fichas (CHG-0969/0972) | archivos de la ficha fijados por sha256 | T7, `auto_integrate` (recalcula `ficha_gaps.json` y `analysis.json`) | **Después**: `visual_spec.json` es archivo nuevo de la ficha, listado en `SOURCE_PIN`. `ficha_readiness.gaps` suma `visual_spec.completeness`, que solo da huecos si la ficha declara prototipo; `ficha_gaps_notice` los publica | Una ficha sin prototipo da `[]`: mismo resultado que main | `test_every_ficha_on_main_is_out_of_scope_today`; regla 8 con los 18 pedidos en el PR de conexión |
| 6 | T7: `t7_entry`, `decision_packet`, `t7_pending_reconcile` | readiness, `ux_request.decide` | `t7-request.yml`, generated-t7 | **CHG-1002**: paso `_visual_stage` (`pilot/ux/t7_stage.py`) en un pedido nuevo, después de planificar y antes de las plantillas, con las áreas de los lotes del plan (la etapa entra solo con lote FRONTEND; sin él, un prototipo cambiado deja el aviso `PROTOTIPO_CAMBIO_SIN_LOTE_FRONTEND`). En `SHADOW`: líneas `T7_UX:`, informe y sigue; `ux_notice.py` abre la `UX_REQUEST` de la ficha o publica el aviso. En `ENFORCED`: alto PG-10 con la clase `ESPERANDO_ESPECIFICACION_VISUAL`; su `resume_pin` es la huella de la ficha (`SOURCE_PIN.json`), que cambia con el PR de la rutina, así que `decision_resume` no cambia | Mismo mecanismo de pausa que las decisiones de ficha (CHG-0951): `request_lifecycle` no gana estados; un pedido con análisis guardado no llega al paso | `test_chg1002_t7_ux_stage` (sombra, pausa y reanudación, sin lote FRONTEND, fallo de la etapa, avisos); regla 8: los 18 pedidos |
| 7 | `request_lifecycle` | `request_lifecycle_control.json` | Train, examinador, rutina UX | Ninguno | La rutina lo consulta antes de cada efecto (`RUTINA_UX.md` §1) | — |
| 8 | Vigilante (`request_stage_watchdog`, `request_failure_notify`, `PEDIDO_ESTANCADO`) | merges y corridas siguientes | owner | El vigilante de etapas solo mira que corra el workflow siguiente (T7 o CP3.6): un pedido en pausa por la etapa UX no se marca estancado. **CHG-1003**: `pilot/ux/ux_watchdog.py`, paso del barrido programado de `request-failure-watchdog.yml` (`continue-on-error`): una `UX_REQUEST` abierta más de `routine_silence_alert_hours` (6 h) sin `ux-working`, sin `ux-blocked` y sin PR `lf/ux/<ficha>` recibe `UX_RUTINA_SIN_RESPUESTA` una vez, igual que cada pedido abierto que nombra | Ninguna: el barrido de fallos y el vigilante de etapas no cambian | `test_chg1003_ux_watchdog` |
| 9 | `rule_fingerprint`, `reuse_assessment` (CHG-0978) | paquete A9, registro | T7, `implemented_registry`, PG-06 | Hoy `visual` (un objeto) no entra en ninguna huella: un cambio visual no reabre la reutilización. **CHG-1004** (`visual_ledger.py`): cada `REQ-…-VR-*` lleva `content_sha256` (`SBX_VISUAL_REQ_CONTENT_V1`) y se compara con `visual_fingerprints` del registro (lo escribe la integración, CHG-1007): igual → `REUSE_AS_IS`; cambiado → `EXTEND`; sin registro → `BUILD_NEW`. Un `modifica` con lote FRONTEND cambia algo visual solo si un VR no se reutiliza tal cual (o si falta la especificación). `rule_fingerprint` y `reuse_assessment` no cambian | Los recibos guardados no pasan por aquí (PG-06); sin `visual_fingerprints` en el registro, todo VR es `BUILD_NEW` | `test_requirements_and_content_fingerprints`, `test_chg1004_visual_ledger` |
| 10 | A9 `front_bindings`, `atomize`, `write_scope` (CHG-0971), `rule_ledger` y `rule_coverage` (CHG-0944, cortes 2 y 3) | `area_rules_v1.json`, `atomize_rules_v1.json`, `write_scope_v1.json` | plan de lotes, libro | **CHG-1004**: los VR son requisitos FRONTEND, pero no van dentro del análisis A1–A9 fijado ni de `rule_ledger` (una fila por regla de la ficha, y un VR no viene de una regla): van en un libro hermano, `visual_ledger` (`SBX_VISUAL_LEDGER_V1`), con los mismos estados (`CUBIERTA:LOTE`, `CUBIERTA:REUSO_HUELLA_IGUAL`, `PENDIENTE:SIN_LOTE`), dentro del informe de la etapa UX y en líneas `T7_VISUAL_LEDGER:`. El lote FRONTEND cubre todos los VR de su pantalla con su suite `ux-<ficha>.json` (CHG-1006). `atomize`, `write_scope`, `rule_ledger` y `rule_coverage` no cambian. **Hueco**: el lote FRONTEND solo escribe `page.tsx` y `lib/<módulo>.ts`; un criterio que exija CSS global, layout o un activo nuevo da `OBLIGACION_FUERA_DE_ALCANCE` (decide el owner) | — | En el PR de conexión, sobre los cortes 2 y 3 |
| 11 | `generate_chain`, suite visible, `playwright_gate`, `chromium_pin`, `task_pack_publication` (T18), precheck nativo, feedback visible, caracterización FRONTEND, `visible_contract` (CHG-0889) | ficha y paquete | lotes FRONTEND, Worker, examinador | **Ahora**: el gate acepta `color_scheme` y `box.x/y`, y fija `flex-shrink` en la mutación de tamaño. **CHG-1006**: la suite visual vive en la ficha (`analysis/fixtures/<ficha>/visual_tests.json`), la escribe el PR de la rutina junto a la especificación y el CI exige que sea exactamente lo que la especificación genera (`visual_tests --check-fichas`). No va en `frontend/visible-tests/`, cuyos casos corren en todo lote FRONTEND de cualquier pedido; tampoco la escribe el PR generado de T7, que Política C limita a `pilot/runs/<pedido>/`. Con la etapa `ENFORCED` y un pedido posterior al corte, `generate_chain` (`visual_lot.binding`) suma al lote FRONTEND de la pantalla la suite como contexto y el comando `frontend-visual-suite` (`playwright_gate.py --suite-file … --mutation-check`); el precheck nativo y el feedback visible corren los mismos comandos, y el id de cada caso dice tamaño de pantalla y tema. `visible_contract` no cambia (solo mira `frontend/visible-tests/`) | En `SHADOW` (hoy) y para pedidos anteriores al corte, `binding` da `None` y cada plantilla queda byte a byte igual; CP3.6 regenera los lotes pendientes con la misma respuesta. Con `ENFORCED` sin fecha de corte tampoco se agrega nada: el owner fija las dos cosas juntas | `test_playwright_gate` (actualizado), `test_gate_color_scheme_and_position_keys`, `test_existing_visible_suite_is_unchanged_by_the_new_keys`; ensayo sintético: 48/48 con mutaciones en la fiel, 151 fallos en la de la ficha vieja; CI `t5-browser-visible` con la suite real |
| 12 | `examiner_brief`, `publish_exam`, T40 | pruebas visibles, ficha | examinador | **No cambian en `SHADOW`**. Con `ENFORCED`, la plantilla FRONTEND trae `frontend-visual-suite` y el examinador la ve como un comando visible más: su referencia también debe cumplir lo visual. El examen oculto no cambia; examinar lo visual en él no se propone | — | — |
| 13 | CP3.5, Train, `implemented_registry` | parches verificados, plantilla registrada del lote | registro, PG-06, `visual_ledger` (CHG-1004) | **CHG-1007**: al integrar un lote FRONTEND (no de caracterización) que corrió `frontend-visual-suite`, la entrada del registro guarda `visual_fingerprints` (`REQ-…-VR-*` → `content_sha256`, leídos de `<ficha>/visual_spec.json` en el commit integrado), como `rule_fingerprints`. Sin esa compuerta (sombra, o cualquier lote de hoy) la entrada queda byte a byte igual | `visual_ledger.read_registry` ya leía la clave (CHG-1004): con ella, un VR igual se reutiliza y uno cambiado se reprograma | `test_registry_records_visual_fingerprints_only_for_gated_lots`, `test_registry_on_main_has_no_visual_fingerprints_yet` |
| 14 | H_REPORT y PG-11, CHAIN_COMPLETE, `request_finalize` | lotes integrados, ficha | cierre, auditoría | **CHG-1007**: CHAIN_COMPLETE guarda en `state.json` `visual_ledger` (`SBX_VISUAL_CLOSURE_V1`, junto a `rule_ledger`): una fila por VR (`CUBIERTA:LOTE_CON_PRUEBAS_VISUALES`, `SIN_COMPUERTA:SOMBRA`, `PENDIENTE:SIN_LOTE`) y la revisión UX `PENDIENTE` con el título de su issue. `pg37_evidence.render` suma la sección "Revisión UX"; `pg37_publish` y `request_finalize` la reproducen byte a byte. En sombra el cierre no espera la revisión; un libro visual inválido frena con `CHAIN_COMPLETE_VISUAL_LEDGER_UNRESOLVED` / `CP37_VISUAL_LEDGER_INVALID`. PG-11 no cambia: los VR no son reglas | Solo pedidos creados después de `closure_applies_to_requests_created_after` con ficha que declara prototipo; los demás conservan `state.json` y H_REPORT (PG-06). Obligatoria (que el cierre espere el veredicto): con el sí del owner, en otro cambio | `test_closure_ledger_states`, `test_closure_ledger_only_for_new_requests_with_a_prototype`, `test_no_request_on_main_gets_a_visual_ledger`, `test_state_and_h_report` |
| 15 | Auditoría (`audit-request`, auditor, `audit-publish`) | `build_input` (`RULE:<código>`) | hallazgos | **CHG-1007**: reparto escrito en `AUDITOR.md` §3.4 y RUTINA_UX §3. El auditor mira reglas, comportamiento y seguridad; la revisión UX, solo `REQ-…-VR-*`. `build_input` no manda los VR al auditor (sin cambios). T48 (`audit-request.yml`) abre además, una sola vez, el issue `UX_REVIEW: <ficha> (<pedido>)` con la etiqueta `ux-review` (la prepara el owner) para cada pedido cerrado con libro visual; el paso nunca hace fallar la solicitud de auditoría | Hoy ningún pedido tiene libro visual: `UX_REVIEW_NONE` | `test_review_request_opens_once`, `test_main_opens_no_review`, `test_auditor_does_not_see_visual_requirements` |
| 16 | `business_context` del Worker | ficha | constructor (GPT) | **Después**: el lote FRONTEND recibe también la especificación visual (derivada y pública) junto a `visual` | — | — |
| 17 | Productores fijados de PG-37 (`test_pg37_evidence`) | código de la ruta | reproducción | **Después**: `visual_spec.py` entra como productor fijado si PG-06 reproduce la decisión visual | — | — |

## Despliegue sin huecos

1. **Pedidos en curso.** `applies_to_requests_created_after` (`ux_stage_v1.json`) se fija en el PR que conecta T7:
   los pedidos anteriores dan `LEGACY` y siguen el flujo de hoy; sus recibos se reproducen igual (PG-06).
2. **Sombra.** `mode: SHADOW`: la etapa corre, mide e informa, y no pausa. Pasa a `ENFORCED` solo con el sí del
   owner, después del ensayo real.
3. **Ensayo real.** El login de Saly con su prototipo, que entrega el coordinador ya cifrado.
   - La especificación debe detectar lo que encontró la prueba en vivo.
   - Se llega hasta las plantillas y los briefs.
   - Hasta entonces, el ensayo sintético demuestra la cadena con páginas propias.
