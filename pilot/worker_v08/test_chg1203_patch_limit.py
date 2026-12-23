"""CHG-1203: the patch limit by lot type, and the early refusals.

req1571frontend4's T40 failed with VISIBLE_MAX_ATTEMPTS_EXHAUSTED
patch=PROPOSAL_INVALID: proposal patch exceeds max_patch_bytes: every lot had
max_patch_bytes 60000 (generate_chain), and a whole screen with its visual
suite does not fit. Owner (22/12/2026): 120 000 for FRONTEND lots with a visual
suite (frontend-visual-suite), 60 000 for the rest. The limit is one rule
(generate_chain.patch_limit / spec_patch_limit) used by the planner, T26's
regeneration and the simulated registration of publish_exam and the T40; the
programmer's precheck and native run, and the reference gate of publish_exam
and the T40, refuse an oversized patch with PARCHE_EXCEDE_TOPE:<bytes>:<limit>
before any Worker run (never a charged attempt). Never reads an exam.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import generate_chain  # noqa: E402
from native_run import PATCH_SIZE_CODE, patch_size_text, proposal_patch_size  # noqa: E402
from programming_agent_runner.worker_patch import PatchValidationError  # noqa: E402

from pilot import pinned_repo  # noqa: E402

# main when CHG-1203 was written (CHG-1202 integrated): req-1571's plan is
# published there with 60000 in every template (CHG-0972: pinned).
PRE = "a90b49b96e4bcf2c7860b57c6001d96d3e6e7f2c"
REQUEST = "req-1571"


def _spec(*names):
    return {"acceptance_commands": [{"name": n} for n in names]}


def test_one_rule_for_both_entry_points():
    from pilot.ux import visual_lot
    assert generate_chain.VISUAL_SUITE_COMMAND == visual_lot.COMMAND
    assert (generate_chain.MAX_PATCH_BYTES, generate_chain.MAX_PATCH_BYTES_VISUAL) == (60000, 120000)
    assert generate_chain.patch_limit(None) == 60000
    assert generate_chain.patch_limit({"elements": []}) == 120000
    assert generate_chain.spec_patch_limit(_spec("frontend-build", "frontend-visual-suite")) == 120000
    for spec in (_spec("frontend-build"), _spec(), {}, {"acceptance_commands": None}, None,
                 {"acceptance_commands": ["frontend-visual-suite"]}):
        assert generate_chain.spec_patch_limit(spec) == 60000
    # The vendor Worker admits it (worker_spec: 1..1_000_000).
    from programming_agent_runner import worker_spec
    assert "1_000_000" in Path(worker_spec.__file__).read_text("utf-8")


def test_template_uses_the_rule_not_a_literal():
    source = (ROOT / "pilot/orchestrator/generate_chain.py").read_text("utf-8")
    assert '"max_patch_bytes":patch_limit(visual_suite)' in source
    assert '"max_patch_bytes":60000' not in source


def test_regeneration_changes_only_the_visual_lot(tmp_path):
    """Rule 8: req-1571 regenerated with this code on its pinned plan changes
    only req1571frontend4's max_patch_bytes (60000 -> 120000); its DATA,
    CONTRATO and BACKEND templates and the plan are byte-for-byte the same."""
    data = pinned_repo.checkout(tmp_path / "data", PRE, paths=None)
    lots = json.loads((data / "pilot/runs" / REQUEST / "lots.json").read_text("utf-8"))
    drift = {p for lot in lots["lots"] for p in lot.get("write_paths", []) if "*" not in p}
    result = generate_chain.generate(str(data), REQUEST, lots, persist=False, allow_source_drift=drift)
    diffs = {}
    for path, template in sorted(result["templates"].items()):
        stored = json.loads((data / path).read_text("utf-8"))
        if stored != template:
            a, b = stored["task_spec"], template["task_spec"]
            diffs[path] = {k: (a.get(k), b.get(k)) for k in set(a) | set(b) if a.get(k) != b.get(k)}
    assert diffs == {f"pilot/runs/{REQUEST}/templates/req1571frontend4.task.json":
                     {"max_patch_bytes": (60000, 120000)}}
    assert result["plan"] == json.loads((data / "pilot/runs" / REQUEST / "chain_plan.json").read_text("utf-8"))


def test_simulated_registration_applies_the_current_rule():
    """publish_exam and the T40 simulate the registration on the exam's own
    (older) template: the limit is the current generator's, as T26's
    regeneration writes it before the real registration."""
    source = (ROOT / "pilot/orchestrator/exam_reference_gate.py").read_text("utf-8")
    body = source[source.index("def simulated_registration("):]
    body = body[:body.index("\ndef ")]
    assert 'template["task_spec"]["max_patch_bytes"] = generate_chain.spec_patch_limit(template["task_spec"])' in body


@pytest.mark.parametrize("size,limit,refused", [(60000, 60000, False), (60001, 60000, True),
                                                (90000, 120000, False), (120001, 120000, True)])
def test_proposal_patch_size(size, limit, refused):
    spec = SimpleNamespace(max_patch_bytes=limit)
    value = {"patch": "a" * size}
    if refused:
        with pytest.raises(PatchValidationError) as exc:
            proposal_patch_size(value, spec)
        assert str(exc.value).startswith(f"{PATCH_SIZE_CODE}:{size}:{limit} ")
        assert f"{size} bytes" in str(exc.value) and f"es {limit}" in str(exc.value)
    else:
        proposal_patch_size(value, spec)


def test_utf8_bytes_are_counted_like_the_worker():
    spec = SimpleNamespace(max_patch_bytes=10)
    proposal_patch_size({"patch": "ñ" * 5}, spec)            # 10 bytes
    with pytest.raises(PatchValidationError):
        proposal_patch_size({"patch": "ñ" * 5 + "a"}, spec)   # 11 bytes
    # Malformed input is left to the Worker's own parser (same code as before).
    for value in (None, {}, {"patch": 3}, {"patch": "\ud800"}):
        proposal_patch_size(value, spec)
    proposal_patch_size({"patch": "x" * 99}, SimpleNamespace(max_patch_bytes=None))


def _calls_before(path: str, function: str, first: str, second: str):
    tree = ast.parse((ROOT / path).read_text("utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == function)
    lines = {}
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", None))
            if name in (first, second):
                lines.setdefault(name, node.lineno)
    return lines[first] < lines[second]


def test_checked_before_the_worker_parses_it():
    """Uncharged: the native run checks before parse_patch_proposal (PREVALIDACION,
    before attempt-proof.json), and so does the programmer's precheck."""
    assert _calls_before("pilot/worker_v08/native_run.py", "execute", "proposal_patch_size", "parse_patch_proposal")
    assert _calls_before("pilot/worker_v08/native_precheck.py", "_run", "proposal_patch_size",
                         "parse_patch_proposal")


