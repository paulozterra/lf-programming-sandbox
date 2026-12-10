"""CHG-0916 (part B of "ficha lista para programar"): an exam only demands what
the ficha defines. Synthetic cases over the login ficha; no exam, reference or
holdout is read (rule 4)."""
from __future__ import annotations

import copy
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "pilot/worker_v08")]

import exam_derivation as ed  # noqa: E402
from analysis.host import ficha_readiness as fr  # noqa: E402

LOGIN = ROOT / "analysis/fixtures/sbx_b2b_login"
REQUEST = "req-1226"


def _pinned(contract: dict) -> dict:
    """The login ficha as req-1226 fixed it, before CHG-0921 loaded the owner's
    decisions: these cases are about a ficha with those gaps, whatever the
    fixture says today."""
    contract = copy.deepcopy(contract)
    ctx = contract["context"]
    for key in ("error_presentation", "visible_states"):
        ctx.pop(key, None)
    for element in ctx.get("elements", []):
        element.pop("interaction", None)
    for error in contract["errors"]:
        error.pop("action", None)
    return contract


def _context(declared: bool = False, area: str = "FRONTEND") -> dict:
    contract, rules_by_ref, general = fr.from_fixture(LOGIN)
    contract = _pinned(contract)
    if declared:
        contract = _declare(contract)
    gaps = [g for g in fr.gaps(contract, rules_by_ref, error_rule_codes=general) if area in g["areas"]]
    return {"contract": contract, "resolve": fr.resolve, "rule_codes": set(rules_by_ref.values()),
            "gaps": gaps, "lot_rules": {"REQ-SBX-B2B-R-ERROR-SAFE-MESSAGE"}, "request": REQUEST,
            "public_path": lambda p: p == "frontend/src/app/sbx-b2b-login/page.tsx"}


def _declare(contract: dict) -> dict:
    """The owner's 10/12 decisions as a synthetic declared ficha (part F
    carries them for real)."""
    contract = copy.deepcopy(contract)
    ctx, decision = contract["context"], {"decision_ref": "owner 10/12"}
    for element in ctx["elements"]:
        if element["role"] in ("INLINE_LINK", "LEGAL_LINK", "SUPPORT_LINK"):
            element["interaction"] = {"kind": "LINK", "behavior": "NO_FUNCTIONAL_DESTINATION",
                                      "rule_refs": ["SBX-B2B-R-UX-ACTIONS"]}
    actions = {"SBX-B2B-E-CREDENTIALS": {"kind": "BUTTON", "behavior": "FOCUS_FIELD",
                                         "target": "SBX-B2B-F-EMAIL"},
               "SBX-B2B-E-RATE": {"kind": "BUTTON", "behavior": "RETURN_TO_FORM_NO_RESUBMIT"},
               "SBX-B2B-E-NETWORK": {"kind": "BUTTON", "behavior": "RESUBMIT_ONCE"},
               "SBX-B2B-E-UNEXPECTED": {"kind": "LINK", "behavior": "NO_FUNCTIONAL_DESTINATION",
                                        "target": "SBX-B2B-EL-SUPPORT"}}
    for error in contract["errors"]:
        error["action"] = {**actions[error["error_code"]], **decision}
    return contract


def _check(case: dict, *, kind: str = "rule", **context):
    base = _context(**context)
    return ed.check_case(case, trace_kind=kind, **base)


# ------------------------------------------------------------------ trace forms

def test_trace_accepts_the_legacy_string_and_the_derived_object():
    flat, cases = ed.split_trace({
        "A": "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE",
        "B": {"trace": "env:build", "derived_from": ["env:build"]}})
    assert flat == {"A": "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE", "B": "env:build"}
    assert cases == {"B": {"derived_from": ["env:build"], "expects": {}}}


@pytest.mark.parametrize("value", [{"derived_from": []}, {"trace": 1}, {"trace": "env:x", "other": 1}, 3])
def test_a_malformed_case_is_a_trace_error(value):
    with pytest.raises(ed.DerivationError, match="^EXAM_TRACE_KIND_INVALID:C$"):
        ed.split_trace({"C": value})


