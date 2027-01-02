"""CHG-1328: the lot of an inherited defect may also write the files its
proposed correction names, only if the registry attributes them to the same
rule and area. No network; reports are read from a temporary git repository."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
from pilot.orchestrator import inherited_defects as ind                     # noqa: E402
from pilot.orchestrator import reuse_assessment as ra                       # noqa: E402
from test_t7_open_findings import (BACKEND, DATA, FRONTEND, _commit, _finding,  # noqa: E402
                                   _report, _write, repo)                   # noqa: E402,F401

RULE, LIB = "SBX-X-R-SAFE", "frontend/src/lib/x.ts"
SHARED = "frontend/src/lib/shared.ts"
SCOPE = ra.CORRECTION_SCOPE_POLICY


def _ref(root, rel):
    return {"path": rel, "sha256": hashlib.sha256((root / rel).read_bytes()).hexdigest()}


def _open(root, targets, file=FRONTEND, request="req-1"):
    """The finding policy of a request after an audit that proposes ``targets``."""
    for rel in (LIB, SHARED):
        _write(root, rel, "export const x = 1;\n")
    _report(root, request, [{**_finding("F-A", RULE, file), "correction": {"code": "c", "targets": targets}}])
    return ra.finding_policy(ra.collect_findings(root, _commit(root), "req-9"), {RULE})[0]


def _registry(root, files, rule=RULE):
    return {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1", "entries": [
        {"request": "req-1", "lot": "SOL-001", "merge_sha": "a" * 40, "status": "ATTESTED", "reasons": [],
         "area": "FRONTEND", "endpoints": [], "rule_codes": [rule], "requirement_ids": ["REQ-" + rule],
         "files": [_ref(root, rel) for rel in files]}]}


def _assess(root, policy, registry, scope=SCOPE, area="FRONTEND"):
    return ra.assess({"schema_version": "T7_CODE_INDEX_V1", "entries": []},
                     [{"requirement_id": "REQ-" + RULE, "source_requirement_id": RULE,
                       "scope_id": "SCOPE-X", "execution_area": area}],
                     registry=registry, root=root, finding_policy=policy,
                     **({"correction_scope": ra.correction_scope_input(root, policy, scope)} if scope else {}))


def _row(root, targets, files, **more):
    return _assess(root, _open(root, targets), _registry(root, files), **more)["obligations"][0]


def test_a_proposed_file_the_registry_gives_to_the_rule_is_opened(repo):
    row = _row(repo, [FRONTEND, LIB], [FRONTEND, LIB, SHARED])
    assert row["decision"] == "EXTEND" and row["write_paths"] == [FRONTEND, LIB]
    assert row["path"] == FRONTEND and row["evidence"]["correction_files"] == [LIB]
    assert SHARED not in row["write_paths"]    # the registry has it, the correction does not ask for it


@pytest.mark.parametrize("targets", [
    [FRONTEND, SHARED],                      # the registry does not give it to the rule
    [FRONTEND, "frontend/src/lib"],          # a folder opens nothing
    [FRONTEND, "frontend/src/lib/../lib/x.ts"], [FRONTEND, "/" + LIB],
    [FRONTEND, "frontend/src/lib/none.ts"], [FRONTEND], [], None, "frontend/src/lib/x.ts", [None, 3]])
def test_anything_else_stays_closed(repo, targets):
    row = _row(repo, targets, [FRONTEND, LIB])
    assert row["write_paths"] == [FRONTEND] and "correction_files" not in row["evidence"]


def test_a_file_of_another_area_stays_a_read_only_dependency(repo):
    row = _row(repo, [FRONTEND, BACKEND], [FRONTEND, BACKEND])
    assert row["write_paths"] == [FRONTEND] and "correction_files" not in row["evidence"]
    assert [x["path"] for x in row["reuse_context"]] == [BACKEND]


def test_a_project_test_stays_closed_and_is_reported(repo):
    """A test the registry attributes to the rule is of the area, not code of a lot."""
    service = BACKEND.replace("XController", "XService")
    test = "apps/time-service/src/test/java/lf/sandbox/time/x/XCharacterizationTest.java"
    for rel in (service, test):
        _write(repo, rel, "class X {}\n")
    policy = _open(repo, [BACKEND, service, test], file=BACKEND)
    registry = _registry(repo, [BACKEND, service, test])
    registry["entries"][0]["area"] = "BACKEND"
    report = _assess(repo, policy, registry, area="BACKEND")
    row, = report["obligations"]
    assert row["write_paths"] == [BACKEND, service] and row["evidence"]["correction_files"] == [service]
    lot = {"id": "SOL-001", "area": "BACKEND", "requirement_ids": ["REQ-" + RULE], "write_paths": row["write_paths"]}
    found, = ind.outside_scope(repo, {**report, ind.KEY: {"version": ind.VERSION, "mode": ind.SHADOW}}, [lot])
    assert found["files"] == [{"path": test, "other_lots": []}]


def test_a_receipt_without_the_policy_is_as_before(repo):
    policy = _open(repo, [FRONTEND, LIB])
    registry = _registry(repo, [FRONTEND, LIB])
    before = _assess(repo, policy, registry, scope=None)
    assert ra.CORRECTION_SCOPE_KEY not in before
    assert before["obligations"][0]["write_paths"] == [FRONTEND]
    assert "correction_files" not in before["obligations"][0]["evidence"]
    after = _assess(repo, policy, registry)
    assert after.pop(ra.CORRECTION_SCOPE_KEY) == SCOPE and after["finding_policy"] == before["finding_policy"]


def test_the_replay_reads_the_recorded_report_and_not_a_later_one(repo):
    policy = _open(repo, [FRONTEND, LIB])
    registry = _registry(repo, [FRONTEND, LIB, SHARED])
    first = _assess(repo, policy, registry)
    _report(repo, "req-1", [{**_finding("F-A", RULE, FRONTEND), "correction": {"targets": [SHARED]}}])
    _commit(repo)
    assert _assess(repo, policy, registry) == first


def test_an_unreadable_report_opens_nothing_and_does_not_stop(repo):
    policy = _open(repo, [FRONTEND, LIB])
    policy["reports"] = {k: "0" * 40 for k in policy["reports"]}
    assert ind.correction_files(repo, policy) == {}
    assert _assess(repo, policy, _registry(repo, [FRONTEND, LIB]))["obligations"][0]["write_paths"] == [FRONTEND]


@pytest.mark.parametrize("kind", ["declared_screen_dependency", "exact_rule_reference", "schema_module",
                                  "registered_foreign_service", None])
def test_only_the_registry_of_this_rule_attributes_a_file(repo, kind):
    row = {"evidence": {"kind": kind}}
    args = ("FRONTEND", [{"path": LIB}], [{"finding": "req-1:F-A"}], {"req-1:F-A": [LIB]})
    assert ra._correction_files(row, *args) == set()
    assert ra._correction_files({"evidence": {"kind": "registered_rule"}}, *args) == {LIB}


def test_data_keeps_its_own_rule(repo):
    row = {"evidence": {"kind": "registered_rule"}}
    assert ra._correction_files(row, "DATA", [{"path": DATA}], [{"finding": "req-1:F-A"}],
                                {"req-1:F-A": [DATA]}) == set()


@pytest.mark.parametrize("bad", [{}, {"version": "X"}, {**SCOPE, "files": [LIB]}])
def test_an_altered_policy_stops(repo, bad):
    with pytest.raises(ra.ReuseBlocked, match="ALCANCE_CORRECCION"):
        _assess(repo, _open(repo, [FRONTEND, LIB]), _registry(repo, [FRONTEND, LIB]), scope=bad or {"x": 1})
    folder = repo / "pilot/runs/req-9"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "reuse_assessment.json").write_text(json.dumps({ra.CORRECTION_SCOPE_KEY: bad}), "utf-8")
    with pytest.raises(ra.ReuseBlocked, match="ALCANCE_CORRECCION"):
        ra.stored_correction_scope(repo, "req-9")


def test_stored_policy_distinguishes_new_old_and_recorded_receipts(repo):
    assert ra.stored_correction_scope(repo, "req-9") == (False, None)
    folder = repo / "pilot/runs/req-9"
    folder.mkdir(parents=True)
    (folder / "reuse_assessment.json").write_text("{}", "utf-8")
    assert ra.stored_correction_scope(repo, "req-9") == (True, None)
    (folder / "reuse_assessment.json").write_text(json.dumps({ra.CORRECTION_SCOPE_KEY: SCOPE}), "utf-8")
    assert ra.stored_correction_scope(repo, "req-9") == (True, SCOPE)


def test_the_notice_names_only_what_stayed_closed(repo):
    policy = _open(repo, [FRONTEND, LIB, SHARED])
    report = _assess(repo, policy, _registry(repo, [FRONTEND, LIB]))
    reuse = {**report, ind.KEY: {"version": ind.VERSION, "mode": ind.SHADOW}}
    lot = {"id": "SOL-001", "area": "FRONTEND", "requirement_ids": ["REQ-" + RULE],
           "write_paths": report["obligations"][0]["write_paths"]}
    found, = ind.outside_scope(repo, reuse, [lot])
    assert found["files"] == [{"path": SHARED, "other_lots": []}]
