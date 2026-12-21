"""CHG-1047: a lot whose context does not fit is split again, by component.

Hermetic: the login's ficha on this checkout (its visual spec, suite and
screen contract) is the example screen; requests, plans and measures are
built in temporary folders, and the measure itself is replaced where a test
only checks the decisions around it. No network, no EKB, no exams, no
claude_meta, no prototype.
"""
from __future__ import annotations

import copy
import hashlib
import inspect
import json
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
from pilot.orchestrator import context_fit as cf  # noqa: E402
from pilot.orchestrator import lot_split as ls  # noqa: E402

FICHA = ROOT / "analysis/fixtures/sbx_saly_login"
SPEC = json.loads((FICHA / "visual_spec.json").read_text("utf-8"))
SUITE = json.loads((FICHA / "visual_tests.json").read_text("utf-8"))
CONTRACT = json.loads((FICHA / "screen_contract.json").read_text("utf-8"))["contract"]
SUITE_PATH = "analysis/fixtures/sbx_saly_login/visual_tests.json"
P = "SBX-SALY-LOGIN-"


def _package(rules: dict[str, str | None]) -> dict:
    """{requirement suffix: rule code (None: a rule no element names)}."""
    reqs, applicable = [], []
    for suffix, rule in rules.items():
        code = rule or P + "R-" + suffix
        reqs.append({"requirement_id": "REQ-" + P + "R-" + suffix, "source_requirement_id": code})
        applicable.append({"rule_code": code, "titulo": "t " + suffix, "source_ref": "x://" + suffix})
    return {"requirements": reqs, "applicable_rules": applicable}


PACKAGE = _package({"SCREEN": None, "TOGGLE": P + "R-AUTH-PASSWORD-TOGGLE",
                    "SUBMIT": P + "R-AUTH-SINGLE-FLIGHT", "LINKS": P + "R-LINKS-PENDING"})
FRONT = {"id": "SOL-003", "area": "FRONTEND", "depends_on": ["SOL-002"],
         "requirement_ids": [r["requirement_id"] for r in PACKAGE["requirements"]],
         "write_paths": ["frontend/src/app/saly-login/page.tsx", "frontend/src/lib/x.ts"],
         "characterized_by": "SOL-009"}


def _doc() -> dict:
    lots = [{"id": "SOL-002", "area": "BACKEND", "depends_on": [], "requirement_ids": ["REQ-B"],
             "write_paths": ["S.java"]},
            copy.deepcopy(FRONT),
            {"id": "SOL-004", "area": "FRONTEND", "depends_on": ["SOL-003"], "requirement_ids": ["REQ-Z"],
             "write_paths": ["z.tsx"]}]
    return {"schema_version": "CP33_LOTS_CANDIDATE_V1", "lots": lots,
            "topological_order": [lot["id"] for lot in lots], "pg06_source_inputs": {"k": 1}}


# ------------------------------------------------------------ components

def test_components_are_the_composition_regions_in_order_each_element_once():
    comps = ls.components(SPEC)
    assert [name for name, _ in comps] == ["BACKGROUND", "BRAND_PANEL", "MAIN", "FOOTER", "OVERLAY"]
    flat = [e for _, members in comps for e in members]
    assert len(flat) == len(set(flat)) == len({c["element"] for c in SPEC["criteria"]} | set(flat))


def test_a_rule_belongs_to_the_elements_of_the_ficha_that_name_it():
    linked = ls.rule_elements(CONTRACT, [], SPEC["screen"])
    assert linked[P + "R-AUTH-PASSWORD-TOGGLE"] == {P + "EL-PASSWORD-VISIBILITY"}
    assert linked[P + "R-LINKS-PENDING"] == {P + "EL-PRIVACY", P + "EL-SUPPORT", P + "EL-TERMS"}
    # rule_refs: an element that references the rule's source row names it.
    contract = copy.deepcopy(CONTRACT)
    contract["context"]["elements"][0]["rule_refs"] = ["x://ref"]
    by_ref = ls.rule_elements(contract, [{"rule_code": P + "R-OTHER", "source_ref": "x://ref"}], SPEC["screen"])
    assert by_ref[P + "R-OTHER"] == {contract["context"]["elements"][0]["code"]}


