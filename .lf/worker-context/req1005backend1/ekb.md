# Errores conocidos (EKB) para este lote

Consultado por la ruta antes de implementar (T56). Revisa cada uno: si tu cambio puede repetirlo, aplica la prevención y deja la validación como prueba.

## SALY-CREATIVE-CLOSURE-WITHOUT-MATERIAL-ARTIFACT-20261130-001 — Cierre TERMINADO con evidencia de imagen escrita por migración sin artefacto real
- Severidad: CRITICAL · Frecuencia: 1 · Categoría: QA_EVIDENCE
- Patrón: EVIDENCE_AUTHORED_NOT_OBSERVED
- Causa raíz: La skill creative_factory no tiene un ejecutor determinista: es un documento de 1074 líneas con versiones apiladas y contradictorias, y registra cada paso operativo por PR/Merge Train. El ejecutor confundió registrar evidencia con producir el artefacto.
- Prevención: RECORD_DELIVERY solo debe aceptar un artefacto observado (bytes subidos y hash recalculado por el sistema), nunca un SHA o artifact_ref escrito en una migración. Antes de reportar un cierre consultar saly.creative_closure_invalidations_v1.
- Validación: Readback: saly.creative_closure_invalidations_v1 con 2 filas (runs 21 y 22).

## LF-ROUTE-DEPENDENCIA-DECLARADA-AUSENTE — Un endpoint registrado por varios lotes rompe las dependencias declaradas
- Severidad: High · Frecuencia: 1 · Categoría: PLANNING
- Patrón: T7_BLOCKED DEPENDENCIA_DECLARADA_AUSENTE con el registro de implementaciones regenerado
- Causa raíz: La corroboración del proveedor no distinguía qué área implementa el endpoint
- Prevención: Corroborar un endpoint solo con su lote BACKEND atestiguado y, si no hay, con el índice de código
- Validación: Prueba sintética con el endpoint en tres áreas

## LF-ROUTE-GITHUB-READ-NO-RETRY — Lecturas de GitHub sin reintento bloquean la ruta ante fallos pasajeros
- Severidad: High · Frecuencia: 1 · Categoría: ROUTE_TOOL
- Patrón: REQUEST_STATE_UNRESOLVED (u otro código fail-closed) en Actions mientras la misma comprobación da OPEN en local o minutos después, sin causa en el log
- Causa raíz: Cada módulo hacía sus propias llamadas gh api con check=True, sin política de reintentos ni causa tipada; fail-closed sin resiliencia convierte cualquier ruido de la API en un bloqueo de la ruta
- Prevención: Hacer toda lectura de GitHub que decide el flujo con el lector compartido y resiliente (request_lifecycle.github_issue_api desde CHG-0724): reintentos acotados solo en lecturas, respetar Retry-After y X-RateLimit-Reset, topes que quepan en el timeout del job, fail-closed al agotar el tope y causa tipada en el log (REQUEST_STATE_UNRESOLVED:<CAUSA>) sin cuerpo ni credenciales. No añadir llamadas gh api ad hoc en componentes nuevos que decidan el flujo.
- Validación: pilot/orchestrator/test_m3_github_reader.py: gh, reloj y sleep falsos con 5xx, rate limit, límite secundario, timeout, 404 sin reintento y tope agotado; regresiones de los consumidores que aceptan el sufijo de causa

## SALY-CREATIVE-CLAIM-EXPIRED-PRODUCING-STRAND-20261129-001 — Claim vencido dejaba item PRODUCIENDO no reclamable
- Severidad: HIGH · Frecuencia: 1 · Categoría: QUEUE_RECOVERY
- Patrón: EXPIRED_LEASE_PRODUCING_ITEM_NOT_RECLAIMABLE
- Causa raíz: La transición PENDIENTE->PRODUCIENDO ocurría al reclamar, pero la ruta de recuperación no incluía PRODUCIENDO ligado al fencing token vencido.
- Prevención: Recuperar PRODUCIENDO únicamente cuando esté ligado al claim vencido o al último EXPIRED/LEASE_EXPIRED sin claim posterior; preservar historial; bloquear lease vigente, RUN EN_COLA/EJECUTANDO, RUN EXITOSO, review_only y dependencias no cumplidas.
- Validación: PG17 aislado: positivos equivalentes a pedidos 23 y 11; negativos RUN EXITOSO como item 26, lease vigente, sucesor 12 no reclamable, review_only y RUN activo; ACL anon/authenticated/service_role sin EXECUTE.

