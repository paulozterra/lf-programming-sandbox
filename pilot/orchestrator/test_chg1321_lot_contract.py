"""CHG-1321: T7 names the contract of every lot that uses the API, or stops
the request there, before any exam or attempt.

Real case (#1747): a request that changed only the screen got a FRONTEND lot
without a contract, because T2 links one only when the plan builds BACKEND and
FRONTEND; the gap appeared in the exam. Synthetic screen only ("demo-widget").
"""
import copy
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import contract_ficha  # noqa: E402
import decision_packet  # noqa: E402
import generate_chain  # noqa: E402
import plan_lots  # noqa: E402
from test_m1_m2_replan_baseline import (CONTRACT, FIXTURE, LIB, MODULE, PAGE, RUN,  # noqa: E402
                                        SKELETON, _generate, contract_for, fe_lots, repo, sha)
from pilot.worker_v08 import exam_api_contract  # noqa: E402

NEW, OLD = "2027-01-02T00:00:00Z", "2026-12-31T15:22:02Z"
OP = "POST /api/demo-widget"
TEXT = contract_for(SKELETON)
AREAS = {"FRONTEND": 0, "BACKEND": 1}


def base(tmp_path, files, date=NEW):
    root = repo(tmp_path, {PAGE: "p\n", LIB: "l\n", **files})
    folder = root / "pilot/runs" / RUN
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "request_meta.json").write_text(json.dumps({"date": date}))
    return root


def one_area(area):
    """The plan of a request that builds only ``area``: no CONTRATO atom."""
    return ({"atoms": [a for a in FIXTURE["atoms"] if a["area"] == area]}, [fe_lots()[AREAS[area]]])


def link(root, area="FRONTEND", stored=None):
    fixture, lots = one_area(area)
    assert plan_lots._t2_contract_lots(fixture, lots, root, RUN) == lots   # the gap
    return plan_lots._own_contract_links(fixture, lots, root, RUN, stored)


def package(op=OP, named=True, rule="DEMO-R-API", requirement="REQ-DEMO-NEW"):
    method, route = op.split(" ")
    config = {"method": method, "route": route, "responses": [{"http_status": 200}]}
    if named:
        config["first_call"] = op
    return {"applicable_rules": [{"rule_code": rule, "valor_config": config}],
            "requirements": [{"requirement_id": requirement, "source_requirement_id": rule}]}


def check(root, lots, pkg=None):
    pkg = pkg or package()
    return contract_ficha.lots_without_contract(root, pkg, {"lots": lots}, exam_api_contract.named_operations(pkg))


@pytest.mark.parametrize("area", ["FRONTEND", "BACKEND"])
def test_a_lot_of_one_area_names_the_contract_of_its_module(tmp_path, area):
    root = base(tmp_path, {CONTRACT: TEXT})
    (lot,) = link(root, area)
    assert lot["contract_context_ref"] == CONTRACT and lot["contract_module"] == MODULE
    assert lot["contract_reuse"] == {"path": CONTRACT, "sha256": sha(TEXT),
                                     "validated_with": generate_chain.OWN_CONTRACT}
    # The exam finds it, and T7 compares it with the ficha as any reused one.
    assert exam_api_contract.lot_contract(lot, [root]) == root / CONTRACT
    assert list(contract_ficha.plan_contracts(root, {}, {"lots": [lot]})[0]) == [CONTRACT]
    assert check(root, [lot]) == [{"lot": lot["id"], "state": "NOMBRADO", "contract": CONTRACT, "missing": []}]


def test_the_programmer_receives_the_contract_read_only(tmp_path):
    root = base(tmp_path, {CONTRACT: TEXT})
    lots = link(root)
    (root / "pilot/runs" / RUN / "request_meta.json").unlink()   # no UX stage for the synthetic screen
    (template,) = _generate(root, lots, page=b"p\n", lib=b"l\n", reuse=False)["templates"].values()
    spec = template["task_spec"]
    assert CONTRACT in spec["context_path_patterns"] and "contracts/**" in spec["protected_path_patterns"]


