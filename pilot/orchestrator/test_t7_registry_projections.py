"""CHG-0875: the implemented registry resolves A9 area projections
(REQ-<rule>-<AREA>) to their origin rule through the package's own link.

Hermetic: synthetic packages plus the pinned lots/analysis files of
pilot/runs (no network, no gh, no database).
- A projection whose row links an origin with rule evidence resolves to the
  origin's rule (the lot can be ATTESTED).
- No link, a link to a requirement outside the package's rules, a repeated
  row, a projection naming another rule: RULE_BINDING_MISSING (None).
- A direct requirement resolves exactly as before.
- Golden: _rules of main over every pinned lot; only the lots unbound before
  and linked by a projection change, to the recorded codes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot.orchestrator.implemented_registry import _rules  # noqa: E402

GOLDEN = ROOT / "pilot/orchestrator/fixtures/t7_registry_projections/golden.json"


def _package(*, projection=True, **row):
    rules = [{"requirement_id": "REQ-SBX-Y-R-DATA", "rule_code": "SBX-Y-R-DATA"},
             {"requirement_id": "REQ-SBX-Y-R-API", "rule_code": "SBX-Y-R-API"}]
    reqs = [{"requirement_id": "REQ-SBX-Y-R-DATA", "source_requirement_id": "SBX-Y-R-DATA",
             "derived_from_requirement_id": None, "execution_area": None},
            {"requirement_id": "REQ-SBX-Y-R-API", "source_requirement_id": "SBX-Y-R-API",
             "derived_from_requirement_id": None, "execution_area": None}]
    if projection:
        reqs.append({"requirement_id": "REQ-SBX-Y-R-DATA-BACKEND",
                     "source_requirement_id": "SBX-Y-R-DATA",
                     "derived_from_requirement_id": "REQ-SBX-Y-R-DATA",
                     "execution_area": "BACKEND", **row})
    return {"applicable_rules": rules, "requirements": reqs}


def test_linked_projection_resolves_to_its_origin_rule():
    assert _rules(_package(), ["REQ-SBX-Y-R-DATA-BACKEND", "REQ-SBX-Y-R-API"]) == [
        "SBX-Y-R-API", "SBX-Y-R-DATA"]
    assert _rules(_package(), ["REQ-SBX-Y-R-DATA-BACKEND"]) == ["SBX-Y-R-DATA"]


@pytest.mark.parametrize("package", [
    _package(projection=False),                                         # no row
    _package(derived_from_requirement_id=None),                         # no link
    _package(derived_from_requirement_id="REQ-SBX-OTHER-R-X"),          # origin outside the rules
    _package(derived_from_requirement_id="REQ-SBX-Y-R-DATA-BACKEND"),   # points to itself
    _package(source_requirement_id="SBX-Y-R-API"),                      # names another rule
    _package(source_requirement_id=None),
    _package(execution_area=None),
    {"applicable_rules": _package()["applicable_rules"],                # repeated row
     "requirements": _package()["requirements"] + [_package()["requirements"][-1]]},
    {"applicable_rules": _package()["applicable_rules"]},               # no requirements
])
def test_unlinked_or_inconsistent_projection_stays_unbound(package):
    assert _rules(package, ["REQ-SBX-Y-R-DATA-BACKEND", "REQ-SBX-Y-R-API"]) is None


def test_the_id_text_is_never_trusted():
    """A REQ-<rule>-<AREA> id with no row is not stripped back to its rule."""
    package = _package(projection=False)
    assert _rules(package, ["REQ-SBX-Y-R-DATA-FRONTEND"]) is None


def test_direct_requirements_resolve_as_before():
    package = _package()
    assert _rules(package, ["REQ-SBX-Y-R-DATA", "REQ-SBX-Y-R-API"]) == ["SBX-Y-R-API", "SBX-Y-R-DATA"]
    assert _rules(package, ["REQ-SBX-Y-R-MISSING"]) is None
    assert _rules({"requirements": []}, ["REQ-SBX-Y-R-DATA"]) is None
    assert _rules({"applicable_rules": [{"requirement_id": "REQ-SBX-Y-R-DATA", "rule_code": ""}]},
                  ["REQ-SBX-Y-R-DATA"]) is None


def test_pinned_lots_change_only_where_a_projection_was_unbound():
    golden = json.loads(GOLDEN.read_text("utf-8"))
    resolved = golden["resolved_by_projection"]
    for key, before in sorted(golden["rules"].items()):
        slug, lot_id = key.split("|")
        package = json.loads((ROOT / f"pilot/runs/{slug}/analysis.json").read_text("utf-8"))
        lots = json.loads((ROOT / f"pilot/runs/{slug}/lots.json").read_text("utf-8"))["lots"]
        lot = next(x for x in lots if x.get("id") == lot_id)
        now = _rules(package, lot.get("requirement_ids", []))
        if key in resolved:
            assert before is None and now == resolved[key], key
        else:
            assert now == before, key


# ------------------------------------------------------------------ registry marker and reuse by area

def test_binding_marks_only_rules_bound_through_a_projection():
    from pilot.orchestrator.implemented_registry import _rule_binding
    assert _rule_binding(_package(), ["REQ-SBX-Y-R-DATA-BACKEND", "REQ-SBX-Y-R-API"]) == (
        ["SBX-Y-R-API", "SBX-Y-R-DATA"], ["SBX-Y-R-DATA"])
    assert _rule_binding(_package(), ["REQ-SBX-Y-R-DATA", "REQ-SBX-Y-R-API"]) == (
        ["SBX-Y-R-API", "SBX-Y-R-DATA"], [])
    assert _rule_binding(_package(projection=False), ["REQ-SBX-Y-R-DATA-BACKEND"]) == (None, [])


def _source(root, rel):
    import hashlib
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("// " + rel + "\n", encoding="utf-8")
    return {"path": rel, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _entry(ref, area, codes, projected=None):
    row = {"request": "req-1", "lot": "SOL-" + area, "area": area, "requirement_ids": ["REQ-X"],
           "rule_codes": codes, "endpoints": [], "files": [ref], "merge_sha": "b" * 40,
           "status": "ATTESTED", "reasons": []}
    if projected:
        row["projected_rule_codes"] = projected
    return row


def _two_area_registry(tmp_path):
    data = _source(tmp_path, "apps/time-service/src/main/resources/db/migration/V2__sbx_y.sql")
    back = _source(tmp_path, "apps/time-service/src/main/java/lf/sandbox/time/y/YService.java")
    return data, back, {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1", "source_main_sha": "a" * 40,
                        "entries": [_entry(data, "DATA", ["SBX-Y-R-DATA"]),
                                    _entry(back, "BACKEND", ["SBX-Y-R-API", "SBX-Y-R-DATA"],
                                           ["SBX-Y-R-DATA"])]}


def test_reuse_picks_the_entry_of_the_obligation_area(tmp_path):
    from pilot.orchestrator.reuse_assessment import assess, index
    data, back, registry = _two_area_registry(tmp_path)
    rows = [{"requirement_id": "REQ-SBX-Y-R-DATA", "source_requirement_id": "SBX-Y-R-DATA",
             "scope_id": "SBX-Y-DATA"},
            {"requirement_id": "REQ-SBX-Y-R-DATA-BACKEND", "source_requirement_id": "SBX-Y-R-DATA",
             "execution_area": "BACKEND", "scope_id": "SBX-Y-BACKEND"}]
    out = assess(index(tmp_path), rows, registry=registry, root=tmp_path)["obligations"]
    assert [(r["decision"], r["path"]) for r in out] == [("REUSE_AS_IS", data["path"]),
                                                         ("REUSE_AS_IS", back["path"])]


def test_untyped_obligation_ignores_projected_rules_and_ambiguity_still_blocks(tmp_path):
    from pilot.orchestrator.reuse_assessment import ReuseBlocked, assess, index
    data, back, registry = _two_area_registry(tmp_path)
    legacy = [{"requirement_id": "REQ-SBX-Y-R-DATA", "source_requirement_id": "SBX-Y-R-DATA"}]
    out = assess(index(tmp_path), legacy, registry=registry, root=tmp_path)["obligations"]
    assert out[0]["path"] == data["path"]
    # Two entries of the same area, or a typed area without its entry: ambiguous.
    registry["entries"].append(_entry(back, "DATA", ["SBX-Y-R-DATA"]))
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
        assess(index(tmp_path), [{**legacy[0], "scope_id": "SBX-Y-DATA"}],
               registry=registry, root=tmp_path)
    registry["entries"].pop()
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
        assess(index(tmp_path), [{**legacy[0], "execution_area": "FRONTEND"}],
               registry=registry, root=tmp_path)