# ------------------------------------------------------------------ what blocks

def test_a_case_without_derivation_is_underivable():
    assert _check({"derived_from": []}) == (ed.UNDERIVABLE, "SIN_DERIVACION")
    assert _check(None) == (ed.UNDERIVABLE, "SIN_DERIVACION")


@pytest.mark.parametrize("item", ["ficha:errors/SBX-B2B-E-NOPE/message", "rule:SBX-NOT-A-RULE",
                                  "contract:frontend/src/app/other.tsx", "request:req-1 x"])
def test_a_citation_of_something_that_does_not_exist_is_underivable(item):
    assert _check({"derived_from": [item]}) == (ed.UNDERIVABLE, "RUTA_INEXISTENTE")


@pytest.mark.parametrize("items", [["nope:x"], ["ficha:"], [7], ["ficha:x\n"]])
def test_a_malformed_citation_is_invalid(items):
    assert _check({"derived_from": items}) == (ed.UNDERIVABLE, "CITA_INVALIDA")


def test_env_is_only_a_derivation_of_an_environment_probe():
    assert _check({"derived_from": ["env:build"]}, kind="env") is None
    assert _check({"derived_from": ["env:build"]}, kind="rule") == (ed.UNDERIVABLE, "CITA_INVALIDA")


def test_a_whole_section_is_not_an_exact_citation():
    assert _check({"derived_from": ["ficha:errors/SBX-B2B-E-NETWORK"]}) == (ed.UNDERIVABLE, "CITA_NO_EXACTA")


def test_citing_an_annotated_gap_is_underivable():
    """req1226frontend5's pattern: what each error button does is a gap of the
    ficha as it is today."""
    case = {"derived_from": ["ficha:errors/SBX-B2B-E-RATE/action", "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE"]}
    assert _check(case) == (ed.UNDERIVABLE, "BRECHA_ANOTADA")
    case = {"derived_from": ["ficha:errors/SBX-B2B-E-RATE/action_label"],
            "expects": {"ficha:errors/SBX-B2B-E-RATE/action/behavior": "RETURN_TO_FORM_NO_RESUBMIT"}}
    assert _check(case) == (ed.UNDERIVABLE, "BRECHA_ANOTADA")
    assert _check({"derived_from": ["ficha:error_presentation/announce"]}) == (ed.UNDERIVABLE, "BRECHA_ANOTADA")


def test_only_a_rule_that_rests_on_a_gap_is_underivable():
    """The rule alone does not say which part of the ficha the case checks."""
    assert _check({"derived_from": ["rule:SBX-B2B-R-ERROR-SAFE-MESSAGE"]}) == (
        ed.UNDERIVABLE, "REGLA_CON_BRECHA")


def test_an_exact_citation_of_what_the_ficha_defines_passes():
    case = {"derived_from": ["ficha:errors/SBX-B2B-E-NETWORK/message", "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE"]}
    assert _check(case) is None
    assert _check({"derived_from": ["contract:frontend/src/app/sbx-b2b-login/page.tsx"]},
                  kind="contract") is None
    assert _check({"derived_from": ["rule:STD-API-01"]}) is None


def test_once_the_ficha_defines_it_the_same_case_is_derivable():
    case = {"derived_from": ["ficha:errors/SBX-B2B-E-RATE/action/behavior"],
            "expects": {"ficha:errors/SBX-B2B-E-RATE/action/behavior": "RETURN_TO_FORM_NO_RESUBMIT"}}
    assert _check(case) == (ed.UNDERIVABLE, "BRECHA_ANOTADA")
    assert _check(case, declared=True) is None


def test_an_expectation_against_the_ficha_is_a_contradiction():
    case = {"derived_from": ["ficha:errors/SBX-B2B-E-RATE/action/behavior"],
            "expects": {"ficha:errors/SBX-B2B-E-RATE/action/behavior": "RESUBMIT_ONCE"}}
    assert _check(case, declared=True) == (ed.CONTRADICTS, "ficha:errors/SBX-B2B-E-RATE/action/behavior")


