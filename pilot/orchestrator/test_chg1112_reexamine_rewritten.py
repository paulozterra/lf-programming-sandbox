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


# --- the Worker receives the text of what is examined again (#1564, punto 2) --------

def _business(tmp_path, reexamined=None):
    import business_context as bc
    run = tmp_path / REQUESTS / REQ
    run.mkdir(parents=True, exist_ok=True)
    (run / "analysis.json").write_text(json.dumps(real("analysis.json")), "utf-8")
    lot = next(x for x in real("lots.json")["lots"] if x["id"] == "SOL-001")
    extra = {} if reexamined is None else {"reexamined_ids": reexamined}
    return bc, lot, bc.material(tmp_path, REQ, lot["requirement_ids"], "FRONTEND", **extra)


def test_the_worker_gets_the_text_of_every_reexamined_rule(tmp_path):
    lots, package = real("lots.json")["lots"], real("analysis.json")
    found = ra.rewritten_reuse(with_policy(real("reuse_assessment.json")), lots, package)
    ids = [row["requirement_id"] for row in found["SOL-001"]]
    bc, lot, before = _business(tmp_path)
    _, _, after = _business(tmp_path, ids)
    again = json.loads(after.pop(bc.REEXAMINED_FILE))
    # A file of its own: every other file, the lot's own rules included, is byte-identical.
    assert after == before and again["schema_version"] == "LF_LOT_REEXAMINED_RULES_V1"
    by_id = {r["requirement_id"]: r for r in package["requirements"]}
    assert [r["requirement_id"] for r in again["requirements"]] == ids
    for row in again["requirements"]:
        assert row["outcome"] == by_id[row["requirement_id"]]["outcome"] and row["outcome"].strip()
        assert set(row) == {"requirement_id", "rule_code", "titulos", "outcome", "acceptance_checks"}
    assert AUDIT_RULES <= {r["requirement_id"] for r in again["requirements"]}
    # Compact: the 21 rules cost ~10 KB, not the ~28 KB of full entries.
    assert len(_business(tmp_path, ids)[2][bc.REEXAMINED_FILE]) < 11_000


def test_no_field_adds_no_file(tmp_path):
    bc, lot, before = _business(tmp_path)
    assert bc.REEXAMINED_FILE not in before


@pytest.mark.parametrize("bad", [[], ["x"], ["REQ-SBX-SALY-LOGIN-R-A11Y-NOT-COLOR-ONLY"] * 2,
                                 "REQ-SBX-SALY-LOGIN-R-A11Y-NOT-COLOR-ONLY"])
def test_a_malformed_reexamined_list_stops_the_registration(tmp_path, bad):
    import business_context as bc
    with pytest.raises(bc.BusinessContextBlocked, match="REEXAMINADAS_INVALIDAS"):
        _business(tmp_path, bad)


def test_a_rule_of_the_lot_is_never_repeated_as_reexamined(tmp_path):
    import business_context as bc
    lot = next(x for x in real("lots.json")["lots"] if x["id"] == "SOL-001")
    with pytest.raises(bc.BusinessContextBlocked, match="REEXAMINADAS_INVALIDAS"):
        _business(tmp_path, [lot["requirement_ids"][0]])


def test_registration_and_t4_replay_pass_the_field():
    registration = (ROOT / "pilot/orchestrator/native_lot_registration.py").read_text("utf-8")
    assert 'extra["reexamined_requirement_ids"] = lot["reexamined_requirement_ids"]' in registration
    replay = (ROOT / "pilot/orchestrator/t4_admission.py").read_text("utf-8")
    assert '{"reexamined_requirement_ids": lot["reexamined_requirement_ids"]}' in replay
    register = (ROOT / "pilot/worker_v08/register_task_context.py").read_text("utf-8")
    assert "business_material, reexamined_ids=list(reexamined_requirement_ids))" in register


# --- a lot may rewrite the file of a rule it examines again (#1564, punto 1) -------

def test_generate_chain_lets_the_lot_write_a_file_of_a_reexamined_rule():
    source = (ROOT / "pilot/orchestrator/generate_chain.py").read_text("utf-8")
    assert ('in lot.get("reexamined_requirement_ids", []))' in source
            and "matching or in_scope or reexamined):" in source)


# --- with CHG-1047/1048/1049 (owner, 21/12/2026) ------------------------------------

