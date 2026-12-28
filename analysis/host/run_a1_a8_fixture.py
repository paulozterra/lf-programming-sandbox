#!/usr/bin/env python3
"""F3: extend the actual F2 runner with A7 front coverage and A8 stop rule."""
from __future__ import annotations

from copy import deepcopy

import argparse
import json
from pathlib import Path

from analysis.host.run_a1_a5_fixture import encoded, LEGACY_FIXTURES
from analysis.host.run_a1_a6_fixture import run_f2
from analysis.host.fixture_readback_host import FixtureHost
from analysis.a7.front_coverage import run as run_a7
from analysis.a8.stop_rule import run as run_a8


def _screen_code(pinned: dict, result: dict) -> str:
    screen = (pinned["screen_contract.json"].get("contract", {})
              .get("metadata", {}).get("screen_code"))
    return screen if isinstance(screen, str) else result["stages"]["A3"].get("target_ref")


def _ficha_rows(pinned: dict, applicable, screen: str) -> list[dict]:
    """Pending values and checklist gaps (with severity) of a readback."""
    from analysis.a9 import pending_decisions
    from analysis.host import ficha_readiness
    pending = pending_decisions.detect(pinned, applicable, screen)
    contract, rules_by_ref, general, service = ficha_readiness.pinned_inputs(pinned, applicable)
    return ficha_readiness.gaps(contract, rules_by_ref, error_rule_codes=general,
                                service_rules=service, checklist_spec=ficha_readiness.checklist(),
                                pending=pending)


def _deferred_items(host, pinned: dict, result: dict) -> list[dict]:
    """The package's deferred items: each with what it absorbed (the gaps and
    pending values the ficha has with it and not without it)."""
    from analysis.host import deferred_items
    screen = _screen_code(pinned, result)
    applicable = [row["rule_code"] for row in
                  result["stages"]["A3"].get("policy_scope_clear_rule_candidates", [])]
    items = deferred_items.package_items(host.deferred)
    with_it = _ficha_rows(host.raw, set(applicable) | deferred_items.excluded_rules(items), screen)
    without = {row["code"] for row in _ficha_rows(pinned, applicable, screen)}
    absorbed = [row for row in with_it if row["code"] not in without]
    return deferred_items.package_items(host.deferred, deferred_items.attribute(items, absorbed))


def _alcance(host, pinned: dict, result: dict):
    """(package section, gaps a ``cubre`` declares, rule-3 violations) of a
    ficha with ``alcance.json``. The validator runs over every rule A3 had
    before the alcance took its out-of-scope ones out, so a ``cubre`` may
    name a gap of a rule that is not built in this request."""
    from analysis.host import alcance
    screen = _screen_code(pinned, result)
    a3 = result["stages"]["A3"]
    applicable = [row["rule_code"] for row in a3.get("policy_scope_clear_rule_candidates", [])]
    moved = [row["rule_code"] for row in a3.get("excluded_rule_items", [])
             if str(row.get("exclusion_reason", "")).startswith("ALCANCE_")]
    rows = _ficha_rows(pinned, applicable + moved, screen)
    unknown = alcance.unknown_covers(rows, host.alcance)
    _, declared = alcance.split_gaps(rows, host.alcance)
    # Only gaps of the rules this request builds can be SIN_DEFINIR here.
    undefined = alcance.undefined_gaps(_ficha_rows(pinned, applicable, screen), host.alcance)
    return (alcance.package_section(host.alcance, declared, unknown, undefined),
            declared, unknown)