def test_each_rule_goes_to_the_last_part_it_touches_and_a_screen_rule_to_the_first():
    parts = ls.candidate(FRONT, 2, package=PACKAGE, contract=CONTRACT, spec=SPEC, suite=SUITE)
    assert [p["id"] for p in parts] == ["SOL-003P1", "SOL-003P2"]
    owner = {r: p["id"] for p in parts for r in p["requirement_ids"]}
    assert owner["REQ-" + P + "R-SCREEN"] == "SOL-003P1"
    # LINKS touches MAIN (support) and FOOTER: the part holding FOOTER.
    footer = next(p["id"] for p in parts if "FOOTER" in p["components"])
    assert owner["REQ-" + P + "R-LINKS"] == footer
    assert sorted(owner) == sorted(FRONT["requirement_ids"])
    assert [c for p in parts for c in p["components"]] == [n for n, _ in ls.components(SPEC)]


def test_a_part_without_a_rule_of_its_own_is_not_a_part():
    only_screen = dict(FRONT, requirement_ids=["REQ-" + P + "R-SCREEN"])
    assert ls.candidate(only_screen, 2, package=PACKAGE, contract=CONTRACT, spec=SPEC, suite=SUITE) is None
    assert ls.candidate(FRONT, 1, package=PACKAGE, contract=CONTRACT, spec=SPEC, suite=SUITE) is None
    assert ls.candidate(FRONT, 6, package=PACKAGE, contract=CONTRACT, spec=SPEC, suite=SUITE) is None


def test_the_candidate_is_deterministic():
    one = ls.candidate(FRONT, 3, package=PACKAGE, contract=CONTRACT, spec=SPEC, suite=SUITE)
    assert one == ls.candidate(FRONT, 3, package=PACKAGE, contract=CONTRACT, spec=SPEC, suite=SUITE)


# ------------------------------------------------------- apply / unsplit

def _split(k=2):
    parts = ls.candidate(FRONT, k, package=PACKAGE, contract=CONTRACT, spec=SPEC, suite=SUITE)
    return [ls.split_entry(FRONT, parts, "T7_CONTEXT_FIT:t:SOL-003:?/200000:EXCEEDS:LOWER_BOUND")]


def test_apply_puts_the_parts_in_place_chained_and_unsplit_is_exact():
    doc = _doc()
    split = ls.apply(doc, _split())
    ids = [lot["id"] for lot in split["lots"]]
    assert ids == ["SOL-002", "SOL-003P1", "SOL-003P2", "SOL-004"] == split["topological_order"]
    p1, p2 = split["lots"][1:3]
    assert p1["depends_on"] == ["SOL-002"] and p2["depends_on"] == ["SOL-002", "SOL-003P1"]
    assert split["lots"][3]["depends_on"] == ["SOL-003P1", "SOL-003P2"]
    assert p1["write_paths"] == p2["write_paths"] == FRONT["write_paths"]
    assert p1["characterized_by"] == p2["characterized_by"] == "SOL-009"
    assert (p1["split_of"], p1["split_part"], p1["split_parts"]) == ("SOL-003", 1, 2)
    assert p1["visual_gate_elements"] == p1["visual_elements"] and "visual_gate_elements" not in p2
    assert sorted(p1["requirement_ids"] + p2["requirement_ids"]) == sorted(FRONT["requirement_ids"])
    assert split["pg06_source_inputs"] == doc["pg06_source_inputs"]
    assert ls.unsplit(split) == doc
    assert ls.unsplit(doc) is doc


def test_three_parts_accumulate_the_gate_elements():
    split = ls.apply(_doc(), _split(3))
    parts = [lot for lot in split["lots"] if lot.get("split_of")]
    assert parts[1]["visual_gate_elements"] == parts[0]["visual_elements"] + parts[1]["visual_elements"]
    assert "visual_gate_elements" not in parts[2]
    assert ls.unsplit(split) == _doc()


