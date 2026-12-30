"""CHG-1239: each inherited audit defect of a lot has a case of its exam or a
declared reason. SHADOW notes it, ENFORCED does not publish."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for entry in (str(ROOT), str(Path(__file__).resolve().parent)):
    if entry not in sys.path:
        sys.path.insert(0, entry)
import exam_defect_coverage as edc                               # noqa: E402
import exam_derivation as ed                                     # noqa: E402
import exam_rehearsal as rh                                      # noqa: E402
from pilot import pinned_repo                                     # noqa: E402
from pilot.orchestrator import examiner_brief as eb              # noqa: E402
from pilot.orchestrator import inherited_defects as ind          # noqa: E402
from pilot.orchestrator import publish_exam as pe                # noqa: E402

# main with req-1673 closed: its data is read at this commit (CHG-0972).
MAIN_AEEA215 = "aeea2158b0dcdf6161ac71aea22c08a13594e8c8"
TASK, REQUEST, FILE, RULE = "req2backend1", "req-2", "a/X.java", "SBX-X-R-API"
A, B = "req-1:F-A", "req-1:F-B"
LOT = {"id": "SOL-001", "area": "BACKEND", "requirement_ids": ["REQ-" + RULE], "write_paths": [FILE]}


def _reuse(root, mode, defects=(A, B)):
    folder = root / "pilot/runs" / REQUEST
    folder.mkdir(parents=True, exist_ok=True)
    value = {"finding_policy": {"open_defects": [
        {"finding": d, "rule_code": RULE, "file": FILE, "area": "BACKEND"} for d in defects]}}
    if mode:
        value[ind.KEY] = {"version": ind.VERSION, "mode": mode}
    (folder / "reuse_assessment.json").write_text(json.dumps(value))


def _derivation(*defects):
    return {str(70 + i): {"kind": "rule", "expects": {}, "derived_from": ["rule:" + RULE, "defect:" + d]}
            for i, d in enumerate(defects)}


def _declared(tmp_path, defects):
    path = tmp_path / "declared.json"
    path.write_text(json.dumps({"schema_version": edc.DECLARATION_VERSION, "defects": defects}))
    return path


def _publish(root, derivation, declared=None, **extra):
    args = SimpleNamespace(task=TASK, request=REQUEST, defects_not_examinable=declared, **extra)
    return pe.check_defect_coverage(root, args, derivation, True)


@pytest.fixture(autouse=True)
def _lot(monkeypatch):
    monkeypatch.setattr(pe, "lot_row", lambda *a: LOT)
    monkeypatch.setattr(ed, "lot_for_task", lambda *a: LOT)


def test_a_case_or_a_reason_per_defect(tmp_path):
    _reuse(tmp_path, ind.ENFORCED)
    declared = _declared(tmp_path, {B: {"reason": "SOLO_LECTURA_DE_CODIGO", "note": "privada"}})
    rows = _publish(tmp_path, _derivation(A), declared)
    assert rows == [{"finding": A, "state": "CASO"},
                    {"finding": B, "state": "NO_EXAMINABLE", "reason": "SOLO_LECTURA_DE_CODIGO"}]
    assert "privada" not in json.dumps(rows)


def test_a_case_of_the_same_rule_does_not_cover_the_defect(tmp_path, capsys):
    _reuse(tmp_path, ind.SHADOW)
    only_rule = {"70": {"kind": "rule", "expects": {}, "derived_from": ["rule:" + RULE]}}
    assert edc.without_case(_publish(tmp_path, only_rule)) == [A, B]
    assert f"EXAM_NOTE:DEFECTO_SIN_CASO:{A},{B}" in capsys.readouterr().err


def test_enforced_does_not_publish_a_defect_without_case(tmp_path):
    _reuse(tmp_path, ind.ENFORCED)
    with pytest.raises(pe.ExamBlocked, match=f"^EXAM_DEFECT_WITHOUT_CASE:{B}$"):
        _publish(tmp_path, _derivation(A))


def test_requests_planned_before_and_published_exams_keep_their_controls(tmp_path, monkeypatch):
    _reuse(tmp_path, None)
    with monkeypatch.context() as m:
        m.setattr(pe, "lot_row", lambda *a: pytest.fail("reads the lot of a request without the policy"))
        assert _publish(tmp_path, {}) is None
    _reuse(tmp_path, ind.ENFORCED)
    assert _publish(tmp_path, {}, add_reference=True) is None
    with pytest.raises(pe.ExamBlocked, match="ONLY_FOR_NEW_EXAM"):
        _publish(tmp_path, {}, _declared(tmp_path, {}), add_reference=True)


@pytest.mark.parametrize("defects,code", [
    ({"req-1:F-Z": {"reason": "TIEMPO_REAL"}}, edc.NOT_IN_LOT),
    ({A: {"reason": "TIEMPO_REAL"}}, edc.CONTRADICTION),
    ({B: {"reason": "PORQUE_SI"}}, edc.INVALID),
    ({B: {"note": "sin motivo"}}, edc.INVALID)])
def test_a_wrong_declaration_blocks(tmp_path, defects, code):
    _reuse(tmp_path, ind.SHADOW)
    with pytest.raises(pe.ExamBlocked, match="^" + code):
        _publish(tmp_path, _derivation(A), _declared(tmp_path, defects))


def _check(items, **extra):
    context = dict(trace_kind="rule", contract={"x": 1}, resolve=lambda c, p: 1, rule_codes={RULE},
                   lot_rules=set(), request=REQUEST, public_path=lambda p: True, gaps=[], defects=[A])
    return ed.check_case({"derived_from": items, "expects": {}}, **{**context, **extra})


def test_naming_a_defect_never_derives_a_case_by_itself():
    assert _check(["defect:" + A, "rule:" + RULE]) is None
    assert _check(["defect:" + A]) == (ed.UNDERIVABLE, ed.SIN_DERIVACION)
    assert _check(["defect:" + B, "rule:" + RULE]) == (ed.UNDERIVABLE, ed.RUTA_INEXISTENTE)
    # A FRONTEND case still needs an exact part of the ficha or the contract.
    assert _check(["defect:" + A, "rule:" + RULE], check_solo_regla=True) == (ed.UNDERIVABLE, ed.SOLO_REGLA)
    assert _check(["defect:" + A, "ficha:x"], check_solo_regla=True) is None
    # A rule resting on a gap is not rescued by the defect.
    gaps = [{"path": "ficha:y", "rule_refs": [RULE]}]
    assert _check(["defect:" + A, "rule:" + RULE], gaps=gaps) == (ed.UNDERIVABLE, ed.REGLA_CON_BRECHA)


def _t40(monkeypatch, tmp_path, derivation, rows):
    import native_exam_control as nec
    monkeypatch.setattr(nec, "load_reference_derivation", lambda *a: {"derivation": derivation})
    monkeypatch.setattr(rh, "public_meta", lambda *a: {} if rows is None else {edc.PUBLIC_KEY: rows})
    return rh.defect_coverage(tmp_path, TASK, tmp_path, "0" * 64, {}, request=REQUEST)


def test_the_t40_recomputes_the_published_list(monkeypatch, tmp_path):
    good = [{"finding": A, "state": "CASO"}, {"finding": B, "state": "SIN_CASO"}]
    lie = [{"finding": A, "state": "CASO"}, {"finding": B, "state": "CASO"}]
    _reuse(tmp_path, ind.SHADOW)
    assert _t40(monkeypatch, tmp_path, _derivation(A), good) == (None, " defectos=1/2")
    assert _t40(monkeypatch, tmp_path, _derivation(A), lie) == (None, " defectos=" + edc.MISMATCH)
    assert _t40(monkeypatch, tmp_path, _derivation(A), None) == (None, " defectos=" + edc.MISMATCH)
    _reuse(tmp_path, ind.ENFORCED)
    assert _t40(monkeypatch, tmp_path, _derivation(A), good)[0] == edc.WITHOUT_CASE
    assert _t40(monkeypatch, tmp_path, _derivation(A), lie)[0] == edc.MISMATCH
    assert _t40(monkeypatch, tmp_path, _derivation(A, B), lie) == (None, " defectos=2/2")
    _reuse(tmp_path, None)
    assert _t40(monkeypatch, tmp_path, {}, None) == (None, "")


def test_the_brief_shows_each_defect_of_the_real_request(tmp_path):
    """req-1673 with the policy: the FRONTEND lot's brief lists its 7 defects."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_AEEA215)
    folder = root / pinned_repo.storage_roots()[0] / "req-1673"
    lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
    lot = next(x for x in lots if x["area"] == "FRONTEND" and not x.get("lot_kind"))
    assert eb.inherited_for(root, folder, lot) is None   # its receipt has no policy
    reuse = json.loads((folder / "reuse_assessment.json").read_text("utf-8"))
    reuse[ind.KEY] = {"version": ind.VERSION, "mode": ind.SHADOW}
    (folder / "reuse_assessment.json").write_text(json.dumps(reuse), encoding="utf-8")
    value = eb.inherited_for(root, folder, lot)
    assert len(value["defects"]) == 7
    text = eb.render_md({"task": "t", "area": "FRONTEND", "request": "req-1673", "lot": lot["id"],
                         "base_head_sha": "x", "issue": 1, "depends_on": [], "write_paths": [], "rules": {},
                         "inherited_defects": value, "context_files": {}, "visible_acceptance_commands": [],
                         "existing_write_path_content": {},
                         "publish": {"command": [], "branch": "b", "paths": [], "trace_kinds": []}})
    assert text.count("### `defect:req-1571:F-FE-") == 7 and "EXAM_NOTE:DEFECTO_SIN_CASO" in text


def test_the_t40_keeps_the_mode_when_the_sealed_part_is_unreadable(monkeypatch, tmp_path):
    """ENFORCED never passes on an unreadable derivation; a context that cannot
    be resolved is the derivation control's failure, not a second note."""
    import native_exam_control as nec

    def broken(*a):
        raise ValueError("x")
    _reuse(tmp_path, ind.ENFORCED)
    monkeypatch.setattr(rh, "public_meta", lambda *a: {})
    monkeypatch.setattr(nec, "load_reference_derivation", broken)
    call = (tmp_path, TASK, tmp_path, "0" * 64, {})
    assert rh.defect_coverage(*call, request=REQUEST) == (edc.INVALID, " defectos=" + edc.INVALID)
    monkeypatch.setattr(ed, "lot_for_task", broken)
    assert rh.defect_coverage(*call, request=REQUEST) == (None, "")