def test_a_link_without_destination_needs_its_expectation():
    """"Contactar soporte" is a link without a functional destination: a case
    that cites it must say so, and expecting it to act is a contradiction."""
    cites = ["ficha:elements/SBX-B2B-EL-SUPPORT/interaction/kind"]
    assert _check({"derived_from": cites}, declared=True) == (ed.UNDERIVABLE, "SIN_EXPECTS_SIN_DESTINO")
    behavior = "ficha:elements/SBX-B2B-EL-SUPPORT/interaction/behavior"
    assert _check({"derived_from": cites, "expects": {behavior: "NAVIGATE"}}, declared=True) == (
        ed.CONTRADICTS, behavior)
    assert _check({"derived_from": cites, "expects": {behavior: "NO_FUNCTIONAL_DESTINATION"}},
                  declared=True) is None


def test_validate_lists_every_failure_by_key_only():
    failures = ed.validate({"64": {"derived_from": []}, "65": {"derived_from": ["rule:STD-API-01"]}},
                           {"64": "rule", "65": "rule", "66": "env"}, **_context())
    assert failures == ["EXAM_CASE_UNDERIVABLE:64:SIN_DERIVACION", "EXAM_CASE_UNDERIVABLE:66:SIN_DERIVACION"]


# ------------------------------------------------------------------ private package

def test_the_derivation_travels_keyed_by_exit_code():
    flat = {"A": "rule:X", "B": "env:y"}
    cases = {"A": {"derived_from": ["rule:X"], "expects": {}}, "B": {"derived_from": ["env:y"], "expects": {}}}
    rows = ed.by_exit(cases, flat, {"A": 64, "B": 65})
    assert rows == {"64": {"kind": "rule", "derived_from": ["rule:X"], "expects": {}},
                    "65": {"kind": "env", "derived_from": ["env:y"], "expects": {}}}
    assert ed.valid_package_derivation(rows, {"64": "REQ-X", "65": None})
    assert not ed.valid_package_derivation(rows, {"64": "REQ-X"})
    assert not ed.valid_package_derivation({"64": {"kind": "rule"}}, {"64": "REQ-X"})


def _reference(schema, **extra):
    value = {"schema_version": schema, "task": "t1", "holdout_sha256": "a" * 64, "patch": "--- a/x\n+++ b/x\n"}
    value.update(extra)
    return json.dumps(value).encode()


def test_the_reference_parser_accepts_v3_and_keeps_v1_and_v2(monkeypatch):
    sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
    import native_exam_control as c
    signal = {"64": "REQ-SBX-R-ONE"}
    derivation = {"64": {"kind": "rule", "derived_from": ["rule:SBX-R-ONE"], "expects": {}}}
    v3 = c._parse_reference_data(_reference(c.SCHEMA_V3, signal=signal, derivation=derivation), "t1", "a" * 64)
    assert v3["derivation"] == derivation
    assert c._parse_reference_data(_reference(c.SCHEMA_V2, signal=signal), "t1", "a" * 64)["signal"] == signal
    assert c._parse_reference_data(_reference(c.SCHEMA), "t1", "a" * 64)["patch"]
    with pytest.raises(ValueError, match="EXAM_REFERENCE_INVALID"):
        c._parse_reference_data(_reference(c.SCHEMA_V3, signal=signal, derivation={}), "t1", "a" * 64)
    with pytest.raises(ValueError, match="EXAM_REFERENCE_INVALID"):
        c._parse_reference_data(_reference(c.SCHEMA_V2, signal=signal, derivation=derivation), "t1", "a" * 64)


def test_load_reference_signal_and_derivation_of_v3(tmp_path):
    sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
    import native_exam_control as c
    signal = {"64": "REQ-SBX-R-ONE"}
    derivation = {"64": {"kind": "rule", "derived_from": ["rule:SBX-R-ONE"], "expects": {}}}
    (tmp_path / "reference.json").write_bytes(_reference(c.SCHEMA_V3, signal=signal, derivation=derivation))
    assert c.load_reference_signal(tmp_path, "t1", "a" * 64) == signal
    assert c.load_reference_derivation(tmp_path, "t1", "a" * 64) == {"signal": signal, "derivation": derivation}
    (tmp_path / "reference.json").write_bytes(_reference(c.SCHEMA_V2, signal=signal))
    assert c.load_reference_derivation(tmp_path, "t1", "a" * 64) is None


