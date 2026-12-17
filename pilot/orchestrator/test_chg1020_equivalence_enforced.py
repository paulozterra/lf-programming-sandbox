"""CHG-1020 (owner decision 17/12/2026): the ENFORCED mode of CHG-1019, ready
to be activated after the rehearsal. A new request's receipt reuses a rule
whose new content main already meets; a stored receipt replays its own
verdict without a database; SHADOW is the way back. Real inputs are read at
fixed commits (CHG-0972)."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot import pinned_repo  # noqa: E402
from pilot.config.project_config import repo_storage  # noqa: E402
from pilot.orchestrator import content_equivalence as ce, reuse_assessment as ra  # noqa: E402

RULE = "SBX-SALY-LOGIN-R-DATA-ACCOUNTS"
# main with #1419 integrated: the ficha v6.2 schema; the registry names
# req-1306's DATA lot (merge 54a34c8e) as the rule's implementation.
MAIN_2F839E67 = "2f839e6783ca3b1cee085f7fcd80416f48069bc1"
REQ1306_DATA_MERGE = "54a34c8ecfe1f2868990f51eac4a50eaca48d330"


def _package():
    return pinned_repo.read_json(f"{repo_storage()['requests_root']}/req-1364/analysis.json", MAIN_2F839E67)


def _registry():
    return pinned_repo.read_json("pilot/registry/implemented.json", MAIN_2F839E67)


def _requirement(package):
    return next(r for r in package["requirements"] if r.get("source_requirement_id") == RULE)


def _migrations():
    names = pinned_repo.files("apps/time-service/src/main/resources/db/migration", MAIN_2F839E67)
    return sorted((p for p in names if Path(p).name.startswith("V")),
                  key=lambda p: int(Path(p).name[1:].split("__")[0]))


def _rows(hashes=("H", "H", "H", "H")):
    seed = [("checker@saly.test", "Operador demo", "SBX-SALY-PROFILE-CHECKER", "ACTIVE"),
            ("maker@saly.test", "Preparador demo", "SBX-SALY-PROFILE-MAKER", "ACTIVE"),
            ("limitado@saly.test", "Consulta demo", "SBX-SALY-PROFILE-LIMITED", "ACTIVE"),
            ("inactivo@saly.test", "Inactivo demo", "SBX-SALY-PROFILE-LIMITED", "INACTIVE")]
    rows = [{"id": i + 1, "email": e, "display_name": n, "profile": p, "status": s,
             "password_hash": hashes[i], "portal_empresas": True, "created_at": "T", "updated_at": "T"}
            for i, (e, n, p, s) in enumerate(seed)]
    migrations = _migrations()
    evidence = {"migrations": migrations, "table": "saly_accounts", "rows": 4,
                "migrations_sha256": ce.migrations_digest_at(ROOT, MAIN_2F839E67, migrations)}
    return lambda root, table: (rows, dict(evidence, table=table))


@pytest.fixture
def context(monkeypatch):
    # The registered files' read-only context is the existing reuse helper,
    # unchanged by CHG-1020; here it is fixed so the test does not read the tree.
    monkeypatch.setattr(ra, "_verified_context",
                        lambda root, entry: [{"path": "apps/x/V3.sql", "sha256": "a" * 64}])


def _receipt(package):
    rid = _requirement(package)["requirement_id"]
    return {"obligations": [
        {"requirement_id": rid, "decision": "EXTEND",
         "evidence": {"kind": "schema_module", "key": "saly_accounts"}},
        {"requirement_id": "REQ-OTHER", "decision": "BUILD_NEW", "evidence": {"kind": "sin coincidencias"}}]}


def test_the_repository_config_is_enforced_and_shadow_is_the_way_back(tmp_path):
    assert ce.mode() == ("ENFORCED", None)
    cfg = json.loads(ce.CONFIG.read_text("utf-8"))
    assert '"mode": "SHADOW"' in cfg["note"]
    back = tmp_path / "c.json"
    back.write_text(json.dumps(dict(cfg, mode="SHADOW")), "utf-8")
    assert ce.mode(back) == ("SHADOW", None)
    # An unreadable or invalid config never activates anything.
    assert ce.mode(tmp_path / "missing.json") == ("SHADOW", "CONFIG_ILEGIBLE")
    back.write_text(json.dumps(dict(cfg, mode="ON")), "utf-8")
    assert ce.mode(back) == ("SHADOW", "CONFIG_INVALIDA")


def test_the_policy_names_the_base_commit():
    assert ce.policy_valid(ce.policy(MAIN_2F839E67))
    assert not ce.policy_valid({"version": ce.VERSION})
    assert not ce.policy_valid(dict(ce.policy(MAIN_2F839E67), base_commit="main"))
    assert not ce.policy_valid(dict(ce.policy(MAIN_2F839E67), extra=1))


def test_a_new_receipt_reuses_the_proven_rule_and_keeps_the_rest(context):
    package, registry = _package(), _registry()
    policy = ce.policy(MAIN_2F839E67)
    receipt, proof = ce.enforce(_receipt(package), package, registry, ROOT, policy, None, rows_of=_rows())
    assert [r["result"] for r in proof["requirements"]] == [ce.VERIFIED]
    data, other = receipt["obligations"]
    assert data["decision"] == "REUSE_AS_IS" and data["write_paths"] == []
    assert data["evidence"]["kind"] == ce.EQUIVALENT_EVIDENCE
    assert data["evidence"]["merge_sha"] == REQ1306_DATA_MERGE
    assert data["evidence"]["delta"] == [{"op": "ADD", "path": "/schema/seed[3]/password_hash_source"}]
    assert other == _receipt(package)["obligations"][1]
    assert receipt["rule_equivalence"] == policy
    assert ce.enforced_lines(proof) == [
        f"T7_CONTENT_EQUIVALENCE:ENFORCED:{RULE}:DATA:VERIFICADA:DATA_SEED",
        f"T7_CONTENT_EQUIVALENCE:ENFORCED:REUSADA:{_requirement(package)['requirement_id']}:DATA",
        "API_CALLS:T7_CONTENT_EQUIVALENCE:0"]


def test_what_main_does_not_meet_is_planned_as_today(context):
    package, registry = _package(), _registry()
    receipt, proof = ce.enforce(_receipt(package), package, registry, ROOT, ce.policy(MAIN_2F839E67),
                                None, rows_of=_rows(("H", "H", "H", "X")))
    assert proof["requirements"][0]["result"] == ce.NOT_VERIFIED
    assert receipt["obligations"] == _receipt(package)["obligations"]


def test_a_stored_receipt_replays_its_verdict_without_a_database(context):
    package, registry = _package(), _registry()
    policy = ce.policy(MAIN_2F839E67)
    stored, _ = ce.enforce(_receipt(package), package, registry, ROOT, policy, None, rows_of=_rows())

    def no_database(root, table):
        raise AssertionError("a replay never opens a database")
    again, proof = ce.enforce(_receipt(package), package, registry, ROOT, policy, stored, rows_of=no_database)
    assert json.dumps(again, sort_keys=True) == json.dumps(stored, sort_keys=True)
    assert proof["requirements"][0]["result"] == ce.VERIFIED


@pytest.mark.parametrize("tamper", [
    lambda e: e.update(current="0" * 64),
    lambda e: e.update(delta=[]),
    lambda e: e.update(verifier="OTRO"),
    lambda e: e["base"].update(migrations_sha256="0" * 64),
    lambda e: e["base"].update(migrations=e["base"]["migrations"][:-1]),
])
def test_a_stored_verdict_that_no_longer_holds_stops_as_a_drift(context, tamper):
    package, registry = _package(), _registry()
    policy = ce.policy(MAIN_2F839E67)
    stored, _ = ce.enforce(_receipt(package), package, registry, ROOT, policy, None, rows_of=_rows())
    stored = copy.deepcopy(stored)
    tamper(stored["obligations"][0]["evidence"])
    with pytest.raises(ra.ReuseBlocked, match="EQUIVALENCIA_DRIFT"):
        ce.enforce(_receipt(package), package, registry, ROOT, policy, stored)


def test_a_stored_equivalent_row_the_package_no_longer_programs_is_a_drift(context):
    package, registry = _package(), _registry()
    policy = ce.policy(MAIN_2F839E67)
    stored, _ = ce.enforce(_receipt(package), package, registry, ROOT, policy, None, rows_of=_rows())
    stored = copy.deepcopy(stored)
    stored["obligations"][1]["evidence"] = dict(stored["obligations"][0]["evidence"])
    with pytest.raises(ra.ReuseBlocked, match="EQUIVALENCIA_DRIFT"):
        ce.enforce(_receipt(package), package, registry, ROOT, policy, stored)


def test_a_receipt_without_the_policy_is_replayed_as_it_was(tmp_path, monkeypatch):
    folder = tmp_path / "req-1"
    folder.mkdir()
    monkeypatch.setattr(ra, "storage_path", lambda kind, root: tmp_path)
    assert ra.stored_rule_equivalence(tmp_path, "req-1") == (False, None)
    (folder / "reuse_assessment.json").write_text(json.dumps({"obligations": []}), "utf-8")
    assert ra.stored_rule_equivalence(tmp_path, "req-1") == (True, None)
    (folder / "reuse_assessment.json").write_text(
        json.dumps({"rule_equivalence": ce.policy(MAIN_2F839E67)}), "utf-8")
    assert ra.stored_rule_equivalence(tmp_path, "req-1") == (True, ce.policy(MAIN_2F839E67))
    (folder / "reuse_assessment.json").write_text(json.dumps({"rule_equivalence": {"version": 1}}), "utf-8")
    with pytest.raises(ra.ReuseBlocked, match="EQUIVALENCIA_POLITICA"):
        ra.stored_rule_equivalence(tmp_path, "req-1")


def test_t7_enforces_only_for_a_new_request_and_keeps_stored_receipts():
    source = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    block = source[source.index("equivalence_mode, equivalence_problem = content_equivalence.mode()"):
                   source.index("decisions = reuse[\"obligations\"]")]
    assert "stored_rule_equivalence(root, slug)" in block
    assert ("if not equivalence_present and decision_gate and equivalence_mode == \"ENFORCED\""
            in block)
    assert "rule_equivalence=equivalence" in block


def test_pg06_replays_from_a_view_without_git(context, tmp_path):
    """PG-06 replays from a historical view (no git): the history is read
    from git_root, the registered files from the view."""
    package, registry = _package(), _registry()
    policy = ce.policy(MAIN_2F839E67)
    stored, _ = ce.enforce(_receipt(package), package, registry, ROOT, policy, None, rows_of=_rows())
    again, _ = ce.enforce(_receipt(package), package, registry, tmp_path, policy, stored, git_root=ROOT)
    assert again == stored


def test_pg06_checks_the_policy_and_the_producer_version():
    source = (ROOT / "pilot/orchestrator/pg06_baseline.py").read_text("utf-8")
    producers = source[source.index("def reproduce_sources"):source.index("HISTORICAL_PRODUCER_VERSION_UNAVAILABLE")]
    # After reuse_assessment.py: an older source already stopped there with its typed code.
    assert producers.index('"pilot/orchestrator/reuse_assessment.py"') < producers.index(
        '"pilot/orchestrator/content_equivalence.py"')
    replay = source[source.index('equivalence=ledger.get("rule_equivalence")'):]
    assert replay.index("content_equivalence.enforce(replay,package,registry,historical,") < replay.index(
        "if replay!=ledger:")
    assert "git_root=root" in replay[:replay.index("if replay!=ledger:")]


@pytest.mark.skipif(not os.environ.get(ce.DSN_ENV) or shutil.which("psql") is None,
                    reason="needs the disposable PostgreSQL of the CP3.3 job")
def test_the_whole_cycle_on_a_real_database(context, tmp_path):
    """Prove on main's real migrations, write the receipt, replay it with git
    only: the stored migrations' sha256 is the one git gives at the base."""
    tree = tmp_path / "main"
    tree.mkdir()
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", MAIN_2F839E67, "apps"],
                             capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
    package, registry = _package(), _registry()
    policy = ce.policy(MAIN_2F839E67)
    stored, proof = ce.enforce(_receipt(package), package, registry, tree, policy, None, git_root=ROOT)
    assert proof["requirements"][0]["result"] == ce.VERIFIED, proof
    assert stored["obligations"][0]["evidence"]["base"]["table"] == "sbx_saly_accounts"

    def no_database(root, table):
        raise AssertionError("a replay never opens a database")
    again, _ = ce.enforce(_receipt(package), package, registry, tmp_path, policy, stored,
                          rows_of=no_database, git_root=ROOT)
    assert again == stored
