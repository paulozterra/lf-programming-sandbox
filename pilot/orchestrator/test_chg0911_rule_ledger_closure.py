"""CHG-0911 (owner decision 16/12/2026): the rule ledger, cut 3 (closure).

A NEW request (planned with content fingerprints, CHG-0978) does not close
while a rule of its ledger lacks evidence: its integrated lot and a case of
the exam that lot passed (the exam's public declaration, CHG-0937), reuse with
the same fingerprint, the owner's deferral, or "not examinable" with its
reason (and the audit focus). Synthetic requests only; every real input is
read at the fixed main commit that holds it (CHG-0972), never the live tree.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot" / "worker_v08"))

import exam_rule_coverage as erc  # noqa: E402
from pilot import pinned_repo  # noqa: E402
from pilot.audit import build_input  # noqa: E402
from pilot.config.testing import install_project_config  # noqa: E402
from pilot.orchestrator import chain_lots as cl  # noqa: E402
from pilot.orchestrator import pg37_evidence, pg37_publish  # noqa: E402
from pilot.orchestrator import request_finalize as fin  # noqa: E402
from pilot.orchestrator import rule_ledger  # noqa: E402
from pilot.orchestrator.lifecycle_test_support import evidence_fixture  # noqa: E402

# main once #1399 (CHG-0960) was integrated: the state this change starts from.
MAIN_EDBDA5E = "edbda5e41222b31ad7725f6098d3856c55d0dd40"
REQUESTS = pinned_repo.storage_roots()[0]
SLUG = "req-17"
SHA = "a" * 40
TASK = "req17backend1"


def _req(code, area="BACKEND"):
    return {"requirement_id": "REQ-" + code, "source_requirement_id": code,
            "scope_id": "SBX-DEMO-" + area, "outcome": "hace " + code}


def _request(root: Path, *, policy=True, declared=True, task=TASK) -> Path:
    """A synthetic request: R-CASE and R-NOEX built in SOL-001, R-REUSE reused
    with the same fingerprint, R-LATER deferred by the owner."""
    install_project_config(root)
    folder = root / REQUESTS / SLUG
    (folder / "claude_meta").mkdir(parents=True)
    package = {"applicable_rules": [{"rule_code": c, "requirement_id": "REQ-" + c, "valor_config": {}}
                                    for c in ("R-CASE", "R-NOEX", "R-REUSE")],
               "requirements": [_req("R-CASE"), _req("R-NOEX"), _req("R-REUSE")],
               "deferred_items": [{"code": "DIFERIDO:SBX-DEMO:X", "owner_decision_date": "2026-12-14",
                                   "leaves_out": {"rules": ["R-LATER"]}}],
               "material_fronts": []}
    reuse = {"obligations": [{"requirement_id": "REQ-R-CASE", "decision": "BUILD_NEW", "evidence": {}},
                             {"requirement_id": "REQ-R-NOEX", "decision": "BUILD_NEW", "evidence": {}},
                             {"requirement_id": "REQ-R-REUSE", "decision": "REUSE_AS_IS",
                              "evidence": {"kind": "registered_rule"}}]}
    if policy:
        reuse["rule_content"] = {"version": rule_ledger.RULE_CONTENT_VERSION}
    lots = {"lots": [{"id": "SOL-001", "area": "BACKEND", "depends_on": [],
                      "requirement_ids": ["REQ-R-CASE", "REQ-R-NOEX"]}]}
    for name, value in (("analysis.json", package), ("reuse_assessment.json", reuse), ("lots.json", lots),
                        ("state.json", {"stage": "LOTS_PLANNED", "request_id": SLUG}),
                        ("request_meta.json", {"issue": 17})):
        (folder / name).write_text(json.dumps(value), encoding="utf-8")
    if declared is not None:
        sealed = erc.build(["REQ-R-CASE", "REQ-R-NOEX"], {"REQ-R-CASE": ["caso"]},
                           {"REQ-R-NOEX": {"reason": "REQUIERE_FALLA_INYECTADA"}})
        meta = {"task_name": task, **(erc.public(sealed) if declared else {})}
        (folder / "claude_meta" / (task + ".json")).write_text(json.dumps(meta), encoding="utf-8")
    return folder


def _rows(ledger):
    return {r["rule_code"]: r for r in ledger["rules"]}


def test_closing_with_every_evidence(tmp_path):
    _request(tmp_path)
    ledger = rule_ledger.closing(tmp_path, SLUG, {"SOL-001": TASK})
    rows = _rows(ledger)
    assert rows["R-CASE"]["closure_state"] == rule_ledger.CASO
    assert rows["R-NOEX"]["closure_state"] == rule_ledger.NO_EXAMINABLE + ":REQUIERE_FALLA_INYECTADA"
    assert rows["R-REUSE"]["closure_state"] == rule_ledger.REUSO
    assert rows["R-LATER"]["closure_state"] == rule_ledger.DIFERIDA
    assert rows["R-CASE"]["exams"] == {"SOL-001": TASK}
    assert ledger["closure_pending"] == []
    assert ledger["audit_focus"] == [{"rule_code": "R-NOEX", "requirement_id": "REQ-R-NOEX",
                                      "reason": "REQUIERE_FALLA_INYECTADA", "lot": "SOL-001", "task": TASK}]


def test_an_exam_published_before_cut_2_covers_as_today(tmp_path):
    """Rule 8: an exam without declaration (published before CHG-0937) stays
    valid; the ledger shows it and asks no audit focus of it."""
    _request(tmp_path, declared=False)
    ledger = rule_ledger.closing(tmp_path, SLUG, {"SOL-001": TASK})
    rows = _rows(ledger)
    assert rows["R-CASE"]["closure_state"] == rows["R-NOEX"]["closure_state"] == rule_ledger.EXAMEN_PREVIO
    assert ledger["closure_pending"] == [] and ledger["audit_focus"] == []


@pytest.mark.parametrize("declared, integrated, state", [
    (True, {}, rule_ledger.LOTE_SIN_CERRAR),                        # lot not integrated
    (None, {"SOL-001": TASK}, rule_ledger.SIN_DECLARACION),         # no claude_meta at all
    ("broken", {"SOL-001": TASK}, rule_ledger.SIN_DECLARACION),     # malformed declaration
    (True, {"SOL-001": "../" + TASK}, rule_ledger.SIN_DECLARACION),  # never a path
])
def test_closing_pending(tmp_path, declared, integrated, state):
    folder = _request(tmp_path, declared=True if declared == "broken" else declared)
    if declared == "broken":
        meta = folder / "claude_meta" / (TASK + ".json")
        meta.write_text(json.dumps({**json.loads(meta.read_text()), erc.PUBLIC_SHA: "x"}))
    ledger = rule_ledger.closing(tmp_path, SLUG, integrated)
    rows = _rows(ledger)
    assert rows["R-CASE"]["closure_state"] == state
    assert rows["R-NOEX"]["closure_state"] == state
    assert ledger["closure_pending"] == ["R-CASE", "R-NOEX"]
    assert ledger["audit_focus"] == []
    assert rows["R-REUSE"]["closure_pending"] == [] and rows["R-LATER"]["closure_pending"] == []


def test_the_integrated_task_is_the_one_that_counts(tmp_path):
    """A variant or successor integrates with its own exam (its own meta)."""
    _request(tmp_path, task="req17backend12")
    ledger = rule_ledger.closing(tmp_path, SLUG, {"SOL-001": TASK})
    assert ledger["closure_pending"] == ["R-CASE", "R-NOEX"]
    ledger = rule_ledger.closing(tmp_path, SLUG, {"SOL-001": "req17backend12"})
    assert ledger["closure_pending"] == []


def test_a_cut_1_pending_rule_stays_pending(tmp_path):
    folder = _request(tmp_path)
    reuse = json.loads((folder / "reuse_assessment.json").read_text())
    reuse["obligations"][2]["evidence"] = {"kind": "legacy_receipt"}
    (folder / "reuse_assessment.json").write_text(json.dumps(reuse))
    ledger = rule_ledger.closing(tmp_path, SLUG, {"SOL-001": TASK})
    assert ledger["closure_pending"] == ["R-REUSE"]
    assert _rows(ledger)["R-REUSE"]["closure_state"] == rule_ledger.SIN_HUELLA


def test_snapshot_is_what_state_keeps(tmp_path):
    _request(tmp_path)
    snap = rule_ledger.snapshot(rule_ledger.closing(tmp_path, SLUG, {}))
    assert rule_ledger.valid_snapshot(snap)
    assert set(snap) == {"schema_version", "rules", "closure_pending", "audit_focus"}
    row = next(r for r in snap["rules"] if r["rule_code"] == "R-CASE")
    assert row == {"rule_code": "R-CASE", "state": rule_ledger.LOTE_SIN_CERRAR, "lots": ["SOL-001"],
                   "exams": {}, "pending": [rule_ledger.LOTE_SIN_CERRAR + ":SOL-001"]}
    for broken in (None, [], {**snap, "schema_version": "X"}, {**snap, "rules": {}},
                   {k: v for k, v in snap.items() if k != "audit_focus"}):
        assert not rule_ledger.valid_snapshot(broken)
    assert json.loads(json.dumps(snap)) == snap


def test_only_fingerprinted_requests_are_new():
    assert rule_ledger.new_request({"rule_content": {"version": rule_ledger.RULE_CONTENT_VERSION}})
    for reuse in (None, {}, {"rule_content": {"version": "OTHER"}}, {"rule_content": {}}):
        assert not rule_ledger.new_request(reuse)


# --- H_REPORT -------------------------------------------------------------

def _pinned_render(tmp_path):
    root = pinned_repo.checkout(tmp_path / "main", MAIN_EDBDA5E, paths=("pilot/orchestrator/pg37_evidence.py",))
    spec = importlib.util.spec_from_file_location("pg37_main", root / "pilot/orchestrator/pg37_evidence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.render


def test_report_without_ledger_is_byte_identical_to_main(tmp_path):
    rows = [evidence_fixture(SLUG, "SOL-001", SHA)]
    old = _pinned_render(tmp_path)
    for records in ([], rows):
        assert pg37_evidence.render(SLUG, records) == old(SLUG, records)
        assert pg37_evidence.render(SLUG, records, None) == old(SLUG, records)


def test_report_shows_the_ledger_rule_by_rule(tmp_path):
    _request(tmp_path)
    snap = rule_ledger.snapshot(rule_ledger.closing(tmp_path, SLUG, {"SOL-001": TASK}))
    text = pg37_evidence.render(SLUG, [evidence_fixture(SLUG, "SOL-001", SHA)], snap)
    assert text.index("## Libro de reglas") < text.index("## Límites")
    for code in ("R-CASE", "R-NOEX", "R-REUSE", "R-LATER"):
        assert f"| {code} | " in text
    assert "Reglas pendientes al cierre: ninguna." in text
    assert "`REQ-R-NOEX` (REQUIERE_FALLA_INYECTADA, SOL-001)" in text
    assert "caso" not in text.split("## Libro de reglas")[1].replace("CASO", "")


def test_report_progress_accepts_the_report_with_its_ledger(tmp_path):
    folder = _request(tmp_path)
    snap = rule_ledger.snapshot(rule_ledger.closing(tmp_path, SLUG, {"SOL-001": TASK}))
    record = evidence_fixture(SLUG, "SOL-001", SHA)
    (folder / "evidence").mkdir()
    (folder / "evidence" / ("SOL-001-" + SHA[:12] + ".json")).write_text(json.dumps(record))
    state = json.loads((folder / "state.json").read_text())
    (folder / "state.json").write_text(json.dumps({**state, "rule_ledger": snap}))
    lots = json.loads((folder / "lots.json").read_text())
    completed = {"SOL-001": {"lot_id": "SOL-001", "merge_sha": SHA, "task_name": TASK}}
    (folder / "H_REPORT.md").write_text(pg37_evidence.render(SLUG, [record]))
    with pytest.raises(ValueError, match="CP37_EXISTING_REPORT_UNRESOLVED"):
        pg37_publish.report_progress(tmp_path, SLUG, lots, completed)
    (folder / "H_REPORT.md").write_text(pg37_evidence.render(SLUG, [record], snap))
    assert pg37_publish.report_progress(tmp_path, SLUG, lots, completed)[3] is True
    (folder / "state.json").write_text(json.dumps({**state, "rule_ledger": {"schema_version": "X"}}))
    with pytest.raises(ValueError, match="CP37_RULE_LEDGER_INVALID"):
        pg37_publish.report_progress(tmp_path, SLUG, lots, completed)


# --- CHAIN_COMPLETE ---------------------------------------------------------

def _reconcile(tmp_path, folder):
    lots = json.loads((folder / "lots.json").read_text())
    state = json.loads((folder / "state.json").read_text())
    completed = {"SOL-001": {"lot_id": "SOL-001", "merge_sha": SHA, "task_name": TASK}}
    drafted = []

    def draft(root, branch, request, paths, *_):
        drafted.append(paths)
        return {"number": 1}

    with (patch.object(cl, "ROOT", tmp_path),
          patch.object(cl, "close_stale_drafts", return_value=[]),
          patch.object(cl, "pending_draft", return_value=False),
          patch.object(cl, "draft", side_effect=draft),
          patch.object(cl, "worktree", side_effect=lambda head, branch, prepare: prepare(tmp_path))):
        result = cl.reconcile_complete_chain(SLUG, state, lots, completed, "b" * 40, sweep=True)
    return result, drafted


def test_chain_complete_waits_for_a_pending_rule(tmp_path):
    folder = _request(tmp_path, declared=None)
    before = (folder / "state.json").read_bytes()
    result, drafted = _reconcile(tmp_path, folder)
    assert result == {"status": "CHAIN_COMPLETE_LEDGER_PENDING", "pending_rules": ["R-CASE", "R-NOEX"],
                      "retired_blocked_prs": []}
    assert drafted == [] and (folder / "state.json").read_bytes() == before


def test_chain_complete_keeps_the_ledger_and_its_report(tmp_path):
    folder = _request(tmp_path)
    record = evidence_fixture(SLUG, "SOL-001", SHA)
    (folder / "evidence").mkdir()
    (folder / "evidence" / ("SOL-001-" + SHA[:12] + ".json")).write_text(json.dumps(record))
    (folder / "H_REPORT.md").write_text(pg37_evidence.render(SLUG, [record]))
    result, drafted = _reconcile(tmp_path, folder)
    assert result["status"] == "CHAIN_COMPLETE_DRAFT"
    state = json.loads((folder / "state.json").read_text())
    assert state["stage"] == "CHAIN_COMPLETE_CANDIDATE"
    assert rule_ledger.valid_snapshot(state["rule_ledger"])
    assert state["rule_ledger"]["closure_pending"] == []
    assert [f["rule_code"] for f in state["rule_ledger"]["audit_focus"]] == ["R-NOEX"]
    base = (REQUESTS + "/" + SLUG).strip("/")
    assert drafted == [[base + "/state.json", base + "/H_REPORT.md"]]
    assert (folder / "H_REPORT.md").read_text() == pg37_evidence.render(SLUG, [record], state["rule_ledger"])


def test_an_old_request_completes_as_before(tmp_path):
    folder = _request(tmp_path, policy=False, declared=False)
    (folder / "H_REPORT.md").write_text("antes\n")
    result, drafted = _reconcile(tmp_path, folder)
    assert result["status"] == "CHAIN_COMPLETE_DRAFT"
    assert "rule_ledger" not in json.loads((folder / "state.json").read_text())
    assert drafted == [[(REQUESTS + "/" + SLUG).strip("/") + "/state.json"]]
    assert (folder / "H_REPORT.md").read_text() == "antes\n"


def test_an_unreadable_new_request_is_denied(tmp_path):
    folder = _request(tmp_path)
    (folder / "analysis.json").unlink()
    with pytest.raises(cl.ChainBlocked, match="CHAIN_COMPLETE_LEDGER_UNRESOLVED"):
        _reconcile(tmp_path, folder)


# --- T9 closure -------------------------------------------------------------

def _closable(tmp_path, *, ledger):
    folder = _request(tmp_path)
    registry = tmp_path / "pilot/registry/implemented.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps({"entries": [{"request": SLUG, "lot": "SOL-001", "merge_sha": SHA,
                                                 "status": "ATTESTED"}]}))
    record = evidence_fixture(SLUG, "SOL-001", SHA)
    (folder / "evidence").mkdir()
    (folder / "evidence" / ("SOL-001-" + SHA[:12] + ".json")).write_text(json.dumps(record))
    state = {"stage": "CHAIN_COMPLETE_CANDIDATE", "request_id": SLUG}
    if ledger is not None:
        state["rule_ledger"] = ledger
    (folder / "state.json").write_text(json.dumps(state))
    (folder / "H_REPORT.md").write_text(pg37_evidence.render(SLUG, [record], ledger))
    return folder


def test_terminal_outcome_requires_a_closed_ledger(tmp_path):
    _request(tmp_path / "x")
    done = rule_ledger.snapshot(rule_ledger.closing(tmp_path / "x", SLUG, {"SOL-001": TASK}))
    pending = rule_ledger.snapshot(rule_ledger.closing(tmp_path / "x", SLUG, {}))
    for name, ledger in (("none", None), ("pending", pending)):
        _closable(tmp_path / name, ledger=ledger)
        assert fin.terminal_outcome(fin.LocalView(tmp_path / name), SLUG) is None
    _closable(tmp_path / "done", ledger=done)
    assert fin.terminal_outcome(fin.LocalView(tmp_path / "done"), SLUG)["stage"] == "CHAIN_COMPLETE_VERIFIED"


def test_terminal_outcome_of_an_old_request_is_unchanged(tmp_path):
    folder = _closable(tmp_path, ledger=None)
    reuse = json.loads((folder / "reuse_assessment.json").read_text())
    reuse.pop("rule_content")
    (folder / "reuse_assessment.json").write_text(json.dumps(reuse))
    assert fin.terminal_outcome(fin.LocalView(tmp_path), SLUG)["stage"] == "CHAIN_COMPLETE_VERIFIED"


def test_a_success_stage_without_a_closed_ledger_is_denied(tmp_path):
    folder = _closable(tmp_path, ledger=None)
    (folder / "state.json").write_text(json.dumps({"stage": "COMPLETED", "request_id": SLUG}))
    with pytest.raises(fin.FinalizationError):
        fin.terminal_outcome(fin.LocalView(tmp_path), SLUG)


# --- audit focus ------------------------------------------------------------

def test_audit_receives_the_not_examinable_rules(tmp_path):
    folder = _request(tmp_path)
    analysis = json.loads((folder / "analysis.json").read_text())
    before = build_input.rule_criteria(analysis)
    assert build_input.audit_focus(folder) == []
    snap = rule_ledger.snapshot(rule_ledger.closing(tmp_path, SLUG, {"SOL-001": TASK}))
    (folder / "state.json").write_text(json.dumps({"stage": "CHAIN_COMPLETE_CANDIDATE", "rule_ledger": snap}))
    focus = build_input.audit_focus(folder)
    after = build_input.rule_criteria(analysis, focus)
    assert [c.split(" :: ")[0] for c in after] == [c.split(" :: ")[0] for c in before]
    changed = [c for c in after if c not in before]
    assert changed == ["RULE:R-NOEX :: hace R-NOEX · " + build_input.FOCUS + ":REQUIERE_FALLA_INYECTADA"]


# --- rule 8 -----------------------------------------------------------------

def test_no_stored_request_is_new_at_main(tmp_path):
    """Rule 8: at main edbda5e no stored request was planned with content
    fingerprints, so none gets the cut-3 gate, a ledger in state.json, a new
    H_REPORT section or an audit focus; #1390 (req-1364) included."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_EDBDA5E)
    seen = 0
    for folder in sorted((root / REQUESTS).glob("req-*")):
        reuse = rule_ledger._json(folder / "reuse_assessment.json")
        assert not rule_ledger.new_request(reuse), folder.name
        assert cl.closure_rule_ledger(folder.name, {}, root=root) is None
        assert pg37_publish.closure_ledger(folder) is None
        assert build_input.audit_focus(folder) == []
        seen += 1
    assert seen >= 18