def test_plans_of_earlier_requests_and_stored_plans_do_not_change(tmp_path):
    root = base(tmp_path / "old", {CONTRACT: TEXT}, OLD)
    assert link(root) == one_area("FRONTEND")[1]
    root = base(tmp_path / "new", {CONTRACT: TEXT})
    linked = link(root)
    assert link(root, stored=one_area("FRONTEND")[1]) == one_area("FRONTEND")[1]
    assert link(root, stored=linked) == linked


def test_a_plan_with_both_areas_is_the_one_of_today(tmp_path, monkeypatch):
    monkeypatch.setattr(generate_chain, "contract_skeleton", lambda *a: copy.deepcopy(SKELETON))
    for name, files in (("reused", {CONTRACT: TEXT}), ("absent", {})):
        root = base(tmp_path / name, files)
        today = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
        assert plan_lots._own_contract_links(FIXTURE, today, root, RUN) == today


@pytest.mark.parametrize("text,code", [("openapi: [unclosed\n", "CONTRACT_YAML_INVALID"), (None, "NO_VERSIONADA")])
def test_an_unreadable_or_unversioned_contract_blocks(tmp_path, text, code):
    root = base(tmp_path, {CONTRACT: text or TEXT})
    if text is None:
        (root / CONTRACT).write_text(TEXT + "# edit\n")
    with pytest.raises(plan_lots.PlanningBlocked, match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:" + code + "$"):
        link(root)


@pytest.mark.parametrize("files,pkg,motives", [
    ({}, package(), [contract_ficha.SIN_CONTRATO]),
    ({"contracts/a.openapi.yaml": TEXT, "contracts/b.openapi.yaml": TEXT}, package(),
     [contract_ficha.EN_VARIOS_CONTRATOS]),
    ({"contracts/a.openapi.yaml": TEXT}, package(named=False), [contract_ficha.NO_NOMBRADA]),
    ({"contracts/a.openapi.yaml": TEXT}, package(), []),
])
def test_without_an_own_contract_each_operation_needs_exactly_one(tmp_path, files, pkg, motives):
    root = base(tmp_path, files)
    lots = link(root)
    assert "contract_context_ref" not in lots[0]
    (row,) = check(root, lots, pkg)
    assert [m["motive"] for m in row["missing"]] == motives
    assert row["state"] == ("FALTA" if motives else "POR_OPERACION")
    assert len(contract_ficha.lot_decisions("DEMO", [row])) == len(motives)
    assert contract_ficha.lot_lines([row]) == (
        [f"FALTA:SOL-001:{motives[0]}:{OP}"] if motives else ["POR_OPERACION:SOL-001:-"])


def test_what_is_not_a_need_does_not_stop(tmp_path):
    root = base(tmp_path, {})
    lots = link(root)
    # Protected or excluded operations are not services of the screen.
    listed = {"applicable_rules": [{"rule_code": "R", "valor_config": {
        "transport": {"protected_operations": [OP]}, "not_in_this_contract": [OP]}}]}
    assert [r["state"] for r in check(root, lots, listed)] == ["SIN_OPERACIONES"]
    # A BACKEND lot answers only for its own rules; it simulates nothing.
    backend = link(root, "BACKEND")
    assert check(root, backend)[0]["state"] == "SIN_OPERACIONES"
    # A characterization lot builds nothing; a contract of this plan may still come.
    assert check(root, [{**lots[0], "lot_kind": "CHARACTERIZATION"}]) == []
    assert check(root, [*lots, {"id": "SOL-C1", "area": "CONTRATO"}])[0]["missing"] == []
    assert contract_ficha.lots_without_contract(root, package(), None, []) == []


def test_a_backend_lot_without_a_contract_is_noticed_in_the_plan_and_goes_on(tmp_path):
    root = base(tmp_path, {})
    (lot,) = lots = link(root, "BACKEND")
    pkg = package(requirement="REQ-DEMO-B")
    rows = check(root, lots, pkg)
    assert rows[0]["state"] == "AVISO" and contract_ficha.lot_decisions("DEMO", rows) == []
    notice = {"lot": lot["id"], "operation": OP, "motive": contract_ficha.SIN_CONTRATO}
    assert plan_lots._contract_notices(root, RUN, pkg, lots, None) == [notice]
    # A stored plan keeps what it said, also when the contract exists by now.
    (root / "contracts").mkdir(exist_ok=True)
    (root / CONTRACT).write_text(TEXT)
    assert plan_lots._contract_notices(root, RUN, pkg, lots, {"contract_notices": [notice]}) == [notice]
    assert plan_lots._contract_notices(root, RUN, pkg, lots, {}) == []
    assert plan_lots._contract_notices(root, RUN, pkg, lots, None) == []
    with pytest.raises(plan_lots.PlanningBlocked, match="LOTES_OUTPUT_DRIFT"):
        plan_lots._contract_notices(root, RUN, pkg, lots, {"contract_notices": [{**notice, "lot": "SOL-X"}]})
    old = base(tmp_path / "old", {}, OLD)
    assert plan_lots._contract_notices(old, RUN, pkg, lots, None) == []


def test_the_report_shows_the_notice_only_when_there_is_one():
    from pilot.orchestrator import analysis_report
    folder = HERE.parents[1] / "pilot/runs/req-1729"
    read = lambda name: json.loads((folder / name).read_text("utf-8"))
    lots = read("lots.json")
    render = lambda doc: analysis_report.render(
        read("analysis.json"), read("reuse_assessment.json"), doc, read("request_meta.json"),
        (folder / "request.md").read_bytes(), {"linked_rules": []}).decode("utf-8")
    plain = render(lots)
    noticed = render({**lots, "contract_notices": [
        {"lot": "SOL-002", "operation": OP, "motive": "SIN_CONTRATO"}]})
    row = f"| SOL-002 | {OP} | ningún contrato versionado la sirve |"
    assert "sin contrato de API" not in plain and row not in plain and row in noticed


def test_the_stop_is_a_decision_that_resumes_with_the_contract(tmp_path, monkeypatch):
    root = base(tmp_path, {})
    (decision,) = contract_ficha.lot_decisions("DEMO", check(root, link(root)))
    assert decision["classification"] == decision_packet.LOT_CONTRACT_CLASS == contract_ficha.LOT_CLASSIFICATION
    assert OP in decision["question"] and "SOL-001" in decision["code"]
    fixture = root / "ficha"
    fixture.mkdir()
    (fixture / "SOURCE_PIN.json").write_text("{}")
    doc = decision_packet.packet(RUN, "0" * 40, {}, [decision], fixture, root)
    # t7_pending_reconcile already waits on this pin (ficha and contracts).
    assert doc["resume_pin"] == decision_packet.resume_pin(fixture, contract=True)
    assert doc["decisions"][0]["risk"] == decision_packet.RISK[decision_packet.LOT_CONTRACT_CLASS]
    assert "contracts/" in doc["decisions"][0]["resume_condition"] and "CHG-1321" in decision_packet.body(doc)


def test_t7_reports_every_lot_and_adds_the_decision(tmp_path, capsys):
    from pilot.orchestrator import t7_entry
    root = base(tmp_path, {})
    decisions = t7_entry._contract_decisions("DEMO", package(), {"lots": link(root)}, root)
    assert [d["classification"] for d in decisions] == [contract_ficha.LOT_CLASSIFICATION]
    assert f"T7_LOT_CONTRACT:FALTA:SOL-001:SIN_CONTRATO:{OP}" in capsys.readouterr().err