# The login's ficha (visual spec, suite and screen contract) pinned to main
# a8056ecf (CHG-1077/1078 integrated), so a later change of the ficha does not
# move these tests (CHG-0972). The package and lots are the ones of CHG-1047's
# tests, built here.
MAIN_A8056EC = "a8056ecf54300de54c39b6498149cbdd7868b2f5"
LOGIN = "analysis/fixtures/sbx_saly_login"
SPLIT_P = "SBX-SALY-LOGIN-"


def _split_fixture():
    from pilot.orchestrator import lot_split as ls
    spec = pinned_repo.read_json(f"{LOGIN}/visual_spec.json", MAIN_A8056EC)
    suite = pinned_repo.read_json(f"{LOGIN}/visual_tests.json", MAIN_A8056EC)
    contract = pinned_repo.read_json(f"{LOGIN}/screen_contract.json", MAIN_A8056EC)["contract"]
    reqs, applicable = [], []
    for suffix, rule in {"SCREEN": None, "TOGGLE": SPLIT_P + "R-AUTH-PASSWORD-TOGGLE",
                         "SUBMIT": SPLIT_P + "R-AUTH-SINGLE-FLIGHT",
                         "LINKS": SPLIT_P + "R-LINKS-PENDING"}.items():
        code = rule or SPLIT_P + "R-" + suffix
        reqs.append({"requirement_id": "REQ-" + SPLIT_P + "R-" + suffix, "source_requirement_id": code})
        applicable.append({"rule_code": code, "titulo": "t " + suffix, "source_ref": "x://" + suffix})
    package = {"requirements": reqs, "applicable_rules": applicable}
    front = {"id": "SOL-003", "area": "FRONTEND", "depends_on": ["SOL-002"],
             "requirement_ids": [r["requirement_id"] for r in reqs],
             "write_paths": ["frontend/src/app/saly-login/page.tsx",
                             "frontend/src/app/saly-recuperar/page.tsx"],
             "characterized_by": "SOL-009"}
    doc = {"schema_version": "CP33_LOTS_CANDIDATE_V1",
           "lots": [{"id": "SOL-002", "area": "BACKEND", "depends_on": [],
                     "requirement_ids": ["REQ-B"], "write_paths": ["S.java"]},
                    copy.deepcopy(front),
                    {"id": "SOL-004", "area": "FRONTEND", "depends_on": ["SOL-003"],
                     "requirement_ids": ["REQ-Z"], "write_paths": ["z.tsx"]}],
           "topological_order": ["SOL-002", "SOL-003", "SOL-004"], "pg06_source_inputs": {"k": 1}}
    kw = {"package": package, "contract": contract, "spec": spec, "suite": suite}
    return ls, doc, front, kw


def test_the_split_fixture_is_pinned_not_read_from_the_live_ficha():
    source = Path(__file__).read_text("utf-8")
    fixture = source[source.index("def _split_fixture"):source.index("def test_the_split_fixture_is_pinned")]
    assert "test_chg1047_lot_split" not in fixture and "read_text" not in fixture
    assert fixture.count("MAIN_A8056EC)") == 3


def test_every_part_examines_the_reused_rules_again_and_unsplit_is_exact():
    # Owner (#1564, after CHG-1077/1078): every part rewrites the lot's files
    # (saly-login/page.tsx, saly-recuperar/page.tsx), so every part examines
    # the rules that reuse them again, not only the last one.
    ls, doc, front, kw = _split_fixture()
    again = ["REQ-SBX-SALY-LOGIN-R-A11Y-NOT-COLOR-ONLY"]
    doc["lots"][1][ls.REEXAMINED_KEY] = list(again)
    front = doc["lots"][1]
    for k in (2, 3):
        parts = ls.candidate(front, k, **kw)
        split = ls.apply(doc, [ls.split_entry(front, parts, "T7_CONTEXT_FIT:x")])
        rows = [lot for lot in split["lots"] if lot.get("split_of") == "SOL-003"]
        assert len(rows) == k
        assert [lot.get(ls.REEXAMINED_KEY) for lot in rows] == [again] * k
        assert all(lot["write_paths"] == front["write_paths"] for lot in rows)
        assert ls.unsplit(split) == doc
        assert ls.reapply(doc, split) == split
    # A lot without the field splits as before: no part gets it.
    plain = copy.deepcopy(doc)
    plain["lots"][1].pop(ls.REEXAMINED_KEY)
    parts = ls.candidate(plain["lots"][1], 2, **kw)
    split = ls.apply(plain, [ls.split_entry(plain["lots"][1], parts, "T7_CONTEXT_FIT:x")])
    assert not any(ls.REEXAMINED_KEY in lot for lot in split["lots"])


