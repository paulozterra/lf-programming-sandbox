"""CHG-0971 (owner decision 15/12/2026, audit of req-1364
``F-LOTS-BROWSER-RULES-IN-BACKEND``): when the ficha declares
``obligation_areas`` for a rule, that list is the only source of the rule's
area. A screen section (``fields`` and ``errors`` -> BACKEND in
``area_rules_v1.json``) links the rule to its declared areas and never adds
another; a rule that declares nothing is partitioned exactly as before.
"""
from __future__ import annotations

import pytest

from analysis.a9.area_projection import project
from analysis.a9.front_bindings import partition

REF = "fixture://synthetic/rule/one"


def packet(section: str, config: dict, category: str = "ux"):
    """One rule, linked to item 0 of ``section`` (fields, errors or visual)."""
    req = {"source_requirement_id": "RULE-ONE", "requirement_id": "REQ-ONE",
           "evidence_refs": [REF], "scope_id": "SYNTHETIC", "outcome": "Behave on the screen"}
    item = {"status": "VIGENTE", "rule_refs": [REF]}
    suffix = "visual/variants/0" if section == "visual" else section + "/0"
    fronts = [{"front_id": "F3-RULE", "candidate_ref": REF, "status": "REQUIRED",
               "evidence_refs": [REF], "simulation_mode": "SIMULATED_SANDBOX_ONLY"},
              {"front_id": "F3-SECTION", "candidate_ref": "fixture://synthetic#contract/" + suffix,
               "status": "REQUIRED", "evidence_refs": [REF],
               "simulation_mode": "SIMULATED_SANDBOX_ONLY"}]
    sections = {"fields": [], "errors": [], "visual": {"variants": []},
                "rules": [{"source_ref": REF, "association_ref": REF + "/link"}]}
    if section == "visual":
        sections["visual"]["variants"] = [item]
    else:
        sections[section] = [item]
    rules = {"RULE-ONE": {"source_ref": REF, "categoria": category, "config": config}}
    return fronts, [req], sections, rules


def areas_of(section: str, config: dict):
    fronts, reqs, sections, rules = packet(section, config)
    active, _ = partition(fronts, reqs, sections, rules, scope="SYNTHETIC",
                          create_empty_inventory=True)
    projected, active, _, _ = project("SYNTHETIC", reqs, active, readiness="READY_CANDIDATE")
    by_area = {f["execution_area"]: sorted(f["requirement_ids"]) for f in active}
    return by_area, projected


@pytest.mark.parametrize("section", ["fields", "errors"])
def test_frontend_only_declaration_is_the_only_area(section):
    by_area, projected = areas_of(section, {"obligation_areas": ["FRONTEND"]})
    assert by_area == {"FRONTEND": ["REQ-ONE"]}
    # no area-projected clone: nothing like REQ-ONE-BACKEND exists
    assert [r["requirement_id"] for r in projected] == ["REQ-ONE"]


def test_two_area_declaration_on_a_field_keeps_the_section_owner():
    by_area, projected = areas_of("fields", {"obligation_areas": ["BACKEND", "FRONTEND"]})
    assert by_area == {"BACKEND": ["REQ-ONE-BACKEND"], "FRONTEND": ["REQ-ONE"]}
    assert projected[1]["derived_from_requirement_id"] == "REQ-ONE"


def test_two_area_declaration_on_an_error_keeps_the_section_owner():
    by_area, _ = areas_of("errors", {"obligation_areas": ["BACKEND", "FRONTEND"]})
    assert by_area == {"BACKEND": ["REQ-ONE"], "FRONTEND": ["REQ-ONE-FRONTEND"]}


def test_backend_only_declaration_on_a_field_has_no_frontend_clone():
    by_area, _ = areas_of("fields", {"obligation_areas": ["BACKEND"]})
    assert by_area == {"BACKEND": ["REQ-ONE"]}


@pytest.mark.parametrize("section,expected", [
    # unchanged: the section relations of area_rules_v1.json decide
    ("fields", {"BACKEND": ["REQ-ONE"]}),
    ("errors", {"BACKEND": ["REQ-ONE"]}),
    ("visual", {"FRONTEND": ["REQ-ONE"]}),
])
def test_undeclared_rules_are_partitioned_as_before(section, expected):
    by_area, _ = areas_of(section, {})
    assert by_area == expected
