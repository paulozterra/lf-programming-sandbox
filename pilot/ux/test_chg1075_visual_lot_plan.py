"""CHG-1075 (owner decision 20/12/2026): in a screen with a visual spec the
visual values of the characterizations yield to the spec; new
characterizations pin behavior only; the examiner's brief carries the lot's
visual spec and the instruction that the reference implements it."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot import pinned_repo  # noqa: E402
from pilot.worker_v08 import characterization_covers as covers  # noqa: E402
from pilot.worker_v08 import playwright_gate as gate  # noqa: E402

TASK = "req1520frontend3"
# main before CHG-1075 (CHG-0972: real request data is read pinned): req-1520 with its three
# templates and req1520frontend3 registered, not integrated; the ficha with its visual spec v2.
PIN = "b3459c71ba89c31dbd7dc9b5616c40a324df63c0"
# CHG-1077: the spec as it was at PIN (CHG-0972: never the live ficha, which moves on).
SPEC = pinned_repo.read_json("analysis/fixtures/sbx_saly_login/visual_spec.json", PIN)
FILES = {"sol-kd0d74397d39f": "frontend/visible-tests/sol-kd0d74397d39f.json",
         "sol-k7fe1dd495c3f": "frontend/visible-tests/sol-k7fe1dd495c3f.json"}


def cases_of(key):
    return {c["id"]: c for c in json.loads((ROOT / FILES[key]).read_text("utf-8"))["cases"]}


def spec_values(element, prop):
    return {c["expected"] for c in SPEC["criteria"]
            if c["element"] == "SBX-SALY-LOGIN-EL-" + element and c["property"] == prop
            and c.get("state", "DEFAULT") == "DEFAULT"}


# --- the protected cases that conflicted, case by case ------------------------
REMOVED = {  # (file, case) -> visual properties that left the characterization
    ("sol-k7fe1dd495c3f", "saly-characterization-main-light"): {"background-color"},
    ("sol-k7fe1dd495c3f", "saly-characterization-heading"): {"font-size"},
    ("sol-k7fe1dd495c3f", "saly-characterization-submit-token-gap"): {"gap"},
    ("sol-kd0d74397d39f", "req1520-char-a11y-touch-email"): {"border-top-left-radius"},
    ("sol-kd0d74397d39f", "req1520-char-design-tokens-page"): {"background-color", "font-family"},
    ("sol-kd0d74397d39f", "req1520-char-design-tokens-heading"): {"font-size", "line-height"},
    ("sol-kd0d74397d39f", "req1520-char-design-tokens-cta"): {"border-top-left-radius"},
    ("sol-kd0d74397d39f", "req1520-char-viewport-desktop-columns"): {"grid-template-columns"},
    ("sol-kd0d74397d39f", "req1520-char-viewport-tablet-padding"): {"padding-left"},
}
KEPT = {  # behavior that stays required everywhere, as before
    ("sol-k7fe1dd495c3f", "saly-characterization-main-light"): {"css": {"color": "rgb(8, 22, 49)"}, "count": 1},
    ("sol-k7fe1dd495c3f", "saly-characterization-heading"): {"css": {"font-weight": "700"},
                                                           "text": "Iniciar sesión", "count": 1},
    ("sol-kd0d74397d39f", "req1520-char-a11y-touch-email"): {"css": {"min-height": "44px"}, "count": 1},
    ("sol-kd0d74397d39f", "req1520-char-design-tokens-heading"): {"css": {"font-weight": "700"},
                                                                 "text": "Iniciar sesión", "count": 1},
    ("sol-kd0d74397d39f", "req1520-char-viewport-desktop-columns"): {"css": {"display": "grid"}},
    ("sol-kd0d74397d39f", "req1520-char-viewport-tablet-padding"): {"count": 1},
}
SPEC_CASES = {  # new case -> (element, css property, spec property)
    "req1520-char-a11y-touch-email-spec-radius": ("EMAIL", "border-top-left-radius", "border-radius"),
    "req1520-char-design-tokens-page-spec-font": ("LAYOUT", "font-family", "font-family"),
    "req1520-char-design-tokens-cta-spec-radius": ("SUBMIT", "border-top-left-radius", "border-radius"),
}


@pytest.mark.parametrize("key,case_id", sorted(REMOVED))
def test_conflicting_visual_values_left_the_characterization(key, case_id):
    case = cases_of(key)[case_id]
    assert not REMOVED[(key, case_id)] & set(case.get("css", {}))
    assert "CHG-1075" in case["derived_from"]
    assert "pending_lot" not in case            # behavior is never postponed
    for field, value in KEPT.get((key, case_id), {}).items():
        if field == "css":
            assert value.items() <= case["css"].items()
        else:
            assert case[field] == value


@pytest.mark.parametrize("case_id", sorted(SPEC_CASES))
def test_spec_values_are_pending_for_the_visual_lot(case_id):
    element, prop, spec_prop = SPEC_CASES[case_id]
    case = cases_of("sol-kd0d74397d39f")[case_id]
    assert case["pending_lot"] == TASK
    assert set(case["css"]) == {prop}
    assert spec_values(element, spec_prop) == {case["css"][prop]}   # one value in every size and theme
    assert "viewport" not in case and "color_scheme" not in case
    gate.check_case(case)


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """The whole tree at PIN (code under test is this tree's; data is PIN's)."""
    return pinned_repo.checkout(tmp_path_factory.mktemp("pin") / "repo", PIN, paths=None)


def test_pending_cases_are_required_for_the_lot_and_postponed_elsewhere(pinned):
    pending = [c for key in FILES for c in cases_of(key).values() if "pending_lot" in c]
    assert sorted(c["id"] for c in pending) == sorted(SPEC_CASES)
    assert gate.lot_integrated(pinned, TASK) is False
    for case in pending:
        assert gate.pending_reason(case, ("task", TASK), pinned) is None
        assert gate.pending_reason(case, ("unknown", None), pinned) is None
        assert gate.pending_reason(case, ("main", None), pinned) == "MAIN_ANTES_DEL_LOTE"
        assert gate.pending_reason(case, ("task", "req1426frontend4"), pinned) == "OTRA_TAREA:req1426frontend4"


def test_characterization_files_keep_their_coverage():
    for path in FILES.values():
        data = json.loads((ROOT / path).read_text("utf-8"))
        assert covers.check(ROOT, path, data["covers"]) == len(data["cases"])


# --- new characterizations: behavior only ------------------------------------
def write_suite(tmp_path, cases):
    rel = "frontend/visible-tests/sol-test.json"
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text(json.dumps({"covers": ["REQ-A"], "cases": cases}), "utf-8")
    return rel


def test_sin_visual_rejects_css_and_box(tmp_path):
    behavior = {"id": "a", "path": "/x", "selector": "h1", "text": "Hola", "count": 1}
    styled = {"id": "b", "path": "/x", "selector": "h1", "css": {"font-size": "22px"}}
    boxed = {"id": "c", "path": "/x", "selector": "h1", "box": {"width": 10}}
    rel = write_suite(tmp_path, [behavior, styled, boxed])
    assert covers.check(tmp_path, rel, ["REQ-A"]) == 3                    # as before without the flag
    with pytest.raises(covers.CoverageBlocked, match="CARACTERIZACION_VISUAL_FIJADA:b,c"):
        covers.check(tmp_path, rel, ["REQ-A"], no_visual=True)
    ok = tmp_path / "ok"
    assert covers.check(ok, write_suite(ok, [behavior]), ["REQ-A"], no_visual=True) == 1


def test_characterization_objective_and_command_only_with_a_visual_spec():
    import generate_chain
    lot = {"area": "FRONTEND", "characterized_files": ["frontend/src/app/x/page.tsx"],
           "write_paths": ["frontend/visible-tests/sol-k1.json"], "characterized_requirement_ids": ["REQ-A"]}
    plain = generate_chain._characterization_objective(lot, {})
    visual = generate_chain._characterization_objective(
        lot, {}, "analysis/fixtures/sbx_x/visual_tests.json")
    assert visual == plain + generate_chain.CHARACTERIZATION_NO_VISUAL.format(
        suite="analysis/fixtures/sbx_x/visual_tests.json")
    assert "css ni box" in visual and "--sin-visual" in visual
    assert "--sin-visual" not in plain


# --- the examiner's brief ------------------------------------------------------
def brief_args(request, task):
    spec = pinned_repo.read_json(f"pilot/runs/{request}/templates/{task}.task.json", PIN)["task_spec"]
    paths = sorted(spec["write_path_patterns"])
    lot = next(x for x in pinned_repo.read_json(f"pilot/runs/{request}/lots.json", PIN)["lots"]
               if sorted(x["write_paths"]) == paths)
    ids = (lot["characterized_requirement_ids"] if lot.get("lot_kind") == "CHARACTERIZATION"
           else lot["requirement_ids"])
    return paths, ids


def test_brief_of_the_visual_lot_carries_the_spec_and_the_instruction(tmp_path, pinned):
    from pilot.orchestrator import examiner_brief as eb
    from pilot.worker_v08.business_context import visual_bytes, visual_material
    paths, ids = brief_args("req-1520", TASK)
    brief = eb.build_brief(pinned, "req-1520", TASK, paths, ids)
    spec = pinned_repo.read_json(f"pilot/runs/req-1520/templates/{TASK}.task.json", PIN)
    doc = visual_material(pinned, spec["task_spec"], "req-1520", "FRONTEND")
    assert brief["visual_spec"] == {"file": "especificacion_visual.json", "spec_path": doc["spec_path"],
                                    "spec_sha256": doc["spec_sha256"], "suite_path": doc["suite_path"],
                                    "suite_sha256": doc["suite_sha256"], "suite_cases": 92,
                                    "criteria_in_suite": doc["criteria_in_suite"]}
    text = eb.render_md(brief)
    assert "## Lote visual: la referencia implementa la especificación visual" in text
    assert "aunque las reglas del lote ya se cumplan en main" in text
    assert "--show-visible-failure" in text and "no** examina lo visual" in text
    out = tmp_path / "out"
    argv = ["examiner_brief.py", "--request", "req-1520", "--task", TASK, "--write-paths", json.dumps(paths),
            "--requirement-ids", json.dumps(ids), "--out", str(out), "--root", str(pinned)]
    old = sys.argv
    try:
        sys.argv = argv
        assert eb.main() == 0
    finally:
        sys.argv = old
    assert (out / "especificacion_visual.json").read_bytes() == visual_bytes(doc)   # GPT's bytes


@pytest.mark.parametrize("request_id,task", [("req-1520", "req1520backend1"), ("req-1520", "req1520frontend2"),
                                             ("req-1426", "req1426frontend4")])
def test_briefs_without_the_visual_gate_have_no_visual_section(request_id, task, pinned):
    from pilot.orchestrator import examiner_brief as eb
    paths, ids = brief_args(request_id, task)
    brief = eb.build_brief(pinned, request_id, task, paths, ids)
    assert "visual_spec" not in brief
    assert "Lote visual" not in eb.render_md(brief)


def test_publish_exam_hint_only_for_a_visual_lot(capsys, pinned):
    from pilot.orchestrator import publish_exam as pe
    assert pe.visual_hint(pinned, "req-1520", TASK, "EXAM_REFERENCE_EMPTY")
    assert pe.visual_hint(pinned, "req-1520", TASK,
                          "EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite:OUTPUT_LIMIT_EXCEEDED")
    assert pe.visual_hint(pinned, "req-1520", TASK, "EXAM_REFERENCE_FAILS_VISIBLE:frontend-visible-suite")
    err = capsys.readouterr().err
    assert err.count("EXAM_HINT_LOTE_VISUAL") == 3
    assert not pe.visual_hint(pinned, "req-1520", TASK, "EXAM_CASE_UNDERIVABLE:FV:CITA_NO_EXACTA")
    assert not pe.visual_hint(pinned, "req-1520", TASK, "EXAM_REFERENCE_FAILS_VISIBLE:frontend-build")
    assert not pe.visual_hint(pinned, "req-1520", "req1520backend1", "EXAM_REFERENCE_EMPTY")
    assert not pe.visual_hint(pinned, "req-1520", "nope1", "EXAM_REFERENCE_EMPTY")
    assert capsys.readouterr().err == ""
