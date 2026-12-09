"""CHG-0890: a known rollback debt counts as an open DATA finding on its U<n>.

Hermetic: a fixed git tree in tmp_path (no network, no gh, no database).
- A V2 debt entry whose rule_codes include a request rule reopens it as a DATA
  lot that writes only that U (CHG-0873 path), with the debt in the policy.
- Rules outside the request: nothing (a note only). A V1 registry, or a U whose
  bytes no longer match, gives no finding.
- A malformed, duplicated or rule-less V2 entry stops with a typed error, in
  T7 and in the CI cycle's loader.
- Parity: the golden of test_t7_data_findings has no debt file and is unchanged.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot.orchestrator import data_flyway_restart as dfr, plan_lots  # noqa: E402
from pilot.orchestrator import test_t7_data_findings as data_findings  # noqa: E402
from pilot.orchestrator.reuse_assessment import (  # noqa: E402
    FINDING_ID, ROLLBACK_DEBT, ReuseBlocked, _apply_open_findings, collect_findings,
    finding_areas, finding_policy, rollback_debt_finding)

MIGRATIONS = "apps/time-service/src/main/resources/db/migration"
ROLLBACKS = "apps/time-service/src/main/resources/db/rollback"
V1, U1 = f"{MIGRATIONS}/V1__sbx_x.sql", f"{ROLLBACKS}/U1__sbx_x.sql"
V2, U2 = f"{MIGRATIONS}/V2__sbx_y.sql", f"{ROLLBACKS}/U2__sbx_y.sql"
RULES = ["SBX-X-R-DATA-A", "SBX-X-R-DATA-B"]
CODE = "DATA_FLYWAY_U_HISTORY_NOT_REVERTED"
FINDING = "rollback-debt:F-U1__SBX_X-" + CODE


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _commit(root: Path) -> str:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "c"], cwd=root, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _entry(root: Path, **over):
    row = {"path": U1, "sha256": hashlib.sha256((root / U1).read_bytes()).hexdigest(),
           "code": CODE, "source": "same gap as U2", "plan": "se corrige por la ruta",
           "rule_codes": list(RULES)}
    row.update(over)
    return {k: v for k, v in row.items() if v is not None}


def _debt(root: Path, entries, version="LF_DATA_ROLLBACK_DEBT_V2"):
    _write(root, ROLLBACK_DEBT, json.dumps({"schema_version": version, "note": "n",
                                            "entries": entries}))


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    for rel in (V1, U1, V2, U2):
        _write(tmp_path, rel, "-- " + rel + "\n")
    _write(tmp_path, "pilot/registry/finding_closures.json",
           json.dumps({"schema_version": "T7_FINDING_CLOSURES_V1", "closures": []}))
    return tmp_path


def test_synthetic_id_is_stable_and_a_valid_finding_id():
    assert rollback_debt_finding(U1, CODE) == FINDING
    assert FINDING_ID.fullmatch(FINDING)
    assert rollback_debt_finding(
        "apps/time-service/src/main/resources/db/rollback/U1__sbx_b2b_login.sql", CODE) == \
        "rollback-debt:F-U1__SBX_B2B_LOGIN-" + CODE


def test_debt_with_request_rules_reopens_a_data_lot_on_that_u_only(repo):
    _debt(repo, [_entry(repo)])
    collected = collect_findings(repo, _commit(repo), "req-9")
    assert finding_areas(collected) == [{"rule_code": r, "area": "DATA"} for r in RULES]
    policy, notes = finding_policy(collected, set(RULES) | {"SBX-X-R-UI"})
    assert notes == []
    assert policy["open_defects"] == [{"finding": FINDING, "rule_code": r, "file": U1,
                                       "area": "DATA"} for r in RULES]
    assert list(policy["reports"]) == [ROLLBACK_DEBT]
    assert policy["rollback_debts"] == [{"finding": FINDING, "path": U1, "code": CODE,
                                         "source": "same gap as U2",
                                         "plan": "se corrige por la ruta", "rule_codes": RULES}]
    # The DATA row is reopened writing only U1; its integrated V1 is read-only context.
    row = data_findings._row("REQ-" + RULES[0], "REUSE_AS_IS", V1, [V1, U1])
    out = _apply_open_findings(row, {"source_requirement_id": RULES[0],
                                     "execution_area": "DATA"}, policy, repo)
    assert out["decision"] == "EXTEND" and out["write_paths"] == [U1]
    assert [x["path"] for x in out["reuse_context"]] == [V1]
    assert out["evidence"]["findings"] == [FINDING]
    # Planning: the debt finding must land in a DATA lot that writes that U.
    folder = repo / "plan"
    folder.mkdir()
    (folder / "reuse_assessment.json").write_text(json.dumps({"finding_policy": policy}), "utf-8")
    plan_lots._check_open_findings(folder, [{"id": "SOL-1", "area": "DATA", "write_paths": [U1],
                                             "requirement_ids": ["REQ-" + r for r in RULES]}])
    with pytest.raises(plan_lots.PlanningBlocked):
        plan_lots._check_open_findings(folder, [{"id": "SOL-1", "area": "DATA", "write_paths": [U2],
                                                 "requirement_ids": ["REQ-" + r for r in RULES]}])


def test_debt_without_request_rules_changes_nothing(repo):
    _debt(repo, [_entry(repo)])
    collected = collect_findings(repo, _commit(repo), "req-9")
    policy, notes = finding_policy(collected, {"SBX-OTHER-R-X"})
    assert policy["open_defects"] == [] and policy["reports"] == {}
    assert "rollback_debts" not in policy
    assert notes == ["HALLAZGO_FUERA_DEL_PEDIDO:" + FINDING + ":" + r for r in RULES]


@pytest.mark.parametrize("setup", ["v1", "absent", "bytes_changed"])
def test_no_finding_for_a_v1_registry_a_missing_one_or_a_corrected_u(repo, setup):
    if setup == "v1":
        _debt(repo, [{k: v for k, v in _entry(repo).items() if k != "rule_codes"}],
              "LF_DATA_ROLLBACK_DEBT_V1")
    elif setup == "bytes_changed":
        _debt(repo, [_entry(repo)])
        _write(repo, U1, "-- corrected\n")
    collected = collect_findings(repo, _commit(repo), "req-9")
    assert collected["defects"] == [] and collected["rollback_debts"] == []
    assert "rollback_debts" not in finding_policy(collected, set(RULES))[0]


@pytest.mark.parametrize("entries", [
    lambda r: [_entry(r, rule_codes=None)],                     # V2 without rule_codes
    lambda r: [_entry(r, rule_codes=[])],
    lambda r: [_entry(r, rule_codes=["SBX-X-R-DATA-A", "SBX-X-R-DATA-A"])],
    lambda r: [_entry(r, rule_codes=["not a rule"])],
    lambda r: [_entry(r), _entry(r)],                           # duplicated path
    lambda r: [{**_entry(r), "extra": 1}],
    lambda r: [_entry(r, plan=None)],
    lambda r: [_entry(r, path=V1)],                             # not a rollback
    lambda r: [_entry(r, sha256="x" * 64)],
    lambda r: [_entry(r, code="OTHER")],
])
def test_malformed_v2_registry_stops_with_a_typed_error(repo, entries):
    _debt(repo, entries(repo))
    with pytest.raises(ReuseBlocked, match="^DEUDA_ROLLBACK_INVALIDA$"):
        collect_findings(repo, _commit(repo), "req-9")


@pytest.mark.parametrize("rule_codes", [None, [], ["A", "A"], [""]])
def test_ci_cycle_loader_rejects_a_v2_entry_without_valid_rule_codes(tmp_path, rule_codes):
    entry = {"path": U1, "sha256": "0" * 64, "code": CODE, "source": "s", "plan": "p"}
    if rule_codes is not None:
        entry["rule_codes"] = rule_codes
    path = tmp_path / "debt.json"
    path.write_text(json.dumps({"schema_version": "LF_DATA_ROLLBACK_DEBT_V2",
                                "entries": [entry]}), "utf-8")
    with pytest.raises(dfr.Failed) as exc:
        dfr.load_debt(path)
    assert exc.value.code == "DATA_FLYWAY_DEBT_INVALID"


def test_ci_cycle_loader_keeps_v1_and_reads_the_real_v2_registry(tmp_path):
    path = tmp_path / "debt.json"
    path.write_text(json.dumps({"schema_version": "LF_DATA_ROLLBACK_DEBT_V1", "entries": [
        {"path": U1, "sha256": "0" * 64, "code": CODE}]}), "utf-8")
    assert list(dfr.load_debt(path)) == [U1]
    real = dfr.load_debt(ROOT / ROLLBACK_DEBT)
    login = "apps/time-service/src/main/resources/db/rollback/U1__sbx_b2b_login.sql"
    # CHG-0901: the route removes the entry once it fixes U1 (req-1226, V3);
    # while it is listed, its rules are the three of the login tables.
    if login in real:
        assert sorted(real[login]["rule_codes"]) == [
            "SBX-B2B-R-DATA-ATTEMPTS", "SBX-B2B-R-DATA-SESSIONS", "SBX-B2B-R-DATA-USER-STORE"]


def test_real_u1_rules_are_the_rules_of_the_tables_it_drops():
    """U1 drops the three tables of V1; each table belongs to one DATA rule of
    the login fixture (accounts, attempts, sessions)."""
    debt = json.loads((ROOT / ROLLBACK_DEBT).read_text("utf-8"))
    entries = [e for e in debt["entries"] if e["path"].endswith("/U1__sbx_b2b_login.sql")]
    if not entries:                     # CHG-0901: the route fixed U1 and removed its debt
        pytest.skip("U1 is no longer listed as rollback debt")
    entry = entries[0]
    undo = (ROOT / entry["path"]).read_text("utf-8")
    rules = json.loads((ROOT / "analysis/fixtures/sbx_b2b_login/direct_rules.json")
                       .read_text("utf-8"))
    owners = {}

    def walk(node, code=None):
        if isinstance(node, dict):
            code = node.get("code", code) if isinstance(node.get("code"), str) else code
            if isinstance(node.get("table"), str):
                owners[node["table"]] = code
            for value in node.values():
                walk(value, code)
        elif isinstance(node, list):
            for value in node:
                walk(value, code)
    walk(rules)
    dropped = sorted(t for t in owners if f"DROP TABLE IF EXISTS {t};" in undo)
    assert len(dropped) == 3
    assert sorted({owners[t] for t in dropped}) == sorted(entry["rule_codes"])


def test_parity_golden_without_debt_file_is_unchanged(tmp_path):
    golden = json.loads((data_findings.PARITY / "golden.json").read_text("utf-8"))
    assert data_findings.parity_outputs(tmp_path) == golden
