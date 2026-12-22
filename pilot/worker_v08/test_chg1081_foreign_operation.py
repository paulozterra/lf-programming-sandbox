"""CHG-1081: an exam may simulate an operation of another screen's contract.

Real case (#1599, req1571frontend4): the Home calls GET /api/saly/auth/session
first; that operation is in the login's contract, not in the Home's (the
lot's). With CHG-0931 alone the exam could not simulate it, so only 3 of the
lot's 16 rules could be examined.

The rule: a declared response whose operation the lot's contract does not
serve is checked against another contract only when a rule of the request's
ficha names that operation and exactly one versioned contract serves it; then
with the same check as the lot's own operations. Everything else stays
blocked, with a clear motive.

Real inputs read at a fixed commit (main before this change): the request's
ficha (req-1571 analysis.json) and the five versioned contracts. The exams are
synthetic (rule 4: no exam, reference or oracle is read).
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from pilot import pinned_repo

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import exam_api_contract as api  # noqa: E402
import exam_derivation as ed  # noqa: E402
import exam_rehearsal  # noqa: E402
import native_exam_control as c  # noqa: E402
from pilot.orchestrator import exam_convention_v2 as v2  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402

PRE = "62557bf324901661a611115cd7ce12737c2b9e1e"   # main before CHG-1081
REQUEST = "req-1571"
TASK = "req1571frontend4"
ANALYSIS = f"pilot/runs/{REQUEST}/analysis.json"
CONTRACTS = ("contracts/sbx-b2b-login.openapi.yaml", "contracts/sbx-colab-list.openapi.yaml",
             "contracts/sbx-rem-list.openapi.yaml", "contracts/sbx-saly-home.openapi.yaml",
             "contracts/sbx-saly-login.openapi.yaml")
LOT_CONTRACT = "contracts/sbx-saly-home.openapi.yaml"
OTHER = "contracts/sbx-saly-login.openapi.yaml"
SESSION = "GET /api/saly/auth/session"
LOGOUT = "POST /api/saly/auth/logout"
SESSION_OK = {"expires_at": "2026-12-22T18:00:00Z", "portal": "SALY_EMPRESAS", "profile": "ADMIN",
              "user_display_name": "Persona Ficticia"}
SESSION_401 = {"session_rejected": "EXPIRED", "trace_code": "SBX-20261222-ABCD1234",
               "correlation_id": "c-1"}


def _main(tmp: Path, analysis: bool = True, contracts=CONTRACTS) -> Path:
    """main at PRE: the contracts and the request's ficha, nothing else."""
    for ref in contracts:
        target = tmp / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(pinned_repo.show(ref, PRE))
    if analysis:
        target = tmp / ANALYSIS
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(pinned_repo.show(ANALYSIS, PRE))
    return tmp


def _exam(responses: dict) -> str:
    return "LF_API_RESPONSES = " + repr(responses) + '\nfail("SYN_CASE_ONE")\n'


def _publish(tmp: Path, script: str):
    exam = tmp / "exam.py"
    exam.write_text(script, "utf-8")
    args = types.SimpleNamespace(request=REQUEST, task=TASK, worktree=tmp, reference=tmp,
                                 python=sys.executable, script=exam)
    pe.check_api_contract(tmp, args, script, True)


@pytest.fixture
def lot(monkeypatch):
    monkeypatch.setattr(pe, "lot_row", lambda root, request, task: {
        "area": "FRONTEND", "contract_context_ref": LOT_CONTRACT})


# --------------------------------------------------------------- the ficha

def test_the_operations_the_ficha_names():
    package = pinned_repo.read_json(ANALYSIS, PRE)
    assert api.named_operations(package) == ["GET /api/saly/auth/session", "GET /api/saly/context",
                                             "GET /api/saly/home", LOGOUT]
    assert api.named_operations({}) == [] and api.named_operations(None) == []
    # a string that only contains an operation, or prose around it, is not one
    assert api.named_operations({"applicable_rules": [{"valor_config": {
        "note": "llama a GET /api/x primero", "op": "GET /api/x ", "list": ["POST /api/y"]}}]}) == [
        "GET /api/x", "POST /api/y"]


