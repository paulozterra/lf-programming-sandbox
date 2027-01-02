"""CHG-1327: a FRONTEND lot whose plan links no contract (a request that
changes only the screen) is attested without endpoints, so it can replace the
entry it corrected and the next request of that screen can be planned.

Hermetic: the synthetic record_merge of test_registry_area_attribution and the
temporary git history of test_t7_registry_supersede (no network, no gh).
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from pilot.orchestrator import implemented_registry as registry
from pilot.orchestrator.reuse_assessment import ReuseBlocked, assess, index
from pilot.orchestrator.test_registry_area_attribution import MERGE, PR, command
from pilot.orchestrator.test_t7_registry_supersede import (  # noqa: F401  (fixture)
    OBLIGATION, RULE, _correction, _entry, _registry, _reuse_report, history)

REASON = "CONTRACT_ENDPOINTS_NOT_DERIVABLE"
OPENAPI = "contracts/demo.openapi.yaml"


def _record(endpoints=None, rules=(RULE,), raw=b"x", **extra):
    lot = {"id": "SOL-1", "area": "FRONTEND", "write_paths": ["x/file"],
           "requirement_ids": ["REQ-UI"], **extra}
    plan = {"bindings": [{"lot_id": "SOL-1", "task_name": "req9task1"}]}

    def json_at(root, commit, path):
        return plan if path == "pilot/runs/req-9/chain_plan.json" else None

    with (patch.object(registry, "command", side_effect=command),
          patch.object(registry, "_plans", return_value=[("req-9", {"lots": [lot]}, {})]),
          patch.object(registry, "json_at", side_effect=json_at),
          patch.object(registry, "_rules", return_value=None if rules is None else list(rules)),
          patch.object(registry, "_contract_endpoints", return_value=endpoints),
          patch.object(registry, "git_file", return_value=raw)):
        return registry.record_merge(Path("/tmp"), MERGE, PR, current_sha=MERGE)


def test_screen_only_lot_is_attested_and_says_it_has_no_contract():
    row = _record()
    assert (row["status"], row["reasons"], row["endpoints"]) == ("ATTESTED", [], [])
    assert row["contract_link"] == "NONE_IN_PLAN"
    assert row["rule_codes"] == [RULE]


@pytest.mark.parametrize("extra", [
    {"area": "BACKEND"},                                   # serves the API
    {"area": "CONTRATO"},
    {"contract_context_ref": OPENAPI},                     # named, not readable
    {"contract_context_ref": ""},                          # malformed, not absent
    {"write_paths": ["x/file", OPENAPI]},                  # writes a contract
    {"lot_kind": "CHARACTERIZATION"},
])
def test_everything_else_without_endpoints_stays_not_derivable(extra):
    row = _record(**extra)
    assert row["status"] == "NO_DERIVABLE" and REASON in row["reasons"]
    assert "contract_link" not in row


def test_a_linked_screen_keeps_its_endpoints_and_shape():
    row = _record(endpoints=["GET /api/demo"], contract_context_ref=OPENAPI)
    assert row["status"] == "ATTESTED" and row["endpoints"] == ["GET /api/demo"]
    assert "contract_link" not in row


def test_the_missing_contract_hides_no_other_reason():
    assert _record(rules=None)["reasons"] == ["RULE_BINDING_MISSING"]
    row = _record(raw=None)
    assert row["status"] == "NO_DERIVABLE" and "INTEGRATED_FILES_MISSING" in row["reasons"]


def _planned(root, older, newer, v, u_new, second):
    first = _entry("req-1", older, [v, u_new], area="FRONTEND")
    row = _entry("req-2", newer, [u_new], area="FRONTEND")
    row.update({k: second[k] for k in ("status", "reasons", "contract_link") if k in second})
    entries = registry.mark_superseded(root, [first, row])
    return assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)


def test_next_request_of_the_screen_is_planned_after_a_screen_only_lot(history):
    root, older, v, u_new = history
    newer = _correction(root, older, _reuse_report(older))
    out = _planned(root, older, newer, v, u_new, _record())
    assert out["obligations"][0]["evidence"]["merge_sha"] == newer
    # Before CHG-1327 the same lot was registered like this, and T7 stopped.
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
        _planned(root, older, newer, v, u_new, {"status": "NO_DERIVABLE", "reasons": [REASON]})


def test_without_a_recorded_relation_it_still_blocks(history):
    root, older, v, u_new = history
    newer = _correction(root, older, None)
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
        _planned(root, older, newer, v, u_new, _record())
