"""CHG-1049: when no split fits, the screen-wide material goes by exact reference.

* The plan marks the lot (lot_split ``context_references``), replayed by PG-06
  like a split; a whole lot or a part, never a characterization lot.
* CP3.4: only a marked lot, only where it used to stop, last (after the
  view, the memory, the EKB and the foreign sources).
* register(): the file stays byte for byte under ``referencias/`` (committed,
  protected, out of the context); ``referencias.json`` and the receipt give
  its path, size and sha256.
* T7, CP3.6 and the CP3.4 net try it before REPARTO_INSUFICIENTE; the T26
  draft carries the marked plan; T4 and F1C replay and verify it.
Hermetic: no request of the repository, no network, no exam.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
import context_references as refs  # noqa: E402
import context_yield  # noqa: E402
import native_lot_registration as nlr  # noqa: E402
from pilot.orchestrator import lot_split  # noqa: E402

TASK = "req9frontend2"
G = f".lf/worker-context/{TASK}/"
JAVA = "apps/time-service/src/main/java/lf/sandbox/time/x/XController.java"


def _plan():
    lots = [{"id": "SOL-001", "area": "CONTRATO", "requirement_ids": ["REQ-1"], "depends_on": [],
             "write_paths": ["contracts/x.openapi.yaml"]},
            {"id": "SOL-002", "area": "FRONTEND", "requirement_ids": ["REQ-2", "REQ-3"],
             "depends_on": ["SOL-001"], "write_paths": ["frontend/src/app/x/page.tsx"]},
            {"id": "SOL-K", "area": "FRONTEND", "lot_kind": "CHARACTERIZATION", "requirement_ids": ["REQ-4"],
             "depends_on": [], "write_paths": ["frontend/src/app/x/__tests__/k.test.tsx"]}]
    return {"lots": lots, "topological_order": [lot["id"] for lot in lots]}


def _split():
    return lot_split.split_entry(
        {"id": "SOL-002"},
        [{"id": "SOL-002P1", "components": ["HEADER"], "elements": ["H1"], "requirement_ids": ["REQ-2"]},
         {"id": "SOL-002P2", "components": ["MAIN"], "elements": ["M1"], "requirement_ids": ["REQ-3"]}],
        "T7_CONTEXT_FIT:x", append=True)


# --- the plan ----------------------------------------------------------------

def test_a_reference_marks_the_lot_and_replays_exactly():
    plan = _plan()
    entry = lot_split.reference_entry("SOL-002", ["pantalla.json"], "CP36_CONTEXT_FIT:x")
    doc = lot_split.add_reference(plan, entry)
    marked = next(lot for lot in doc["lots"] if lot["id"] == "SOL-002")
    assert marked[lot_split.REFERENCES_KEY] == ["pantalla.json"]
    assert [lot["id"] for lot in doc["lots"]] == ["SOL-001", "SOL-002", "SOL-K"]
    assert doc["topological_order"] == plan["topological_order"]
    assert doc["context_split"]["references"] == [entry] and doc["context_split"]["splits"] == []
    assert lot_split.unsplit(doc) == plan                          # PG-06: the plan its solutions came from
    assert lot_split.reapply(plan, doc) == doc                     # plan_lots replays the same bytes


def test_a_part_can_read_by_reference_and_a_later_split_keeps_it():
    plan = _plan()
    split = lot_split.apply(plan, [_split()])
    doc = lot_split.add_reference(split, lot_split.reference_entry(
        "SOL-002P2", ["pantalla.json", "especificacion_visual.json"], "CP36_CONTEXT_FIT:y"))
    part = next(lot for lot in doc["lots"] if lot["id"] == "SOL-002P2")
    assert part[lot_split.REFERENCES_KEY] == ["pantalla.json", "especificacion_visual.json"]
    assert lot_split.unsplit(doc) == plan and lot_split.reapply(plan, doc) == doc
    # A plan without references keeps CHG-1047's record byte for byte.
    assert "references" not in split["context_split"]


@pytest.mark.parametrize("entry", [
    {"lot_id": "SOL-002", "material": ["especificacion_visual.json", "pantalla.json"], "reason": "x"},
    {"lot_id": "SOL-002", "material": [], "reason": "x"},
    {"lot_id": "SOL-002", "material": ["reglas_negocio.json"], "reason": "x"},
    {"lot_id": "SOL-K", "material": ["pantalla.json"], "reason": "x"},
    {"lot_id": "SOL-404", "material": ["pantalla.json"], "reason": "x"},
    {"lot_id": "SOL-002", "material": ["pantalla.json"], "reason": "x", "extra": 1},
])
def test_an_invalid_reference_is_refused(entry):
    with pytest.raises(lot_split.SplitBlocked, match="LOTES_REFERENCIA_INVALIDA"):
        lot_split.add_reference(_plan(), entry)


def test_the_same_lot_is_never_marked_twice():
    entry = lot_split.reference_entry("SOL-002", ["pantalla.json"], "x")
    doc = lot_split.add_reference(_plan(), entry)
    with pytest.raises(lot_split.SplitBlocked):
        lot_split.add_reference(doc, entry)


# --- the material and its index -----------------------------------------------

def test_split_material_keeps_the_lots_own_rules_and_moves_only_screen_material():
    business = {"reglas_negocio.json": b"r\n", "pantalla.json": b"p\n", "especificacion_visual.json": b"v\n"}
    kept, moved = refs.split_material(business, ["pantalla.json"])
    assert kept == {"reglas_negocio.json": b"r\n", "especificacion_visual.json": b"v\n"}
    assert moved == {"pantalla.json": b"p\n"}
    with pytest.raises(refs.ReferencesInvalid, match="REFERENCIAS_SIN_MATERIAL"):
        refs.split_material({"reglas_negocio.json": b"r\n"}, ["pantalla.json"])
    for bad in (["reglas_negocio.json"], [], ["especificacion_visual.json", "pantalla.json"]):
        with pytest.raises(refs.ReferencesInvalid):
            refs.split_material(business, bad)


def test_the_index_gives_path_size_and_sha_and_replays():
    raw = refs.index_bytes(TASK, {"especificacion_visual.json": b"vv\n", "pantalla.json": b"p\n"})
    doc = json.loads(raw)
    assert [r["name"] for r in doc["references"]] == ["pantalla.json", "especificacion_visual.json"]
    assert doc["references"][0] == {"name": "pantalla.json", "path": G + "referencias/pantalla.json",
                                    "bytes": 2, "sha256": hashlib.sha256(b"p\n").hexdigest()}
    assert "base_head_sha" in doc["note"] and "ROUTE_DEFECT" in doc["note"]
    assert refs.stored_material(raw) == ["pantalla.json", "especificacion_visual.json"]
    assert refs.stored_material(b"{}") is None
    assert list(refs.MATERIAL) == list(lot_split.REFERENCE_MATERIAL)


def test_register_moves_the_file_out_of_the_context_byte_for_byte(monkeypatch):
    import business_context
    import test_register_task_context as base
    business = {"reglas_negocio.json": b'{"r": 1}\n', "pantalla.json": b'{"p": "' + b"x" * 5000 + b'"}\n'}
    monkeypatch.setattr(business_context, "run_slug", lambda patterns: "req-9")
    monkeypatch.setattr(business_context, "material", lambda *a, **k: dict(business))
    spec = base.task_spec()
    common = dict(task_name="ex8", requirement_ids=["REQ-SBX-X-R-A"])
    before, before_art = base.run({"task_spec": copy.deepcopy(spec)}, **common)
    after, after_art = base.run({"task_spec": copy.deepcopy(spec)}, **common,
                                reference_material=["pantalla.json"])
    folder = ".lf/worker-context/ex8/"
    moved = folder + "referencias/pantalla.json"
    assert after_art[moved] == business["pantalla.json"]           # never truncated
    assert folder + "pantalla.json" in before["task_spec"]["context_path_patterns"]
    context = after["task_spec"]["context_path_patterns"]
    assert folder + "pantalla.json" not in context and moved not in context
    assert folder + "referencias.json" in context and folder + "reglas_negocio.json" in context
    assert moved in after["task_spec"]["protected_path_patterns"]
    receipt = json.loads(after_art[folder + "receipt.json"])
    assert receipt["context_references"] == [{"name": "pantalla.json", "path": moved, "bytes": len(business["pantalla.json"]),
                                              "sha256": hashlib.sha256(business["pantalla.json"]).hexdigest()}]
    assert moved not in receipt["context_paths"] and "pantalla.json" not in receipt["context_sha256"]
    # Without the marker: the registration of before, byte for byte.
    again, again_art = base.run({"task_spec": copy.deepcopy(spec)}, **common)
    assert (again, again_art) == (before, before_art) and "context_references" not in json.loads(
        before_art[folder + "receipt.json"])


# --- CP3.4: the step ---------------------------------------------------------

class Fake:
    def __init__(self, monkeypatch, *, base: int, screen: int, java: int = 0):
        self.base, self.screen, self.java, self.calls = base, screen, java, []
        monkeypatch.setattr(nlr, "register", self.register)
        monkeypatch.setattr(nlr, "worker_context_bytes", lambda root, spec, art: self.weight(spec, art))
        monkeypatch.setattr(nlr, "expanded_context_size",
                            lambda root, patterns, excluded: self.weight({"context_path_patterns": patterns}, {}))
        monkeypatch.setattr(nlr, "examinable_requirements", lambda lot: ["REQ-A"])
        monkeypatch.setattr(nlr, "_lot_request_memory", lambda *a: (None, "REQUEST_MEMORY_DISABLED"))

    def weight(self, spec, artifacts):
        return ((self.java if JAVA in spec["context_path_patterns"] else 0)
                + sum(len(v) for k, v in artifacts.items() if "/referencias/" not in k))

    def register(self, template, *, budget, area, yield_foreign_sources=False, reference_material=None, **_):
        artifacts = {G + "receipt.json": b"{}", G + "base.md": b"b" * self.base,
                     G + "pantalla.json": b"p" * self.screen}
        context = list(template["task_spec"]["context_path_patterns"])
        if yield_foreign_sources:
            context = [p for p in context if p not in context_yield.foreign_sources(context, area)]
        if reference_material:
            artifacts[G + "referencias/pantalla.json"] = artifacts.pop(G + "pantalla.json")
            artifacts[G + "referencias.json"] = b"i" * 300
        self.calls.append((yield_foreign_sources, reference_material))
        spec = {"max_context_bytes": budget, "context_path_patterns": context + sorted(
            k for k in artifacts if "/referencias/" not in k)}
        if self.weight(spec, artifacts) > budget + 5000:
            raise nlr.ContextBlocked("REGISTER_CONTEXT_BLOCK:CONTEXT_BUDGET_EXCEEDED")
        return {"task_spec": spec}, artifacts


def _run(lot_extra=None):
    template = {"task_spec": {"max_context_bytes": 200000,
                              "context_path_patterns": [JAVA, "contracts/x.openapi.yaml"]}}
    lot = {"id": "SOL-1", "area": "FRONTEND", "requirement_ids": ["REQ-A"], **(lot_extra or {})}
    return nlr.lot_context_registration(Path("."), Path("."), lot, ["frontend/src/app/x/page.tsx"],
                                        TASK, template, "lf_java", ekb_lookup=lambda *a: None)


def test_a_marked_lot_that_fits_registers_as_before(monkeypatch):
    fake = Fake(monkeypatch, base=100000, screen=40000)
    _, artifacts, statuses = _run({lot_split.REFERENCES_KEY: ["pantalla.json"]})
    assert fake.calls == [(False, None)] and "context_references" not in statuses
    assert G + "pantalla.json" in artifacts


def test_only_a_marked_lot_reads_by_reference_and_only_last(monkeypatch):
    fake = Fake(monkeypatch, base=150000, screen=60000, java=20000)
    with pytest.raises((nlr.NativeLotBlocked, nlr.ContextBlocked)):
        _run()                                                     # unmarked: the stop of before
    assert not any(call[1] for call in fake.calls)
    fake = Fake(monkeypatch, base=150000, screen=60000, java=20000)
    _, artifacts, statuses = _run({lot_split.REFERENCES_KEY: ["pantalla.json"]})
    assert statuses["context_references"] == "CONTEXT_REFERENCES:pantalla.json"
    assert statuses["foreign_sources"] == context_yield.STATUS     # the foreign sources gave way first
    first = next(i for i, call in enumerate(fake.calls) if call[1])
    assert any(call[0] and not call[1] for call in fake.calls[:first])
    assert G + "referencias/pantalla.json" in artifacts


def test_a_marked_lot_that_does_not_fit_even_so_stops(monkeypatch):
    Fake(monkeypatch, base=230000, screen=60000)
    with pytest.raises((nlr.NativeLotBlocked, nlr.ContextBlocked)):
        _run({lot_split.REFERENCES_KEY: ["pantalla.json"]})


# --- wiring ------------------------------------------------------------------

def _src(rel):
    return (ROOT / rel).read_text("utf-8")


def test_t7_cp36_and_the_net_try_references_before_insufficient():
    fit = _src("pilot/orchestrator/context_fit.py")
    tail = fit.split("def split_request", 1)[1].split("def reference_options", 1)[0]
    assert tail.index("T7_CONTEXT_REFERENCES") < tail.index("done = not insufficient")
    published = fit.split("def published_split", 1)[1]
    assert published.count("_published_references(") == 2         # NO_DIVISIBLE and NINGUN_REPARTO_CABE
    chain = _src("pilot/orchestrator/chain_lots.py")
    assert chain.count('result["verdict"] in ("SPLIT", "REFERENCES")') == 2
    assert "PLAN_REFERENCES_DRAFT" in chain
    refresh = _src("pilot/orchestrator/pending_plan_refresh.py")
    assert "lot_split.add_reference(lots, entry) if reference" in refresh


def test_reference_options_never_for_characterization_or_twice():
    from pilot.orchestrator import context_fit
    assert context_fit.reference_options({"id": "SOL-1"}) == [
        ["pantalla.json"], ["pantalla.json", "especificacion_visual.json"]]
    assert context_fit.reference_options({"id": "SOL-1", "lot_kind": "CHARACTERIZATION"}) == []
    assert context_fit.reference_options({"id": "SOL-1", lot_split.REFERENCES_KEY: ["pantalla.json"]}) == []


def test_t4_and_f1c_know_the_references():
    t4 = _src("pilot/orchestrator/t4_admission.py")
    assert '"reference_material": references' in t4 and "stored_material" in t4
    assert '"yield_foreign_sources": True' in t4
    f1c = _src("pilot/orchestrator/intervention_report.py")
    assert 'receipt.get("context_references")' in f1c and 'context + "referencias/"' in f1c


def test_the_visual_caps_only_while_the_spec_is_in_the_context():
    bc = _src("pilot/worker_v08/business_context.py")
    # CHG-1077: the cap is the V2 or the V3 one, by the suite's form.
    assert "if capped and len(visual_bytes(doc)) > (VISUAL_MAX_BYTES_V3 if v3 else VISUAL_MAX_BYTES):" in bc
    rtc = _src("pilot/worker_v08/register_task_context.py")
    assert '"especificacion_visual.json" in (reference_material or [])' in rtc
    assert "task_spec=spec, visual_capped=False)" in rtc
    brief = _src("pilot/orchestrator/examiner_brief.py")
    assert 'capped=not by_reference' in brief and 'capped=not brief["visual_spec"].get("by_reference")' in brief


def test_visual_material_without_the_cap_is_the_same_document(monkeypatch):
    import business_context as bc
    monkeypatch.setattr(bc, "VISUAL_MAX_BYTES", 10)
    assert bc.visual_material(ROOT, None, "req-9", "FRONTEND", capped=False) is None   # no gate: unchanged


def test_the_visual_cap_follows_the_cascade_only_for_a_lot_marked_with_it(monkeypatch):
    calls = []

    def register(template, *, reference_material=None, **_):
        calls.append(reference_material)
        if not reference_material:
            raise nlr.ContextBlocked("REGISTER_CONTEXT_BLOCK:CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE")
        return {"task_spec": {"max_context_bytes": 200000, "context_path_patterns": []}}, {G + "receipt.json": b"{}"}
    monkeypatch.setattr(nlr, "register", register)
    monkeypatch.setattr(nlr, "worker_context_bytes", lambda *a: 1000)
    monkeypatch.setattr(nlr, "examinable_requirements", lambda lot: ["REQ-A"])
    monkeypatch.setattr(nlr, "_lot_request_memory", lambda *a: (None, "REQUEST_MEMORY_DISABLED"))
    with pytest.raises(nlr.ContextBlocked):
        _run({lot_split.REFERENCES_KEY: ["pantalla.json"]})        # the spec stays in the context
    assert calls == [None]
    calls.clear()
    _, _, statuses = _run({lot_split.REFERENCES_KEY: ["pantalla.json", "especificacion_visual.json"]})
    assert calls[-1] == ["pantalla.json", "especificacion_visual.json"]
    assert statuses["context_references"] == "CONTEXT_REFERENCES:pantalla.json+especificacion_visual.json"
