"""CHG-1249: the exam of a lot the plan links to no contract.

Real case (#1747, req1729frontend2): a request that changes only the screen
has no BACKEND lot, so T7 plans no contract link, and any exam that simulated
the API was refused with EXAM_CONTRACT_UNRESOLVED. Its operations now follow
CHG-1081's rule: the ficha names them and exactly one versioned contract
serves them. Everything else stays refused. Real inputs at a fixed commit
(test_chg1081_foreign_operation); the exams are synthetic."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import test_chg1081_foreign_operation as base  # noqa: E402

api, pe = base.api, base.pe
PLANNED = "93e0f276bc4c1253ac5596167c4b1a7ad7581332"   # main when #1747 was refused
HOME = "GET /api/saly/home"
NOT_JSON = {"operation": HOME, "status": 200, "body": {"inventado": True}}
SESSION = {"operation": base.SESSION, "status": 200, "body": base.SESSION_OK}


@pytest.fixture
def lot(monkeypatch):
    """The lot of a request that changes only the screen: no contract link."""
    monkeypatch.setattr(pe, "lot_row", lambda *a: {"area": "FRONTEND", "id": "SOL-001"})


def _refused(main: Path, responses: dict) -> str:
    with pytest.raises(pe.ExamBlocked) as blocked:
        base._publish(main, base._exam(responses))
    return str(blocked.value)


# --- what passes now ------------------------------------------------------------

def test_the_real_plan_has_no_contract_link():
    lots = base.pinned_repo.read_json("pilot/runs/req-1729/lots.json", PLANNED)["lots"]
    lot = next(x for x in lots if x["id"] == "SOL-001")
    assert lot["area"] == "FRONTEND" and "contract_context_ref" not in lot


def test_a_named_operation_with_one_contract_is_checked_against_it(tmp_path, lot):
    base._publish(base._main(tmp_path), base._exam({
        "session": SESSION, "rejected": {"operation": base.SESSION, "status": 401, "body": base.SESSION_401}}))


# --- what stays refused -----------------------------------------------------------

def test_a_response_outside_the_contract(tmp_path, lot):
    main = base._main(tmp_path)
    prefix = "EXAM_CASE_CONTRADICTS_CONTRACT:GET:/api/saly/home:"
    assert _refused(main, {"home": NOT_JSON}) == prefix + "200:CUERPO_FUERA_DE_ESQUEMA"
    assert _refused(main, {"home": {**NOT_JSON, "status": 418}}) == prefix + "418:STATUS_INEXISTENTE"
    # one good response does not cover a bad one
    assert _refused(main, {"session": SESSION, "home": NOT_JSON}) == prefix + "200:CUERPO_FUERA_DE_ESQUEMA"


def test_no_contract_serves_the_operation(tmp_path, lot):
    main = base._main(tmp_path, contracts=[c for c in base.CONTRACTS if c != base.OTHER])
    assert _refused(main, {"session": SESSION}).endswith(":OPERACION_SIN_CONTRATO")


def test_two_contracts_serve_the_operation(tmp_path, lot):
    main = base._main(tmp_path)
    (main / "contracts/sbx-copia.openapi.yaml").write_bytes((main / base.OTHER).read_bytes())
    assert _refused(main, {"session": SESSION}).endswith(":OPERACION_EN_VARIOS_CONTRATOS")


def test_the_ficha_does_not_name_the_operation(tmp_path, lot):
    """Even when a versioned contract serves it (the other portal's session)."""
    main = base._main(tmp_path)
    assert _refused(main, {"x": {"operation": "GET /api/auth/session", "status": 200, "body": {}}}
                    ).endswith(":OPERACION_INEXISTENTE")


def test_a_ficha_that_names_nothing_or_no_contracts_folder(tmp_path, lot):
    assert _refused(base._main(tmp_path / "a", analysis=False), {"session": SESSION}) == api.UNRESOLVED
    assert _refused(base._main(tmp_path / "b", contracts=()), {"session": SESSION}) == api.UNRESOLVED


def test_an_unreadable_contract(tmp_path, lot):
    main = base._main(tmp_path)
    (main / base.LOT_CONTRACT).write_text("openapi: [", "utf-8")
    assert _refused(main, {"session": SESSION}) == api.UNRESOLVED


@pytest.mark.parametrize("ref", ["contracts/no-existe.openapi.yaml", "../fuera.yaml", 7, ""])
def test_a_link_that_is_there_but_wrong_is_not_a_missing_link(tmp_path, monkeypatch, ref):
    monkeypatch.setattr(pe, "lot_row", lambda *a: {"area": "FRONTEND", "contract_context_ref": ref})
    assert _refused(base._main(tmp_path), {"session": SESSION}) == api.UNRESOLVED


# --- what does not change -----------------------------------------------------------

def test_a_linked_lot_gets_the_arguments_of_before(tmp_path):
    contract = tmp_path / "c.yaml"
    linked = {"contract_context_ref": base.LOT_CONTRACT}
    assert api.lot_args(linked, contract, ["--named", "n"]) == ["--contract", str(contract), "--named", "n"]
    assert api.lot_args(linked, contract, []) == ["--contract", str(contract)]
    assert api.lot_args(linked, None, ["--named", "n"]) == ["--named", "n"]
    assert api.lot_args({}, None, []) == [] and api.lot_args(None, None, ["--named", "n"]) == ["--named", "n"]


def test_an_exam_without_the_declaration_keeps_its_answer(tmp_path):
    named, folder = [HOME], base._main(tmp_path) / "contracts"
    simulated = "page.route('**/api/saly/home', lambda route: route.fulfill(status=200, json={}))\n"
    before = api.read_responses(simulated, None, "published", named, folder)
    assert before["outcome"] == api.UNRESOLVED
    assert api.read_responses(simulated, None, "published", named, folder, True) == before
    assert api.read_responses('fail("A")\n', None, "new", named, folder, True)["outcome"] == api.SIN_SIMULACION


@pytest.mark.parametrize("responses, expected", [
    ({"session": SESSION}, " api=CONFORME"),
    ({"home": NOT_JSON}, " api=EXAM_CASE_CONTRADICTS_CONTRACT:CUERPO_FUERA_DE_ESQUEMA"),
])
def test_t40_reads_it_the_same_way(tmp_path, monkeypatch, responses, expected):
    import pilot.orchestrator.request_lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "request_for_task", lambda task, root=None, **k: base.REQUEST)
    monkeypatch.setattr(base.ed, "lot_for_task", lambda *a: {"area": "FRONTEND"})
    monkeypatch.setattr(base.exam_rehearsal, "API_PYTHON", sys.executable)
    main = base._main(tmp_path / "main")
    private = base._private(tmp_path, base._exam(responses))
    note = base.exam_rehearsal.contract_notes(main, base.TASK, private, "a" * 64, {}, main)
    assert note == expected