# ------------------------------------------------------------------ publish_exam

def _publish(monkeypatch, tmp_path, *, area="FRONTEND"):
    from pilot.orchestrator import publish_exam as pe
    monkeypatch.setattr(pe, "lot_row", lambda root, request, task: {
        "area": area, "requirement_ids": ["REQ-SBX-B2B-R-ERROR-SAFE-MESSAGE"]})
    context = _context()
    context = {k: context[k] for k in ("contract", "resolve", "rule_codes", "gaps")}
    monkeypatch.setattr(ed, "request_context", lambda *a, **k: context)
    args = types.SimpleNamespace(request=REQUEST, task="t1", worktree=ROOT, reference=tmp_path)
    return pe, args


SCRIPT = 'fail("CASE_ONE")\nfail("CASE_TWO")\n'


def test_publish_blocks_a_new_exam_case_without_derivation(monkeypatch, tmp_path):
    pe, args = _publish(monkeypatch, tmp_path)
    flat = {"CASE_ONE": "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE", "CASE_TWO": "env:build"}
    cases = {"CASE_TWO": {"derived_from": ["env:build"], "expects": {}}}
    with pytest.raises(pe.ExamBlocked, match="^EXAM_CASE_UNDERIVABLE:CASE_ONE:SIN_DERIVACION$"):
        pe.check_derivation(ROOT, args, SCRIPT, flat, cases, True)


def test_publish_blocks_a_case_derived_from_a_gap(monkeypatch, tmp_path):
    pe, args = _publish(monkeypatch, tmp_path)
    flat = {"CASE_ONE": "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE", "CASE_TWO": "env:build"}
    cases = {"CASE_ONE": {"derived_from": ["rule:SBX-B2B-R-ERROR-SAFE-MESSAGE"], "expects": {}},
             "CASE_TWO": {"derived_from": ["env:build"], "expects": {}}}
    with pytest.raises(pe.ExamBlocked, match="^EXAM_CASE_UNDERIVABLE:CASE_ONE:REGLA_CON_BRECHA$"):
        pe.check_derivation(ROOT, args, SCRIPT, flat, cases, True)


def test_publish_returns_the_derivation_of_a_well_derived_exam(monkeypatch, tmp_path):
    pe, args = _publish(monkeypatch, tmp_path)
    flat = {"CASE_ONE": "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE", "CASE_TWO": "env:build"}
    cases = {"CASE_ONE": {"derived_from": ["ficha:errors/SBX-B2B-E-NETWORK/message",
                                           "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE"], "expects": {}},
             "CASE_TWO": {"derived_from": ["env:build"], "expects": {}}}
    rows = pe.check_derivation(ROOT, args, SCRIPT, flat, cases, True)
    assert set(rows) == {"64", "65"} and rows["65"]["kind"] == "env"
    package = json.loads(pe.reference_package("t1", b"raw", "patch", {"64": "REQ-X", "65": None}, rows))
    assert package["schema_version"] == "LF_EXAM_REFERENCE_V3" and package["derivation"] == rows


def test_a_legacy_exam_already_published_keeps_its_trace(monkeypatch, tmp_path):
    pe, args = _publish(monkeypatch, tmp_path)
    args.add_reference = True
    flat = {"CASE_ONE": "rule:SBX-B2B-R-ERROR-SAFE-MESSAGE", "CASE_TWO": "env:build"}
    assert pe.check_derivation(ROOT, args, SCRIPT, flat, {}, True) is None
    assert pe.check_derivation(ROOT, args, SCRIPT, flat, {}, False) is None
    package = json.loads(pe.reference_package("t1", b"raw", "patch", {"64": "REQ-X"}, None))
    assert package["schema_version"] == "LF_EXAM_REFERENCE_V2" and "derivation" not in package


# ------------------------------------------------------------------ T40, independent

