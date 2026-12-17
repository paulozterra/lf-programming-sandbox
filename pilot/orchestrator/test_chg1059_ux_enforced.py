"""CHG-1059: the UX stage is mandatory for new requests, and the FRONTEND lot fits.

* The stage's mode for a request comes from its date: ENFORCED only after the
  committed cut, SHADOW before (test_chg1002 covers T7's pause).
* The FRONTEND lot gets the visual spec and every case of its visible suite,
  compact, in especificacion_visual.json (test_chg1009 covers the material).
* A lot that still does not fit after every other step gives up, last, the
  code of the other implementation area (context_yield): measured on req-1426's
  FRONTEND lot with the login's real spec, pinned to a main commit.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
import context_yield  # noqa: E402
import native_lot_registration as nlr  # noqa: E402
import reuse_view  # noqa: E402

TASK = "req9frontend2"
G = f".lf/worker-context/{TASK}/"
REPORT = "pilot/runs/req-9/reuse_assessment.json"
JAVA = "apps/time-service/src/main/java/lf/sandbox/time/x/XController.java"
# main once #1442 (req1426frontend4) was integrated: the login's visual spec of
# #1430 and req-1426's plan, templates and T7 report are there.
PINNED = "81eeb87e53eefe013c36b16079ff3f4c4f651164"


def test_foreign_sources_are_only_the_other_areas_code():
    paths = [JAVA, "apps/time-service/src/main/resources/application.yml", "contracts/x.openapi.yaml",
             "contracts/x.skeleton.json", "frontend/src/app/x/page.tsx", "apps/**/*.java", REPORT,
             G + "pantalla.json", "backend/y/Y.java"]
    assert context_yield.foreign_sources(paths, "FRONTEND") == [JAVA, "backend/y/Y.java"]
    assert context_yield.foreign_sources(paths, "BACKEND") == ["frontend/src/app/x/page.tsx"]
    for area in ("CONTRATO", "DATA", "INFRA"):
        assert context_yield.foreign_sources(paths, area) == []


class Fake:
    """register() and the count: the report weighs ``report`` bytes, the view
    ``view`` bytes, the foreign source ``java`` bytes."""

    def __init__(self, monkeypatch, *, base: int, report: int, java: int, view: int = 1000,
                 memory: bytes | None = None):
        self.base, self.report, self.java, self.view, self.calls = base, report, java, view, []
        monkeypatch.setattr(nlr, "register", self.register)
        monkeypatch.setattr(nlr, "worker_context_bytes",
                            lambda root, spec, artifacts: self.weight(spec, artifacts))
        monkeypatch.setattr(nlr, "expanded_context_size",
                            lambda root, patterns, excluded: self.weight(
                                {"context_path_patterns": patterns}, {}))
        monkeypatch.setattr(nlr, "examinable_requirements", lambda lot: ["REQ-A"])
        monkeypatch.setattr(nlr, "_lot_request_memory",
                            lambda *a: (memory, "REQUEST_MEMORY_ADDED" if memory else "REQUEST_MEMORY_DISABLED"))

    def weight(self, spec, artifacts):
        context = spec["context_path_patterns"]
        return ((self.report if REPORT in context else 0) + (self.java if JAVA in context else 0)
                + sum(map(len, artifacts.values())))

    def register(self, template, *, budget, area, request_memory=None, ekb_markdown=None,
                 ekb_manifest=None, reuse_view_requirements=None, yield_foreign_sources=False, **_):
        artifacts = {G + "receipt.json": b"{}", G + "base.md": b"b" * self.base}
        context = list(template["task_spec"]["context_path_patterns"])
        if reuse_view_requirements is not None:
            artifacts[G + reuse_view.FILE] = b"v" * self.view
            context.remove(REPORT)
        if yield_foreign_sources:
            gone = context_yield.foreign_sources(context, area)
            assert gone == [JAVA]
            context = [p for p in context if p not in gone]
            artifacts[G + "receipt.json"] = json.dumps({context_yield.RECEIPT_KEY: gone}).encode()
        if request_memory is not None:
            artifacts[G + "memoria_pedido.md"] = request_memory
        self.calls.append((bool(reuse_view_requirements), yield_foreign_sources, bool(request_memory)))
        spec = {"max_context_bytes": budget, "context_path_patterns": context + sorted(artifacts)}
        if self.weight(spec, artifacts) > budget + 5000:   # register()'s own, coarser estimate
            raise nlr.ContextBlocked("REGISTER_CONTEXT_BLOCK:CONTEXT_BUDGET_EXCEEDED")
        return {"task_spec": spec}, artifacts


def _run(area="FRONTEND", context=(REPORT, JAVA, "contracts/x.openapi.yaml")):
    template = {"task_spec": {"max_context_bytes": 200000, "context_path_patterns": list(context)}}
    return nlr.lot_context_registration(
        Path("."), Path("."), {"id": "SOL-1", "area": area, "requirement_ids": ["REQ-A"]},
        ["frontend/src/app/x/page.tsx"], TASK, template, "lf_java", ekb_lookup=lambda *a: None)


def test_a_lot_that_fits_or_fits_with_the_view_keeps_its_foreign_sources(monkeypatch):
    fake = Fake(monkeypatch, base=100000, report=56000, java=23000)
    output, _, statuses = _run()
    assert JAVA in output["task_spec"]["context_path_patterns"] and "foreign_sources" not in statuses
    assert fake.calls == [(False, False, False)]
    fake = Fake(monkeypatch, base=130000, report=56000, java=23000, memory=b"m" * 9000)
    output, artifacts, statuses = _run()
    assert JAVA in output["task_spec"]["context_path_patterns"]
    assert statuses["reuse_view"] == "REUSE_VIEW_LOT:CONTEXT_BUDGET"
    assert "foreign_sources" not in statuses and not any(c[1] for c in fake.calls)


def test_where_it_used_to_stop_the_foreign_sources_give_way_last(monkeypatch):
    # The view and dropping the memory are not enough: before CHG-1059 this
    # lot stopped with CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES.
    fake = Fake(monkeypatch, base=178000, report=56000, java=23000, memory=b"m" * 9000)
    output, artifacts, statuses = _run()
    assert JAVA not in output["task_spec"]["context_path_patterns"]
    assert json.loads(artifacts[G + "receipt.json"]) == {context_yield.RECEIPT_KEY: [JAVA]}
    assert statuses["foreign_sources"] == context_yield.STATUS
    assert statuses["reuse_view"] == "REUSE_VIEW_LOT:CONTEXT_BUDGET"
    # The order: as before (view, then without the memory), then the foreign
    # sources, with the memory back first.
    first_foreign = next(i for i, call in enumerate(fake.calls) if call[1])
    assert (True, False, False) in fake.calls[:first_foreign]          # the view, without the memory
    assert fake.calls[first_foreign] == (True, True, True)             # then the sources, memory back


def test_registers_own_refusal_takes_the_view_then_the_foreign_sources(monkeypatch):
    fake = Fake(monkeypatch, base=166000, report=56000, java=40000)
    _, _, statuses = _run()
    assert fake.calls[:3] == [(False, False, False), (True, False, False), (True, True, False)]
    assert statuses["foreign_sources"] == context_yield.STATUS


def test_without_foreign_sources_or_in_a_contract_lot_it_stops_as_before(monkeypatch):
    # The same stop as before CHG-1059 (register()'s own refusal, or the count).
    stops = (nlr.NativeLotBlocked, nlr.ContextBlocked)
    for kwargs in ({"area": "CONTRATO"}, {"context": (REPORT, "contracts/x.openapi.yaml")}):
        fake = Fake(monkeypatch, base=199000, report=56000, java=23000)
        with pytest.raises(stops):
            _run(**kwargs)
        assert not any(call[1] for call in fake.calls)
    fake = Fake(monkeypatch, base=240000, report=56000, java=23000)
    with pytest.raises(stops):                                        # not even without them
        _run()
    assert any(call[1] for call in fake.calls)


def test_register_and_t4_know_the_new_argument():
    import inspect
    import register_task_context as rtc
    source = inspect.getsource(rtc.register)
    assert "yield_foreign_sources: bool = False" in source
    assert '**({"context_yielded_foreign_sources": yielded} if yielded else {})' in source


# ----------------------------------------------------- the real case (pinned)

@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    from pilot import pinned_repo
    tree = pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", PINNED, paths=None)
    for ref in ("refs/heads/main", "refs/remotes/origin/main"):
        subprocess.run(["git", "-C", str(tree), "update-ref", ref, PINNED],
                       check=True, capture_output=True, timeout=60)
    return tree


def _simulate(tree: Path, task: str, gated: bool, monkeypatch):
    import exam_reference_gate as gate
    from pilot.ux import visual_lot
    suite = "analysis/fixtures/sbx_saly_login/visual_tests.json"
    if gated:
        # What generate_chain gives the FRONTEND lot of a request created after
        # the cut (visual_lot.binding): the visual suite as one more command.
        original = gate.template_binding

        def bound(data, request, name):
            folder, lot, template = original(data, request, name)
            template["task_spec"]["acceptance_commands"] = list(
                template["task_spec"]["acceptance_commands"]) + [
                {"name": visual_lot.COMMAND, "argv": visual_lot.command(suite), "timeout_seconds": 420}]
            return folder, lot, template
        monkeypatch.setattr(gate, "template_binding", bound)
    return gate.simulated_registration(HERE.parents[1], tree, "req-1426", task, tree, PINNED)


def test_req1426_frontend_lot_with_the_login_spec_fits(pinned, monkeypatch):
    """Worst case measured for the owner (17/12/2026): the login's FRONTEND lot
    of req-1426 with its real spec (#1430) and all 92 visible cases."""
    spec, artifacts = _simulate(pinned, "req1426frontend5", True, monkeypatch)
    total = nlr.worker_context_bytes(pinned, spec, artifacts)
    assert total <= 190000 < spec["max_context_bytes"] + 1, total
    visual = json.loads(artifacts[".lf/worker-context/req1426frontend5/especificacion_visual.json"])
    assert visual["suite"]["cases"] == 92 == sum(map(len, visual["suite"]["by_selector"].values()))
    context = spec["context_path_patterns"]
    assert "analysis/fixtures/sbx_saly_login/visual_tests.json" not in context
    assert not [p for p in context if p.startswith("apps/")]
    receipt = json.loads(artifacts[".lf/worker-context/req1426frontend5/receipt.json"])
    assert receipt[context_yield.RECEIPT_KEY] == [
        "apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java",
        "apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginService.java"]
    assert "contracts/sbx-saly-login.openapi.yaml" in context
    # They stay protected: the lot can read them in its workspace, never write them.
    assert all(p in spec["protected_path_patterns"] or any(
        q.endswith("/**") and p.startswith(q[:-2]) for q in spec["protected_path_patterns"])
        for p in receipt[context_yield.RECEIPT_KEY])


def test_req1426_frontend_lot_without_the_stage_registers_as_before(pinned, monkeypatch):
    """req-1426 was created before the cut: its FRONTEND lot keeps the backend
    sources and gets no visual material (registered as before CHG-1059)."""
    spec, artifacts = _simulate(pinned, "req1426frontend5", False, monkeypatch)
    assert not any(k.endswith("especificacion_visual.json") for k in artifacts)
    assert [p for p in spec["context_path_patterns"] if p.startswith("apps/")]
    receipt = json.loads(artifacts[".lf/worker-context/req1426frontend5/receipt.json"])
    assert context_yield.RECEIPT_KEY not in receipt
