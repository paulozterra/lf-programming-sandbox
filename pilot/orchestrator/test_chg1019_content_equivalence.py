"""CHG-1019 (owner decision 16/12/2026): prove that main already meets a rule's
new content, in SHADOW. Real inputs are read at fixed commits (CHG-0972); the
database test runs where a disposable PostgreSQL is available (the CP3.3 job
of the CI, SELECTOR_EXP_TEST_DSN) and is skipped elsewhere."""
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
from pilot.orchestrator import content_equivalence as ce, rule_fingerprint as rf, rule_ledger  # noqa: E402

RULE = "SBX-SALY-LOGIN-R-DATA-ACCOUNTS"
# req-1306's DATA lot registered the rule (fingerprint 322f9b5b…, ficha v4/v5).
REQ1306_DATA_MERGE = "54a34c8ecfe1f2868990f51eac4a50eaca48d330"
REGISTERED = "322f9b5bb83b61c2ab2e26406044518b5c893eab81a6ea3cf01e24c091604d01"
# main with #1419 integrated: req-1364's analysis carries the ficha v6.2 schema.
MAIN_2F839E67 = "2f839e6783ca3b1cee085f7fcd80416f48069bc1"
CURRENT = "b416f06b85dfaa5aa6a7bb395fb310cca0da9f10956b51900ef088e3e09165ea"
ENTRY = {"request": "req-1306", "area": "DATA", "merge_sha": REQ1306_DATA_MERGE,
         "rule_codes": [RULE], "rule_fingerprints": {RULE: REGISTERED}}


def _real():
    old, reason = ce.registered_content(ROOT, ENTRY, RULE, "DATA")
    analysis = pinned_repo.read_json(f"{repo_storage()['requests_root']}/req-1364/analysis.json", MAIN_2F839E67)
    new = rf.content(analysis, RULE, "DATA")
    return old, reason, new


def _rows(hashes=("H", "H", "H", "H"), names=None):
    seed = [("checker@saly.test", "Operador demo", "SBX-SALY-PROFILE-CHECKER", "ACTIVE"),
            ("maker@saly.test", "Preparador demo", "SBX-SALY-PROFILE-MAKER", "ACTIVE"),
            ("limitado@saly.test", "Consulta demo", "SBX-SALY-PROFILE-LIMITED", "ACTIVE"),
            ("inactivo@saly.test", "Inactivo demo", "SBX-SALY-PROFILE-LIMITED", "INACTIVE")]
    rows = []
    for i, (email, name, profile, status) in enumerate(seed):
        rows.append({"id": i + 1, "email": email, "display_name": (names or {}).get(i, name),
                     "profile": profile, "status": status, "password_hash": hashes[i],
                     "portal_empresas": True, "created_at": "T", "updated_at": "T"})
    return lambda root, table: (rows, {"table": table, "rows": len(rows), "stub": True})


def test_the_registered_content_is_rebuilt_exactly_and_the_delta_is_one_leaf():
    old, reason, new = _real()
    assert reason == "OK"
    assert ce.delta(old, new) == [
        {"op": "ADD", "path": "/schema/seed[3]/password_hash_source",
         "new": "app.saly.auth.default-password-bcrypt"}]
    import hashlib
    assert hashlib.sha256(ce._canonical(new)).hexdigest() == CURRENT


def test_a_content_that_does_not_hash_to_the_registered_fingerprint_proves_nothing():
    entry = dict(ENTRY, rule_fingerprints={RULE: "0" * 64})
    assert ce.registered_content(ROOT, entry, RULE, "DATA") == (None, "DELTA_NO_REPRODUCIBLE")
    assert ce.registered_content(ROOT, {"area": "DATA"}, RULE, "DATA") == (None, "DELTA_SIN_HUELLA_REGISTRADA")


def test_the_inactive_account_meets_the_new_seed_as_its_peers_do():
    old, _, new = _real()
    result = ce.verify(old, new, ROOT, rows_of=_rows())
    assert result["result"] == ce.VERIFIED and result["verifier"] == "DATA_SEED"
    assert result["proofs"] == [{"path": "/schema/seed[3]/password_hash_source", "by": "pares",
                                 "peers": [0, 1, 2],
                                 "same_columns": ["created_at", "password_hash", "portal_empresas",
                                                  "updated_at"]}]


@pytest.mark.parametrize("rows,mutate,reason", [
    # The schema seeds the inactive account with another hash: not like its peers.
    (_rows(("H", "H", "H", "X")), None, "SEMILLA_DISTINTA_A_SUS_PARES:/schema/seed[3]/password_hash_source:password_hash"),
    # The new content names the account differently from what V3 seeds.
    (_rows(), lambda s: s[3].update(display_name="Cuenta inactiva demo"), "SEMILLA_FILA_NO_CUMPLE:3"),
    # A source no account declared before: no peer proves it.
    (_rows(), lambda s: s[3].update(password_hash_source="otra.propiedad"), "SIN_PARES:/schema/seed[3]/password_hash_source"),
])
def test_what_main_does_not_meet_keeps_the_lot(rows, mutate, reason):
    old, _, new = _real()
    new = copy.deepcopy(new)
    if mutate:
        mutate(new["schema"]["seed"])
    result = ce.verify(old, new, ROOT, rows_of=rows)
    assert result["result"] == ce.NOT_VERIFIED and result["reason"] == reason