def test_an_inconsistent_split_is_refused():
    for change in (lambda e: e["parts"][0]["requirement_ids"].pop(),
                   lambda e: e["parts"][1].update(id="SOL-003P7"),
                   lambda e: e["parts"][1]["elements"].append(e["parts"][0]["elements"][0]),
                   lambda e: e.update(lot_id="SOL-404")):
        entry = _split()[0]
        change(entry)
        with pytest.raises(ls.SplitBlocked, match="LOTES_REPARTO_INVALIDO"):
            ls.apply(_doc(), [entry])


def test_a_replay_reapplies_the_stored_split_or_changes_nothing():
    doc = _doc()
    assert ls.reapply(doc, {"lots": []}) is doc
    assert ls.reapply(doc, None) is doc
    stored = ls.apply(doc, _split())
    assert ls.reapply(doc, stored) == stored
    tampered = copy.deepcopy(stored)
    tampered["context_split"]["replaced"][0]["write_paths"] = ["other.tsx"]
    with pytest.raises(ls.SplitBlocked, match="LOTES_REPARTO_DERIVA"):
        ls.reapply(doc, tampered)


def test_plan_lots_replays_the_split_and_t7_writes_it_once():
    import plan_lots
    source = inspect.getsource(plan_lots.plan)
    assert "lot_split.reapply(document,json.loads(existing.read_text(\"utf-8\")))" in source
    assert source.index("lot_split.reapply") < source.index("state_next=dict(state")
    writer = inspect.getsource(plan_lots.write_split)
    assert '"context_split" in stored' in writer and "LOTES_REPARTO_NO_PERMITIDO" in writer


def test_write_split_rewrites_only_the_plan_t7_just_wrote(tmp_path):
    import plan_lots
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", "req-9", root=tmp_path)
    folder.mkdir(parents=True)
    raw = plan_lots.canonical(_doc())
    (folder / "lots.json").write_bytes(raw)
    state = {"stage": "LOTS_PLANNED", "lots_sha256": hashlib.sha256(raw).hexdigest(), "lot_count": 3}
    (folder / "state.json").write_bytes(plan_lots.canonical(state))
    doc = plan_lots.write_split(tmp_path, "req-9", _split())
    after = json.loads((folder / "state.json").read_text("utf-8"))
    assert after["lot_count"] == 4
    assert after["lots_sha256"] == hashlib.sha256((folder / "lots.json").read_bytes()).hexdigest()
    assert json.loads((folder / "lots.json").read_text("utf-8")) == doc
    with pytest.raises(plan_lots.PlanningBlocked, match="LOTES_REPARTO_NO_PERMITIDO"):
        plan_lots.write_split(tmp_path, "req-9", _split())


def test_pg06_sees_the_plan_before_the_split():
    import pg06_baseline
    source = inspect.getsource(pg06_baseline)
    assert "_solution_lots(unsplit(lots)[\"lots\"],pg05)" in source
    assert "solution_lots=_unsplit(lots)[\"lots\"]" in source


# ------------------------------------------------------------ visual gate

def test_the_gate_runs_the_cases_of_the_named_elements_only():
    import playwright_gate as gate
    cases = SUITE["cases"]
    assert gate.filter_elements(cases, None) is cases
    some = gate.filter_elements(cases, [P + "EL-LAYOUT", P + "EL-SUBMIT"], [P + "EL-SUBMIT"])
    assert some and {c["selector"] for c in some} == {f'[data-sbx-el="{P}EL-LAYOUT"]',
                                                      f'[data-sbx-el="{P}EL-SUBMIT"]'}
    for bad in (lambda: gate.filter_elements(cases, ["SBX-NOPE-EL-X"]),):
        with pytest.raises(gate.BrowserBlocked, match="BROWSER_SUITE_ELEMENTS_UNMATCHED"):
            bad()
    with pytest.raises(gate.BrowserBlocked, match="BROWSER_SUITE_ELEMENTS_INVALID"):
        gate.filter_elements(cases, [P + "EL-LAYOUT"], [P + "EL-SUBMIT"])
    for raw in ("", "a,b", P + "EL-X," + P + "EL-X", "SBX-X;rm"):
        with pytest.raises(gate.BrowserBlocked, match="BROWSER_SUITE_ELEMENTS_INVALID"):
            gate.element_list(raw)
    assert gate.element_list(None) is None


