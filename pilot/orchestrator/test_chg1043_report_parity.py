"""CHG-1043: T9 verifies exactly the H_REPORT that CP3.7 and CP3.6 write.

req-1426 did not close: T9 (request_finalize.verified_report) rendered the
H_REPORT without the programmers, while CP3.7 had published it with the
"Programador por lote" section (CHG-1029), so REQUEST_TERMINAL_EVIDENCE_INVALID
on every run and CP3.7 answered REPORT_ALREADY_PRESENT. Now every writer and
the verifier go through pg37_evidence.closure_report.

Parity on real data, read pinned to a commit (CHG-0972, pilot/pinned_repo):
main at 953323f1 (Merge PR #1448), where req-1426 is CHAIN_COMPLETE_CANDIDATE
with its H_REPORT (#1507, #1511) and T9 still answered
REQUEST_TERMINAL_EVIDENCE_INVALID. For every request there with an H_REPORT
and every lot integrated, the report the publication path renders, the one
T9 verifies and the bytes at that commit are the same. Rule 8: with no
programmers the report is byte for byte the former render.
"""
from __future__ import annotations

import hashlib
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
from pilot import pinned_repo
from pilot.orchestrator import pg37_evidence as ev
from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import request_finalize as rf

# main when req-1426 could not close (Merge PR #1448).
MAIN_953323F = "953323f1edb40f696255350e2a5299e53baaab21"
# Every request at that commit with an H_REPORT and all its lots integrated.
COMPLETE = ("req-825", "req-1005", "req-1095", "req-1201", "req-1226", "req-1364", "req-1426")


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    root = pinned_repo.checkout(tmp_path_factory.mktemp("main953323f") / "repo", MAIN_953323F,
                                paths=(*pinned_repo.REQUEST_PATHS, "pilot/config", "pilot/registry"))
    return root, rf.LocalView(root)


def _folder(root, request):
    return root / rf.request_path(request)


def _state(root, request):
    return json.loads((_folder(root, request) / "state.json").read_text("utf-8"))


def _assignment(root, request):
    return pa.read_bytes(_folder(root, request) / pa.FILE)


def _lots(view, request):
    ids, merged = rf.lot_registry(view, request)
    assert ids and set(ids) == set(merged), request
    return ids, merged


def test_the_pinned_commit_has_exactly_these_complete_requests(pinned):
    root, view = pinned
    found = []
    for folder in (root / "pilot/runs").glob("req-*"):
        if re.fullmatch(r"req-[1-9][0-9]*", folder.name) and (folder / "H_REPORT.md").is_file():
            ids, merged = rf.lot_registry(view, folder.name)
            if ids and set(ids) == set(merged):
                found.append(folder.name)
    assert sorted(found) == sorted(COMPLETE)


def test_the_three_kinds_of_complete_request(pinned):
    root, _ = pinned
    with_claude = {r for r in COMPLETE if ev.closure_programmer_rows(r, _assignment(root, r)) is not None}
    with_visual = {r for r in COMPLETE if ev.closure_visual_ledger(_state(root, r)) is not None}
    assert with_claude == {"req-1426"}
    assert set(COMPLETE) - with_visual, "a complete request without a visual ledger"


@pytest.mark.parametrize("request_id", COMPLETE)
def test_publication_and_t9_render_the_same_report(pinned, request_id):
    root, view = pinned
    ids, merged = _lots(view, request_id)
    rows = rf.evidence_records(view, request_id, ids, merged)
    published = pg37_publish.folder_report(request_id, rows, _folder(root, request_id)).encode("utf-8")
    on_main = (_folder(root, request_id) / "H_REPORT.md").read_bytes()
    assert published == on_main
    # T9 accepts exactly those bytes (it raises on any difference).
    assert rf.verified_report(view, request_id, ids, merged) == hashlib.sha256(on_main).hexdigest()


@pytest.mark.parametrize("request_id", COMPLETE)
def test_rule8_without_programmers_the_report_is_the_former_render(pinned, request_id):
    root, view = pinned
    ids, merged = _lots(view, request_id)
    rows = rf.evidence_records(view, request_id, ids, merged)
    state = _state(root, request_id)
    former = ev.render(request_id, rows, state.get("rule_ledger"), ev.closure_visual_ledger(state))
    assignment = _assignment(root, request_id)
    shared = ev.closure_report(request_id, rows, state, assignment)
    if ev.closure_programmer_rows(request_id, assignment) is None:
        assert shared == former
    else:
        # The regression: the former T9 render lacked "Programador por lote".
        assert shared != former and "Programador por lote" in shared and "Programador por lote" not in former


def test_req1426_closes_with_t9(pinned):
    """The real case: at that commit req-1426 was a candidate T9 refused."""
    root, view = pinned
    assert _state(root, "req-1426")["stage"] == "CHAIN_COMPLETE_CANDIDATE"
    outcome = rf.terminal_outcome(view, "req-1426")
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