## DB-001 — Contrato de campos del handoff distinto al esquema real de la EKB
- Severidad: Medium · Frecuencia: 247 · Categoría: SQL
- Patrón: Una consulta, DML o diseño de carga usa tablas/columnas/constraints asumidos por memoria, handoff o descripción funcional antes de inspeccionar el catálogo real; PostgreSQL falla o el mapping queda incompleto.
- Causa raíz: R2_NO_VE: se ejecutaron lecturas o DML contra nombres/contratos recordados o funcionalmente descritos sin verificar primero el catálogo desplegado. Históricamente esto apareció en la EKB; la recurrencia Cliente confirma que la clase es transversal a cualquier schema existente.
- Prevención: Antes de consultar o escribir sobre un objeto existente, inspeccionar como mínimo tipo de objeto, columnas, tipos, nullability/defaults, identity, constraints e índices relevantes; si es view, resolver también su base. Documentar el mapping y no ejecutar lógica de negocio con nombres no observados.
[S30_20260906_IDENTITY] En schema-first de tablas existentes, column_default no basta para decidir si una columna acepta valores explícitos. Inspeccionar también is_identity e identity_generation; GENERATED ALWAYS debe omitirse del INSERT salvo una operación explícita y autorizada de override.
- Validación: RECURRENCIA CONTENIDA: lectura lf_knowledge_base asumió content_hash; PostgreSQL 42703. information_schema confirmó que no existe; se releyó usando evidence_pack/evidence_event_id/updated_at. Cero DML derivado del fallo.
RECURRENCIA CONTENIDA 2026-08-31: v_lf_operation_steps_with_contracts asumió status; PostgreSQL 42703. information_schema confirmó operation_status/contract_status; cero DML derivado del fallo.
RECURRENCIA 2026-08-31 LF-AUTOLEARN-RUN-20260831-015: intento de cierre GOVERNANCE_CLOSURE asumió envelope incompleto. Trigger private.fn_enforce_lf_event_type_contract_v2 exige operational-event/v2 con execution_id=created_by_execution_id, producer, purpose, acceptance_declared=false y occurred_at válido; transacciones fallidas no persistieron. Se inspeccionó función real antes del reintento causal.
[LF_AUTOLEARN_RUN19_20260831] Tres recurrencias SELECT-only contenidas antes de DML: (1) lf_operation_policy_bindings.active inexistente; catálogo confirmó binding_status. (2) lf_operation_step_judge_bindings.binding_status inexistente; catálogo confirmó status=ACTIVE_ENFORCEMENT. (3) v_lf_fuente_operativa.metadata inexistente; catálogo confirmó columnas reales. Las tres consultas abortaron sin escrituras; se introspectó information_schema antes de reintentar.
[RECURRENCIA_RUN20_20260831] SELECT de v_lf_fuente_operativa asumió columna nombre_activo; PostgreSQL 42703. information_schema confirmó nombre_canonico. Cero DML derivado del fallo; lectura corregida y Router/source readback completado antes de mutar.
[RECURRENCIA_RUN21_20260831] Dos SELECT-only 42703 contenidos antes de DML dependiente: se asumieron lf_error_knowledge.detalle y v_lf_fuente_operativa.version/metadata. Se introspectó information_schema y se corrigió a descripcion/causa_raiz/... y version_normalizada sin efectos parciales.
[RUN22_20260831] SELECT-only asumió finished_at en lf_operation_execution; catálogo confirmó completed_at. Cero DML derivado del fallo.
[RUN23_20260831_SCHEMA] Recurrencia