def test_without_a_split_the_command_and_its_ledger_reading_are_as_before():
    from pilot.ux import visual_ledger, visual_lot
    assert visual_lot.command(SUITE_PATH) == ["python3", visual_lot.GATE, "--suite-file", SUITE_PATH,
                                              "--mutation-check"]
    spec = {"acceptance_commands": [{"name": "frontend-visual-suite", "argv": visual_lot.command(SUITE_PATH)}]}
    assert visual_ledger.gated_suite(spec) == SUITE_PATH
    assert visual_ledger.gate_scope(spec) == {"suite": SUITE_PATH, "elements": None, "part_elements": None}


def test_a_part_that_runs_some_components_never_counts_as_the_suite_run():
    from pilot.ux import visual_ledger, visual_lot
    first = {"acceptance_commands": [{"name": "frontend-visual-suite", "argv": visual_lot.command(
        SUITE_PATH, [P + "EL-LAYOUT"], [P + "EL-LAYOUT"])}]}
    last = {"acceptance_commands": [{"name": "frontend-visual-suite", "argv": visual_lot.command(
        SUITE_PATH, None, [P + "EL-SUBMIT"])}]}
    assert visual_ledger.gated_suite(first) is None
    assert visual_ledger.gate_scope(first)["elements"] == [P + "EL-LAYOUT"]
    assert visual_ledger.gated_suite(last) == SUITE_PATH
    broken = {"acceptance_commands": [{"name": "frontend-visual-suite",
                                       "argv": visual_lot.command(SUITE_PATH) + ["--elements", "x;y"]}]}
    assert visual_ledger.gate_scope(broken) is None and visual_ledger.gated_suite(broken) is None


def test_a_part_gets_its_own_components_and_cases_whole():
    import business_context as bc
    from pilot.ux import visual_lot
    whole = bc.visual_material(ROOT, {"acceptance_commands": [
        {"name": "frontend-visual-suite", "argv": visual_lot.command(SUITE_PATH)}]}, "r", "FRONTEND",
        capped=False)       # CHG-1077: the whole login suite travels by reference (CHG-1049)
    own = [P + "EL-EMAIL", P + "EL-PASSWORD"]
    part = bc.visual_material(ROOT, {"acceptance_commands": [{"name": "frontend-visual-suite", "argv":
                                     visual_lot.command(SUITE_PATH, own, own)}]}, "r", "FRONTEND",
                              capped=False)
    assert "part" not in whole and part["part"]["elements"] == own
    selectors = {f'[data-sbx-el="{e}"]' for e in own}
    if part["schema_version"] == bc.VISUAL_SCHEMA_FULL:
        # CHG-1077: the full form carries the cases verbatim; a part of an
        # element's anatomy ([data-sbx-part="E:PART"]) goes with its element.
        from pilot.ux import visual_spec
        spec = json.loads((ROOT / SUITE_PATH).parent.joinpath(visual_spec.SPEC_FILE).read_text("utf-8"))
        mine = [c for c in whole["suite"]["cases"] if visual_spec.selector_element(spec, c["selector"]) in own]
        assert part["suite"]["cases"] == mine and mine
        assert selectors <= {c["selector"] for c in mine}
    else:
        assert set(part["suite"]["by_selector"]) == selectors
        for sel in selectors:      # every case of the part's elements, unchanged
            assert part["suite"]["by_selector"][sel] == whole["suite"]["by_selector"][sel]
    for entry in part["spec"]["composition"]:
        assert [e for r in entry["regions"] for e in r["elements"]] == own
        assert "MAIN" not in entry["other_regions"] and "FOOTER" in entry["other_regions"]
    assert {k: v for k, v in part["spec"].items() if k not in ("composition", "components")} == \
        {k: v for k, v in whole["spec"].items() if k not in ("composition", "components")}
    assert len(bc.visual_bytes(part)) < len(bc.visual_bytes(whole))
    with pytest.raises(bc.BusinessContextBlocked, match="ESPECIFICACION_VISUAL_INVALIDA"):
        bc.visual_material(ROOT, {"acceptance_commands": [{"name": "frontend-visual-suite", "argv":
                           visual_lot.command(SUITE_PATH, None, [P + "EL-NOPE"])}]}, "r", "FRONTEND")


