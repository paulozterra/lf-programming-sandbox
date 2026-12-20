"""CHG-1044: the registry recognizes a correction of a rule whose content
changed as the replacement of the entry it cites.

implemented_registry._cites read only reused_evidence.kind "registered_rule"
(CHG-0883). Since CHG-0978 a rule whose content changed is cited as
"registered_rule_content_changed", so the corrected entry stayed in force and
the next "modifica" of the screen stopped in T7 with REUTILIZACION_INDETERMINADA
(req-1426 → req-1520). The kinds now live in one place (registry_citation)
shared with the writers, with a parity test.

- parity: the citation map equals the evidence kinds the writers emit with a
  merge_sha (reuse_assessment, content_equivalence);
- hermetic (temporary git history of test_t7_registry_supersede): a
  content-changed citation marks (EXTEND, reopened EXTEND, DATA BUILD_NEW);
  the conditions of always still hold (same rule, same cited merge, ancestor,
  same area); REUSE_AS_IS, endpoint citations and unknown kinds never mark;
- real case, pinned to main bc71ba64 (CHG-0972): the marks on main's own
  entries are exactly the 3 rules of req-1364 SOL-002 → req-1426 SOL-002, and
  the 3 rules then resolve to the req-1426 entry.
"""
from __future__ import annotations

import ast
import copy
import json
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import registry_citation as rc
from pilot.orchestrator.declared_dependencies import _req_area
from pilot.orchestrator.implemented_registry import REGISTRY_CODE, mark_superseded
from pilot.orchestrator.reuse_assessment import registry_entry
from pilot.orchestrator.test_t7_registry_supersede import (  # noqa: F401  (fixture)
    RULE, _correction, _entries, _reuse_report, history)

ROOT = Path(__file__).resolve().parents[2]
WRITERS = ("pilot/orchestrator/reuse_assessment.py", "pilot/orchestrator/content_equivalence.py")


# --- parity with the writers ---------------------------------------------------

def _string_values(node, names):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _string_values(node.body, names) | _string_values(node.orelse, names)
    if isinstance(node, ast.Name) and node.id in names:
        return {names[node.id]}
    raise AssertionError(f"kind not statically known: {ast.dump(node)}")


def _cited_kinds(path):
    """Kinds of every dict literal that names a registry entry (kind + merge_sha)."""
    tree = ast.parse((ROOT / path).read_text("utf-8"))
    names = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
             for t in n.targets if isinstance(t, ast.Name)
             and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)}
    kinds = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = {k.value: v for k, v in zip(node.keys, node.values)
                if isinstance(k, ast.Constant)}
        if "kind" in keys and "merge_sha" in keys:
            kinds |= _string_values(keys["kind"], names)
    return kinds


def test_citation_map_equals_what_the_writers_emit():
    emitted = set().union(*(_cited_kinds(p) for p in WRITERS))
    assert emitted == set(rc.REGISTERED_ENTRY_EVIDENCE)


def test_the_registry_code_closure_lists_the_shared_module():
    assert "pilot/orchestrator/registry_citation.py" in REGISTRY_CODE


# --- hermetic: which citations mark --------------------------------------------

def _report(older, *, kind="registered_rule_content_changed", rule=RULE,
            decision="EXTEND", finding=True):
    evidence = {"kind": kind, "key": rule, "merge_sha": older}
    if kind == "registered_rule_content_changed":
        evidence.update(registered="a" * 64, current="b" * 64)
    if finding:
        evidence = {"kind": "open_audit_finding", "decision_before": decision,
                    "findings": ["req-1:F-X"], "reused_evidence": evidence}
    return {"obligations": [{"requirement_id": "REQ-" + rule, "decision": decision,
                             "evidence": evidence}]}


@pytest.mark.parametrize("decision,finding", [
    ("EXTEND", True),       # req-1426: reopened by an audit finding
    ("EXTEND", False),      # a plain correction of the changed rule
    ("BUILD_NEW", False),   # a DATA rule programmed again as a new migration
])
def test_content_changed_citation_marks_the_earlier_entry(history, decision, finding):
    root, older, v, _ = history
    newer = _correction(root, older, _report(older, decision=decision, finding=finding))
    entries = _entries(root, older, newer, v)
    untouched = copy.deepcopy(entries[1])
    mark_superseded(root, entries)
    assert entries[0]["superseded_by"] == [{"merge_sha": newer, "rule_code": RULE}]
    assert entries[1] == untouched
    assert mark_superseded(root, copy.deepcopy(entries)) == entries   # idempotent