## TRAIN-MIGRATION-TEST-PATH-BRITTLE-015 — Train-renumbered SQL migration broke tests using hardcoded timestamped filenames
- Severidad: MEDIA · Frecuencia: 2 · Categoría: TRANSVERSAL_ENGINEERING
- Patrón: Renumbering a migration during Train sync silently invalidates tests and produces repeated FAIL even when the SQL is correct.
- Causa raíz: Tests coupled source location to a mutable Train-assigned timestamp rather than the stable semantic migration identifier.
- Prevención: In every migration test that must survive Train retimestamping, locate the migration by its stable semantic suffix in supabase/migrations and assert exactly one match. Never hardcode the 14-digit migration version in a test file unless version immutability itself is under test.
- Validación: PR #2598 initial CI FAILED because previous merged SQL filename changed; tests updated to stable suffix glob with unique-match assertion; subsequent test, classification, admission, and route checks succeeded. Train #38522418887 SUCCESS; ledger 20261014062911 and final event 20883 read back.
[VALIDACION_PR4847_RETSTAMP_20261128] Corrected HEAD [REDACTADO]: pg17-disposable SUCCESS, F1 integrated T01-T15 SUCCESS, independent HOST01/HOST02/AUTH-EXEC01 harness SUCCESS, PASE/classify/migration-source-parity SUCCESS.

## LF-NUCLEO-TANDA6-7-JUICIOS-Y-REINTENTO-V4-20261123-001 — Tanda 6: seis PASS y una DEVOLVER + revisión v4
- Severidad: MEDIUM · Frecuencia: 1 · Categoría: NUCLEO_REGLAS
- Patrón: NUCLEO_TANDA6_DEVOLUCION_VERSION_GOBERNADA
- Causa raíz: La descripción v3 presentaba requisitos como alternativas; el backend, las pruebas y la condición requieren todos. REG_TEC_009 borde de idempotencia pendiente de validación runtime de Paulo.
- Prevención: No promover REG_CHK_004 v4 sin otro juicio independiente. Validar en Paulo comportamiento real del borde exacto AUTH/IDEMPOTENCY_KEY_VALIDITY_MINUTES=5 y bindings de usuario, clave, sha y operación.
- Validación: PG17 BEGIN ROLLBACK, hash alterado negativo por 7 reglas, 6 AUTO, v3 DEVUELTA, v4 CANDIDATA no promovida, 17 regresiones y lector IG 14/14.

## LF-ROUTE-PEDIDO-T7-FALLIDO — Admisión T7 fallida
- Severidad: High · Frecuencia: 6 · Categoría: ENGINEERING_ORCHESTRATION
- Patrón: Bloqueo PEDIDO_T7_FALLIDO
- Causa raíz: La admisión no pudo producir un plan válido; el código específico requiere diagnóstico
- Prevención: Revisar evidencia de A9, reutilización y selección antes de reintentar
- Validación: Pruebas sintéticas T7 y CI exacto del plan

## SALY-CREATIVE-RESERVED-RUN-LEASE-EXPIRED-RETRY-20261129-001 — RUN reservado venció antes de transmisión y dejó claim activo vencido
- Severidad: HIGH · Frecuencia: 2 · Categoría: QUEUE_RECOVERY
- Patrón: STALE_RUN_PLUS_STALE_CLAIM_PLUS_UNUSED_RESERVATION
- Causa raíz: La admisión gobernada ocurrió, pero el render real no se completó dentro de la ventana congelada del RUN/claim.
- Prevención: Cerrar primero el RUN vencido con creative_run_expire_v1; después recuperar el claim por creative_queue_claim_by_id_v1 y admitir un intento nuevo con snapshot/prompt sellados. Nunca reutilizar token, RUN o reserva vencidos.
- Validación: Pedido 11: RUN 17 deadline vencido + claim 12 lease vencido + reserva 5 no transmitida -> RUN 17 FALLIDO/LEASE_EXPIRED -> claim 12 EXPIRED/LEASE_EXPIRED -> nuevo claim/RUN/wire con prompt_sha 17c975cc… intacto.
Recurrencia 2: RUN 18 / claim 13 / reserva 6 repitieron el patrón; RUN 18 terminó FALLIDO/LEASE_EXPIRED, claim 13 EXPIRED y reserva 6 permaneció RESERVED_NOT_DISPATCHED. Recuperación final: RUN 21 EXITOSO, claim 16 DONE, pedido 11 TERMINADO.

