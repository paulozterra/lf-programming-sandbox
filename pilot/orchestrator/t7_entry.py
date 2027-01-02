#!/usr/bin/env python3
"""T7 safe main-request admission, reusing the pinned A1-A9 / T1-T4 stages.

Refuses untyped semantic interpretation, reuse ambiguity and incomplete
catalogue formats. Never fabricates an oracle, selector or code rewrite.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import LEGACY_COMMANDS_PROJECT, active_project, storage_path, storage

import argparse
import contextlib
import importlib.util
import json
import os
import subprocess
from pathlib import Path
import re
import sys

from analysis.host.request_catalog import resolve, CatalogueBlocked
from analysis.host.run_a1_a9_fixture import run_f4
from pilot.orchestrator import atomize, plan_lots, generate_chain, intake
from pilot.orchestrator.reuse_assessment import (write_assessment, ReuseBlocked,
    stored_finding_policy, policy_product, stored_product_base, collect_findings, finding_areas, finding_policy,
    accepted_risk_notes,
    stored_schema_index, pending_data_registry, SCHEMA_INDEX_VERSION,
    stored_technical_profile, stored_rule_content, RULE_CONTENT_POLICY,
    stored_foreign_service, FOREIGN_SERVICE_POLICY,
    stored_reexamine, REEXAMINE_POLICY, stored_inherited,
    stored_correction_scope, CORRECTION_SCOPE_POLICY,
    stored_rule_equivalence)
from pilot.orchestrator.analysis_report import write as write_analysis_report, ReportBlocked

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SAFE = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


class EntryBlocked(ValueError):
    pass


def _product_at(chain, policy=None) -> dict:
    """CHG-1329: where collect_findings looks up the files of a product's
    findings: its main now, or the commit a stored policy recorded. {} for a
    request of this repository and for a policy that recorded none."""
    if chain is None:
        return {}
    if policy is None:
        return {"product_at": (chain.product, chain.tip)}
    pin = policy_product(policy)
    if pin is None:
        return {}
    from pilot.orchestrator.composite_lot import on_main
    on_main(chain.product, pin["commit"], chain.tip, "COMPOSITE_PRODUCT_NOT_ON_MAIN")
    return {"product_at": (chain.product, pin["commit"])}


def process(root: Path, slug: str, base_sha: str, *, chain=None) -> dict:
    if not SAFE.fullmatch(slug):
        raise EntryBlocked("PEDIDO_AMBIGUO")
    folder = storage_path("requests_root", root=root) / slug
    request = folder / "request.md"
    if folder.is_symlink() or request.is_symlink() or not request.is_file():
        raise EntryBlocked("PEDIDO_AMBIGUO")
    raw = request.read_bytes()
    code, source = resolve(root, raw)
    if source.resolve() != source.absolute() or source.is_symlink():
        raise EntryBlocked("PANTALLA_NO_EN_CATALOGO")
    pin = json.loads((source / "SOURCE_PIN.json").read_text("utf-8"))
    if pin.get("schema_version") not in ("SBX_FIXTURE_PIN_V1",
                                         "SOURCE_SCREEN_PIN_V1"):
        raise EntryBlocked("ANALISIS_FUENTE_NO_COMPATIBLE")
    # CHG-0788 (B): the open-finding policy is fixed once, at the request's
    # base commit, and stored in its reuse receipt. A receipt without one is
    # a legacy request and keeps its original decisions (no policy).
    present, stored_policy = stored_finding_policy(root, slug)
    collected = None
    if not present:
        collected = collect_findings(root, base_sha, slug, **_product_at(chain))
    elif stored_policy is not None:
        collected = collect_findings(root, stored_policy["cutoff_commit"], slug,
                                     **_product_at(chain, stored_policy))
    else:
        print("T7_FINDING_POLICY:LEGACY_RECEIPT_WITHOUT_POLICY", file=sys.stderr)
    # Owner decision 13/12/2026: pending ficha values stop a NEW request in
    # the analysis (REQUIRES_DECISION). A request with a stored analysis is a
    # historical receipt and is replayed byte for byte (rule 8).
    decision_gate = not (folder / "analysis.json").exists()
    if decision_gate:
        _DECISION_GATED.add(slug)
    # CHG-0951: a decision stop leaves the request folder as it found it.
    preexisting = {name for name in ("analysis.json", "state.json", "ficha_gaps.json")
                   if (folder / name).exists()}
    # CHG-0967: what the folder held before this run, so a write-scope stop
    # (after the lots are computed) leaves it as it found it.
    entries_before = {p.name for p in folder.iterdir()}
    try:
        # Only passed when there is an open DEFECT; A9 is identical without it.
        areas = finding_areas(collected)
        generated = run_f4(root, slug=slug, fixtures=source, decision_gate=decision_gate,
                           **({"finding_areas": areas} if areas else {}))
    except ValueError as exc:
        # A1/A2's typed semantic signals are pinned to their original text.
        # A different request cannot silently inherit the old classification.
        if "SBX_SEMANTIC_REQUEST" in str(exc):
            raise EntryBlocked("ANALISIS_SENALES_NO_DERIVABLES") from exc
        raise
    package = generated["package"]
    # CHG-0915: "ficha lista para programar", warning only, before any lot
    # or exam exists. A request admitted before (stored receipt) is replayed
    # untouched.
    if not present:
        _ficha_readiness(folder, slug, package, base_sha)
        _reserved_keys(package)
    if decision_gate:
        _decision_stop(folder, slug, package, source=source, root=root, base_sha=base_sha,
                       preexisting=preexisting)
    # Use the SHA-pinned screen inventory, not inferred request prose.
    from analysis.host.fixture_readback_host import FixtureHost
    pinned = FixtureHost(source).read_all(raw.decode("utf-8").strip())
    inventory = pinned.get("inventory.json", {})
    dependencies = inventory.get("dependencies")
    if not isinstance(dependencies, list):
        raise EntryBlocked("DEPENDENCIA_DECLARADA_AUSENTE")
    policy = None
    if collected is not None:
        rules = {r["rule_code"] for r in package.get("applicable_rules", [])}
        # CHG-0888: before the policy, so an expired accepted risk is
        # reported even when its reopened finding stops T7.
        for note in accepted_risk_notes(collected, rules):
            print("T7_FINDING_POLICY:" + note, file=sys.stderr)
        policy, notes = finding_policy(collected, rules)
        if stored_policy is not None and policy != stored_policy:
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_DRIFT")
        for note in notes:
            print("T7_FINDING_POLICY:" + note, file=sys.stderr)
    # CHG-0795: new requests get the schema index; a stored receipt without
    # it (planned before) is replayed with its original decisions.
    schema_present, stored_schema = stored_schema_index(root, slug)
    schema = ({"version": SCHEMA_INDEX_VERSION, "base_commit": base_sha}
              if not schema_present else stored_schema)
    if schema is None:
        print("T7_SCHEMA_INDEX:LEGACY_RECEIPT_WITHOUT_SCHEMA_INDEX", file=sys.stderr)
    else:
        _registry_notice(root)
    # D15 (point 1): a new request pins the technical profile it was analysed
    # with (path and sha256) in its reuse receipt, which the gate-less replays
    # (PG-06, the auto-integration content check) do not regenerate. A stored
    # receipt keeps what it pinned; a legacy one (no pin) is replayed as is.
    profile_present, profile = stored_technical_profile(root, slug)
    if not profile_present and decision_gate:
        profile = generated["source"].get("technical_profile")
        if profile is None:
            raise EntryBlocked("ANALISIS_DECISION_INCONSISTENTE")
    # CHG-0978 (owner decision 15/12/2026): a new request reuses a rule as is
    # only if its content is the one it had when implemented. A stored receipt
    # keeps what it recorded; a legacy one (no policy) is replayed as is.
    content_present, content = stored_rule_content(root, slug)
    if not content_present and decision_gate:
        content = dict(RULE_CONTENT_POLICY)
    # CHG-1020: in ENFORCED mode (content_equivalence_v1.json) a new request
    # reuses a rule whose new content main already meets. A stored receipt
    # keeps what it recorded (with the policy: its stored verdict; without
    # it: replayed as is), whatever the mode is now.
    from pilot.orchestrator import content_equivalence
    equivalence_mode, equivalence_problem = content_equivalence.mode()
    if equivalence_problem and decision_gate:
        print(f"T7_CONTENT_EQUIVALENCE:{equivalence_problem}:SHADOW", file=sys.stderr)
    equivalence_present, equivalence = stored_rule_equivalence(root, slug)
    if not equivalence_present and decision_gate and equivalence_mode == "ENFORCED" \
            and content is not None:
        equivalence = content_equivalence.policy(base_sha)
    # CHG-1111 (owner decision 21/12/2026): a new request reuses, read-only,
    # a service another screen already implements (contract, controller and
    # registry agree) and stops if its ficha declares it otherwise. A stored
    # receipt keeps what it recorded; one without the policy is replayed as is.
    foreign_present, foreign = stored_foreign_service(root, slug)
    if not foreign_present and decision_gate:
        foreign = dict(FOREIGN_SERVICE_POLICY)
    # CHG-1112 (owner decision 21/12/2026): in a new request, a rule reused as
    # is whose files a lot rewrites is examined again in that lot. A stored
    # receipt keeps what it recorded; one without the policy plans as before.
    reexamine_present, reexamine = stored_reexamine(root, slug)
    if not reexamine_present and decision_gate:
        reexamine = dict(REEXAMINE_POLICY)
    # CHG-1238 (owner decision 30/12/2026): a new request with inherited audit
    # defects records how they are treated (SHADOW: only reported). A stored
    # receipt keeps what it recorded; one without the policy is as before.
    inherited_present, inherited = stored_inherited(root, slug)
    if not inherited_present and decision_gate:
        from pilot.orchestrator import inherited_defects
        inherited = inherited_defects.new_policy(policy)
        problem = inherited_defects.mode()[1]
        if problem:
            print(f"T7_INHERITED_DEFECTS:{problem}:SHADOW", file=sys.stderr)
        if inherited is not None:
            print(f"T7_INHERITED_DEFECTS:{inherited['mode']}:"
                  + ",".join(d["finding"] for d in inherited_defects.audit_defects(policy)), file=sys.stderr)
    # CHG-1328 (owner decision 01/01/2027): in a new request with inherited audit
    # defects, a lot may also write the files the proposed correction names, if
    # the registry attributes them to the same rule and area. A stored receipt
    # keeps what it recorded; one without the policy is as before.
    scope_present, scope = stored_correction_scope(root, slug)
    if not scope_present and decision_gate and inherited is not None:
        scope = dict(CORRECTION_SCOPE_POLICY)
    # CHG-1330: the product's commit this plan stands on. {} for the sandbox.
    product_present, product = stored_product_base(root, slug)
    if not product_present and chain is not None:
        product = {"destination": chain.name, "commit": chain.tip}
    proofs = []
    reuse = write_assessment(root, slug, package,
                             declared_dependencies=dependencies,
                             finding_policy=policy, schema_index=schema,
                             technical_profile=profile, rule_content=content,
                             rule_equivalence=equivalence, equivalence_sink=proofs,
                             reexamine=reexamine, inherited=inherited,
                             correction_scope=scope,
                             **({"product": product} if product is not None else {}),
                             foreign_service=foreign)
    if decision_gate and equivalence is not None and proofs:
        for line in content_equivalence.enforced_lines(proofs[0]):
            print(line, file=sys.stderr)
    decisions = reuse["obligations"]
    if not decisions or len(decisions) != len(package.get("requirements", [])):
        raise EntryBlocked("REUTILIZACION_INDETERMINADA")
    if all(row["decision"] == "REUSE_AS_IS" for row in decisions):
        if decision_gate:
            # CHG-0975: nothing is built, so the versioned contract must already
            # say what the ficha declares; a difference stops the new request.
            _contract_halt(folder, slug, code, package, None, source=source, root=root,
                           base_sha=base_sha, entries_before=entries_before)
            # CHG-1002: no lot is planned, so the stage never stops this
            # request; it only reports (and notices a changed prototype).
            _visual_stage(folder, slug, code, package, None, raw, source=source, root=root,
                          base_sha=base_sha, entries_before=entries_before)
        write_analysis_report(root, slug, source)
        _shadow_rule_coverage(root, slug)
        return {"request": slug, "screen": code, "status": "REUSE_AS_IS",
                "obligations": len(decisions), "lots": 0}
    # Existing planning stages are reused verbatim. No fictional new area,
    # write scope, or implementation route is introduced in this adapter.
    atom = atomize.atomize(package, root, base_sha, run=slug,
                            reuse_assessment=reuse)
    target = folder / "atomized_inputs.json"
    content = intake.canonical(atom)
    if target.is_symlink() or (target.exists() and target.read_bytes() != content):
        raise EntryBlocked("ATOM_OUTPUT_DRIFT")
    if not target.exists():
        target.write_bytes(content)
    # Capture available, already-executed exact-main CI evidence, before
    # the existing plan is serialized. No historical CI dispatch or retry.
    # On replay use the existing sealed bytes, not a fresh API selection.
    baseline_context = None
    if (not (folder/"lots.json").exists() and re.fullmatch(r"req-[1-9][0-9]*",slug)
            and os.environ.get("GITHUB_REPOSITORY")==route_identity.ROUTE_REPO
            # CHG-1148: that evidence is of this repository's code, not of a product's.
            and active_project()==LEGACY_COMMANDS_PROJECT
            and (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))):
        from pilot.orchestrator.pg06_baseline import plan_capture,actions_archive
        from pilot.orchestrator.request_lifecycle import github_issue_api,RequestStateError
        try:
            baseline_context=plan_capture(root,slug,base_sha,api=github_issue_api,
                archive_reader=actions_archive,run_id=int(os.environ["GITHUB_RUN_ID"]),
                run_attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]))
        except (ValueError,KeyError,TypeError,OSError,RequestStateError,subprocess.SubprocessError):
            # Not a gate. Missing proof remains explicitly not attested.
            baseline_context=None
    planned_before = (folder / "lots.json").exists()
    lots = plan_lots.plan(root, slug, a7_original=generated["source"]["a7"],
                          baseline_context=baseline_context)
    if not planned_before and decision_gate:
        # CHG-1019 (SHADOW): which lots a proof that main already meets the
        # rule's new content would avoid. Only reported; the plan, the receipt
        # and the ledger stay as they are. Never stops T7. In ENFORCED mode
        # (CHG-1020) the receipt already reused them: nothing to report here.
        if equivalence is None:
            for line in content_equivalence.shadow(root, slug, package, lots):
                print(line, file=sys.stderr)
        # CHG-0967: an obligation of the ficha or the profile that no lot may
        # write stops a NEW request here, with the PG-10 packet, before any
        # template, exam or attempt exists. A stored plan is replayed as is.
        _write_scope(folder, slug, code, package, lots, source=source, root=root,
                     base_sha=base_sha, entries_before=entries_before)
        # CHG-1002: the UX stage, once the plan says which areas are built and
        # before any template, exam or attempt exists. In SHADOW it only
        # reports; in ENFORCED a screen with a prototype and no complete visual
        # spec waits here. A stored plan is replayed as is.
        _visual_stage(folder, slug, code, package, lots, raw, source=source, root=root,
                      base_sha=base_sha, entries_before=entries_before)
    if not planned_before:
        # CHG-0889: before any lot opens (and in T7 dry runs); a stored plan
        # is replayed as before.
        _visible_contract(root, slug, code, package, lots, base_sha)
    chain = generate_chain.generate(root, slug, lots)
    if not planned_before:
        lots, chain = _context_fit(root, slug, lots, chain, halt=dict(
            folder=folder, screen=code, package=package, source=source, base_sha=base_sha,
            entries_before=entries_before))
        _inherited_scope(root, slug, reuse, lots, chain, base_sha)
    write_analysis_report(root, slug, source)
    _shadow_rule_coverage(root, slug)
    return {"request": slug, "screen": code, "status": "LOTS_PLANNED",
            "lots": len(lots["lots"]), "tasks": len(chain["bindings"])}


def admit(root: Path, slug: str, base_sha: str, *, fetch=None) -> dict:
    """CHG-1148: ``process`` on the code the request is about. The sandbox's is
    ``root``, as always (no network). A request whose product lives in another
    repository is analysed and planned on a disposable tree with that product's
    main (remote_chain.plan_tree), under its configuration and with its name in
    the local selector; only what T7 writes for the request comes back."""
    from pilot.orchestrator.remote_chain import open_chain, plan_tree
    # CHG-1330: a stored receipt is replayed on the product's commit it records.
    _, base = stored_product_base(root, slug)
    with open_chain(root, slug, fetch=fetch, at=base) as chain, plan_tree(root, chain) as tree:
        if chain is not None:
            from pilot.orchestrator import selector_db
            with contextlib.redirect_stdout(sys.stderr):
                selector_db.seed_t1_patterns()
        return process(tree, slug, base_sha, **({} if chain is None else {"chain": chain}))


def _inherited_scope(root: Path, slug: str, reuse: dict, lots: dict, chain: dict, base_sha: str) -> None:
    """CHG-1241: with the plan final (after any split), the inherited defects
    whose proposed correction needs a file their lot may not write. Only
    reported, in both modes: nothing stops and no write scope changes."""
    from pilot.orchestrator import inherited_defects, inherited_scope_notice
    try:
        rows = inherited_defects.outside_scope(root, reuse, lots.get("lots"))
        lines = inherited_scope_notice.log_lines(rows)
    except Exception as exc:  # noqa: BLE001 - reported, the admission goes on
        rows, lines = [], ["T7_INHERITED_SCOPE:UNAVAILABLE:" + type(exc).__name__]
    for line in lines:
        print(line, file=sys.stderr)
    _summary(lines)
    inherited_scope_notice.write(slug, base_sha, rows, chain)


def _context_fit(root: Path, slug: str, lots: dict, chain: dict, *, halt: dict | None = None):
    """CHG-1046 (SHADOW): every lot of a NEW request measured with the CP3.4
    assembler (context_fit), once its templates exist. Only reported; a
    failure of the measure itself is one line. A stored plan is not measured.

    CHG-1047 (ENFORCED, a request created after the policy's cut): a lot that
    does not fit is split again here (context_fit.split_request), before any
    exam or attempt exists; the plan, its templates and its chain are written
    again with the parts. A lot that cannot be split so that every part fits
    reads the screen-wide material by exact reference if that fits (CHG-1049);
    otherwise it stops the request with the PG-10 packet (REPARTO_INSUFICIENTE:
    the owner decides). Returns the plan and chain T7 goes on with."""
    from pilot.orchestrator import context_fit, context_fit_notice
    base = (halt or {}).get("base_sha")
    try:
        mode = context_fit.effective_mode(root, slug)
    except Exception:  # noqa: BLE001 - an unreadable policy only reports, as before
        mode = context_fit.SHADOW
    try:
        rows = context_fit.t7_rows(root, slug, lots, chain)
    except Exception as exc:  # noqa: BLE001 - reported, never silent
        lines = ["T7_CONTEXT_FIT:UNAVAILABLE:" + type(exc).__name__, "API_CALLS:T7_CONTEXT_FIT:0"]
        for line in lines:
            print(line, file=sys.stderr)
        _summary(lines[:1])
        stops = halt is not None and mode == context_fit.ENFORCED
        context_fit_notice.write(slug, base, error=type(exc).__name__, stopped=stops)
        if stops:
            # ENFORCED: a plan whose lots were not measured does not go on.
            raise EntryBlocked("CONTEXTO_LOTE_INDETERMINADO") from exc
        return lots, chain
    lines = [context_fit.line("T7_CONTEXT_FIT", row) for row in rows.values()]
    lines.append("API_CALLS:T7_CONTEXT_FIT:0")
    for line in lines:
        print(line, file=sys.stderr)
    _summary([line for line in lines if not line.startswith("API_CALLS:")])
    # CHG-1236: a lot the dry run could not register is said on the request's
    # issue now, not when its exam blocks. Only a report; nothing stops here.
    # Only a split may stop the request: until it ends well, the report says so.
    splits = (halt is not None and mode == context_fit.ENFORCED
              and any(r.get("verdict") == context_fit.EXCEEDS for r in rows.values()))
    full = _visible_suite_room(root, lots)
    # A task name comes from the chain in both reports, also for these rows.
    context_fit_notice.write(slug, base, [*rows.values(), *full], plan=chain, stopped=splits)
    if not splits:
        return lots, chain
    result = context_fit.split_request(root, slug, lots, rows)
    for line in result["lines"]:
        print(line, file=sys.stderr)
    _summary([line for line in result["lines"] if not line.startswith(("API_CALLS:", "T7_CONTEXT_SPLIT:K"))])
    if result["insufficient"]:
        from pilot.orchestrator import write_scope
        _halt(halt["folder"], slug, halt["package"],
              write_scope.split_decisions(halt["screen"], result["insufficient"]),
              source=halt["source"], root=root, base_sha=halt["base_sha"],
              entries_before=halt["entries_before"])
    # The split numbers the tasks again: the report names them as in the final plan.
    context_fit_notice.write(slug, base, [*rows.values(), *_visible_suite_room(root, result["lots"], quiet=True)],
                             plan=result["plan"])
    return result["lots"], result["plan"]


def _visible_suite_room(root: Path, lots: dict, *, quiet: bool = False) -> list[dict]:
    """CHG-1246: the characterization lots whose fewest cases do not fit in the
    visible suite, for the early notice. Only reported; a failure is one line."""
    from pilot.orchestrator import visible_suite_room
    try:
        found = visible_suite_room.rows(root, lots)
        lines = [visible_suite_room.line(row) for row in found]
        full = visible_suite_room.notice_rows(found)
    except Exception as exc:  # noqa: BLE001 - reported, the admission goes on
        lines, full = ["T7_VISIBLE_SUITE:UNAVAILABLE:" + type(exc).__name__], []
    if not quiet:
        for line in lines:
            print(line, file=sys.stderr)
        _summary(lines)
    return full


def _visible_contract(root: Path, slug: str, screen: str, package: dict, lots: dict,
                      base_sha: str) -> None:
    """CHG-0889: a protected visible test that contradicts the new screen
    contract stops T7 before the FRONTEND lot opens (no attempt is spent).
    Unbound cases are a warning only. Nothing is read when the registry has
    no entry for the screen or the plan has no FRONTEND lot."""
    if not any(isinstance(lot, dict) and lot.get("area") == "FRONTEND"
               for lot in lots.get("lots", [])):
        return
    from pilot.orchestrator import visible_contract
    suite = generate_chain._visible_suite_root()
    if suite is None:
        return
    report = visible_contract.check(root, screen, package, suite)
    if not report:
        return
    lines = visible_contract.log_lines(report)
    # Warnings first, so the blocking lines stay at the end of the log.
    ordered = ([x for x in lines if x.startswith("VISIBLE_TEST_SIN_VINCULO:")]
               + [x for x in lines if not x.startswith("VISIBLE_TEST_SIN_VINCULO:")])
    for line in ordered:
        print("T7_VISIBLE_CONTRACT:" + line, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if ordered and summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("\n".join("- `" + line + "`" for line in ordered) + "\n")
        except OSError:
            pass
    visible_contract.write_report(slug, report, base_sha)
    code = visible_contract.blocking_code(report)
    if code:
        raise EntryBlocked(code)


DECISION_BLOCKED = "ANALISIS_REQUIERE_DECISION"
# Requests this T7 process analysed with the decision gate (new requests).
# Kept out of the A9 package on purpose: for a ficha without decisions the
# package stays byte for byte what the gate-less replays (PG-06
# reproduce_sources, the auto-integration content check) regenerate.
_DECISION_GATED: set[str] = set()
# Point 2 (pending values), point 3 (checklist BLOQUEA gaps) and point 1
# (D15: no current technical profile).
FICHA_DECISION_CLASSES = ("FICHA_PENDING_VALUE", "FICHA_CHECKLIST_BLOQUEA",
                          "PERFIL_TECNICO_AUSENTE", "FICHA_DIFERIDO_INCOHERENTE")


def ficha_decisions(package: dict) -> list[dict]:
    """The pending ficha decisions of an A9 package (owner decision 13/12/2026)."""
    return [d for d in package.get("decisions_pending") or []
            if isinstance(d, dict) and d.get("classification") in FICHA_DECISION_CLASSES]


def _decision_stop(folder: Path, slug: str, package: dict, *, source: Path | None = None,
                   root: Path | None = None, base_sha: str | None = None,
                   preexisting=frozenset()) -> None:
    """A new request whose ficha has pending values stops here, before any
    reuse receipt, lot or exam exists: no attempt is spent. The analysis and
    intake state this run wrote are removed, so the request stays unadmitted
    and is analysed again, with the corrected ficha, by a later T7.
    CHG-0951: the decision packet (PG-10) is handed to the publishing step;
    a request without decisions hands a CLEAR report (removes the label)."""
    from pilot.orchestrator import decision_packet
    decisions = ficha_decisions(package)
    if not decisions:
        if base_sha is not None:
            decision_packet.write_report(decision_packet.clear(slug, base_sha))
        return
    if package.get("package_readiness_candidate") == "READY_CANDIDATE":
        raise EntryBlocked("ANALISIS_DECISION_INCONSISTENTE")
    if source is not None and base_sha is not None:
        decision_packet.write_report(decision_packet.packet(
            slug, base_sha, package, decisions, source, root or folder.parents[2]))
    for name in ("analysis.json", "state.json", "ficha_gaps.json"):
        if name in preexisting or (name == "ficha_gaps.json" and source is None):
            continue
        target = folder / name
        if target.is_file() and not target.is_symlink():
            target.unlink()
    lines = ["T7_DECISION:" + d["code"] for d in decisions]
    lines.append("T7_DECISION_BLOCKING:" + str(package["research_stop"].get("blocking_code")))
    for line in lines:
        print(line, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("\n".join("- `" + line + "`" for line in lines) + "\n")
        except OSError:
            pass
    raise EntryBlocked(DECISION_BLOCKED)


def _summary(lines: list[str]) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if lines and summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("\n".join("- `" + line + "`" for line in lines) + "\n")
        except OSError:
            pass


def _reserved_keys(package: dict) -> None:
    """CHG-0967: a warning (never a stop) when the ficha uses a key name the
    controls read with another shape: the control would ignore it."""
    from pilot.orchestrator import write_scope
    try:
        lines = ["T7_RESERVED_KEY:" + w for w in write_scope.reserved_key_warnings(package)]
    except (OSError, ValueError, KeyError, TypeError):
        lines = ["T7_RESERVED_KEY:VOCABULARIO_NO_DISPONIBLE"]
    for line in lines:
        print(line, file=sys.stderr)
    _summary(lines)


def _write_scope(folder: Path, slug: str, screen: str, package: dict, lots: dict, *,
                 source: Path, root: Path, base_sha: str, entries_before: set) -> None:
    """CHG-0967 (owner decision 14/12/2026, point 5): a file the technical
    profile or the ficha requires that no lot of the plan may write is a
    BLOQUEA decision; CHG-0977: so is a route the ficha requires a FRONTEND
    lot to publish that no FRONTEND lot may write; CHG-0971: and a rule whose
    behaviour runs on the screen outside the FRONTEND lots. Same brake and packet as CHG-0949 to CHG-0951; the files
    this run wrote (analysis, receipt, plan) are removed, so R1 analyses the
    request again once the ficha, the profile or the vocabulary changes.
    CHG-0975: and a contract the plan reuses as is that differs from the ficha.
    CHG-1321: and a lot that needs an API contract the plan cannot name."""
    from analysis.host import technical_profile
    from pilot.orchestrator import write_scope
    profile_file = Path(technical_profile.ROOT) / technical_profile.PATH
    try:
        profile = (json.loads(profile_file.read_text("utf-8"))
                   if profile_file.is_file() and not profile_file.is_symlink() else {})
        found = write_scope.obligations(profile, technical_profile.PATH, package, lots)
        # CHG-0977: the routes the ficha requires the FRONTEND lot to publish.
        pages = write_scope.routes(package, lots, root=root)
        # CHG-0971: the rules whose behaviour runs on the screen.
        rules = write_scope.screen_rules(package, lots)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EntryBlocked("ALCANCE_ESCRITURA_INDETERMINADO") from exc
    for row in found:
        print("T7_WRITE_SCOPE:" + ("OK" if row["lots"] else "FUERA_DE_ALCANCE") + ":"
              + row["reference"] + ":" + row["path"]
              + (":" + ",".join(row["lots"]) if row["lots"] else ""), file=sys.stderr)
    for row in pages:
        print("T7_ROUTE:" + ("OK" if row["lots"] else "FUERA_DE_ALCANCE") + ":" + row["kind"]
              + ":" + row["route"] + ":" + row["path"]
              + (":" + ",".join(row["lots"]) if row["lots"] else ""), file=sys.stderr)
    for row in rules:
        print("T7_SCREEN_RULE:" + ("OK" if row["ok"] else "FUERA_DEL_FRONTEND") + ":" + row["basis"]
              + ":" + row["rule"] + ":" + "+".join(row["areas"]) + ":" + (",".join(row["frontend_lots"]) or "-")
              + (":AJENOS=" + ",".join(row["foreign_lots"]) if row["foreign_lots"] else ""), file=sys.stderr)
    # CHG-0975: a contract the plan reuses as is may not differ from the ficha.
    contract = _contract_decisions(screen, package, lots, root)
    # CHG-0944: every rule of the ficha is covered by the plan (rule ledger).
    ledger = _ledger_decisions(folder, screen, package, lots, source)
    decisions = sorted(write_scope.decisions(screen, found) + write_scope.route_decisions(screen, pages)
                       + write_scope.screen_rule_decisions(screen, rules) + contract + ledger,
                       key=lambda d: d["code"])
    _halt(folder, slug, package, decisions, source=source, root=root, base_sha=base_sha,
          entries_before=entries_before)


def _contract_decisions(screen: str, package: dict, lots: dict | None, root: Path) -> list[dict]:
    """CHG-0975 (owner request 15/12/2026): the BLOQUEA decisions of the
    contracts the plan reuses as is that differ from what the ficha declares;
    one T7_CONTRACT_FICHA line per difference (or one OK line per contract).
    CHG-1321: and those of the lots that need a contract the plan cannot name;
    one T7_LOT_CONTRACT line per lot."""
    from pilot.orchestrator import contract_ficha
    from pilot.worker_v08.exam_api_contract import named_operations
    try:
        specs, required = contract_ficha.plan_contracts(root, package, lots)
        diffs = contract_ficha.compare(specs, contract_ficha.declared(package),
                                       operations_required=required)
        lot_rows = contract_ficha.lots_without_contract(root, package, lots, named_operations(package))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EntryBlocked("CONTRATO_FICHA_INDETERMINADO") from exc
    differing = {d["contract"] or "-" for d in diffs}
    for path in sorted(specs):
        if path not in differing:
            print("T7_CONTRACT_FICHA:OK:" + path, file=sys.stderr)
    for diff in diffs:
        print("T7_CONTRACT_FICHA:" + contract_ficha.line(diff), file=sys.stderr)
    for text in contract_ficha.lot_lines(lot_rows):
        print("T7_LOT_CONTRACT:" + text, file=sys.stderr)
    return contract_ficha.decisions(screen, diffs) + contract_ficha.lot_decisions(screen, lot_rows)


def _contract_halt(folder: Path, slug: str, screen: str, package: dict, lots: dict | None, *,
                   source: Path, root: Path, base_sha: str, entries_before: set) -> None:
    # CHG-0944: with nothing built, the rule ledger still has to cover every rule.
    decisions = sorted(_contract_decisions(screen, package, lots, root)
                       + _ledger_decisions(folder, screen, package, lots, source),
                       key=lambda d: d["code"])
    _halt(folder, slug, package, decisions, source=source,
          root=root, base_sha=base_sha, entries_before=entries_before)


def _ledger_decisions(folder: Path, screen: str, package: dict, lots: dict | None,
                      source: Path) -> list[dict]:
    """CHG-0944 (owner decision 16/12/2026), cut 1: the rule ledger of a NEW
    request; one T7_RULE_LEDGER line per rule of the ficha and a BLOQUEA
    decision per rule the plan leaves uncovered (not already decided by
    another control). The ficha is the pinned fixture the analysis read."""
    from pilot.orchestrator import rule_ledger
    try:
        receipt = folder / "reuse_assessment.json"
        reuse = (json.loads(receipt.read_text("utf-8"))
                 if receipt.is_file() and not receipt.is_symlink() else None)
        if not isinstance(reuse, dict):
            raise ValueError("LIBRO_RECIBO_AUSENTE")
        ledger = rule_ledger.plan(package, lots, reuse, rule_ledger.ficha_rules(source))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EntryBlocked("LIBRO_DE_REGLAS_INDETERMINADO") from exc
    for line in rule_ledger.log_lines(ledger):
        print(line, file=sys.stderr)
    return rule_ledger.decisions(screen, ledger)


def _halt(folder: Path, slug: str, package: dict, decisions: list[dict], *, source: Path,
          root: Path, base_sha: str, entries_before: set) -> None:
    """Stop a NEW request with the PG-10 packet when there are decisions; the
    files this run wrote are removed (CHG-0967)."""
    import shutil
    from pilot.orchestrator import decision_packet
    if not decisions:
        return
    decision_packet.write_report(decision_packet.packet(slug, base_sha, package, decisions, source, root))
    for entry in sorted(folder.iterdir()):
        if entry.name in entries_before:
            continue
        if entry.is_symlink() or entry.is_file():
            entry.unlink()
        elif entry.is_dir():
            shutil.rmtree(entry)
    lines = ["T7_DECISION:" + d["code"] for d in decisions]
    lines += ["T7_DECISION_BLOCKING:" + c for c in sorted({d["classification"] for d in decisions})]
    for line in lines:
        print(line, file=sys.stderr)
    _summary(lines)
    raise EntryBlocked(DECISION_BLOCKED)


def _visual_stage(folder: Path, slug: str, screen: str, package: dict, lots: dict | None,
                  raw: bytes, *, source: Path, root: Path, base_sha: str,
                  entries_before: set) -> None:
    """CHG-1002 (owner decision 16/12/2026): the UX stage of a NEW request.
    It never changes T7's output in SHADOW mode; a failure of the stage itself
    is one warning line there. In ENFORCED mode a REQUIRED decision stops the
    request with the PG-10 packet, and a stage that cannot decide blocks."""
    from pilot.ux import t7_stage, visual_ledger, visual_lot
    # CHG-1061: the request's date decides its mode (ENFORCED only after the cut).
    created = visual_lot.request_date(root, slug)
    try:
        report = t7_stage.evaluate(slug, source, raw, lots,
                                   registry=visual_ledger.read_registry(root),
                                   request_created_at=created)
    except Exception as exc:  # noqa: BLE001 - reported, never silent
        report = t7_stage.unavailable(slug, exc, request_created_at=created)
    lines = t7_stage.log_lines(report)
    for line in lines:
        print(line, file=sys.stderr)
    _summary(lines)
    try:
        t7_stage.write_report(report)
    except OSError:
        print("T7_UX:" + t7_stage.UNAVAILABLE + ":REPORT_NOT_WRITTEN", file=sys.stderr)
    if report.get("status") != "OK":
        if report.get("mode") == "ENFORCED":
            raise EntryBlocked("ETAPA_UX_INDETERMINADA")
        return
    if report["pauses"]:
        _halt(folder, slug, package, [t7_stage.decision(screen, report)], source=source,
              root=root, base_sha=base_sha, entries_before=entries_before)


FICHA_REPORT_DIR_ENV = "LF_FICHA_GAPS_REPORT_DIR"
FICHA_UNAVAILABLE = "FICHA_REVISION_NO_DISPONIBLE"


def _ficha_readiness(folder: Path, slug: str, package: dict, base_sha: str) -> None:
    """CHG-0915: write ficha_gaps.json (pure projection of the A9 package) and
    hand the notice step a report. Never blocks T7: if the check itself
    fails, the report says FICHA_REVISION_NO_DISPONIBLE and the issue shows it."""
    report = {"request": slug, "base_sha": base_sha}
    try:
        from analysis.host import ficha_readiness
        # The committed list stays the CHG-0915 projection (the one the
        # auto-integration content check recomputes). Point 3: a request
        # analysed with the decision gate (new request) gets the checklist
        # severity in the notice report and the T7 lines; an admitted request
        # never has BLOQUEA gaps (they stop it in the analysis).
        stored = ficha_readiness.document(slug, package)
        doc = (ficha_readiness.document(slug, package, with_checklist=True)
               if slug in _DECISION_GATED else stored)
        target = folder / "ficha_gaps.json"
        if target.is_symlink():
            raise ValueError("FICHA_GAPS_SYMLINK")
        content = ficha_readiness.serialize(stored)
        if not target.exists() or target.read_bytes() != content:
            target.write_bytes(content)
        report.update(status="OK", screen=doc["screen"], mode=doc["mode"],
                      gaps=[g["code"] for g in doc["gaps"]])
        if doc.get("deferred"):   # owner decision 14/12/2026
            report["deferred"] = list(doc["deferred"])
        if "blocking" in doc:
            report["blocking"] = list(doc["blocking"])
            report["severity"] = {g["code"]: g["severity"] for g in doc["gaps"]}
            report["checklist_sha256"] = doc["checklist_sha256"]
        lines = ["T7_FICHA:" + g["code"] + (":" + g["severity"] if "severity" in g else "")
                 for g in doc["gaps"]]
    except Exception as exc:  # warning mode: the admission goes on, never silently
        report.update(status=FICHA_UNAVAILABLE, reason=type(exc).__name__)
        lines = ["T7_FICHA:" + FICHA_UNAVAILABLE + ":" + type(exc).__name__]
    for line in lines:
        print(line, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and lines:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("\n".join("- `" + line + "`" for line in lines) + "\n")
        except OSError:
            pass
    out = os.environ.get(FICHA_REPORT_DIR_ENV)
    if out:
        try:
            Path(out).mkdir(parents=True, exist_ok=True)
            (Path(out) / (slug + ".json")).write_text(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8")
        except OSError:
            print("T7_FICHA:" + FICHA_UNAVAILABLE + ":REPORT_NOT_WRITTEN", file=sys.stderr)


def _registry_notice(root: Path) -> None:
    """CHG-0795 (informative, never blocks): integrated migrations the CP3.6
    registry does not cover yet, to the log and the step summary."""
    try:
        registry = json.loads((root / "pilot/registry/implemented.json").read_text("utf-8"))
        pending = pending_data_registry(root, registry)
    except (OSError, ValueError, KeyError, TypeError):
        return
    lines = ["T7_SCHEMA_INDEX:REGISTRO_DATA_PENDIENTE:" + rel for rel in pending]
    for line in lines:
        print(line, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if lines and summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("\n".join("- `" + line + "`" for line in lines) + "\n")
        except OSError:
            pass


def _shadow_rule_coverage(root: Path, slug: str) -> None:
    """CHG-0788 (A, shadow): log and step summary only; never changes T7's
    output, exit code or files. Any error is reduced to one warning line."""
    try:
        from pilot.orchestrator.rule_coverage import shadow_report
        shadow_report(root, slug)
    except Exception:  # noqa: BLE001 - shadow mode must not alter T7
        print("::warning::RULE_COVERAGE_SHADOW_ERROR", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--base-head-sha", required=True)
    args = parser.parse_args()
    try:
        value = admit(args.root.resolve(), args.request_id, args.base_head_sha)
    except EntryBlocked as exc:
        if str(exc) != DECISION_BLOCKED:
            print("T7_BLOCKED:" + str(exc).split(":", 1)[0], file=sys.stderr)
            return 2
        # CHG-0951: a clean stop, not a failure. The packet step publishes the
        # decisions; nothing is planned or committed for this request.
        print("T7_DECISION_STOP:" + DECISION_BLOCKED, file=sys.stderr)
        print(json.dumps({"request": args.request_id, "status": "REQUIRES_DECISION", "lots": 0},
                         sort_keys=True))
        return 0
    except (CatalogueBlocked, ReuseBlocked, ReportBlocked, ValueError,
            KeyError, TypeError, OSError) as exc:
        text = str(exc).split(":", 1)[0]
        print("T7_BLOCKED:" + text, file=sys.stderr)
        return 2
    print(json.dumps(value, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