def test_every_operation_the_ficha_names_is_served_by_exactly_one_contract(tmp_path):
    """So every response the Home's exam needs can be simulated: the lot's two
    operations by its contract, the session and the logout by the login's."""
    main = _main(tmp_path)
    named = api.named_operations(pinned_repo.read_json(ANALYSIS, PRE))
    foreign = api.foreign_specs(main / LOT_CONTRACT, named, main / "contracts")
    assert sorted(foreign) == [SESSION, LOGOUT]
    assert all(len(specs) == 1 for specs in foreign.values())


# -------------------------------------------------------------- publish_exam

def test_the_session_of_another_screen_is_checked_against_its_one_contract(tmp_path, lot):
    main = _main(tmp_path)
    _publish(main, _exam({"session": {"operation": SESSION, "status": 200, "body": SESSION_OK},
                          "rejected": {"operation": SESSION, "status": 401, "body": SESSION_401}}))
    bad = dict(SESSION_OK, portal="OTRO")
    with pytest.raises(pe.ExamBlocked) as blocked:
        _publish(main, _exam({"session": {"operation": SESSION, "status": 200, "body": bad}}))
    assert str(blocked.value) == ("EXAM_CASE_CONTRADICTS_CONTRACT:GET:/api/saly/auth/session:200:"
                                  "CUERPO_FUERA_DE_ESQUEMA")
    with pytest.raises(pe.ExamBlocked) as blocked:
        _publish(main, _exam({"session": {"operation": SESSION, "status": 418, "body": SESSION_OK}}))
    assert str(blocked.value).endswith(":418:STATUS_INEXISTENTE")


def test_an_operation_no_rule_names_stays_blocked(tmp_path, lot):
    main = _main(tmp_path)
    other_portal = {"operation": "GET /api/auth/session", "status": 200, "body": {}}
    with pytest.raises(pe.ExamBlocked) as blocked:
        _publish(main, _exam({"other": other_portal}))
    assert str(blocked.value).endswith(":OPERACION_INEXISTENTE")


def test_a_request_without_its_ficha_keeps_the_rule_of_before(tmp_path, lot):
    main = _main(tmp_path, analysis=False)
    with pytest.raises(pe.ExamBlocked) as blocked:
        _publish(main, _exam({"session": {"operation": SESSION, "status": 200, "body": SESSION_OK}}))
    assert str(blocked.value) == ("EXAM_CASE_CONTRADICTS_CONTRACT:GET:/api/saly/auth/session:200:"
                                  "OPERACION_INEXISTENTE")


def test_no_contract_or_two_contracts_fail_closed(tmp_path, lot):
    session = _exam({"session": {"operation": SESSION, "status": 200, "body": SESSION_OK}})
    none = _main(tmp_path / "none", contracts=[c_ for c_ in CONTRACTS if c_ != OTHER])
    with pytest.raises(pe.ExamBlocked) as blocked:
        _publish(none, session)
    assert str(blocked.value).endswith(":200:OPERACION_SIN_CONTRATO")
    two = _main(tmp_path / "two")
    (two / "contracts/sbx-copy.openapi.yaml").write_bytes(pinned_repo.show(OTHER, PRE))
    with pytest.raises(pe.ExamBlocked) as blocked:
        _publish(two, session)
    assert str(blocked.value).endswith(":200:OPERACION_EN_VARIOS_CONTRATOS")
    # a symbolic link is never read as a contract
    link = _main(tmp_path / "link")
    (link / "contracts/sbx-link.openapi.yaml").symlink_to(link / OTHER)
    _publish(link, session)


def test_the_lots_own_operations_keep_their_check(tmp_path, lot):
    main = _main(tmp_path)
    with pytest.raises(pe.ExamBlocked) as blocked:
        _publish(main, _exam({"home": {"operation": "GET /api/saly/home", "status": 200, "body": {}}}))
    assert str(blocked.value) == "EXAM_CASE_CONTRADICTS_CONTRACT:GET:/api/saly/home:200:CUERPO_FUERA_DE_ESQUEMA"