def test_the_split_weighs_the_reexamined_rules_in_every_part(monkeypatch):
    ls, _, front, kw = _split_fixture()
    front = copy.deepcopy(front)
    package = copy.deepcopy(kw["package"])
    package["requirements"].append({"requirement_id": "REQ-SBX-SALY-LOGIN-R-HEAVY",
                                    "source_requirement_id": "SBX-SALY-LOGIN-R-HEAVY",
                                    "outcome": "x" * 400_000})
    kw = dict(kw, package=package)
    plain = ls.candidate(front, 2, **kw)
    # The same text weighs in every part, so it never moves the cut (before,
    # weighed on the last part only, it pushed the cut earlier).
    front[ls.REEXAMINED_KEY] = ["REQ-SBX-SALY-LOGIN-R-HEAVY"]
    assert ls.candidate(front, 2, **kw) == plain
    # And it is counted in each part's cost: record what candidate sums.
    heavy = ls.requirement_bytes(package, "REQ-SBX-SALY-LOGIN-R-HEAVY")
    seen = []
    real_max = max

    def spy(values, *a, **k):
        values = list(values)
        if not a and not k:  # the cost; max(..., default=0) picks a part index
            seen.append(values)
        return real_max(values, *a, **k)
    monkeypatch.setattr(ls, "max", spy, raising=False)
    ls.candidate(front, 2, **kw)
    costs = [v for v in seen if len(v) == 2 and all(isinstance(x, int) for x in v)]
    assert costs and all(min(v) >= heavy for v in costs)
    source = Path(ls.__file__).read_text("utf-8")
    assert "if g == k - 1" not in source and "row.pop(REEXAMINED_KEY" not in source


def test_reference_options_add_the_reexamined_rules_only_for_a_lot_that_has_them():
    from pilot.orchestrator import context_fit as cf
    from pilot.orchestrator import lot_split as ls
    lot = {"id": "SOL-001", "area": "FRONTEND", "requirement_ids": ["REQ-A"]}
    assert cf.reference_options(lot) == [["pantalla.json"], ["pantalla.json", "especificacion_visual.json"]]
    options = cf.reference_options(dict(lot, **{ls.REEXAMINED_KEY: ["REQ-B"]}))
    assert options[:2] == cf.reference_options(lot) and options[2:] == [
        ["pantalla.json", "reglas_reexaminadas.json"],
        ["pantalla.json", "especificacion_visual.json", "reglas_reexaminadas.json"]]
    assert all(ls._valid_reference(ls.reference_entry("SOL-001", o, "x")) for o in options)


def test_by_reference_the_text_leaves_and_its_list_stays(tmp_path):
    import context_references as cr
    lots, package = real("lots.json")["lots"], real("analysis.json")
    found = ra.rewritten_reuse(with_policy(real("reuse_assessment.json")), lots, package)
    ids = [row["requirement_id"] for row in found["SOL-001"]]
    bc, lot, business = _business(tmp_path, ids)
    kept, referenced = cr.split_material(business, ["pantalla.json", bc.REEXAMINED_FILE])
    assert set(referenced) == {"pantalla.json", bc.REEXAMINED_FILE} and "reglas_negocio.json" in kept
    listed = json.loads(bc.reexamined_list(referenced[bc.REEXAMINED_FILE]))
    assert [r["requirement_id"] for r in listed["requirements"]] == ids
    assert all(set(r) == {"requirement_id", "rule_code", "titulos"} for r in listed["requirements"])
    assert all(r["titulos"] for r in listed["requirements"])
    # The lot's own rules never go by reference.
    with pytest.raises(cr.ReferencesInvalid):
        cr.split_material(business, ["reglas_negocio.json"])
    index = cr.index_bytes("req1520frontend3", referenced)
    assert cr.stored_material(index) == ["pantalla.json", bc.REEXAMINED_FILE]


def test_register_keeps_the_list_when_the_text_goes_by_reference():
    register = (ROOT / "pilot/worker_v08/register_task_context.py").read_text("utf-8")
    assert "business[REEXAMINED_LIST] = reexamined_list(referenced[REEXAMINED_FILE])" in register
