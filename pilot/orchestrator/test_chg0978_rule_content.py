"""CHG-0978 (owner decision 15/12/2026, option 1): a rule is reused as is
only if its content is the same as when it was implemented; if it changed,
it is programmed again and examined.

Every real input is read at the fixed main commit that holds it (CHG-0972),
never from the live tree.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import implemented_registry, rule_fingerprint
from pilot.orchestrator.reuse_assessment import (RULE_CONTENT_POLICY, ReuseBlocked, assess,
                                                 index, stored_rule_content)

ROOT = Path(__file__).resolve().parents[2]
REQUESTS = pinned_repo.storage_roots()[0]
# main once #1393 and #1394 (CHG-0971) were integrated
MAIN_D4046F7 = "d4046f76a20b3dfbd0f5312ae310afd7aa0a3a77"
LOCKOUT = "SBX-SALY-LOGIN-R-SECURITY-LOCKOUT"
ACCOUNTS = "SBX-SALY-LOGIN-R-DATA-ACCOUNTS"


def _package(request: str = "req-1364") -> dict:
    return pinned_repo.read_json(f"{REQUESTS}/{request}/analysis.json", MAIN_D4046F7)


def _registry() -> dict:
    return pinned_repo.read_json("pilot/registry/implemented.json", MAIN_D4046F7)


def _row(package: dict, rule: str) -> dict:
    return next(r for r in package["applicable_rules"] if r["rule_code"] == rule)


def _content(package: dict) -> dict:
    return {"policy": dict(RULE_CONTENT_POLICY), "current": rule_fingerprint.current(package),
            "git_root": ROOT}


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    """The whole tree at the fixed commit: the code index reads its files."""
    dest = pinned_repo.checkout(tmp_path_factory.mktemp("main") / "repo", MAIN_D4046F7, paths=None)
    return dest, index(dest)


def _by_id(report: dict) -> dict:
    return {r["requirement_id"]: r for r in report["obligations"]}


# --- the fingerprint ---------------------------------------------------------

def test_fingerprint_is_stable_and_ignores_key_order_and_the_area_declaration():
    package = _package()
    value = rule_fingerprint.fingerprint(package, LOCKOUT)
    assert value == rule_fingerprint.fingerprint(copy.deepcopy(package), LOCKOUT)
    reordered = copy.deepcopy(package)
    row = _row(reordered, LOCKOUT)
    row["valor_config"] = dict(reversed(list(row["valor_config"].items())))
    assert rule_fingerprint.fingerprint(reordered, LOCKOUT) == value
    # obligation_areas decides the partition (CHG-0971), not the content
    declared = copy.deepcopy(package)
    _row(declared, LOCKOUT)["valor_config"]["obligation_areas"] = ["BACKEND"]
    assert rule_fingerprint.fingerprint(declared, LOCKOUT) == value


def test_fingerprint_changes_with_configuration_description_or_linked_ficha():
    package = _package()
    value = rule_fingerprint.fingerprint(package, LOCKOUT)
    config = copy.deepcopy(package)
    _row(config, LOCKOUT)["valor_config"]["policy"] = "otra"
    assert rule_fingerprint.fingerprint(config, LOCKOUT) != value
    described = copy.deepcopy(package)
    requirement = next(r for r in described["requirements"]
                       if r["requirement_id"] == _row(described, LOCKOUT)["requirement_id"])
    requirement["outcome"] = str(requirement.get("outcome")) + " (otra)"
    assert rule_fingerprint.fingerprint(described, LOCKOUT) != value
    content = rule_fingerprint.content(package, LOCKOUT)
    assert content["version"] == "SBX_RULE_CONTENT_V1" and content["requirement"] is not None


def test_unknown_or_duplicated_rule_has_no_fingerprint():
    package = _package()
    assert rule_fingerprint.fingerprint(package, "SBX-NO-EXISTE") is None
    twice = copy.deepcopy(package)
    twice["applicable_rules"].append(copy.deepcopy(_row(twice, LOCKOUT)))
    assert rule_fingerprint.fingerprint(twice, LOCKOUT) is None


def test_data_scope_covers_only_the_schema():
    package = _package()
    data = rule_fingerprint.content(package, ACCOUNTS, "DATA")
    assert data["scope"] == "DATA" and set(data) == {"version", "rule_code", "scope", "schema"}
    other = copy.deepcopy(package)
    _row(other, ACCOUNTS)["valor_config"]["email_normalization"] = "otra"
    assert (rule_fingerprint.fingerprint(other, ACCOUNTS, "DATA")
            == rule_fingerprint.fingerprint(package, ACCOUNTS, "DATA"))
    assert (rule_fingerprint.fingerprint(other, ACCOUNTS, "BACKEND")
            != rule_fingerprint.fingerprint(package, ACCOUNTS, "BACKEND"))
    # a rule without a schema keeps its whole content in the DATA scope too
    assert (rule_fingerprint.fingerprint(package, LOCKOUT, "DATA")
            == rule_fingerprint.fingerprint(package, LOCKOUT))
    assert set(rule_fingerprint.current(package)) == {"*", "DATA"}


# --- the registered fingerprint ----------------------------------------------

def _entry(rule: str, area: str) -> dict:
    return next(e for e in _registry()["entries"]
                if rule in e.get("rule_codes", []) and e["area"] == area)


def test_registered_prefers_the_stored_fingerprint():
    entry = dict(_entry(LOCKOUT, "BACKEND"), rule_fingerprints={LOCKOUT: "a" * 64})
    assert rule_fingerprint.registered(ROOT, entry, LOCKOUT) == "a" * 64


def test_registered_of_a_legacy_entry_is_derived_with_git_at_its_merge():
    entry = _entry(LOCKOUT, "BACKEND")
    assert "rule_fingerprints" not in entry
    then = pinned_repo.read_json(f"{REQUESTS}/{entry['request']}/analysis.json", entry["merge_sha"])
    assert (rule_fingerprint.registered(ROOT, entry, LOCKOUT)
            == rule_fingerprint.fingerprint(then, LOCKOUT, "BACKEND"))


def test_registered_is_none_when_it_cannot_be_obtained():
    entry = dict(_entry(LOCKOUT, "BACKEND"), request="req-no-existe")
    assert rule_fingerprint.registered(ROOT, entry, LOCKOUT) is None
    assert rule_fingerprint.registered(ROOT, {"area": "BACKEND"}, LOCKOUT) is None


def test_record_merge_stores_the_fingerprints_of_the_lot_rules():
    package = _package()
    got = implemented_registry._fingerprints(package, [LOCKOUT, ACCOUNTS], "DATA")
    assert got == {LOCKOUT: rule_fingerprint.fingerprint(package, LOCKOUT, "DATA"),
                   ACCOUNTS: rule_fingerprint.fingerprint(package, ACCOUNTS, "DATA")}


# --- the reuse decision --------------------------------------------------------

def test_real_req_1364_only_the_changed_data_seed_is_not_reused(tree):
    root, code = tree
    package = _package()
    before = assess(code, package["requirements"], registry=_registry(), root=root)
    after = assess(code, package["requirements"], registry=_registry(), root=root,
                   rule_content=_content(package))
    assert {r["decision"] for r in before["obligations"]} == {"REUSE_AS_IS"}
    changed = {k: v for k, v in _by_id(after).items() if v["decision"] != "REUSE_AS_IS"}
    # ficha v6.2 added the inactive account's password source to the seed
    assert sorted(changed) == ["REQ-" + ACCOUNTS]
    row = changed["REQ-" + ACCOUNTS]
    assert row["decision"] == "BUILD_NEW" and row["write_paths"] == []
    assert row["evidence"]["kind"] == "registered_rule_content_changed"
    assert row["evidence"]["registered"] != row["evidence"]["current"]
    assert after["rule_content"] == RULE_CONTENT_POLICY and "rule_content" not in before


def test_changed_behaviour_rule_is_extended_on_all_its_files(tree):
    root, code = tree
    package = _package()
    _row(package, LOCKOUT)["valor_config"]["policy"] = "replayLock"
    rows = _by_id(assess(code, package["requirements"], registry=_registry(), root=root,
                         rule_content=_content(package)))
    row = rows["REQ-" + LOCKOUT]
    entry = _entry(LOCKOUT, "BACKEND")
    assert row["decision"] == "EXTEND"
    # every file of its own area is writable; what stays is read-only context
    # of another area (the area restriction of the reuse assessment)
    assert all(f.get("role") == "DEPENDENCIA" for f in row["reuse_context"])
    assert set(row["write_paths"]) <= {f["path"] for f in entry["files"]}
    assert len(row["write_paths"]) > 1
    assert row["evidence"]["merge_sha"] == entry["merge_sha"]


def test_unobtainable_registered_content_counts_as_changed(tree):
    root, code = tree
    package = _package()
    registry = copy.deepcopy(_registry())
    for entry in registry["entries"]:
        if LOCKOUT in entry.get("rule_codes", []):
            entry["request"] = "req-no-existe"
    rows = _by_id(assess(code, package["requirements"], registry=registry, root=root,
                         rule_content=_content(package)))
    assert rows["REQ-" + LOCKOUT]["decision"] == "EXTEND"
    assert rows["REQ-" + LOCKOUT]["evidence"]["registered"] is None


def test_invalid_policy_or_missing_registry_blocks(tree):
    root, code = tree
    package = _package()
    for content in ({"policy": {"version": "X"}, "current": rule_fingerprint.current(package)},
                    {"policy": dict(RULE_CONTENT_POLICY), "current": {"*": {}}}):
        with pytest.raises(ReuseBlocked):
            assess(code, package["requirements"], registry=_registry(), root=root,
                   rule_content=content)
    with pytest.raises(ReuseBlocked):
        assess(code, package["requirements"], root=root, rule_content=_content(package))


def test_stored_policy_of_a_receipt(tmp_path, monkeypatch):
    from pilot.config import project_config
    folder = project_config.storage_path("requests_root", root=tmp_path) / "req-1"
    folder.mkdir(parents=True)
    assert stored_rule_content(tmp_path, "req-1") == (False, None)
    receipt = folder / "reuse_assessment.json"
    receipt.write_text(json.dumps({"schema_version": "T7_REUSE_ASSESSMENT_V1"}), "utf-8")
    assert stored_rule_content(tmp_path, "req-1") == (True, None)
    receipt.write_text(json.dumps({"rule_content": RULE_CONTENT_POLICY}), "utf-8")
    assert stored_rule_content(tmp_path, "req-1") == (True, RULE_CONTENT_POLICY)
    receipt.write_text(json.dumps({"rule_content": {"version": "X"}}), "utf-8")
    with pytest.raises(ReuseBlocked):
        stored_rule_content(tmp_path, "req-1")


def test_legacy_receipts_on_main_carry_no_policy_and_replay_as_before():
    for path in pinned_repo.files(REQUESTS, MAIN_D4046F7):
        if path.endswith("/reuse_assessment.json"):
            assert "rule_content" not in pinned_repo.read_json(path, MAIN_D4046F7), path