## IG-M101-SUPABASE-PUBLIC-DEFAULT-RPC-GRANTS-001 — Supabase public schema default EXECUTE grants must be explicitly revoked for new facades
- Severidad: HIGH · Frecuencia: 1 · Categoría: IG_SECURITY_FACADE
- Patrón: Schema-level default grants can silently expose a SECURITY INVOKER wrapper even when its runtime authority is intended to remain restricted.
- Causa raíz: postgres pg_default_acl for public functions grants EXECUTE directly to anon, authenticated and service_role. Revoking PUBLIC alone does not remove those explicit default privileges.
- Prevención: For each new public facade, query pg_default_acl first; REVOKE specifically from anon and authenticated, and service_role for owner-only dependencies. Verify has_function_privilege across roles in a ROLLBACK transaction, keep SECURITY INVOKER and reuse original function, then Git PR merge, exact migration ledger and DB readback. Do not add SECURITY DEFINER to bypass privilege errors.
- Validación: Initial source rollback failed M101_NEW_FACADE_PUBLIC_ROLE_EXPOSURE. Corrected in PR #2301 and verified: anon/authenticated EXECUTE=false on both new facades; service_role only worker_spec=true, currentness=false. Positive and negative router behavior parity in rollback, no residues. PR#2301 merged main [REDACTADO]; migration 20261012153000 exact Git blob [REDACTADO]. CP4 DONE, no production/runtime activation.

## IG-M107-G2B-TWO-BACKEND-EXECUTED-021 — M10.7 G2B dos sesiones reales: commit fuente y fence final del fixture
- Severidad: HIGH · Frecuencia: 1 · Categoría: GOVERNANCE
- Patrón: G2B_TWO_SESSION_COMMIT_AND_FINAL_LOCK_FIXTURE
- Causa raíz: Se carecía de Operation admitida de dos sesiones sobre el fixture; se reutilizó transporte confiable existente bajo modo fijo sin SQL/credenciales en el PR solicitante.
- Prevención: No declarar G2B global ni activar consumidores hasta comprobar cobertura transaccional de todos los writers de fuentes reales, paridades y rendimiento CP3; conservar currentness actual.
- Validación: PASS_FIXTURE_ONLY: run 38827928190, job 116739743662, 12/12, READ COMMITTED, write commit, TOCTOU lock, readback 0 filas, 21 triggers. NO equivale a G2B global PASS.

## IG-VALIDATOR-HANDOFF-PRODUCER-NOT-WIRED-001 — Validator Edge promotion blocked: verified Curator handoff producer not wired
- Severidad: HIGH · Frecuencia: 1 · Categoría: INPUT_GOVERNANCE_REFACTOR
- Patrón: -
- Causa raíz: Edge Curator v12 calls materialize but does not invoke fn_input_governance_curator_handoff_receipt_v1; no SQL producer references, and zero EVIDENCE_VERIFICATION receipts for input_governance_curator_handoff. New Validator requires receipt before first validation chunk.
- Prevención: Do not deploy the deadline Validator/Agent until an actual Curator→handoff receipt→EVIDENCE_VERIFIER VERIFIED→Validator consumer run is proven end-to-end with rollback and fail-closed negative cases. Repair producer at its canonical owner; do not bypass handoff or invent receipt. Preserve deployment backups and use selective sandbox verification.
- Validación: 2026-10-08: deployed Validator v15 and Agent v14 from GitHub, exact-source sandbox resume 8/8 PASS; preflight detected 0 verified handoff receipts and Curator v12 no producer call. Rolled back to original Edge code (Validator deployed v16, Agent deployed v15), verified exact backup parity and verify_jwt. RPC bridge PR #2002 reverted by PR #2004 and migration rollback applied. M8.8 remains 6/7 pending real post-deploy verification. [IG_M88_UPSTREAM_REPAIRED_20261008] PR #2005 merged [REDACTADO]; migration applied, canonical materialize readback producer/consumer guards true; rollback E2E 47/47 families, 5 continuations + COMPLETED sixth, VERIFIED handoff each, 0 residue. PR #2006 merged [REDACTADO]; service_role-only RPC adapters restored. Edge Agent v16 and Validator v17 deployed exact source with verify_jwt; anon HTTP 403. Authenticated Edge E2E and 30-day performance margin remain unproven, hence checkpoint CHUNK_MARGIN_READBACK PENDING.