@pytest.mark.parametrize("case", [
    "OTHER_SHA", "OTHER_RULE", "REUSE_AS_IS", "EQUIVALENT_REUSE",
    "ENDPOINT_CITATION", "UNKNOWN_KIND", "NO_MERGE_SHA",
])
def test_conditions_of_always_still_hold(history, case):
    root, older, v, _ = history
    report = {
        "OTHER_SHA": lambda: _report("c" * 40),
        "OTHER_RULE": lambda: _report(older, rule="SBX-Y-R-OTHER"),
        "REUSE_AS_IS": lambda: _report(older, decision="REUSE_AS_IS", finding=False),
        "EQUIVALENT_REUSE": lambda: _report(older, kind="registered_rule_content_equivalent",
                                            decision="REUSE_AS_IS", finding=False),
        "ENDPOINT_CITATION": lambda: _report(older, kind="registered_endpoint_new_rule"),
        "UNKNOWN_KIND": lambda: _report(older, kind="registered_rule_v2"),
        "NO_MERGE_SHA": lambda: {"obligations": [{
            "requirement_id": "REQ-" + RULE, "decision": "EXTEND",
            "evidence": {"kind": "registered_rule_content_changed", "key": RULE}}]},
    }[case]()
    newer = _correction(root, older, report)
    entries = _entries(root, older, newer, v)
    before = copy.deepcopy(entries)
    assert mark_superseded(root, entries) == before


def test_other_area_is_not_marked(history):
    root, older, v, _ = history
    newer = _correction(root, older, _report(older))
    entries = _entries(root, older, newer, v)
    entries[1]["area"] = "BACKEND"
    before = copy.deepcopy(entries)
    assert mark_superseded(root, entries) == before


def test_registered_rule_keeps_marking_as_before(history):
    root, older, v, _ = history
    newer = _correction(root, older, _reuse_report(older))
    entries = mark_superseded(root, _entries(root, older, newer, v))
    assert entries[0]["superseded_by"] == [{"merge_sha": newer, "rule_code": RULE}]


# --- real case, pinned -----------------------------------------------------------

MAIN_BC71BA6 = "bc71ba64667b85930962b88dbb4dad6ac726f75c"   # req-1520 stopped on this registry
OLD = "20f66cc8"     # req-1364 SOL-002
NEW = "d7e52f94"     # req-1426 SOL-002
RULES = ("SBX-SALY-LOGIN-R-AUTH-GENERIC-FAILURE", "SBX-SALY-LOGIN-R-AUTH-SERVER-BOUNDARY",
         "SBX-SALY-LOGIN-R-SECURITY-LOCKOUT")


def _new_marks(before, after):
    out = []
    for old, new in zip(before, after):
        out += [(new["request"], new["lot"], new["merge_sha"][:8], m["rule_code"], m["merge_sha"][:8])
                for m in new.get("superseded_by", []) if m not in old.get("superseded_by", [])]
    return sorted(out)


def test_real_registry_gains_exactly_the_three_marks():
    registry = pinned_repo.read_json("pilot/registry/implemented.json", MAIN_BC71BA6)
    before = copy.deepcopy(registry["entries"])
    after = mark_superseded(ROOT, copy.deepcopy(registry["entries"]))
    assert _new_marks(before, after) == [("req-1364", "SOL-002", OLD, rule, NEW) for rule in RULES]
    strip = lambda row: {k: v for k, v in row.items() if k != "superseded_by"}  # noqa: E731
    assert [strip(x) for x in after] == [strip(x) for x in before]


def test_real_rules_then_resolve_to_the_correction():
    registry = pinned_repo.read_json("pilot/registry/implemented.json", MAIN_BC71BA6)
    package = pinned_repo.read_json("pilot/runs/req-1426/analysis.json", MAIN_BC71BA6)
    obligations = [r for r in package["requirements"] if r["source_requirement_id"] in RULES
                   and _req_area(r) == "BACKEND"]     # their FRONTEND projections aside
    assert len(obligations) == len(RULES)
    for obligation in obligations:                   # before: still two entries
        assert registry_entry(registry, obligation) is None
    marked = {**registry, "entries": mark_superseded(ROOT, copy.deepcopy(registry["entries"]))}
    for obligation in obligations:
        assert registry_entry(marked, obligation)["merge_sha"].startswith(NEW)


def test_supersedes_reads_the_shared_map_only():
    row = {"decision": "EXTEND", "evidence": {"kind": "registered_rule_content_changed",
                                              "key": RULE, "merge_sha": "a" * 40}}
    assert rc.supersedes(row, RULE, "a" * 40)
    assert not rc.supersedes(row, RULE, "b" * 40)
    assert rc.cited_entry({"evidence": "x"}) is None
    assert json.dumps(sorted(rc.SUPERSEDING_DECISIONS)) == '["BUILD_NEW", "EXTEND"]'
