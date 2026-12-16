"""CHG-0937 (rule ledger cut 2, owner decision 16/12/2026): before an exam is
published, every rule of its lot has a case of the exam or is declared NOT
EXAMINABLE with a catalogue reason; the declaration is sealed in the
reference (V4) and claude_meta publishes only its fingerprint and the
not-examinable list. The T40 recomputes it with main's code.

Synthetic exams, signals, derivations and lots only (rule 4): nothing here
is a published exam, reference or oracle."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("vendor/programming-agent/src", "pilot/worker_v08", "pilot/orchestrator"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

import exam_rule_coverage as erc                                  # noqa: E402
import native_exam_control as nec                                 # noqa: E402
import exam_rehearsal as rh                                       # noqa: E402  (as the T40 imports it)
from pilot.orchestrator import publish_exam as pe                 # noqa: E402
from pilot.orchestrator import examiner_brief                     # noqa: E402

TASK, REQUEST, HOLDOUT = "req9backend1", "req-9", "a" * 64
LOT = ["REQ-SBX-X-R-ONE", "REQ-SBX-X-R-TWO", "REQ-SBX-X-R-THREE"]
SIGNAL = {"64": "REQ-SBX-X-R-ONE", "65": "CONTRACT:contracts/x.yaml", "66": None, "67": "STD-SEC-01"}
DERIVATION = {
    "64": {"kind": "rule", "derived_from": ["rule:SBX-X-R-ONE"], "expects": {}},
    "65": {"kind": "contract", "derived_from": ["contract:contracts/x.yaml", "rule:SBX-X-R-TWO"], "expects": {}},
    "66": {"kind": "env", "derived_from": ["env:build"], "expects": {}},
    "67": {"kind": "rule", "derived_from": ["rule:STD-SEC-01"], "expects": {}},
}
DECLARED = {"schema_version": erc.DECLARATION_VERSION,
            "rules": {"REQ-SBX-X-R-THREE": {"reason": "REQUIERE_FALLA_INYECTADA",
                                            "note": "la base caída no se simula en el examen"}}}


def _sealed(lot=LOT, declared=DECLARED):
    return erc.build(lot, erc.covered(SIGNAL, DERIVATION, lot), erc.declaration(declared))


# --- the declaration and the coverage (pure) --------------------------------------

def test_a_rule_is_covered_by_the_case_obligation_or_by_a_rule_citation():
    assert erc.covered(SIGNAL, DERIVATION, LOT) == {"REQ-SBX-X-R-ONE": ["64"], "REQ-SBX-X-R-TWO": ["65"]}
    # Standards, contract and env obligations never cover a lot rule, nor
    # does a rule of another lot.
    assert erc.covered(SIGNAL, DERIVATION, ["REQ-SBX-OTRA-R-X"]) == {}


def test_every_lot_rule_has_a_case_or_a_declaration():
    sealed = _sealed()
    assert sealed["lot_rules"] == sorted(LOT)
    assert sealed["covered"] == {"REQ-SBX-X-R-ONE": ["64"], "REQ-SBX-X-R-TWO": ["65"]}
    assert sealed["not_examinable"] == {"REQ-SBX-X-R-THREE": {
        "reason": "REQUIERE_FALLA_INYECTADA", "note": "la base caída no se simula en el examen"}}
    assert erc.valid_sealed(sealed)


def test_a_rule_without_case_nor_declaration_blocks_naming_every_one():
    with pytest.raises(erc.CoverageError, match=r"^EXAM_RULE_WITHOUT_CASE:REQ-SBX-X-R-THREE$"):
        _sealed(declared=None)
    lot = LOT + ["REQ-SBX-X-R-FOUR"]
    with pytest.raises(erc.CoverageError, match=r"^EXAM_RULE_WITHOUT_CASE:REQ-SBX-X-R-FOUR,REQ-SBX-X-R-THREE$"):
        _sealed(lot=lot, declared=None)


@pytest.mark.parametrize("rules,code", [
    ({"REQ-SBX-X-R-THREE": {"reason": "NO_ME_DIO_TIEMPO"}}, "EXAM_RULE_COVERAGE_REASON_INVALID:REQ-SBX-X-R-THREE"),
    ({"REQ-SBX-OTRA-R-X": {"reason": "TIEMPO_REAL"}}, "EXAM_RULE_COVERAGE_NOT_IN_LOT:REQ-SBX-OTRA-R-X"),
    ({"REQ-SBX-X-R-ONE": {"reason": "TIEMPO_REAL"}, "REQ-SBX-X-R-THREE": {"reason": "TIEMPO_REAL"}},
     "EXAM_RULE_COVERAGE_CONTRADICTION:REQ-SBX-X-R-ONE"),
    ({"SBX-X-R-THREE": {"reason": "TIEMPO_REAL"}}, "EXAM_RULE_COVERAGE_INVALID"),
    ({"REQ-SBX-X-R-THREE": {"reason": "TIEMPO_REAL", "case": "x"}}, "EXAM_RULE_COVERAGE_INVALID"),
    ({"REQ-SBX-X-R-THREE": {"reason": "TIEMPO_REAL", "note": "x" * 501}}, "EXAM_RULE_COVERAGE_INVALID"),
])
def test_a_wrong_declaration_blocks_with_its_own_code(rules, code):
    with pytest.raises(erc.CoverageError) as found:
        _sealed(declared={"schema_version": erc.DECLARATION_VERSION, "rules": rules})
    assert str(found.value) == code


def test_the_reason_catalogue_is_closed():
    assert set(erc.REASONS) == {"REQUIERE_FALLA_INYECTADA", "REQUIERE_CONFIGURACION_ALTERNATIVA",
                                "SOLO_NAVEGADOR_REAL", "TIEMPO_REAL"}
    with pytest.raises(erc.CoverageError, match="^EXAM_RULE_COVERAGE_INVALID$"):
        erc.declaration({"schema_version": "OTRA", "rules": {}})


def test_the_public_part_has_no_case_and_no_note():
    sealed = _sealed()
    public = erc.public(sealed)
    assert public == {"rule_coverage_sha256": erc.fingerprint(sealed),
                      "not_examinable": [{"requirement_id": "REQ-SBX-X-R-THREE",
                                          "reason": "REQUIERE_FALLA_INYECTADA"}]}
    text = json.dumps(public["not_examinable"])
    assert "64" not in text and "65" not in text and "note" not in text and "caída" not in text
    assert erc.valid_public(public) and erc.declared_in_meta(public)
    assert not erc.declared_in_meta({"holdout_sha256": HOLDOUT})


# --- the T40 recomputation (pure) -------------------------------------------------

def test_verify_holds_for_the_published_declaration():
    sealed = _sealed()
    assert erc.verify(sealed, SIGNAL, DERIVATION, LOT, erc.public(sealed)) is None


def test_verify_detects_a_fingerprint_a_list_a_lot_or_a_signal_that_do_not_match():
    sealed = _sealed()
    meta = erc.public(sealed)
    assert erc.verify(sealed, SIGNAL, DERIVATION, LOT, dict(meta, rule_coverage_sha256="b" * 64)) == erc.FINGERPRINT
    other = dict(sealed, not_examinable={"REQ-SBX-X-R-THREE": {"reason": "TIEMPO_REAL"}})
    assert erc.verify(other, SIGNAL, DERIVATION, LOT, dict(meta, rule_coverage_sha256=erc.fingerprint(other))) \
        == erc.PUBLIC_MISMATCH
    assert erc.verify(sealed, SIGNAL, DERIVATION, LOT + ["REQ-SBX-X-R-FOUR"], meta) == erc.RECOMPUTED
    assert erc.verify(sealed, dict(SIGNAL, **{"68": "REQ-SBX-X-R-TWO"}), DERIVATION, LOT, meta) == erc.RECOMPUTED
    assert erc.verify(sealed, SIGNAL, DERIVATION, LOT, {"holdout_sha256": HOLDOUT}) == erc.INVALID


# --- the reference package: V4 next to V1-V3 ---------------------------------------

def _package(schema="LF_EXAM_REFERENCE_V4", **extra):
    value = {"schema_version": schema, "task": TASK, "holdout_sha256": HOLDOUT,
             "patch": "--- a/x\n+++ b/x\n", "signal": SIGNAL, "derivation": DERIVATION,
             "rule_coverage": _sealed()}
    if schema == "LF_EXAM_REFERENCE_V3":
        value.pop("rule_coverage")
    value.update(extra)
    return json.dumps(value).encode("utf-8")


def test_a_v4_reference_is_read_with_its_signal_derivation_and_declaration(tmp_path):
    (tmp_path / "reference.json").write_bytes(_package())
    assert nec.load_reference(tmp_path, TASK, HOLDOUT) == "--- a/x\n+++ b/x\n"
    assert nec.load_reference_signal(tmp_path, TASK, HOLDOUT) == SIGNAL
    assert nec.load_reference_derivation(tmp_path, TASK, HOLDOUT)["derivation"] == DERIVATION
    assert nec.load_reference_rule_coverage(tmp_path, TASK, HOLDOUT)["rule_coverage"] == _sealed()


def test_a_v3_reference_reads_as_before_and_has_no_declaration(tmp_path):
    (tmp_path / "reference.json").write_bytes(_package("LF_EXAM_REFERENCE_V3"))
    assert nec.load_reference_signal(tmp_path, TASK, HOLDOUT) == SIGNAL
    assert nec.load_reference_rule_coverage(tmp_path, TASK, HOLDOUT) is None


@pytest.mark.parametrize("extra", [{"rule_coverage": {"schema_version": "X"}},
                                   {"rule_coverage": dict(_sealed(), covered={})}])
def test_a_v4_reference_with_an_invalid_declaration_is_rejected(tmp_path, extra):
    (tmp_path / "reference.json").write_bytes(_package(**extra))
    with pytest.raises(ValueError, match="EXAM_REFERENCE_INVALID"):
        nec.load_reference(tmp_path, TASK, HOLDOUT)


def test_publish_builds_v4_only_with_a_declaration():
    v3 = json.loads(pe.reference_package(TASK, b"raw", "p", SIGNAL, DERIVATION))
    v4 = json.loads(pe.reference_package(TASK, b"raw", "p", SIGNAL, DERIVATION, _sealed()))
    assert v3["schema_version"] == "LF_EXAM_REFERENCE_V3" and "rule_coverage" not in v3
    assert v4["schema_version"] == "LF_EXAM_REFERENCE_V4" and v4["rule_coverage"] == _sealed()


# --- publish_exam: the gate before any build ---------------------------------------

def _args(tmp_path, declared=None, **extra):
    path = None
    if declared is not None:
        path = tmp_path / "not_examinable.json"
        path.write_text(json.dumps(declared))
    return SimpleNamespace(task=TASK, request=REQUEST, not_examinable=path, **extra)


def _lot(monkeypatch, rules=LOT, kind=None):
    row = {"id": "SOL-001", "requirement_ids": rules}
    if kind == "CHARACTERIZATION":
        row = {"id": "SOL-000", "lot_kind": kind, "requirement_ids": [], "characterized_requirement_ids": rules}
    monkeypatch.setattr(pe, "lot_row", lambda *a: row)


def test_publish_seals_the_declaration_of_a_new_exam(monkeypatch, tmp_path):
    _lot(monkeypatch)
    assert pe.check_rule_coverage(tmp_path, _args(tmp_path, DECLARED), SIGNAL, DERIVATION, True) == _sealed()


def test_publish_blocks_a_rule_without_case(monkeypatch, tmp_path):
    _lot(monkeypatch)
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_RULE_WITHOUT_CASE:REQ-SBX-X-R-THREE$"):
        pe.check_rule_coverage(tmp_path, _args(tmp_path), SIGNAL, DERIVATION, True)


def test_a_characterization_lot_is_measured_on_its_characterized_rules(monkeypatch, tmp_path):
    _lot(monkeypatch, kind="CHARACTERIZATION")
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_RULE_WITHOUT_CASE:REQ-SBX-X-R-THREE$"):
        pe.check_rule_coverage(tmp_path, _args(tmp_path), SIGNAL, DERIVATION, True)


def test_an_unreadable_declaration_blocks(monkeypatch, tmp_path):
    _lot(monkeypatch)
    args = _args(tmp_path)
    args.not_examinable = tmp_path / "missing.json"
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_RULE_COVERAGE_INVALID$"):
        pe.check_rule_coverage(tmp_path, args, SIGNAL, DERIVATION, True)


def test_an_exam_already_published_keeps_its_controls(monkeypatch, tmp_path):
    _lot(monkeypatch)
    assert pe.check_rule_coverage(tmp_path, _args(tmp_path, add_reference=True), SIGNAL, DERIVATION, True) is None
    with pytest.raises(pe.ExamBlocked, match=r"^EXAM_RULE_COVERAGE_ONLY_FOR_NEW_EXAM$"):
        pe.check_rule_coverage(tmp_path, _args(tmp_path, DECLARED, add_reference=True), SIGNAL, DERIVATION, True)


def test_a_lot_without_rules_like_the_canary_passes(monkeypatch, tmp_path):
    _lot(monkeypatch, rules=[])
    sealed = pe.check_rule_coverage(tmp_path, SimpleNamespace(task=TASK, request=REQUEST), SIGNAL, DERIVATION, True)
    assert sealed["lot_rules"] == [] and sealed["not_examinable"] == {}


def test_main_publishes_the_list_and_stops_before_encrypting_without_a_case(monkeypatch, tmp_path, capsys):
    from pilot.orchestrator import test_s2_exam_convention as s2
    written = {}
    s2._stub_pipeline(tmp_path, monkeypatch, written)
    lot = ["REQ-SBX-R-ONE", "REQ-SBX-R-OTHER"]
    monkeypatch.setattr(pe, "lot_row", lambda *a: {"id": "SOL-001", "requirement_ids": lot})
    monkeypatch.setattr(sys, "argv", s2._main_args(tmp_path))
    assert pe.main() == 1
    assert capsys.readouterr().out.strip() == "EXAM_RULE_WITHOUT_CASE:REQ-SBX-R-OTHER"
    assert "_gates" not in written or written["_gates"] == []   # before the gates: nothing encrypted
    assert not any(k.endswith(".age") for k in written)
    declared = tmp_path / "not_examinable.json"
    declared.write_text(json.dumps({"schema_version": erc.DECLARATION_VERSION, "rules": {
        "REQ-SBX-R-OTHER": {"reason": "TIEMPO_REAL", "note": "privada"}}}))
    monkeypatch.setattr(sys, "argv", s2._main_args(tmp_path) + ["--not-examinable", str(declared)])
    assert pe.main() == 0
    reference = json.loads(written[f"{s2.TASK}.reference.json.age"])
    assert reference["schema_version"] == "LF_EXAM_REFERENCE_V4"
    meta = json.loads((tmp_path / "runs/req-9/claude_meta" / f"{s2.TASK}.json").read_text())
    assert meta["not_examinable"] == [{"requirement_id": "REQ-SBX-R-OTHER", "reason": "TIEMPO_REAL"}]
    assert meta["rule_coverage_sha256"] == erc.fingerprint(reference["rule_coverage"])
    assert "privada" not in json.dumps(meta)


# --- the T40 -----------------------------------------------------------------------

def _t40(monkeypatch, tmp_path, package: bytes, meta: dict | None):
    private = tmp_path / "private"
    private.mkdir()
    (private / "reference.json").write_bytes(package)
    data = tmp_path / "data"
    folder = data / "pilot/runs" / REQUEST / "claude_meta"
    folder.mkdir(parents=True)
    if meta is not None:
        (folder / f"{TASK}.json").write_text(json.dumps(meta))
    import exam_derivation as ed
    monkeypatch.setattr(ed, "lot_for_task", lambda d, r, s: {"id": "SOL-001", "requirement_ids": LOT})
    return data, private


def _meta(**extra):
    return {"holdout_ref": f"pilot/holdouts/{TASK}.oracle.json.age", "holdout_sha256": HOLDOUT, **extra}


def test_t40_passes_a_sealed_declaration_that_matches_claude_meta(monkeypatch, tmp_path):
    data, private = _t40(monkeypatch, tmp_path, _package(), _meta(**erc.public(_sealed())))
    assert rh.rule_coverage_failure(data, TASK, private, HOLDOUT, {}, request=REQUEST) is None


def test_t40_fails_a_claude_meta_that_does_not_match_the_sealed_copy(monkeypatch, tmp_path):
    public = erc.public(_sealed())
    data, private = _t40(monkeypatch, tmp_path, _package(), _meta(**dict(public, not_examinable=[])))
    assert rh.rule_coverage_failure(data, TASK, private, HOLDOUT, {}, request=REQUEST) == erc.PUBLIC_MISMATCH


def test_t40_fails_a_declaration_published_without_its_sealed_copy(monkeypatch, tmp_path):
    data, private = _t40(monkeypatch, tmp_path, _package("LF_EXAM_REFERENCE_V3"),
                         _meta(**erc.public(_sealed())))
    assert rh.rule_coverage_failure(data, TASK, private, HOLDOUT, {}, request=REQUEST) == erc.UNSEALED
    assert rh.legacy_rule_coverage_failure(data, TASK) == erc.UNSEALED


def test_t40_passes_an_exam_published_before_as_it_did(monkeypatch, tmp_path):
    data, private = _t40(monkeypatch, tmp_path, _package("LF_EXAM_REFERENCE_V3"), _meta())
    assert rh.rule_coverage_failure(data, TASK, private, HOLDOUT, {}, request=REQUEST) is None
    assert rh.legacy_rule_coverage_failure(data, TASK) is None


def test_t40_recomputes_the_coverage_against_the_lot(monkeypatch, tmp_path):
    data, private = _t40(monkeypatch, tmp_path, _package(), _meta(**erc.public(_sealed())))
    import exam_derivation as ed
    monkeypatch.setattr(ed, "lot_for_task", lambda d, r, s: {"id": "SOL-001", "requirement_ids": LOT[:2]})
    assert rh.rule_coverage_failure(data, TASK, private, HOLDOUT, {}, request=REQUEST) == erc.RECOMPUTED


# --- the brief and the instructions ------------------------------------------------

def test_the_brief_lists_the_lot_rules_the_catalogue_and_the_argument():
    brief = examiner_brief.rule_coverage_brief(["REQ-B", "REQ-A"])
    assert brief == {"requirement_ids": ["REQ-A", "REQ-B"], "reasons": erc.REASONS,
                     "declaration": {"argument": "--not-examinable <scratch>/not_examinable.json",
                                     "schema_version": erc.DECLARATION_VERSION}}
    instructions = (ROOT / "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md").read_text("utf-8")
    for code in list(erc.REASONS) + [erc.WITHOUT_CASE, erc.DECLARATION_VERSION, "LF_EXAM_REFERENCE_V4",
                                     "--not-examinable", "rule_coverage_sha256"]:
        assert code in instructions, code
