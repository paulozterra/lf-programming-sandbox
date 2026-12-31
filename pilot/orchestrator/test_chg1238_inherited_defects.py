"""CHG-1238: a lot receives each inherited audit defect with what is expected
and how the auditor measured it; requests planned before are untouched."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess

import pytest

from pilot import pinned_repo
from pilot.orchestrator import inherited_defects as ind
from pilot.orchestrator.reuse_assessment import ReuseBlocked, stored_inherited
from pilot.worker_v08 import business_context as bc

ROOT = Path(__file__).resolve().parents[2]
RULE, FILE, OTHER = "SBX-X-R-API", "frontend/src/x.ts", "frontend/src/y.ts"
REPORT = "pilot/runs/req-1/audit/report.json"
# main with req-1673 closed: its data is read at this commit (CHG-0972).
MAIN_AEEA215 = "aeea2158b0dcdf6161ac71aea22c08a13594e8c8"


def _finding(fid, **changes):
    return {"id": fid, "kind": "DEFECT", "status": "CONFIRMED", "code": "RULE:" + RULE,
            "location": {"file": FILE, "function": "f", "start_line": 1, "end_line": 2, "commit": "a" * 40},
            "defect": "Sale 500.", "root_cause": "No valida.",
            "expected": {"behavior": "Responde 403.", "contract_refs": ["contracts/x.yaml"]},
            "correction": {"code": "Validar antes.", "targets": [FILE, OTHER], "proposed_only": True},
            "positive_test": {"description": "Enviar nulo: 500."},
            "negative_test": {"description": "Sin nulo: 200."}, **changes}


@pytest.fixture
def repo(tmp_path):
    def write(rel, data):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    write(REPORT, {"findings": [_finding("F-NUL"), _finding("F-B")]})
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    blob = subprocess.check_output(["git", "rev-parse", ":" + REPORT], cwd=tmp_path, text=True).strip()
    reuse = {"finding_policy": {"reports": {REPORT: blob}, "open_defects": [
        {"finding": "req-1:F-NUL", "rule_code": RULE, "file": FILE, "area": "FRONTEND"},
        {"finding": "rollback-debt:F-U1-X", "rule_code": RULE, "file": FILE, "area": "DATA"}]},
        ind.KEY: {"version": ind.VERSION, "mode": ind.SHADOW}}
    write("pilot/runs/req-2/reuse_assessment.json", reuse)
    return tmp_path, reuse, write


LOT = dict(area="FRONTEND", requirement_ids=["REQ-" + RULE + "-FRONTEND"], write_paths=[FILE])
SPEC = {"write_path_patterns": [FILE]}


def _material(root, spec=SPEC):
    return bc.inherited_material(root, spec, "req-2", LOT["requirement_ids"], "FRONTEND")


def test_the_lot_reads_what_happens_what_is_expected_and_the_test(repo):
    root, _, _ = repo
    row, = _material(root)["defects"]
    assert row["finding"] == "req-1:F-NUL" and row["defect"] == "Sale 500."
    assert row["expected"] == "Responde 403." and row["proposed_correction"] == "Validar antes."
    assert row["auditor_test"] == {"shows_the_defect": "Enviar nulo: 500.", "control": "Sin nulo: 200."}
    assert row["proposed_files_outside_the_lot"] == [OTHER]


@pytest.mark.parametrize("change", [
    {"area": "BACKEND"}, {"requirement_ids": ["REQ-SBX-X-R-OTHER"]}, {"write_paths": [OTHER]}])
def test_a_defect_goes_only_to_the_lot_that_can_correct_it(repo, change):
    _, reuse, _ = repo
    assert len(ind.for_lot(reuse, **LOT)) == 1
    assert ind.for_lot(reuse, **{**LOT, **change}) == []


def test_a_request_planned_before_receives_nothing_new(repo):
    root, reuse, write = repo
    del reuse[ind.KEY]
    write("pilot/runs/req-2/reuse_assessment.json", reuse)
    assert _material(root) is None
    assert stored_inherited(root, "req-2") == (True, None)
    assert stored_inherited(root, "req-3") == (False, None)


def test_the_text_is_the_one_t7_saw_even_if_the_report_changes(repo):
    root, _, write = repo
    write(REPORT, {"findings": [_finding("F-NUL", defect="Otro texto.")]})
    assert _material(root)["defects"][0]["defect"] == "Sale 500."


def test_a_text_that_looks_like_a_secret_is_left_out_without_stopping(repo):
    root, reuse, write = repo
    fake = "pass" + "word=" + "Zx9" * 8
    write(REPORT, {"findings": [_finding("F-NUL", defect=fake)]})
    blob = subprocess.check_output(["git", "hash-object", REPORT], cwd=root, text=True).strip()
    reuse["finding_policy"]["reports"][REPORT] = blob
    write("pilot/runs/req-2/reuse_assessment.json", reuse)
    row, = _material(root)["defects"]
    assert row["defect"] is None and row["text_omitted"] and "Zx9" not in json.dumps(row)


def test_many_defects_keep_what_is_mandatory_within_the_size(repo):
    root, reuse, write = repo
    ids = [f"F-N{i}" for i in range(12)]
    write(REPORT, {"findings": [_finding(i, root_cause="r" * 900) for i in ids]})
    blob = subprocess.check_output(["git", "hash-object", REPORT], cwd=root, text=True).strip()
    reuse["finding_policy"] = {"reports": {REPORT: blob}, "open_defects": [
        {"finding": "req-1:" + i, "rule_code": RULE, "file": FILE, "area": "FRONTEND"} for i in ids]}
    write("pilot/runs/req-2/reuse_assessment.json", reuse)
    doc = _material(root)
    assert len(bc.inherited_bytes(doc)) <= bc.INHERITED_MAX_BYTES and "Por tamaño" in doc["note"]
    assert all(r["defect"] and r["expected"] and r["auditor_test"] and r["root_cause"] is None
               for r in doc["defects"])


def test_missing_text_blocks_with_its_reason(repo):
    root, reuse, write = repo
    reuse["finding_policy"]["open_defects"][0]["finding"] = "req-1:F-NONE"
    write("pilot/runs/req-2/reuse_assessment.json", reuse)
    with pytest.raises(bc.BusinessContextBlocked, match="DEFECTOS_HEREDADOS_HALLAZGO_AUSENTE"):
        _material(root)


def test_policy_only_for_requests_with_audit_defects(repo):
    root, reuse, write = repo
    assert ind.new_policy(reuse["finding_policy"]) == {"version": ind.VERSION, "mode": ind.SHADOW}
    only_debt = copy.deepcopy(reuse["finding_policy"])
    only_debt["open_defects"].pop(0)
    assert ind.new_policy(only_debt) is None and ind.new_policy(None) is None
    reuse[ind.KEY]["mode"] = "OTHER"
    write("pilot/runs/req-2/reuse_assessment.json", reuse)
    with pytest.raises(ReuseBlocked):
        stored_inherited(root, "req-2")


def test_the_repository_starts_in_shadow_and_a_bad_config_only_reports(tmp_path):
    assert ind.mode() == (ind.SHADOW, None)
    bad = tmp_path / "c.json"
    assert ind.mode(bad) == (ind.SHADOW, "CONFIG_ILEGIBLE")
    bad.write_text('{"mode": "ENFORCED"}')
    assert ind.mode(bad) == (ind.SHADOW, "CONFIG_INVALIDA")


def test_real_request_every_inherited_defect_reaches_exactly_one_lot(tmp_path):
    """req-1673 inherited 8 defects by identifier only; with the policy each one
    reaches its lot with its text."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_AEEA215)
    folder = root / pinned_repo.storage_roots()[0] / "req-1673"
    reuse = json.loads((folder / "reuse_assessment.json").read_text("utf-8"))
    lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
    reuse[ind.KEY] = {"version": ind.VERSION, "mode": ind.SHADOW}
    got = []
    for lot in lots:
        rows = ind.lot_details(root, reuse, area=lot["area"], requirement_ids=lot["requirement_ids"],
                               write_paths=lot["write_paths"])
        assert not (lot.get("lot_kind") and rows)
        got += rows
    assert sorted(r["finding"] for r in got) == sorted(
        d["finding"] for d in reuse["finding_policy"]["open_defects"])
    assert all(r["defect"] and r["expected"] and r["auditor_test"]["shows_the_defect"] for r in got)
