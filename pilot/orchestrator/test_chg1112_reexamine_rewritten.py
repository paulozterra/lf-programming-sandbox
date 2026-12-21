"""CHG-1112 (owner decision 21/12/2026; audit of req-1520, finding
F-LOTS-LAYOUT-RULES-NOT-REEXAMINED): a rule reused as is (REUSE_AS_IS) whose
files a lot of its area rewrites is examined again in that lot; it is not
taken as met because "it was already there".

The real case is read from main pinned to a commit (CHG-0972): req-1520's
SOL-001 rewrote frontend/src/app/saly-login/page.tsx while RESP-VIEWPORTS,
A11Y-INTERACTION and DESIGN-TOKENS were closed by their fingerprint.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import reuse_assessment as ra
from pilot.orchestrator import rule_ledger

ROOT = Path(__file__).resolve().parents[2]
REQUESTS = pinned_repo.storage_roots()[0]
# main once req-1520 closed and its audit (#1561) was integrated.
MAIN_B10A5A6 = "b10a5a65b1d85a9d1ed83757e7f57511b3d303bc"
REQ = "req-1520"
AUDIT_RULES = {"REQ-SBX-SALY-LOGIN-R-RESP-VIEWPORTS", "REQ-SBX-SALY-LOGIN-R-A11Y-INTERACTION",
               "REQ-SBX-SALY-LOGIN-R-DESIGN-TOKENS"}
FRONTEND_FILES = ["frontend/src/app/saly-login/page.tsx", "frontend/src/lib/sbx-saly-login.ts"]

sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
import exam_rule_coverage as erc  # noqa: E402
import plan_lots  # noqa: E402
import t4_admission  # noqa: E402


def real(name: str):
    return pinned_repo.read_json(f"{REQUESTS}/{REQ}/{name}", MAIN_B10A5A6)


def with_policy(receipt: dict) -> dict:
    return {**copy.deepcopy(receipt), ra.REEXAMINE_KEY: dict(ra.REEXAMINE_POLICY)}


# --- the reuse piece (CHG-1111's reuse_assessment) ---------------------------------

def test_req_1520_rules_whose_files_sol_001_rewrites_are_reexamined():
    lots, package = real("lots.json")["lots"], real("analysis.json")
    found = ra.rewritten_reuse(with_policy(real("reuse_assessment.json")), lots, package)
    assert sorted(found) == ["SOL-001", "SOL-002"]
    frontend = {row["requirement_id"]: row["paths"] for row in found["SOL-001"]}
    # The audit's three rules, and every other FRONTEND rule held by those files.
    assert AUDIT_RULES <= set(frontend) and len(frontend) == 21
    assert all(paths == FRONTEND_FILES for paths in frontend.values())
    # SOL-002 rewrites the login controller and service: the BACKEND rules they hold.
    backend = {row["requirement_id"] for row in found["SOL-002"]}
    assert len(backend) == 14 and "REQ-SBX-SALY-LOGIN-R-SECURITY-ANTIBOT" in backend
    assert not set(frontend) & backend
    # Never a rule the lot already carries, nor a characterization lot.
    for lot in lots:
        assert not {r["requirement_id"] for r in found.get(lot["id"], [])} & set(lot["requirement_ids"])
        assert lot.get("lot_kind") is None or lot["id"] not in found


def test_a_receipt_without_the_policy_reexamines_nothing():
    assert ra.rewritten_reuse(real("reuse_assessment.json"), real("lots.json")["lots"],
                              real("analysis.json")) == {}
    for path in pinned_repo.files(REQUESTS, MAIN_B10A5A6):
        if path.endswith("/reuse_assessment.json"):
            assert ra.REEXAMINE_KEY not in pinned_repo.read_json(path, MAIN_B10A5A6), path


def test_only_reuse_as_is_of_the_lot_area_counts():
    package = real("analysis.json")
    receipt = with_policy(real("reuse_assessment.json"))
    lot = {"id": "SOL-X", "area": "BACKEND", "requirement_ids": [], "write_paths": FRONTEND_FILES}
    assert ra.rewritten_reuse(receipt, [lot], package) == {}
    assert ra.rewritten_reuse(receipt, [{**lot, "area": "FRONTEND", "lot_kind": "CHARACTERIZATION"}],
                              package) == {}
    for area in ("INFRA", "CONTRATO"):
        assert ra.rewritten_reuse(receipt, [{**lot, "area": area}], package) == {}
    extended = copy.deepcopy(receipt)
    for row in extended["obligations"]:
        row["decision"] = "EXTEND"
    assert ra.rewritten_reuse(extended, [{**lot, "area": "FRONTEND"}], package) == {}


def test_stored_policy_is_read_and_checked(tmp_path):
    folder = tmp_path / REQUESTS / REQ
    folder.mkdir(parents=True)
    assert ra.stored_reexamine(tmp_path, REQ) == (False, None)
    (folder / "reuse_assessment.json").write_text(json.dumps(real("reuse_assessment.json")), "utf-8")
    assert ra.stored_reexamine(tmp_path, REQ) == (True, None)
    (folder / "reuse_assessment.json").write_text(
        json.dumps(with_policy(real("reuse_assessment.json"))), "utf-8")
    assert ra.stored_reexamine(tmp_path, REQ) == (True, ra.REEXAMINE_POLICY)
    (folder / "reuse_assessment.json").write_text(
        json.dumps({**real("reuse_assessment.json"), ra.REEXAMINE_KEY: {"version": "X"}}), "utf-8")
    with pytest.raises(ra.ReuseBlocked, match="REEXAMEN_POLITICA"):
        ra.stored_reexamine(tmp_path, REQ)


# --- the plan (plan_lots) -------------------------------------------------------------

def _folder(tmp_path, receipt):
    folder = tmp_path / REQ
    folder.mkdir()
    (folder / "reuse_assessment.json").write_text(json.dumps(receipt), "utf-8")
    (folder / "analysis.json").write_text(json.dumps(real("analysis.json")), "utf-8")
    return folder


def test_plan_marks_the_rewriting_lots(tmp_path):
    lots = real("lots.json")["lots"]
    out = plan_lots._reexamined_lots(_folder(tmp_path, with_policy(real("reuse_assessment.json"))), lots)
    by_id = {lot["id"]: lot for lot in out}
    assert AUDIT_RULES <= set(by_id["SOL-001"]["reexamined_requirement_ids"])
    assert len(by_id["SOL-002"]["reexamined_requirement_ids"]) == 14
    assert "reexamined_requirement_ids" not in by_id["SOL-Kd0d74397d39f"]
    # Nothing else of the plan changes.
    for lot in out:
        lot.pop("reexamined_requirement_ids", None)
    assert out == lots


def test_a_plan_without_the_policy_is_returned_as_is(tmp_path):
    lots = real("lots.json")["lots"]
    assert plan_lots._reexamined_lots(_folder(tmp_path, real("reuse_assessment.json")), lots) is lots


# --- what the exam is bound to (cut 2) ------------------------------------------------

def test_the_exam_of_the_lot_carries_the_reexamined_rules():
    lot = {"id": "SOL-001", "area": "FRONTEND", "requirement_ids": ["REQ-A"],
           "reexamined_requirement_ids": ["REQ-B", "REQ-C"]}
    assert erc.lot_rules(lot) == ["REQ-A", "REQ-B", "REQ-C"]
    assert t4_admission.exam_requirements(lot) == ["REQ-A", "REQ-B", "REQ-C"]
    # The Worker's context is bound to what it was before (context budget).
    assert t4_admission.examinable_requirements(lot) == ["REQ-A"]
    # Unchanged without the field, and for a characterization lot.
    assert erc.lot_rules({"requirement_ids": ["REQ-A"]}) == ["REQ-A"]
    assert erc.lot_rules({"lot_kind": "CHARACTERIZATION", "requirement_ids": [],
                          "characterized_requirement_ids": ["REQ-Z"]}) == ["REQ-Z"]
    # A malformed field blocks (None) instead of shrinking the exam.
    for bad in ([], ["REQ-A"], ["REQ-B", "REQ-B"], ["X"], "REQ-B"):
        assert erc.lot_rules({**lot, "reexamined_requirement_ids": bad}) is None
    with pytest.raises(erc.CoverageError):
        erc.build(["REQ-A", "REQ-B"], {"REQ-A": ["c1"]}, {})


def test_every_exam_site_uses_the_same_lot_rules():
    old = 'lot.get("characterized_requirement_ids") if lot.get("lot_kind") == "CHARACTERIZATION"'
    for name in ("pilot/orchestrator/publish_exam.py", "pilot/orchestrator/examiner_brief.py",
                 "pilot/worker_v08/native_s2_signal.py", "pilot/worker_v08/exam_rehearsal.py"):
        source = (ROOT / name).read_text("utf-8")
        assert old not in source, name
        assert "lot_rules(lot)" in source, name


# --- the rule ledger (cut 1 and cut 3) ------------------------------------------------

def _ledger(lots):
    return rule_ledger.plan(real("analysis.json"), {"lots": lots},
                            with_policy(real("reuse_assessment.json")), {})


def test_ledger_shows_the_rule_in_its_lot_not_as_reused():
    lots = real("lots.json")["lots"]
    marked = copy.deepcopy(lots)
    found = ra.rewritten_reuse(with_policy(real("reuse_assessment.json")), lots, real("analysis.json"))
    for lot in marked:
        if lot["id"] in found:
            lot["reexamined_requirement_ids"] = [r["requirement_id"] for r in found[lot["id"]]]
    before = {row["rule_code"]: row for row in _ledger(lots)["rules"]}
    after = {row["rule_code"]: row for row in _ledger(marked)["rules"]}
    rule = "SBX-SALY-LOGIN-R-RESP-VIEWPORTS"
    assert before[rule]["state"] == rule_ledger.REUSO and before[rule]["lots"] == []
    assert after[rule]["state"] == rule_ledger.REEXAMINADA and after[rule]["lots"] == ["SOL-001"]
    assert after[rule]["requirements"][0]["reexamined_in"] == ["SOL-001"]
    # A rule the lot implements keeps its state; nothing becomes pending.
    assert after["SBX-SALY-LOGIN-R-AUTH-FIELD-VALIDATION"]["state"] == \
        before["SBX-SALY-LOGIN-R-AUTH-FIELD-VALIDATION"]["state"]
    assert _ledger(marked)["pending"] == _ledger(lots)["pending"]


def test_closure_asks_the_reexamining_lot_for_its_exam(tmp_path, monkeypatch):
    lots = copy.deepcopy(real("lots.json")["lots"])
    for lot in lots:
        if lot["id"] == "SOL-001":
            lot["reexamined_requirement_ids"] = sorted(AUDIT_RULES)
    ledger = _ledger(lots)
    monkeypatch.setattr(rule_ledger, "stored", lambda root, request: copy.deepcopy(ledger))
    pending = rule_ledger.closing(tmp_path, REQ, {})
    row = next(r for r in pending["rules"] if r["rule_code"] == "SBX-SALY-LOGIN-R-RESP-VIEWPORTS")
    assert row["closure_state"] == rule_ledger.LOTE_SIN_CERRAR
    monkeypatch.setattr(rule_ledger, "_exam_public", lambda folder, task: {"not_examinable": {}})
    done = rule_ledger.closing(tmp_path, REQ, {lot["id"]: "t" + lot["id"].lower().replace("-", "")
                                               for lot in lots})
    row = next(r for r in done["rules"] if r["rule_code"] == "SBX-SALY-LOGIN-R-RESP-VIEWPORTS")
    assert row["closure_state"] == rule_ledger.CASO and list(row["exams"]) == ["SOL-001"]


# --- the gates: T7 (new request only), PG-06 replay, Worker objective ------------------

def test_t7_gives_the_policy_only_to_a_new_request():
    source = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    assert "reexamine_present, reexamine = stored_reexamine(root, slug)" in source
    assert "if not reexamine_present and decision_gate:" in source
    assert "reexamine=reexamine," in source


def test_pg06_replays_a_receipt_with_the_policy():
    source = (ROOT / "pilot/orchestrator/pg06_baseline.py").read_text("utf-8")
    assert 'replay={**replay,"reexamine_rewritten":dict(reexamine)}' in source


def test_worker_objective_names_the_rules_only_when_there_are_some():
    source = (ROOT / "pilot/orchestrator/generate_chain.py").read_text("utf-8")
    assert 'if lot.get("reexamined_requirement_ids") else ""' in source
