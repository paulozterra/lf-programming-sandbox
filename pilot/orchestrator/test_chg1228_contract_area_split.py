"""CHG-1228: an integrated contract is reused when the only requirement it does
not name is the area split of a rule it already names.

Synthetic screen only ("demo-widget"), with the helpers of CHG-0709 (M2).
"""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_chain  # noqa: E402
import plan_lots  # noqa: E402
from test_m1_m2_replan_baseline import (  # noqa: E402
    CONTRACT, FIXTURE, RUN, SKELETON, contract_for, fe_lots, repo, sha)

SPLIT = "REQ-DEMO-A-FRONTEND"
NEW, OLD = "2026-12-29T15:00:00Z", "2026-12-22T00:25:58Z"


def _requirements(**change):
    split = {"requirement_id": SPLIT, "derived_from_requirement_id": "REQ-DEMO-A",
             "execution_area": "FRONTEND", "outcome": "demo a"}
    split.update(change)
    return [{"requirement_id": "REQ-DEMO-A", "outcome": "demo a"},
            {"requirement_id": "REQ-DEMO-B", "outcome": "demo b"}, split]


def _plan(tmp_path, monkeypatch, *, named=("REQ-DEMO-A", "REQ-DEMO-B"), date=NEW,
          requirements=None, rules=(), skeleton_change=None, registry=None):
    skeleton = copy.deepcopy(SKELETON)
    skeleton["requirement_ids"] = ["REQ-DEMO-B", SPLIT]
    text = contract_for(SKELETON, list(named))
    skeleton.update(skeleton_change or {})
    monkeypatch.setattr(generate_chain, "contract_skeleton",
                        lambda root, run, module, ids: copy.deepcopy(skeleton))
    files = {CONTRACT: text, f"pilot/runs/{RUN}/analysis.json": json.dumps(
        {"requirements": requirements or _requirements(), "applicable_rules": list(rules)})}
    entry = {"area": "CONTRATO", "status": "ATTESTED", "requirement_ids": ["REQ-DEMO-A", "REQ-DEMO-B"],
             "files": [{"path": CONTRACT, "sha256": sha(text)}]}
    if registry != "ABSENT":
        files["pilot/registry/implemented.json"] = json.dumps({"entries": [{**entry, **(registry or {})}]})
    if date is not None:
        files[f"pilot/runs/{RUN}/request_meta.json"] = json.dumps({"date": date})
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), repo(tmp_path, files), RUN)
    return out, text


def _contract_lots(out):
    return [x["id"] for x in out if x["area"] == "CONTRATO"]


def test_split_of_a_named_rule_reuses_the_contract(tmp_path, monkeypatch, capsys):
    out, text = _plan(tmp_path, monkeypatch)
    assert _contract_lots(out) == []
    assert all(x["contract_reuse"]["sha256"] == sha(text) for x in out)
    assert f"T7_CONTRACT_REUSE:REGLA_YA_DECLARADA:{SPLIT}:REQ-DEMO-A" in capsys.readouterr().err


@pytest.mark.parametrize("date", [OLD, None])
def test_an_earlier_or_undated_request_plans_as_before(tmp_path, monkeypatch, date):
    out, _ = _plan(tmp_path, monkeypatch, date=date)
    assert _contract_lots(out) == ["SOL-CC9"]
    assert out == plan_lots._t2_contract_lots(FIXTURE, fe_lots())


@pytest.mark.parametrize("registry", [
    {"files": [{"path": CONTRACT, "sha256": "0" * 64}]},           # the contract changed since its exam
    {"status": "NO_DERIVABLE"},                                    # no passed exam attests it
    {"area": "BACKEND"},
    {"requirement_ids": ["REQ-DEMO-B"]},                           # that exam did not carry the rule
    "ABSENT",
])
def test_without_the_passed_exam_of_these_bytes_plans_the_contract_lot(tmp_path, monkeypatch, registry):
    out, _ = _plan(tmp_path, monkeypatch, registry=registry)
    assert _contract_lots(out) == ["SOL-CC9"]


@pytest.mark.parametrize("case", [
    {"named": ("REQ-DEMO-B",)},                                    # the rule is not in the contract
    {"named": ("REQ-DEMO-A",)},                                    # another requirement is missing
    {"requirements": _requirements(outcome="another text")},
    {"requirements": _requirements(derived_from_requirement_id=None)},
    {"requirements": _requirements(execution_area="BACKEND")},
    {"rules": ({"requirement_id": "REQ-DEMO-A", "valor_config": {
        "required_contract_operations": ["POST /api/demo-widget"]}},)},
    {"skeleton_change": {"errors": [{"error_code": "DEMO-E-NEW"}]}},
    {"skeleton_change": {"fields": [{"field_code": "DEMO-F-NEW", "required": True, "api_name": "fresh"}]}},
])
def test_anything_else_missing_still_plans_the_contract_lot(tmp_path, monkeypatch, capsys, case):
    out, _ = _plan(tmp_path, monkeypatch, **case)
    assert _contract_lots(out) == ["SOL-CC9"]
    assert "T7_CONTRACT_REUSE" not in capsys.readouterr().err