def test_generate_chain_gives_each_part_its_gate_and_the_last_the_whole_suite():
    import generate_chain
    source = inspect.getsource(generate_chain.generate)
    assert '"visual_elements":lot.get("visual_gate_elements")' in source
    assert '"visual_part_elements":lot["visual_elements"]' in source
    first = generate_chain.acceptance("FRONTEND", ["a.tsx"], visual_suite=SUITE_PATH,
                                      visual_elements=[P + "EL-LAYOUT"], visual_part_elements=[P + "EL-LAYOUT"])
    plain = generate_chain.acceptance("FRONTEND", ["a.tsx"], visual_suite=SUITE_PATH)
    gate = [c for c in first if c["name"] == "frontend-visual-suite"][0]["argv"]
    assert gate[-4:] == ["--elements", P + "EL-LAYOUT", "--part-elements", P + "EL-LAYOUT"]
    assert [c for c in plain if c["name"] == "frontend-visual-suite"][0]["argv"][-1] == "--mutation-check"


# ------------------------------------------------------------- T7 policy

def test_enforced_only_for_requests_created_after_the_cut(tmp_path, monkeypatch):
    from pilot.ux import visual_lot
    cfg = {"schema_version": cf.SCHEMA, "mode": "ENFORCED",
           "enforced_for_requests_created_after": "2026-12-22T00:00:00Z"}
    for date, mode in (("2026-12-21T10:00:00Z", cf.SHADOW), ("2026-12-22T00:00:00Z", cf.SHADOW),
                       ("2026-12-22T00:00:01Z", cf.ENFORCED), (None, cf.SHADOW)):
        monkeypatch.setattr(visual_lot, "request_date", lambda root, run, d=date: d)
        assert cf.effective_mode(tmp_path, "req-1", cfg) == mode
    assert cf.effective_mode(tmp_path, "req-1", dict(cfg, mode="SHADOW")) == cf.SHADOW


def _bed(tmp_path: Path) -> Path:
    from pilot.config.project_config import storage_path
    shutil.copytree(FICHA, tmp_path / "analysis/fixtures/sbx_saly_login")
    folder = storage_path("requests_root", "req-9", root=tmp_path)
    folder.mkdir(parents=True)
    (folder / "analysis.json").write_text(json.dumps(PACKAGE), "utf-8")
    (folder / "lots.json").write_text(json.dumps(_doc()), "utf-8")
    (folder / "state.json").write_text("{}", "utf-8")
    return tmp_path


def _row(lot_id, verdict, size=None):
    return {"task": "t" + lot_id, "lot_id": lot_id, "area": "FRONTEND", "max_context_bytes": 200000,
            "exactness": "LOWER_BOUND", "verdict": verdict, "bytes": size}