def test_a_change_outside_the_seed_has_no_verifier_and_no_database_means_no_proof():
    old, _, new = _real()
    other = copy.deepcopy(new)
    other["schema"]["columns"]["email"] = "varchar(320) NOT NULL"
    result = ce.verify(old, other, ROOT, rows_of=_rows())
    assert (result["verifier"], result["result"], result["reason"]) == (None, ce.NOT_VERIFIED, "SIN_VERIFICADOR")
    assert ce.verify({"rule": 1}, {"rule": 2}, ROOT)["reason"] == "SIN_VERIFICADOR"   # area "*"
    saved = os.environ.pop(ce.DSN_ENV, None)
    try:
        result = ce.verify(old, new, ROOT)
    finally:
        if saved is not None:
            os.environ[ce.DSN_ENV] = saved
    assert (result["result"], result["reason"]) == (ce.NOT_VERIFIED, "EQUIVALENCIA_SIN_BASE")


def test_only_lots_whose_every_requirement_is_proven_are_avoidable():
    report = {"requirements": [{"requirement_id": "R-DATA", "result": ce.VERIFIED},
                               {"requirement_id": "R-B", "result": ce.NOT_VERIFIED}]}
    lots = {"lots": [{"id": "SOL-003", "area": "DATA", "requirement_ids": ["R-DATA"]},
                     {"id": "SOL-002", "area": "BACKEND", "requirement_ids": ["R-DATA", "R-B"]},
                     {"id": "SOL-K1", "area": "DATA", "lot_kind": "CHARACTERIZATION",
                      "characterizes_lot": "SOL-003"},
                     {"id": "SOL-K2", "area": "BACKEND", "lot_kind": "CHARACTERIZATION",
                      "characterizes_lot": "SOL-002"}]}
    assert ce.avoidable_lots(report, lots) == [
        {"lot": "SOL-003", "area": "DATA", "requirement_ids": ["R-DATA"]},
        {"lot": "SOL-K1", "area": "DATA", "characterizes": "SOL-003"}]
    lines = ce.shadow_lines({"requirements": [
        {"rule_code": "X", "area": "DATA", "result": ce.VERIFIED, "verifier": "DATA_SEED",
         "requirement_id": "R-DATA"}]}, lots)
    assert lines == ["T7_CONTENT_EQUIVALENCE:SHADOW:X:DATA:VERIFICADA:DATA_SEED",
                     "T7_CONTENT_EQUIVALENCE:SHADOW:LOTE_EVITABLE:SOL-003:DATA",
                     "T7_CONTENT_EQUIVALENCE:SHADOW:LOTE_EVITABLE:SOL-K1:DATA",
                     "API_CALLS:T7_CONTENT_EQUIVALENCE:0"]


def test_the_shadow_never_stops_t7_and_writes_nothing(tmp_path):
    before = sorted(p for p in tmp_path.rglob("*"))
    assert ce.shadow(tmp_path, "req-1", {}, None) == [
        "T7_CONTENT_EQUIVALENCE:SHADOW:ERROR:FileNotFoundError", "API_CALLS:T7_CONTENT_EQUIVALENCE:0"]
    assert sorted(p for p in tmp_path.rglob("*")) == before


def test_t7_runs_the_shadow_only_for_a_new_plan_and_before_its_gates():
    source = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    block = source[source.index("    if not planned_before and decision_gate:"):]
    assert block.index("content_equivalence.shadow(") < block.index("_write_scope(")
    # CHG-1020: the shadow reports only when the receipt has no ENFORCED policy.
    assert block.index("if equivalence is None:") < block.index("content_equivalence.shadow(")


def test_the_ledger_covers_a_proven_rule_only_with_the_enforced_evidence():
    package = {"applicable_rules": [{"rule_code": RULE, "requirement_id": "REQ-" + RULE, "valor_config": {}}],
               "requirements": [{"requirement_id": "REQ-" + RULE, "source_requirement_id": RULE,
                                 "scope_id": "SBX-SALY-LOGIN-DATA"}],
               "deferred_items": [], "material_fronts": []}
    proof = {"kind": ce.EQUIVALENT_EVIDENCE, "verifier": "DATA_SEED", "merge_sha": REQ1306_DATA_MERGE,
             "current": CURRENT}
    reuse = {"rule_content": {"version": "SBX_RULE_CONTENT_V1"},
             "obligations": [{"requirement_id": "REQ-" + RULE, "decision": "REUSE_AS_IS", "evidence": proof}]}
    row = rule_ledger.plan(package, None, reuse, {})["rules"][0]
    assert row["state"] == rule_ledger.EQUIVALENTE == "CUBIERTA:REUSO_EQUIVALENCIA_DEMOSTRADA"
    assert row["requirements"][0]["equivalence"] == {"verifier": "DATA_SEED",
                                                     "merge_sha": REQ1306_DATA_MERGE, "current": CURRENT}
    legacy = dict(reuse, rule_content=None)
    assert rule_ledger.plan(package, None, legacy, {})["rules"][0]["state"] == rule_ledger.SIN_HUELLA


@pytest.mark.skipif(not os.environ.get(ce.DSN_ENV) or shutil.which("psql") is None,
                    reason="needs the disposable PostgreSQL of the CP3.3 job")
def test_main_migrations_meet_the_new_seed_on_a_real_database():
    old, _, new = _real()
    tree = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "chg1019-main"
    if tree.exists():
        shutil.rmtree(tree)
    tree.mkdir(parents=True)
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", MAIN_2F839E67, "apps"],
                             capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
    cwd = Path.cwd()
    result = ce.verify(old, new, tree)
    assert cwd == Path.cwd()
    assert result["result"] == ce.VERIFIED, result
    assert result["evidence"]["table"] == "sbx_saly_accounts" and result["evidence"]["rows"] == 4
    assert result["proofs"][0]["peers"] == [0, 1, 2]
    assert "password_hash" in result["proofs"][0]["same_columns"]