def run_f3(fixtures=None, output_dir=None, request=None, decision_gate=False):
    result = run_f2(fixtures=fixtures if fixtures is not None else LEGACY_FIXTURES, output_dir=output_dir, request=request)
    # Verified by F1 host SOURCE_PIN.json before this metadata is read.
    checked_host = FixtureHost(fixtures if fixtures is not None else LEGACY_FIXTURES)
    pinned = checked_host.read_all(request)
    def binding(rows):
        return {row["code"]: {"source_ref": row["source_ref"],
                              "categoria": row["categoria"]} for row in rows}
    category_sources = {
        "direct": binding(pinned["direct_rules.json"]["linked_rules"]),
        "effective": binding(pinned["effective_rules.json"]["rules"]),
        "fixture_provenance": {
            name: checked_host.provenance[name] for name in
            ("direct_rules.json", "effective_rules.json")
        },
    }
    result["category_sources"] = category_sources
    result["verified_inventory"] = {"value": pinned["inventory.json"], "source_ref": checked_host.provenance["inventory.json"]}
    result["verified_screen_contract"] = {
        "value": pinned["screen_contract.json"]["contract"],
        "source_ref": checked_host.provenance["screen_contract.json"],
    }
    a7 = run_a7(
        result["stages"], result["a2_signals"], result["admission_envelope"],
        result["admission"], result["a6"], category_sources)
    a8 = run_a8(result["stages"]["A3"], result["stages"]["A5"], a7, result["admission"])
    a4 = result["stages"]["A4"]
    inv = pinned["inventory.json"]
    verified = a4.get("host_simulated_dependency_attestation", {})
    attested = (bool(inv.get("dependencies"))
                and verified.get("status") == "CONFIRMED"
                and verified.get("simulation") is True
                and verified.get("production_authority") is False
                and len(verified.get("entries", [])) == len(inv["dependencies"])
                and all(row.get("attestation_mode") == "SIMULATED"
                        and isinstance(row.get("evidence"), list)
                        and row["evidence"] for row in verified["entries"]))
    empty = (a4.get("target_change_action") == "CREATE"
             and a4.get("target_code_destination") is None
             and all(inv.get(key) == [] for key in ("objects", "impacts"))
             and (not inv.get("dependencies") or attested))
    a8["non_blocking_gaps"] = ([{
        "code": "A4_EXISTING_SHARED_DEPENDENCIES_NOT_ATTESTED",
        "classification": "NON_BLOCKING_GAP",
        "basis": ("SIMULATED_MAIN_GIT_DEPENDENCY_ATTESTATION" if attested
                  else "EMPTY_PINNED_INVENTORY_CREATE"),
        "source_ref": checked_host.provenance["inventory.json"],
        **({"evidence": deepcopy(verified["entries"]),
            "main_commit_sha": verified["main_commit_sha"]}
           if attested else {}),
    }] if empty else [])
    # A modification: A4 gaps that only say existing evidence is unattested,
    # with every declared dependency attested against main, are non-blocking.
    from analysis.a9.front_bindings import MODIFY_NON_BLOCKING_A4_GAPS, a4_gap_code
    unresolved = [row["candidate_ref"] for row in a7["material_fronts"]
                  if row["candidate_ref"].startswith("A4:unresolved:")]
    modify = (a4.get("target_change_action") == "MODIFY"
              and all(a4_gap_code(ref) in MODIFY_NON_BLOCKING_A4_GAPS for ref in unresolved)
              and (not inv.get("dependencies") or attested))
    if modify:
        a8["non_blocking_gaps"] = [{
            "code": a4_gap_code(ref), "classification": "NON_BLOCKING_GAP",
            "basis": "UNATTESTED_EXISTING_IMPLEMENTATION_MODIFY",
            "source_ref": ref,
            **({"evidence": deepcopy(verified["entries"]),
                "main_commit_sha": verified["main_commit_sha"]} if attested else {}),
        } for ref in sorted(set(unresolved))]
    if not empty and not modify and unresolved:
        a8["decision"] = "CONTINUE"
        a8["decision_stable"] = False
        a8["reason"] = "A4 inventory dependency not verified against main"
        a8["requested_material_evidence_refs"] = ["A4_EXISTING_SHARED_DEPENDENCIES_NOT_ATTESTED"]
    # Owner decision 14/12/2026: what the ficha defers left the readback
    # (FixtureHost). The package lists it, with every gap or pending value the
    # deferral absorbed, marked DIFERIDO instead of BLOQUEA. Same with or
    # without the gate (a pure function of the pinned ficha); absent without
    # a mark, so historical packages stay byte for byte.
    if checked_host.deferred is not None:
        result["deferred_items"] = _deferred_items(checked_host, pinned, result)
    # alcance.json (when pinned): declared partial stops in A8 and the gaps a
    # pendiente already declares (A9). Same with or without the gate.
    scope_declared, scope_unknown = [], []
    if checked_host.alcance is not None:
        from analysis.host import alcance
        result["alcance"], scope_declared, scope_unknown = _alcance(checked_host, pinned, result)
        alcance.apply_a8(a8, checked_host.alcance)
    if decision_gate:
        # Owner decision 13/12/2026 (new requests only, T7): a pending value of
        # the pinned ficha stops the analysis with REQUIRES_DECISION.
        from analysis.a9 import pending_decisions
        screen = (pinned["screen_contract.json"].get("contract", {})
                  .get("metadata", {}).get("screen_code"))
        applicable = [row["rule_code"] for row in
                      result["stages"]["A3"].get("policy_scope_clear_rule_candidates", [])]
        screen = screen if isinstance(screen, str) else result["stages"]["A3"].get("target_ref")
        pending = pending_decisions.detect(pinned, applicable, screen)
        # Point 3: what the "ficha lista" checklist marks BLOQUEA enters
        # decisions_pending too (same pinned inputs as T7's ficha_gaps.json).
        from analysis.host import ficha_readiness
        contract, rules_by_ref, general, service = ficha_readiness.pinned_inputs(pinned, applicable)
        spec = ficha_readiness.checklist()
        rows = ficha_readiness.gaps(contract, rules_by_ref, error_rule_codes=general,
                                    service_rules=service, checklist_spec=spec, pending=pending)
        if checked_host.alcance is not None:
            # A gap a pendiente of alcance.json declares is not a new BLOQUEA.
            from analysis.host import alcance
            rows, _ = alcance.split_gaps(rows, checked_host.alcance)
            covered = {row.get("decision_code") for row in scope_declared}
            pending = [d for d in pending if d.get("code") not in covered]
        pending = pending + ficha_readiness.blocking_decisions(rows, spec)
        # D15 (point 1): without a current technical profile, REQUIRES_DECISION.
        # A current one is pinned by the new request (T7 records it in the
        # request's reuse receipt; the A9 package does not change).
        from analysis.host import technical_profile
        profile_pin, profile_reason = technical_profile.check()
        if profile_pin is None:
            pending.append(technical_profile.decision(profile_reason, screen))
        # Owner decision 14/12/2026: an incoherent deferral BLOQUEA.
        from analysis.host import deferred_items
        pending += deferred_items.decisions(checked_host.deferred)
        if checked_host.alcance is not None:
            # Rule 3: a cubre the validator does not produce BLOQUEA.
            pending += alcance.decisions(checked_host.alcance, scope_unknown)
        result["technical_profile"] = profile_pin
        pending = sorted(pending, key=lambda d: d["code"])
        result["ficha_decisions_pending"] = pending
        result["ficha_decision_gate"] = {
            "vocabulary": pending_decisions.vocabulary()["schema_version"],
            "vocabulary_sha256": pending_decisions.vocabulary_sha256(),
            "checklist": spec["schema_version"],
            "checklist_sha256": ficha_readiness.checklist_sha256(),
        }
        if pending:
            a8.update(technical_profile.stop_fields(pending, pending_decisions.stop_fields(pending)))
    from analysis.host.simulated_admission_gate import digest
    a8["stop_rule_fingerprint_sha256"] = digest({
        key: value for key, value in a8.items()
        if key != "stop_rule_fingerprint_sha256"})
    result["a7"] = a7
    result["a8"] = a8
    if output_dir is not None:
        dest = Path(output_dir)
        (dest / "a7.json").write_bytes(encoded(a7))
        (dest / "a8.json").write_bytes(encoded(a8))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    output = run_f3(output_dir=args.output_dir)
    print(json.dumps({
        "simulation_mode": "SIMULATED_SANDBOX_ONLY",
        "materiality_level": output["a7"]["materiality_level"],
        "fronts": [{
            "front_id": row["front_id"],
            "kind": row["front_kind"],
            "status": row["status"],
            "closure": row["closure"],
            "area": row["execution_area_hint"],
            "area_candidates": row["execution_area_candidates"],
            "obligations": row["obligation_refs"],
            "blockers": row["blockers"],
            "closure_basis": row["closure_basis"],
            "lifted_code": row["lifted_code"],
        } for row in output["a7"]["material_fronts"]],
        "all_material_fronts_accounted": output["a7"]["all_material_fronts_accounted"],
        "a8_decision": output["a8"]["decision"],
        "a8_reason": output["a8"]["reason"],
        "a8_decision_stable": output["a8"]["decision_stable"],
        "a8_decision_stable_basis": output["a8"]["decision_stable_basis"],
        "a8_decision_stable_lifted_codes": output["a8"]["decision_stable_lifted_codes"],
        "a8_requested_material_evidence": output["a8"]["requested_material_evidence_refs"],
        "a7_fingerprint": output["a7"]["coverage_fingerprint_sha256"],
        "a8_fingerprint": output["a8"]["stop_rule_fingerprint_sha256"],
    }, sort_keys=True, ensure_ascii=False))
