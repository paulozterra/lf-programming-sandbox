"""CHG-1044: the reuse-assessment evidence that cites one registered entry.

One place shared by the writers of a reuse assessment (reuse_assessment,
content_equivalence) and by its reader that marks superseded registry entries
(implemented_registry._cites), so the two never drift apart again: CHG-0883
read only "registered_rule", and the "registered_rule_content_changed" written
since CHG-0978 left the corrected entry in force (req-1426 → req-1520 stopped in
T7 with REUTILIZACION_INDETERMINADA).

Every kind here names a pilot/registry/implemented.json entry by its merge_sha,
with `key` being the rule code or the endpoint the entry was matched by. The
parity test (test_chg1044_registry_citation) keeps this map equal to the
evidence kinds the writers emit together with a merge_sha.

Data only: no imports, so pilot/orchestrator/implemented_registry.py keeps its
registry-code closure (REGISTRY_CODE) small.
"""
from __future__ import annotations

RULE = "rule"
ENDPOINT = "endpoint"

# kind → what `key` names in the cited entry.
REGISTERED_ENTRY_EVIDENCE = {
    "registered_rule": RULE,                        # same rule, same content (CHG-0883)
    "registered_rule_content_changed": RULE,        # same rule, content changed (CHG-0978)
    "registered_rule_content_equivalent": RULE,     # changed but proven equal (CHG-1020)
    "registered_endpoint_new_rule": ENDPOINT,       # new rule on a registered endpoint
}

# The obligation programs the rule again (it does not just reuse it): only
# these decisions can replace the entry they cite. REUSE_AS_IS never does.
SUPERSEDING_DECISIONS = frozenset({"EXTEND", "BUILD_NEW"})


def cited_entry(row: dict) -> dict | None:
    """The registry citation of one assessment row: its own evidence, or the
    evidence it had before an open audit finding reopened it (reused_evidence).
    None when the row cites no registered entry."""
    evidence = row.get("evidence") if isinstance(row, dict) else None
    if not isinstance(evidence, dict):
        return None
    source = evidence.get("reused_evidence", evidence)
    if (not isinstance(source, dict)
            or source.get("kind") not in REGISTERED_ENTRY_EVIDENCE
            or not isinstance(source.get("key"), str)
            or not isinstance(source.get("merge_sha"), str)):
        return None
    return source


def supersedes(row: dict, rule: str, merge_sha: str) -> bool:
    """True when this row programs `rule` again and cites, as the registered
    implementation of that same rule, the entry merged at `merge_sha`."""
    source = cited_entry(row)
    return (source is not None
            and row.get("decision") in SUPERSEDING_DECISIONS
            and REGISTERED_ENTRY_EVIDENCE[source["kind"]] == RULE
            and source["key"] == rule
            and source["merge_sha"] == merge_sha)
