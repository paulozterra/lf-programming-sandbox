"""CHG-1021: a lot whose context does not fit reads the lot's view of the T7
report instead of the whole report; every control still reads the whole report.

Hermetic parts use a temporary directory and a fake register() (same pattern as
CHG-0893). The real case (req-1426, req1426contrato1 and req1426frontend5) is
read at the pinned commit c6164c3, the one the examiner's simulation used
(CHG-0972: never a live read of a request). No network, no EKB, no exams.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src", ROOT):
    sys.path.insert(0, str(extra))
import native_lot_registration as nlr  # noqa: E402
import reuse_view  # noqa: E402

TASK = "req9contrato1"
G = f".lf/worker-context/{TASK}/"
REPORT = "pilot/runs/req-9/reuse_assessment.json"
PINNED = "c6164c306b2fce313eafb809ffefd2f69c08bfa4"   # main of the examiner's simulation


def _report() -> dict:
    return {"schema_version": "T7_REUSE_ASSESSMENT_V1",
            "finding_policy": {"version": 1}, "technical_profile": {"code": "P"},
            "obligations": [
                {"requirement_id": "REQ-A", "decision": "EXTEND", "evidence": "e" * 50,
                 "reuse_context": [{"path": "apps/S.java", "sha256": "1" * 64}],
                 "reused_endpoints": ["POST /login"]},
                {"requirement_id": "REQ-B", "decision": "BUILD_NEW", "evidence": "b",
                 "reuse_context": []},
                {"requirement_id": "REQ-C", "decision": "REUSE_AS_IS", "evidence": "c" * 400,
                 "reuse_context": [{"path": "frontend/page.tsx", "sha256": "2" * 64},
                                   {"path": "apps/S.java", "sha256": "1" * 64}]},
                {"requirement_id": "REQ-D", "decision": "REUSE_AS_IS", "evidence": "d" * 400,
                 "reuse_context": [{"path": "frontend/page.tsx", "sha256": "2" * 64},
                                   {"path": "apps/S.java", "sha256": "1" * 64}]},
                {"requirement_id": "REQ-E", "decision": "REUSE_AS_IS", "evidence": "x" * 400,
                 "reuse_context": [{"path": "db/V1.sql", "sha256": "3" * 64}]}]}


# ------------------------------------------------------------------ the view

def test_view_keeps_the_lots_rules_whole_and_only_why_the_rest_is_read():
    raw = json.dumps(_report(), indent=2).encode("utf-8")
    view = json.loads(reuse_view.build(REPORT, raw, ["REQ-A", "REQ-B"],
                                       ["apps/S.java", "frontend/page.tsx", "x.skeleton.json"]))
    report = _report()
    assert view["obligations"] == report["obligations"][:2]          # whole, in order
    assert view["report_fields"] == {k: v for k, v in report.items() if k != "obligations"}
    # REQ-C and REQ-D cite files the lot reads: one group, no evidence;
    # REQ-E cites a file the lot does not read: only counted.
    assert view["other_lots_context_references"] == [
        {"decision": "REUSE_AS_IS", "paths": ["apps/S.java", "frontend/page.tsx"],
         "requirement_ids": ["REQ-C", "REQ-D"]}]
    assert view["other_lots_obligations_omitted"] == 3
    assert view["source_report"] == REPORT
    assert view["source_report_sha256"] == hashlib.sha256(raw).hexdigest()
    assert "c" * 400 not in json.dumps(view)
    assert len(reuse_view.build(REPORT, raw, ["REQ-A"], [])) < len(raw)
    # Deterministic: same inputs, same bytes (T4 replays it).
    assert reuse_view.build(REPORT, raw, ["REQ-B", "REQ-A"], ["frontend/page.tsx", "apps/S.java",
                                                               "x.skeleton.json"]) == \
        reuse_view.build(REPORT, raw, ["REQ-A", "REQ-B"], ["apps/S.java", "frontend/page.tsx",
                                                           "x.skeleton.json"])
    assert reuse_view.stored_requirements(
        reuse_view.build(REPORT, raw, ["REQ-B", "REQ-A"], [])) == ["REQ-A", "REQ-B"]


def test_view_refuses_what_is_not_a_t7_report():
    with pytest.raises(reuse_view.ReuseViewInvalid, match="REUTILIZACION_INDETERMINADA"):
        reuse_view.build("pilot/runs/req-9/other.json", b"{}", [], [])
    with pytest.raises(reuse_view.ReuseViewInvalid, match="INFORME_ILEGIBLE"):
        reuse_view.build(REPORT, b'{"schema_version": "X"}', [], [])


# ------------------------------------------------ what the controls read

def _tree(tmp_path: Path, raw: bytes, view: bytes | None) -> Path:
    (tmp_path / REPORT).parent.mkdir(parents=True)
    (tmp_path / REPORT).write_bytes(raw)
    if view is not None:
        (tmp_path / G).mkdir(parents=True)
        (tmp_path / (G + reuse_view.FILE)).write_bytes(view)
    return tmp_path


def test_controls_find_the_whole_report_directly_or_through_the_view(tmp_path):
    raw = json.dumps(_report()).encode("utf-8")
    source = _tree(tmp_path, raw, reuse_view.build(REPORT, raw, ["REQ-A"], ["apps/S.java"]))
    # A lot registered as before: the same list as the old regex gave.
    assert reuse_view.report_refs(["apps/S.java", REPORT, G + "receipt.json"], source) == [REPORT]
    assert reuse_view.report_refs(["apps/S.java"], source) == []
    # A lot registered with its view: the report it was cut from.
    assert reuse_view.report_refs(["apps/S.java", G + reuse_view.FILE], source) == [REPORT]


@pytest.mark.parametrize("case,code", [("changed", "INFORME_DISTINTO"), ("both", "AMBIGUA"),
                                       ("missing", "AUSENTE")])
def test_a_view_that_does_not_match_its_report_fails_closed(tmp_path, case, code):
    raw = json.dumps(_report()).encode("utf-8")
    source = _tree(tmp_path, raw, reuse_view.build(REPORT, raw, ["REQ-A"], []))
    patterns = [G + reuse_view.FILE]
    if case == "changed":
        (source / REPORT).write_bytes(raw + b"\n")
    elif case == "both":
        patterns.append(REPORT)
    else:
        (source / (G + reuse_view.FILE)).unlink()
    with pytest.raises(reuse_view.ReuseViewInvalid, match=code):
        reuse_view.report_refs(patterns, source)


def test_the_worker_gate_reads_the_report_through_the_view(tmp_path, monkeypatch):
    import native_run
    import reuse_guard
    raw = json.dumps(_report()).encode("utf-8")
    source = _tree(tmp_path, raw, reuse_view.build(REPORT, raw, ["REQ-A"], ["apps/S.java"]))
    seen = {}

    def check(root, patch, context, writable=(), evidence_report=None):
        seen.update(context=context, report=evidence_report)
    monkeypatch.setattr(reuse_guard, "check", check)
    spec = {"context_path_patterns": ["apps/S.java", G + reuse_view.FILE],
            "write_path_patterns": ["contracts/a.openapi.yaml"]}
    assert native_run._reuse_gate(source, spec, "") == (True, None)
    # The same references the whole report gives for the files the lot reads.
    assert seen == {"report": REPORT, "context": [
        {"path": "apps/S.java", "sha256": "1" * 64}] * 3}
    (source / REPORT).write_bytes(raw + b" ")
    assert native_run._reuse_gate(source, spec, "") == (True, "REUTILIZACION_INDETERMINADA")


# ------------------------------------------------------------ the fit order

class Fake:
    """register() and the count; the whole report weighs ``report`` bytes,
    the view ``view`` bytes."""

    def __init__(self, monkeypatch, *, base: int, report: int, view: int = 1000,
                 memory: bytes | None = None):
        self.base, self.report, self.view, self.calls = base, report, view, []
        monkeypatch.setattr(nlr, "register", self.register)
        monkeypatch.setattr(nlr, "worker_context_bytes",
                            lambda root, spec, artifacts: self.weight(spec, artifacts))
        monkeypatch.setattr(nlr, "expanded_context_size",
                            lambda root, patterns, excluded: self.report if REPORT in patterns else 0)
        monkeypatch.setattr(nlr, "examinable_requirements", lambda lot: ["REQ-A"])
        monkeypatch.setattr(nlr, "_lot_request_memory",
                            lambda *a: (memory, "REQUEST_MEMORY_ADDED" if memory else "REQUEST_MEMORY_DISABLED"))

    def weight(self, spec, artifacts):
        return (self.report if REPORT in spec["context_path_patterns"] else 0) + \
            sum(map(len, artifacts.values()))

    def register(self, template, *, budget, request_memory=None, ekb_markdown=None,
                 ekb_manifest=None, reuse_view_requirements=None, **_):
        artifacts = {G + "receipt.json": b"{}", G + "base.md": b"b" * self.base}
        context = list(template["task_spec"]["context_path_patterns"])
        if reuse_view_requirements is not None:
            assert reuse_view_requirements == ["REQ-A", "REQ-B"]
            artifacts[G + reuse_view.FILE] = b"v" * self.view
            context.remove(REPORT)
        if request_memory is not None:
            artifacts[G + "memoria_pedido.md"] = request_memory
        self.calls.append(sorted(k.rsplit("/", 1)[1] for k in artifacts))
        spec = {"max_context_bytes": budget, "context_path_patterns": context + sorted(artifacts)}
        if self.weight(spec, artifacts) > budget + 5000:   # register()'s own, coarser estimate
            raise nlr.ContextBlocked("REGISTER_CONTEXT_BLOCK:CONTEXT_BUDGET_EXCEEDED")
        return {"task_spec": spec}, artifacts


def _run(context=(REPORT, "apps/S.java")):
    template = {"task_spec": {"max_context_bytes": 200000, "context_path_patterns": list(context)}}
    return nlr.lot_context_registration(
        Path("."), Path("."), {"id": "SOL-1", "area": "CONTRATO", "requirement_ids": ["REQ-B", "REQ-A"]},
        ["contracts/a.yaml"], TASK, template, "lf_java", ekb_lookup=lambda *a: None)


def test_a_lot_that_fits_keeps_the_whole_report(monkeypatch):
    fake = Fake(monkeypatch, base=100000, report=56000)
    output, artifacts, statuses = _run()
    assert REPORT in output["task_spec"]["context_path_patterns"]
    assert G + reuse_view.FILE not in artifacts and "reuse_view" not in statuses
    assert len(fake.calls) == 1


def test_over_budget_the_view_gives_way_first_even_before_the_memory(monkeypatch):
    fake = Fake(monkeypatch, base=140000, report=56000, memory=b"m" * 9000)
    output, artifacts, statuses = _run()
    assert REPORT not in output["task_spec"]["context_path_patterns"]
    assert artifacts[G + reuse_view.FILE] == b"v" * 1000
    assert artifacts[G + "memoria_pedido.md"] == b"m" * 9000        # the memory stays
    assert statuses["reuse_view"] == "REUSE_VIEW_LOT:CONTEXT_BUDGET"
    assert statuses["request_memory"] == "REQUEST_MEMORY_ADDED"
    assert fake.calls[-1] == sorted(["base.md", "memoria_pedido.md", "receipt.json", reuse_view.FILE])


def test_registers_own_refusal_of_the_first_build_takes_the_view(monkeypatch):
    # req-1426: register() refuses even the context without EKB nor memory.
    fake = Fake(monkeypatch, base=150000, report=56000)
    output, artifacts, statuses = _run()
    assert fake.calls[0] == ["base.md", "receipt.json"] and reuse_view.FILE in fake.calls[1]
    assert statuses["reuse_view"] == "REUSE_VIEW_LOT:CONTEXT_BUDGET"


def test_without_a_report_nothing_changes_and_it_stops_as_before(monkeypatch):
    Fake(monkeypatch, base=210000, report=0)
    with pytest.raises(nlr.ContextBlocked, match="CONTEXT_BUDGET_EXCEEDED"):
        _run(context=("apps/S.java",))


def test_if_even_the_view_does_not_fit_it_stops_before_any_commit(monkeypatch):
    Fake(monkeypatch, base=200500, report=56000, view=100)
    with pytest.raises(nlr.NativeLotBlocked, match="CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES"):
        _run()


def test_t4_replays_a_registration_with_its_view():
    import inspect
    import t4_admission
    source = inspect.getsource(t4_admission)
    assert 'prefix + "reutilizacion_lote.json"' in source
    assert '"reuse_view_requirements": reuse_view' in source
    import route_tool_defect
    assert "report_refs(paths, source)" in inspect.getsource(route_tool_defect)


# ----------------------------------------------------- the real case (pinned)

@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    from pilot import pinned_repo
    tree = pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", PINNED, paths=None)
    # The examiner's simulation ran with main at this commit (lot_preflight
    # requires the base to be an ancestor of main).
    for ref in ("refs/heads/main", "refs/remotes/origin/main"):
        subprocess.run(["git", "-C", str(tree), "update-ref", ref, PINNED],
                       check=True, capture_output=True, timeout=60)
    return tree


def _simulate(tree: Path, task: str):
    import exam_reference_gate as gate
    # The code under test is this checkout's; every request file is read from
    # the pinned tree (CHG-0972).
    code = HERE.parents[1]
    return gate.simulated_registration(code, tree, "req-1426", task, tree, PINNED)


@pytest.mark.parametrize("task,area_limit", [("req1426contrato1", 190000),
                                             ("req1426frontend5", 175000)])
def test_req1426_lots_fit_with_their_view_and_the_controls_see_the_same(pinned, task, area_limit):
    spec, artifacts = _simulate(pinned, task)
    report = "pilot/runs/req-1426/reuse_assessment.json"
    view = f".lf/worker-context/{task}/{reuse_view.FILE}"
    assert report not in spec["context_path_patterns"] and view in spec["context_path_patterns"]
    total = nlr.worker_context_bytes(pinned, spec, artifacts)
    assert total <= area_limit < spec["max_context_bytes"]
    # What the T7 gate collects is what the whole report gives for the files
    # the lot reads: nothing the controls see changes.
    (pinned / view).parent.mkdir(parents=True, exist_ok=True)
    (pinned / view).write_bytes(artifacts[view])
    try:
        assert reuse_view.report_refs(spec["context_path_patterns"], pinned) == [report]
    finally:
        (pinned / view).unlink()
    doc = json.loads((pinned / report).read_text("utf-8"))
    lot_rules = set(json.loads(artifacts[view])["requirement_ids"])
    assert [r for r in doc["obligations"] if r["requirement_id"] in lot_rules] == \
        json.loads(artifacts[view])["obligations"]
    # reutilizar.md is computed from the template, as before.
    assert f".lf/worker-context/{task}/reutilizar.md" in artifacts


def test_req1426_lots_that_fit_register_as_before(pinned):
    spec, artifacts = _simulate(pinned, "req1426backend3")
    assert "pilot/runs/req-1426/reuse_assessment.json" in spec["context_path_patterns"]
    assert not any(k.endswith(reuse_view.FILE) for k in artifacts)


def test_worker_gate_passes_a_contract_edit_on_the_real_registration(pinned, tmp_path):
    import shutil
    import native_run
    spec, artifacts = _simulate(pinned, "req1426contrato1")
    source = tmp_path / "source"
    shutil.copytree(pinned, source, ignore=shutil.ignore_patterns(".git"))
    for rel, raw in artifacts.items():
        (source / rel).parent.mkdir(parents=True, exist_ok=True)
        (source / rel).write_bytes(raw)
    target = "contracts/sbx-saly-login.openapi.yaml"
    before = (source / target).read_text("utf-8").splitlines(keepends=True)
    after = before + ["# CHG-1021 prueba\n"]
    patch = f"diff --git a/{target} b/{target}\n" + "".join(
        difflib.unified_diff(before, after, f"a/{target}", f"b/{target}"))
    assert native_run._reuse_gate(source, spec, patch) == (True, None)