def test_the_tool_without_the_new_arguments_answers_as_before(tmp_path):
    main = _main(tmp_path)
    exam = tmp_path / "exam.py"
    exam.write_text(_exam({"session": {"operation": SESSION, "status": 200, "body": SESSION_OK}}), "utf-8")
    result = api.run_tool(sys.executable, ["responses", "--script", str(exam), "--contract",
                                           str(main / LOT_CONTRACT), "--mode", "new"])
    assert result["outcome"] == api.CONTRADICE
    assert [f["motive"] for f in result["findings"]] == [api.OPERACION_INEXISTENTE]
    named = tmp_path / "named.json"
    named.write_text(json.dumps(["no es una operación"]), "utf-8")
    result = api.run_tool(sys.executable, ["responses", "--script", str(exam), "--contract",
                                           str(main / LOT_CONTRACT), "--mode", "new", "--named",
                                           str(named), "--contracts", str(main / "contracts")])
    assert result["outcome"] == api.UNRESOLVED


# ----------------------------------------------------------------------- T40

def _private(tmp: Path, body: str) -> Path:
    private = tmp / "private"
    private.mkdir()
    oracle = {"commands": [{"argv": ["lf-python", "-I", "-c", v2.wrap(body)]}]}
    (private / "holdout.oracle.json").write_text(json.dumps(oracle), "utf-8")
    derivation = {"64": {"kind": "contract", "derived_from": [
        "contract:" + OTHER + "#/paths/~1api~1saly~1auth~1session/get/responses/200/content/"
        "application~1json/schema/properties/portal/enum"], "expects": {}}}
    (private / "reference.json").write_text(json.dumps({
        "schema_version": c.SCHEMA_V3, "task": TASK, "holdout_sha256": "a" * 64,
        "patch": "--- a/x\n+++ b/x\n", "signal": {"64": None}, "derivation": derivation}), "utf-8")
    return private


@pytest.mark.parametrize("contracts, expected", [
    (CONTRACTS, " api=CONFORME"),
    ([c_ for c_ in CONTRACTS if c_ != OTHER], " api=EXAM_CASE_CONTRADICTS_CONTRACT:OPERACION_SIN_CONTRATO"),
])
def test_t40_applies_the_same_rule_and_prints_only_a_closed_code(tmp_path, monkeypatch, contracts, expected):
    import pilot.orchestrator.request_lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "request_for_task", lambda task, root=None, **k: REQUEST)
    monkeypatch.setattr(ed, "lot_for_task", lambda data, request, spec: {
        "area": "FRONTEND", "contract_context_ref": LOT_CONTRACT})
    monkeypatch.setattr(exam_rehearsal, "API_PYTHON", sys.executable)
    main = _main(tmp_path / "main", contracts=contracts)
    private = _private(tmp_path, _exam({"session": {"operation": SESSION, "status": 200, "body": SESSION_OK}}))
    note = exam_rehearsal.contract_notes(main, TASK, private, "a" * 64, {}, main)
    assert note == expected
    assert not any(secret in note for secret in ("SYN_CASE_ONE", "/api/", "GET", "200", "session"))


# --------------------------------------------------------------- derivation

def test_a_case_may_cite_the_other_contract(tmp_path):
    main = _main(tmp_path)
    part = ("contract:" + OTHER + "#/paths/~1api~1saly~1auth~1session/get/responses/200/content/"
            "application~1json/schema/properties/portal/enum")
    context = api.contract_resolvers(sys.executable, [main], {"C": {"derived_from": [part],
                                                                     "expects": {part: ["SALY_EMPRESAS"]}}},
                                     tmp_path)
    assert context["contract_citation"](part) == "OK"
    assert context["contract_expect"](part, ["SALY_EMPRESAS"]) == "OK"
