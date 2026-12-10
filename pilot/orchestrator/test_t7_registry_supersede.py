"""CHG-0883: a correction lot supersedes the earlier registry entry of the
same rule and area.

Hermetic: a temporary git repository, synthetic registries and a fake GitHub
reader (no network, no gh, no database).
- The registry marks the earlier ATTESTED entry superseded_by the later one
  only when the later lot's own reuse assessment (read at its merge) EXTENDs
  that rule citing the earlier merge, and the earlier merge is an ancestor.
- Without that evidence (no citation, another merge cited, other area, not an
  ancestor) nothing is marked.
- assess picks the latest entry; its context keeps the corrected entry's other
  files. Two entries without a recorded relation: REUTILIZACION_INDETERMINADA,
  as before. A single entry: unchanged.
- The CI candidate check uses the same selection (registry_entry).
- A registry PR whose only other change is the mark is attributed to the
  correcting request.
- Golden: the committed registry is unchanged by mark_superseded.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.orchestrator.implemented_registry import mark_superseded  # noqa: E402
from pilot.orchestrator.reuse_assessment import (  # noqa: E402
    ReuseBlocked, assess, index, registry_entry)

RULE = "SBX-Y-R-DATA"
V = "apps/time-service/src/main/resources/db/migration/V2__sbx_y.sql"
U = "apps/time-service/src/main/resources/db/rollback/U2__sbx_y.sql"


def _git(root, *argv):
    return subprocess.run(["git", "-C", str(root), *argv], check=True,
                          capture_output=True, text=True).stdout.strip()


def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return {"path": rel, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _commit(root, message):
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "commit", "-q", "--allow-empty", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _reuse_report(cited_sha, *, rule=RULE, decision="EXTEND", finding=True):
    evidence = {"kind": "registered_rule", "key": rule, "merge_sha": cited_sha}
    if finding:
        evidence = {"kind": "open_audit_finding", "decision_before": "REUSE_AS_IS",
                    "findings": ["req-1:F-X"], "reused_evidence": evidence}
    return {"obligations": [{"requirement_id": "REQ-" + rule, "decision": decision,
                             "evidence": evidence}]}


def _entry(request, merge_sha, files, *, area="DATA", rules=(RULE,)):
    return {"request": request, "lot": "SOL-001", "area": area,
            "requirement_ids": ["REQ-" + r for r in rules], "rule_codes": list(rules),
            "endpoints": [], "files": files, "merge_sha": merge_sha,
            "status": "ATTESTED", "reasons": []}


@pytest.fixture
def history(tmp_path):
    """older merge (V and U), then a correction merge that rewrites U."""
    _git(tmp_path, "init", "-q")
    v = _write(tmp_path, V, "create table y();\n")
    _write(tmp_path, U, "drop table y;\n")
    older = _commit(tmp_path, "older")
    u_new = _write(tmp_path, U, "drop table y;\ndelete from history;\n")
    return tmp_path, older, v, u_new


def _correction(root, older, report):
    if report is not None:
        _write(root, "pilot/runs/req-2/reuse_assessment.json", json.dumps(report))
    return _commit(root, "correction")


def _entries(root, older, newer, v):
    u_old = {"path": U, "sha256": hashlib.sha256(b"drop table y;\n").hexdigest()}
    u_new = {"path": U, "sha256": hashlib.sha256((root / U).read_bytes()).hexdigest()}
    return [_entry("req-1", older, [v, u_old]), _entry("req-2", newer, [u_new])]


def test_correction_with_evidence_marks_the_earlier_entry(history):
    root, older, v, _ = history
    newer = _correction(root, older, _reuse_report(older))
    entries = _entries(root, older, newer, v)
    untouched = copy.deepcopy(entries[1])
    mark_superseded(root, entries)
    assert entries[0]["superseded_by"] == [{"merge_sha": newer, "rule_code": RULE}]
    assert entries[1] == untouched
    # Idempotent over an already marked registry.
    again = copy.deepcopy(entries)
    assert mark_superseded(root, again) == entries


@pytest.mark.parametrize("report", [
    None,                                                 # no reuse assessment
    "OTHER_SHA",                                          # cites another merge
    "OTHER_RULE",                                         # cites another rule
    "REUSE",                                              # not an EXTEND
])
def test_without_evidence_nothing_is_marked(history, report):
    root, older, v, _ = history
    value = {None: None,
             "OTHER_SHA": _reuse_report("c" * 40),
             "OTHER_RULE": _reuse_report(older, rule="SBX-Y-R-OTHER"),
             "REUSE": _reuse_report(older, decision="REUSE_AS_IS")}[report]
    newer = _correction(root, older, value)
    entries = _entries(root, older, newer, v)
    before = copy.deepcopy(entries)
    assert mark_superseded(root, entries) == before


def test_plain_extend_citing_the_entry_also_supersedes(history):
    root, older, v, _ = history
    newer = _correction(root, older, _reuse_report(older, finding=False))
    entries = mark_superseded(root, _entries(root, older, newer, v))
    assert entries[0]["superseded_by"][0]["merge_sha"] == newer


def test_other_area_or_not_an_ancestor_is_not_marked(history):
    root, older, v, _ = history
    newer = _correction(root, older, _reuse_report(older))
    entries = _entries(root, older, newer, v)
    entries[0]["area"] = "BACKEND"
    before = copy.deepcopy(entries)
    assert mark_superseded(root, entries) == before
    # A sibling commit that cites `older` but does not descend from it.
    _git(root, "checkout", "-q", "--orphan", "side")
    _write(root, "pilot/runs/req-2/reuse_assessment.json", json.dumps(_reuse_report(older)))
    sibling = _commit(root, "sibling")
    entries = _entries(root, older, sibling, v)
    before = copy.deepcopy(entries)
    assert mark_superseded(root, entries) == before


def _registry(entries):
    return {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1", "source_main_sha": "a" * 40,
            "entries": entries}


OBLIGATION = {"requirement_id": "REQ-" + RULE, "source_requirement_id": RULE}


def test_assess_picks_the_correction_and_keeps_the_other_files(history):
    root, older, v, u_new = history
    newer = _correction(root, older, _reuse_report(older))
    entries = _entries(root, older, newer, v)
    # Live hashes (the T41 drift lineage needs Train merges; tested elsewhere).
    entries[0]["files"] = [v, u_new]
    mark_superseded(root, entries)
    out = assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)
    row = out["obligations"][0]
    assert row["decision"] == "REUSE_AS_IS"
    assert row["evidence"]["merge_sha"] == newer
    assert sorted(x["path"] for x in row["reuse_context"]) == sorted([U, V])
    assert registry_entry(_registry(entries), OBLIGATION)["merge_sha"] == newer


def test_two_entries_without_relation_still_block(history):
    root, older, v, u_new = history
    newer = _correction(root, older, None)
    entries = _entries(root, older, newer, v)
    entries[0]["files"] = [v, u_new]
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
        assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)
    assert registry_entry(_registry(entries), OBLIGATION) is None


@pytest.mark.parametrize("mark", [
    [{"merge_sha": "d" * 40, "rule_code": RULE}],           # successor absent
    "not-a-list",
    [{"merge_sha": "d" * 40}],
])
def test_an_unprovable_mark_never_selects_silently(history, mark):
    root, older, v, u_new = history
    newer = _correction(root, older, None)
    entries = _entries(root, older, newer, v)
    entries[0]["files"] = [v, u_new]
    entries[0]["superseded_by"] = mark
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
        assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)
    assert registry_entry(_registry(entries), OBLIGATION) is None


def test_a_mark_for_another_rule_does_not_apply(history):
    root, older, v, u_new = history
    newer = _correction(root, older, None)
    entries = _entries(root, older, newer, v)
    entries[0]["files"] = [v, u_new]
    entries[0]["superseded_by"] = [{"merge_sha": newer, "rule_code": "SBX-Y-R-OTHER"}]
    with pytest.raises(ReuseBlocked, match="^REUTILIZACION_INDETERMINADA$"):
        assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)


def test_single_entry_is_unchanged(history):
    root, older, v, u_new = history
    entries = [_entry("req-1", older, [v, u_new])]
    out = assess(index(root), [OBLIGATION], registry=_registry(entries), root=root)
    row = out["obligations"][0]
    assert (row["decision"], row["evidence"]) == ("REUSE_AS_IS", {
        "kind": "registered_rule", "key": RULE, "merge_sha": older})
    assert registry_entry(_registry(entries), OBLIGATION) == entries[0]


def test_registry_pr_with_a_mark_is_attributed_to_the_correcting_request(monkeypatch):
    from pilot import request_failure_notify as notify
    older = _entry("req-1095", "1" * 40, [])
    newer = _entry("req-1201", "2" * 40, [])
    marked = {**older, "superseded_by": [{"merge_sha": "2" * 40, "rule_code": RULE}]}
    blobs = {"main": [older], "f" * 40: [marked, newer]}

    class Api:
        def api(self, method, path):
            ref = path.rsplit("?ref=", 1)[1]
            raw = json.dumps({"entries": blobs[ref]}).encode()
            return {"content": base64.b64encode(raw).decode()}

    monkeypatch.setattr(notify, "_plan_lots", lambda slug: {"SOL-001"})
    assert notify.registry_request(Api(), "f" * 40) == 1201
    # A real change to the earlier entry still names a second request.
    blobs["f" * 40] = [{**marked, "status": "NO_DERIVABLE"}, newer]
    assert notify.registry_request(Api(), "f" * 40) is None


def test_committed_registry_is_unchanged_by_the_mark():
    # CHG-0922: the code that marks may run ahead of the committed registry
    # (the governed registry sync brings the new marks after the merge). The
    # mark only ever adds superseded_by: every other field, every entry and
    # every mark already committed stay as they are.
    registry = json.loads((ROOT / "pilot/registry/implemented.json").read_text("utf-8"))
    before = copy.deepcopy(registry["entries"])
    after = mark_superseded(ROOT, registry["entries"])
    assert len(after) == len(before)
    strip = lambda row: {k: v for k, v in row.items() if k != "superseded_by"}  # noqa: E731
    for old, new in zip(before, after):
        assert strip(old) == strip(new)
        assert all(mark in new.get("superseded_by", []) for mark in old.get("superseded_by", []))