def test_t40_reports_only_the_exit_code_and_the_motive(monkeypatch, tmp_path):
    sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
    import exam_rehearsal as rh
    import native_exam_control as c
    derivation = {"64": {"kind": "rule", "derived_from": ["rule:SBX-B2B-R-ERROR-SAFE-MESSAGE"], "expects": {}}}
    monkeypatch.setattr(c, "load_reference_derivation",
                        lambda *a: {"signal": {"64": "REQ-X"}, "derivation": derivation})
    monkeypatch.setattr("pilot.orchestrator.request_lifecycle.request_for_task", lambda *a, **k: REQUEST)
    monkeypatch.setattr(ed, "lot_for_task", lambda *a: {"area": "FRONTEND",
                                                        "requirement_ids": ["REQ-SBX-B2B-R-ERROR-SAFE-MESSAGE"]})
    context = _context()
    monkeypatch.setattr(ed, "request_context", lambda *a, **k: {
        k2: context[k2] for k2 in ("contract", "resolve", "rule_codes", "gaps")})
    failure, legacy = rh.derivation_failure(ROOT, ROOT, "t1", tmp_path, "a" * 64,
                                            {"task_spec": {}}, ROOT, "")
    assert (failure, legacy) == ("EXAM_CASE_UNDERIVABLE:exit=64:REGLA_CON_BRECHA", False)
    import re
    assert re.fullmatch(r"REHEARSAL_FAIL(?::[\w ./:=,-]{1,300})?", "REHEARSAL_FAIL:" + failure)
    derivation["64"]["derived_from"] = ["ficha:errors/SBX-B2B-E-NETWORK/message"]
    assert rh.derivation_failure(ROOT, ROOT, "t1", tmp_path, "a" * 64, {"task_spec": {}}, ROOT, "") == (
        None, False)
    monkeypatch.setattr(c, "load_reference_derivation", lambda *a: None)
    assert rh.derivation_failure(ROOT, ROOT, "t1", tmp_path, "a" * 64, {"task_spec": {}}, ROOT, "") == (
        None, True)


# ------------------------------------------------------------------ real request, read-only

def test_request_context_of_req_1226_reads_its_pinned_ficha_and_gaps():
    context = ed.request_context(ROOT, REQUEST, "FRONTEND")
    assert fr.resolve(context["contract"], "ficha:errors/SBX-B2B-E-NETWORK/action_label") == "Reintentar"
    assert "SBX-B2B-R-ERROR-SAFE-MESSAGE" in context["rule_codes"]
    assert "ficha:errors/SBX-B2B-E-RATE/action" in {g["path"] for g in context["gaps"]}


def test_canary_traces_are_derived_from_their_own_targets():
    for trace_file in sorted((ROOT / "pilot/orchestrator/fixtures/exam_canary").glob("*/trace.json")):
        flat, cases = ed.split_trace(json.loads(trace_file.read_text("utf-8")))
        assert set(cases) == set(flat)
        assert all(cases[code]["derived_from"] == [flat[code]] for code in flat)


# ------------------------------------------------------------------ legacy (rule 8)

def test_every_exam_published_before_is_listed_as_legacy():
    from pilot.metrics import exam_derivation_report as rep
    listed = {row["task"] for row in rep.legacy(ROOT)}
    published = {p.name[:-len(".oracle.json.age")] for p in (ROOT / "pilot/holdouts").glob("*.oracle.json.age")}
    # Frozen at CHG-0916: every exam published then; later ones carry a derivation.
    assert listed <= published and "req1226frontend5" in listed


def test_the_legacy_report_flags_lots_whose_area_has_gaps():
    from pilot.metrics import exam_derivation_report as rep
    value = rep.report(ROOT)
    rows = {r["task"]: r for r in value["exams"]}
    assert rows["req1226frontend5"]["status"] == "LEGADO_SIN_DERIVACION"
    assert rows["req1226frontend5"]["review"] is True and rows["req1226frontend5"]["area"] == "FRONTEND"
    assert rows["req1226backend3"]["review"] is False
    assert "| `req1226frontend5` |" in rep.markdown(value)