def test_split_request_takes_the_fewest_parts_that_all_fit(tmp_path, monkeypatch):
    from pilot.ux import visual_lot
    root = _bed(tmp_path)
    monkeypatch.setattr(visual_lot, "binding", lambda r, run: {"fixture": "sbx_saly_login", "path": SUITE_PATH})
    written = []
    monkeypatch.setattr(cf, "_rewrite", lambda r, run, original, splits: (written.append(
        [p["id"] for e in splits for p in e["parts"]]) or (ls.apply(_doc(), splits), {"bindings": []})))
    # Two parts: the second does not fit; three parts: every part fits.
    monkeypatch.setattr(cf, "t7_rows", lambda r, run, lots, chain, only=None: {
        i: _row(i, cf.FITS if len(only) == 3 or i.endswith("P1") else cf.EXCEEDS, 1) for i in sorted(only)})
    result = cf.split_request(root, "req-9", _doc(), {"SOL-003": _row("SOL-003", cf.EXCEEDS),
                                                       "SOL-002": _row("SOL-002", cf.FITS, 9)})
    assert not result["insufficient"]
    assert [p["id"] for p in result["splits"][0]["parts"]] == ["SOL-003P1", "SOL-003P2", "SOL-003P3"]
    assert written[-1] == ["SOL-003P1", "SOL-003P2", "SOL-003P3"]
    assert "T7_CONTEXT_SPLIT:SOL-003:OK:SOL-003P1=" in "\n".join(result["lines"])
    assert result["lines"][-1] == "API_CALLS:T7_CONTEXT_SPLIT:0"


def test_a_lot_that_cannot_be_split_to_fit_is_the_owners_decision(tmp_path, monkeypatch):
    from pilot.ux import visual_lot
    root = _bed(tmp_path)
    monkeypatch.setattr(visual_lot, "binding", lambda r, run: {"fixture": "sbx_saly_login", "path": SUITE_PATH})
    written = []
    monkeypatch.setattr(cf, "_rewrite", lambda r, run, original, splits: (written.append(splits) or
                                                                         (_doc(), {"bindings": []})))
    monkeypatch.setattr(cf, "t7_rows", lambda r, run, lots, chain, only=None: {
        i: _row(i, cf.EXCEEDS) for i in sorted(only)})
    rows = {"SOL-003": _row("SOL-003", cf.EXCEEDS), "SOL-002": dict(_row("SOL-002", cf.EXCEEDS), area="BACKEND")}
    result = cf.split_request(root, "req-9", _doc(), rows)
    assert {r["lot_id"]: r["reason"] for r in result["insufficient"]} == {
        "SOL-002": "NO_DIVISIBLE", "SOL-003": "NINGUN_REPARTO_CABE"}
    assert written[-1] == [] and result["splits"] == []     # the plan stays as T7 wrote it
    from pilot.orchestrator import decision_packet, write_scope
    decisions = write_scope.split_decisions("SBX-SALY-LOGIN", result["insufficient"])
    assert [d["code"] for d in decisions] == ["REQUIRES_DECISION:SBX-SALY-LOGIN:REPARTO#SOL-002",
                                              "REQUIRES_DECISION:SBX-SALY-LOGIN:REPARTO#SOL-003"]
    assert all(d["classification"] == decision_packet.SPLIT_CLASS for d in decisions)
    assert decision_packet.SPLIT_CLASS in decision_packet.RISK
    pin = decision_packet.resume_pin(FICHA, split=True)
    assert pin != decision_packet.resume_pin(FICHA)


