"""CHG-0929: the T40 derivation check receives the task_spec exactly as
rehearse() gets it from load_registration (native_tasks/<task>.json), not a
template wrapped in {"task_spec": ...}. CHG-0916 indexed raw_task["task_spec"],
so every V3 exam rehearsed by T40 failed with
EXAM_DERIVATION_CONTEXT_UNRESOLVED. The registration is the real one of
req1226frontend5 (read-only); the reference is synthetic, written to a
temporary folder (never pilot/holdouts): no exam, reference or holdout is
read or decrypted (rule 4)."""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "pilot/worker_v08"), str(ROOT / "vendor/programming-agent/src")]

import exam_rehearsal as rh  # noqa: E402
import native_exam_control as c  # noqa: E402
from native_run import load_registration  # noqa: E402

TASK = "req1226frontend5"
FIXTURE = ROOT / "pilot/rehearsal/fixtures/exam_derivation/cases.json"


def _reference(folder: Path, derived_from: list[str], expects: dict | None = None) -> Path:
    spec = json.loads(FIXTURE.read_text("utf-8"))
    folder.mkdir(parents=True)
    derivation = {"64": {"kind": "rule", "derived_from": derived_from, "expects": expects or {}},
                  "65": {"kind": "env", "derived_from": ["env:build"], "expects": {}}}
    (folder / "reference.json").write_text(json.dumps({
        "schema_version": c.SCHEMA_V3, "task": TASK, "holdout_sha256": "0" * 64,
        "patch": "--- a/x\n+++ b/x\n", "signal": {"64": spec["signal_obligation"], "65": None},
        "derivation": derivation}), "utf-8")
    return folder


def _case(name: str) -> dict:
    return json.loads(FIXTURE.read_text("utf-8"))["cases"][name]


@pytest.fixture()
def task_spec() -> dict:
    spec, _sha = load_registration(ROOT, TASK)
    assert "task_spec" not in spec and "write_path_patterns" in spec
    return spec


def test_the_real_registration_shape_resolves_the_lot_context(task_spec, tmp_path):
    case = _case("derived")
    private = _reference(tmp_path / "ok", case["derived_from"], case.get("expects"))
    assert rh.derivation_failure(ROOT, ROOT, TASK, private, "0" * 64, task_spec, ROOT, "") == (None, False)


def test_the_real_shape_still_blocks_a_case_derived_from_a_gap(task_spec, tmp_path):
    case = _case("gap")
    private = _reference(tmp_path / "gap", case["derived_from"])
    failure, legacy = rh.derivation_failure(ROOT, ROOT, TASK, private, "0" * 64, task_spec, ROOT, "")
    assert legacy is False and failure.startswith("EXAM_CASE_UNDERIVABLE:exit=64:")


def test_the_real_shape_still_blocks_a_contradiction(task_spec, tmp_path):
    case = _case("contradiction")
    private = _reference(tmp_path / "con", case["derived_from"], case.get("expects"))
    failure, _ = rh.derivation_failure(ROOT, ROOT, TASK, private, "0" * 64, task_spec, ROOT, "")
    assert failure.startswith("EXAM_CASE_CONTRADICTS_FICHA:exit=64:")


def test_the_wrapped_form_keeps_working(task_spec, tmp_path):
    """The earlier callers (the exam-derivation rehearsal) pass a whole
    template; that form gives the same answer."""
    case = _case("derived")
    private = _reference(tmp_path / "wrapped", case["derived_from"], case.get("expects"))
    wrapped = {"task_spec": task_spec}
    assert rh.derivation_failure(ROOT, ROOT, TASK, private, "0" * 64, wrapped, ROOT, "") == (None, False)


def test_an_unresolvable_lot_still_fails_closed(tmp_path):
    case = _case("derived")
    private = _reference(tmp_path / "none", case["derived_from"], case.get("expects"))
    foreign = {"write_path_patterns": ["nowhere/at/all/**"]}
    assert rh.derivation_failure(ROOT, ROOT, TASK, private, "0" * 64, foreign, ROOT, "") == (
        "EXAM_DERIVATION_CONTEXT_UNRESOLVED", False)


def test_rehearse_passes_load_registrations_task_spec_unchanged():
    """Structure: rehearse() hands derivation_failure the first value of
    load_registration, the same object it gives the T7/T8 gates."""
    tree = ast.parse((ROOT / "pilot/worker_v08/exam_rehearsal.py").read_text("utf-8"))
    rehearse = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "rehearse")
    names = set()
    for node in ast.walk(rehearse):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                and getattr(node.value.func, "id", None) == "load_registration":
            names.add(node.targets[0].elts[0].id)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "derivation_failure":
            passed = node.args[5].id
    assert passed in names
