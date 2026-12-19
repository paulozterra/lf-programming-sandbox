"""CHG-1043: T9 verifies exactly the H_REPORT that CP3.7 and CP3.6 write.

req-1426 did not close: T9 (request_finalize.verified_report) rendered the
H_REPORT without the programmers, while CP3.7 had published it with the
"Programador por lote" section (CHG-1029), so REQUEST_TERMINAL_EVIDENCE_INVALID
on every run and CP3.7 answered REPORT_ALREADY_PRESENT. Now every writer and
the verifier go through pg37_evidence.closure_report.

Parity on main as it is: for every request with an H_REPORT whose lots are
all integrated, the report the publication path renders, the one T9
verifies and the bytes on main are the same. Rule 8: with no programmers the
report is byte for byte the former render.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))

import pg37_publish
from pilot.orchestrator import pg37_evidence as ev
from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import request_finalize as rf

VIEW = rf.LocalView(ROOT)
RUNS = ROOT / "pilot/runs"


def _complete():
    """Requests on main with an H_REPORT and every planned lot integrated."""
    rows = []
    for folder in sorted(RUNS.glob("req-*"), key=lambda p: int(p.name[4:])):
        if not re.fullmatch(r"req-[1-9][0-9]*", folder.name) or not (folder / "H_REPORT.md").is_file():
            continue
        ids, merged = rf.lot_registry(VIEW, folder.name)
        if ids and set(ids) == set(merged):
            rows.append((folder.name, ids, merged))
    return rows


COMPLETE = _complete()


def _state(request):
    return json.loads((RUNS / request / "state.json").read_text("utf-8"))


def _assignment(request):
    return pa.read_bytes(RUNS / request / pa.FILE)


def test_main_has_the_three_kinds_of_complete_request():
    names = {request for request, _, _ in COMPLETE}
    assert "req-1426" in names
    with_claude = {r for r in names if ev.closure_programmer_rows(r, _assignment(r)) is not None}
    with_visual = {r for r in names if ev.closure_visual_ledger(_state(r)) is not None}
    assert "req-1426" in with_claude
    assert names - with_claude, "a complete request without Claude"
    assert names - with_visual, "a complete request without a visual ledger"


@pytest.mark.parametrize("request_id,ids,merged", COMPLETE, ids=[r for r, _, _ in COMPLETE])
def test_publication_and_t9_render_the_same_report(request_id, ids, merged):
    rows = rf.evidence_records(VIEW, request_id, ids, merged)
    published = pg37_publish.folder_report(request_id, rows, RUNS / request_id).encode("utf-8")
    on_main = (RUNS / request_id / "H_REPORT.md").read_bytes()
    assert published == on_main
    # T9 accepts exactly those bytes (it raises on any difference).
    assert rf.verified_report(VIEW, request_id, ids, merged) == __import__("hashlib").sha256(on_main).hexdigest()


@pytest.mark.parametrize("request_id,ids,merged", COMPLETE, ids=[r for r, _, _ in COMPLETE])
def test_rule8_without_programmers_the_report_is_the_former_render(request_id, ids, merged):
    rows = rf.evidence_records(VIEW, request_id, ids, merged)
    state = _state(request_id)
    former = ev.render(request_id, rows, state.get("rule_ledger"), ev.closure_visual_ledger(state))
    shared = ev.closure_report(request_id, rows, state, _assignment(request_id))
    if ev.closure_programmer_rows(request_id, _assignment(request_id)) is None:
        assert shared == former
    else:
        # The regression: the former T9 render lacked "Programador por lote".
        assert shared != former and "Programador por lote" in shared and "Programador por lote" not in former


def test_req1426_closes_with_t9():
    outcome = rf.terminal_outcome(VIEW, "req-1426")
    if _state("req-1426").get("stage") in rf.DECIDED or "terminal" in _state("req-1426"):
        pytest.skip("req-1426 already carries a terminal decision on main")
    assert outcome is not None and outcome["stage"] == "CHAIN_COMPLETE_VERIFIED"


def _tmp_request(tmp_path, state, assignment, report):
    root = tmp_path / "root"
    folder = root / "pilot/runs/req-990043"
    folder.mkdir(parents=True)
    shutil.copytree(ROOT / "pilot/config", root / "pilot/config")
    (folder / "state.json").write_text(json.dumps(state), "utf-8")
    if assignment is not None:
        (folder / pa.FILE).write_text(json.dumps(assignment), "utf-8")
    if report is not None:
        (folder / "H_REPORT.md").write_text(report, "utf-8")
    return root, folder


ASSIGNMENT = {"schema_version": pa.SCHEMA, "request_id": "req-990043",
              "tasks": {"req990043backend1": {
                  "programmer": "claude", "lot_id": "SOL-K248c4ac37bd7", "since": "2026-12-18T15:33:55Z",
                  "requested_by": "paulozterra", "source": "OWNER_LABEL:" + pa.OWNER_LABEL}},
              "history": [{"task": "req990043backend1", "from": "gpt", "to": "claude",
                           "at": "2026-12-18T15:33:55Z", "requested_by": "paulozterra",
                           "source": "OWNER_LABEL:" + pa.OWNER_LABEL}]}


@pytest.mark.parametrize("assignment", [None, ASSIGNMENT], ids=["gpt", "claude"])
def test_the_empty_terminal_report_is_the_one_t9_verifies(tmp_path, assignment):
    """CP3.6's empty report (no lot integrated) now carries the programmers
    too: T9 verifies it with the same function."""
    state = {"request_id": "req-990043", "stage": "LOTS_PLANNED"}
    raw = None if assignment is None else json.dumps(assignment).encode("utf-8")
    report = ev.closure_report("req-990043", [], state, raw)
    assert ("Programador por lote" in report) == (assignment is not None)
    root, _ = _tmp_request(tmp_path, state, assignment, report)
    view = rf.LocalView(root)
    assert rf.verified_report(view, "req-990043", ["SOL-K248c4ac37bd7"], {})
    if assignment is not None:
        # The former empty report (ledger only) is refused by T9, as for req-1426.
        root2, _ = _tmp_request(tmp_path / "former", state, assignment, ev.render("req-990043", [], None))
        with pytest.raises(rf.FinalizationError, match="REQUEST_TERMINAL_EVIDENCE_INVALID"):
            rf.verified_report(rf.LocalView(root2), "req-990043", ["SOL-K248c4ac37bd7"], {})


def test_the_folder_and_the_view_read_the_same_inputs(tmp_path):
    state = {"request_id": "req-990043", "stage": "LOTS_PLANNED"}
    report = ev.closure_report("req-990043", [], state, json.dumps(ASSIGNMENT).encode())
    _, folder = _tmp_request(tmp_path, state, ASSIGNMENT, report)
    assert pg37_publish.folder_report("req-990043", [], folder) == report
    assert pg37_publish.closure_programmers(folder) == ev.closure_programmer_rows(
        "req-990043", json.dumps(ASSIGNMENT).encode())


def test_cp37_keeps_its_error_codes(tmp_path):
    _, folder = _tmp_request(tmp_path, {"stage": "X", "rule_ledger": {"bad": 1}}, None, None)
    with pytest.raises(ValueError, match=r"\ACP37_RULE_LEDGER_INVALID\Z"):
        pg37_publish.folder_report("req-990043", [], folder)
    with pytest.raises(ValueError, match=r"\ACP37_RULE_LEDGER_INVALID\Z"):
        pg37_publish.closure_ledger(folder)
    _, folder = _tmp_request(tmp_path / "v", {"stage": "X", "visual_ledger": {"bad": 1}}, None, None)
    with pytest.raises(ValueError, match=r"\ACP37_VISUAL_LEDGER_INVALID\Z"):
        pg37_publish.folder_report("req-990043", [], folder)


def test_no_writer_renders_the_h_report_by_hand():
    """Only pg37_evidence.closure_report calls render for a request report."""
    for name in ("pg37_publish.py", "chain_lots.py", "request_finalize.py"):
        source = (ROOT / "pilot/orchestrator" / name).read_text("utf-8")
        assert not re.search(r"(?<![A-Za-z_.])render\(", source), name
    # CP3.7 keeps its render seam (its tests replace it) but only passes it on.
    assert "render_report=render" in (ROOT / "pilot/orchestrator/pg37_publish.py").read_text("utf-8")
    assert "closure_report(" in (ROOT / "pilot/orchestrator/request_finalize.py").read_text("utf-8")
    assert "closure_report(" in (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    assert "folder_report(" in (ROOT / "pilot/orchestrator/pg37_publish.py").read_text("utf-8")