def test_t7_splits_only_in_enforced_and_stops_with_the_packet(monkeypatch, capsys):
    import t7_entry
    source = inspect.getsource(t7_entry._context_fit)
    assert "context_fit.split_request(root, slug, lots, rows)" in source
    assert "write_scope.split_decisions" in source and "_halt(" in source
    monkeypatch.setattr(cf, "effective_mode", lambda root, run: cf.ENFORCED)
    monkeypatch.setattr(cf, "t7_rows", lambda *a, **k: {"SOL-1": _row("SOL-1", cf.FITS, 10)})
    monkeypatch.setattr(cf, "split_request", lambda *a: pytest.fail("a plan that fits is never split"))
    monkeypatch.setattr(t7_entry, "_summary", lambda lines: None)
    assert t7_entry._context_fit(ROOT, "req-1", {"lots": []}, {"bindings": []}, halt={}) == (
        {"lots": []}, {"bindings": []})
    monkeypatch.setattr(cf, "t7_rows", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(t7_entry.EntryBlocked, match="CONTEXTO_LOTE_INDETERMINADO"):
        t7_entry._context_fit(ROOT, "req-1", {"lots": []}, {"bindings": []}, halt={})


# --- consumers that find a lot by its write paths (CHG-1047) -----------------

def _split_request_tree(tmp_path):
    folder = tmp_path / "pilot" / "runs" / "req-9"
    (folder / "templates").mkdir(parents=True)
    lots = [{"id": "SOL-003P1", "area": "FRONTEND", "write_paths": ["frontend/src/app/x/page.tsx"],
             "requirement_ids": ["REQ-A"]},
            {"id": "SOL-003P2", "area": "FRONTEND", "write_paths": ["frontend/src/app/x/page.tsx"],
             "requirement_ids": ["REQ-B"]}]
    (folder / "lots.json").write_text(json.dumps({"lots": lots}))
    plan = {"request_id": "req-9", "bindings": [
        {"lot_id": "SOL-003P1", "task_name": "req9frontend1",
         "template_path": "pilot/runs/req-9/templates/req9frontend1.task.json"},
        {"lot_id": "SOL-003P2", "task_name": "req9frontend2",
         "template_path": "pilot/runs/req-9/templates/req9frontend2.task.json"}]}
    (folder / "chain_plan.json").write_text(json.dumps(plan))
    return lots


def test_narrow_keeps_the_bound_part_and_leaves_single_rows_alone(tmp_path, monkeypatch):
    from pilot.orchestrator import lot_recovery
    monkeypatch.setattr(lot_recovery, "public_task", lambda root, request, task, lot=None: task)
    lots = _split_request_tree(tmp_path)
    assert ls.narrow(tmp_path, "req-9", "req9frontend2", lots) == [lots[1]]
    assert ls.narrow(tmp_path, "req-9", "req9frontend1", lots) == [lots[0]]
    # one row (every request without a split): unchanged object
    assert ls.narrow(tmp_path, "req-9", "req9frontend2", lots[:1]) == lots[:1]
    # unknown task: unchanged, the caller keeps its own "not exactly one" code
    assert ls.narrow(tmp_path, "req-9", "req9data7", lots) == lots
    assert ls.narrow(tmp_path, "req-9", None, lots) == lots


def test_task_of_spec_and_name_collision():
    assert ls.task_of_spec({"task_id": "LF-WORKER-NATIVE-REQ9FRONTEND2"}) == "req9frontend2"
    assert ls.task_of_spec({"task_id": "OTHER"}) is None
    assert ls.task_name_collision(["req9frontend1", "req9frontend12"]) == "req9frontend12"
    assert ls.task_name_collision(["req9frontend1", "req9frontend2", "req9data3"]) is None
    # 10 is not a family suffix of 1 ("0" is not one)
    assert ls.task_name_collision(["req9frontend1", "req9frontend10"]) is None


def test_consumers_that_match_write_paths_narrow_by_binding():
    """examiner_brief, publish_exam (two sites), exam_derivation and
    native_s2_signal all go through ls.narrow (read-only source check)."""
    root = Path(__file__).resolve().parents[2]
    for rel, needle in (("pilot/orchestrator/examiner_brief.py", "narrow(root, request, task, rows)"),
                        ("pilot/orchestrator/publish_exam.py", "narrow_split_rows(root, request, task, rows)"),
                        ("pilot/worker_v08/exam_derivation.py", "narrow(root, request, task_of_spec(task_spec), rows)"),
                        ("pilot/worker_v08/native_s2_signal.py", "narrow(control, request, task, rows)")):
        text = (root / rel).read_text("utf-8")
        assert needle in text, rel
    assert (root / "pilot/orchestrator/publish_exam.py").read_text("utf-8").count(
        "rows = narrow_split_rows(root, request, task, rows)") == 2