def test_reference_gate_refuses_an_oversized_reference(tmp_path):
    from exam_rehearsal import reference_gate_detail
    raw = {"max_patch_bytes": 100, "write_path_patterns": ["a.txt"]}
    assert reference_gate_detail(ROOT, tmp_path, raw, "t", "x" * 101) == (
        "REFERENCE_PATCH_SIZE", f"{PATCH_SIZE_CODE}:101:100")
    assert patch_size_text(101, 100).split(" ", 1)[0] == f"{PATCH_SIZE_CODE}:101:100"
    from exam_rehearsal import reference_gate_failure
    # The T40's public verdict: the fixed code with both numbers.
    assert reference_gate_failure(ROOT, tmp_path, raw, "t", "x" * 101) == (
        f"REFERENCE_PATCH_SIZE:{PATCH_SIZE_CODE}:101:100")
    from exam_t40_failure import CODE
    assert CODE.fullmatch(f"REHEARSAL_FAIL:REFERENCE_PATCH_SIZE:{PATCH_SIZE_CODE}:120001:120000")


def test_instructions_name_the_limit():
    modo = (ROOT / "pilot/orchestrator/MODO_CONTINUO.md").read_text("utf-8")
    examiner = (ROOT / "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md").read_text("utf-8")
    for text in (modo, examiner):
        assert "CHG-1203" in text and "120 000" in text and "60 000" in text
        assert "frontend-visual-suite" in text and PATCH_SIZE_CODE in text
    assert "REFERENCE_PATCH_SIZE" in examiner
