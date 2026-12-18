"""CHG-1036: the programmer assignment accepts the real lot ids of main.

The first real use (req-1426, sweep 50327993679) stopped with
PROGRAMMER_ASSIGNMENT_INVALID:TASK: the lot pattern of programmer_assignment
refused every hashed id that plan_lots writes (SOL-K248c4ac37bd7). The tests
used synthetic ids only. These tests read the real plans of main:

* every lot id of every plan validates, and a wrong lot id now says LOT;
* every id the former pattern admitted is still admitted (rule 8);
* for every plan on main, the owner label step (programmer_label.step) runs
  end to end to write_draft with the real lots, bindings, recoveries and
  integrated lots (implemented registry); only the GitHub reads and the draft
  are doubles;
* req-1426: the successor req1426backend22 is written with SOL-K248c4ac37bd7.

CHG-1037: main changes under these tests. Once the owner merges a real
assignment (the draft of req-1426, #1479), main already carries
programmer_assignment.json. The first sweep is rehearsed on a temporary root
with the project config and no assignment; the next sweep, with the assignment
just written or with the one on main, must find it CURRENT. No main SHA is
pinned: the tests hold with and without the file.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))

import chain_lots
from pilot.orchestrator import lot_recovery
from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import programmer_label as pl

# The owner's real labeled event on #1426 (15:33:55Z, repository admin).
EVENT = {"event": "labeled", "label": {"name": pa.OWNER_LABEL},
         "actor": {"login": "paulozterra"}, "created_at": "2026-12-18T15:33:55Z"}
FORMER = re.compile(r"[A-Z][A-Z0-9_-]{0,31}\Z")
PLANS = chain_lots.plans()


def _entry(lot_id: str) -> dict:
    return {"programmer": "claude", "lot_id": lot_id, "since": "2026-12-18T15:33:55Z",
            "requested_by": "paulozterra", "source": "OWNER_LABEL:" + pa.OWNER_LABEL}


def _value(request: str, tasks: dict[str, str]) -> dict:
    return {"schema_version": pa.SCHEMA, "request_id": request,
            "tasks": {task: _entry(lot) for task, lot in tasks.items()}, "history": []}


def _real_lot_ids() -> set[str]:
    ids = set()
    for _request, lots, _state, _bindings in PLANS:
        ids |= {lot["id"] for lot in lots["lots"]}
    return ids


def test_main_has_hashed_lot_ids():
    ids = _real_lot_ids()
    assert "SOL-K248c4ac37bd7" in ids
    assert any(re.fullmatch(r"SOL-[A-Z][0-9a-f]{12}", i) for i in ids - {"SOL-K248c4ac37bd7"})
    assert all(lot_recovery.LOT.fullmatch(i) for i in ids)


def test_every_real_lot_id_validates():
    for lot_id in sorted(_real_lot_ids()):
        assert pa.validate(_value("req-1", {"req1backend1": lot_id}), "req-1")


@pytest.mark.parametrize("lot_id", ["SOL-001", "BE-001", "FE-001", "X", "A_B-C", "Z" * 32])
def test_every_id_the_former_pattern_admitted_is_still_admitted(lot_id):
    assert FORMER.fullmatch(lot_id)
    assert pa.LOT.fullmatch(lot_id)
    assert pa.validate(_value("req-1", {"req1backend1": lot_id}), "req-1")


@pytest.mark.parametrize("lot_id", ["", "sol-001", "SOL 001", "SOL-001\n", "-SOL", "S" * 33,
                                    "SOL-K248c4ac37bd7/..", 7, None])
def test_a_bad_lot_id_says_lot(lot_id):
    with pytest.raises(pa.AssignmentError, match=r"PROGRAMMER_ASSIGNMENT_INVALID:LOT\Z"):
        pa.validate(_value("req-1", {"req1backend1": lot_id}), "req-1")


def test_a_bad_task_still_says_task():
    with pytest.raises(pa.AssignmentError, match=r"PROGRAMMER_ASSIGNMENT_INVALID:TASK\Z"):
        pa.validate(_value("req-1", {"Req1backend1": "SOL-K248c4ac37bd7"}), "req-1")
    value = _value("req-1", {"req1backend1": "SOL-K248c4ac37bd7"})
    value["tasks"]["req1backend1"]["programmer"] = "copilot"
    with pytest.raises(pa.AssignmentError, match=r"PROGRAMMER_ASSIGNMENT_INVALID:TASK\Z"):
        pa.validate(value, "req-1")


def test_every_plan_on_main_can_be_assigned_whole():
    """Control: every lot of every lots.json on main (and every owner
    successor) can go to Claude and back through the validator."""
    assert PLANS
    for request, lots, _state, bindings in PLANS:
        if not pa.REQUEST.fullmatch(request):
            continue
        recoveries = chain_lots.lot_recoveries(chain_lots.ROOT, request, bindings)
        tasks = {binding["task_name"]: lot for lot, binding in bindings.items()}
        tasks.update({row["successor_task"]: lot for lot, row in recoveries.items()})
        event = {"actor": "paulozterra", "at": "2026-12-18T15:33:55Z"}
        value = pl.wanted_value(request, None, tasks, "claude", event)
        back = pl.wanted_value(request, value, tasks, "gpt", event)
        assert set(value["tasks"]) == set(tasks) and back["tasks"] == {}


def _integrated(request: str) -> dict:
    """Integrated lots from the implemented registry on main (local, as the
    watchdog reads them). The sweep uses the first-parent Train history,
    whose PR reads need GitHub; both name the same lots."""
    registry = json.loads((ROOT / "pilot/registry/implemented.json").read_text("utf-8"))
    return {row["lot"]: row for row in registry.get("entries", [])
            if isinstance(row, dict) and row.get("request") == request}


def _root(tmp_path: Path, request: str, value: dict | None = None) -> Path:
    """A root with the project config and, optionally, an assignment: the
    step reads only the assignment from ``root`` (lots, bindings and
    recoveries come from main)."""
    root = tmp_path / "root"
    (root / "pilot/config").mkdir(parents=True, exist_ok=True)
    for name in (ROOT / "pilot/config").iterdir():
        if name.is_file():
            (root / "pilot/config" / name.name).write_bytes(name.read_bytes())
    folder = root / "pilot/runs" / request
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / pa.FILE
    if value is None:
        target.unlink(missing_ok=True)
    else:
        target.write_text(json.dumps(value), "utf-8")
    return root


def _step(request, lots, bindings, capsys, root):
    completed = _integrated(request)
    recoveries = chain_lots.lot_recoveries(chain_lots.ROOT, request, bindings)
    reads, drafts = [], []

    def api(path):
        reads.append(path)
        assert path == "collaborators/paulozterra/permission"
        return {"permission": "admin"}

    def api_list(path):
        reads.append(path)
        assert path == f"issues/{request[4:]}/events"
        return [EVENT]

    def write_draft(branch, request_id, value, tasks):
        drafts.append((branch, request_id, value, tasks))
        return {"draft": "DOUBLE"}

    head = "c24a362f32b6" + "0" * 28
    issue = {"number": int(request[4:]), "labels": [{"name": pa.OWNER_LABEL}]}
    out = pl.step(request, lots, bindings, recoveries, completed, head, issue,
                  api=api, api_list=api_list, runs_listing=lambda: {"workflow_runs": []},
                  pending_draft=lambda prefix: False, remote_branch=lambda branch: False,
                  write_draft=write_draft, root=root)
    calls = re.findall(r"API_CALLS:CP36_PROGRAMMER:([0-9]+)", capsys.readouterr().err)
    return out, drafts, completed, recoveries, calls


@pytest.mark.parametrize("plan", [p for p in PLANS if p[2].get("stage") == "LOTS_PLANNED"
                                  and pa.REQUEST.fullmatch(p[0])],
                         ids=lambda p: p[0])
def test_the_label_step_reaches_write_draft_for_every_planned_request(plan, capsys, tmp_path):
    request, lots, _state, bindings = plan
    out, drafts, completed, recoveries, calls = _step(request, lots, bindings, capsys,
                                                      _root(tmp_path, request))
    open_lots = {lot["id"] for lot in lots["lots"]
                 if lot["id"] in bindings and lot["id"] not in completed}
    if not open_lots:
        assert out == [dict(request=request, programmer="claude", status="PROGRAMMER_ASSIGNMENT_CURRENT")]
        return
    assert [o["status"] for o in out] == ["PROGRAMMER_ASSIGNMENT_DRAFT"]
    (branch, request_id, value, tasks), = drafts
    assert branch == f"lf/chain-programmer/{request}-c24a362f32b6" and request_id == request
    assert pa.validate(value, request) == value
    assert {entry["lot_id"] for entry in value["tasks"].values()} == open_lots
    for task, entry in value["tasks"].items():
        lot = entry["lot_id"]
        expected = (recoveries[lot]["successor_task"] if lot in recoveries
                    else bindings[lot]["task_name"])
        assert task == expected
    assert calls == ["3"]  # events, permission, Worker run listing
    # The next sweep, once the owner merged that draft: nothing to change.
    again, drafts, _, _, calls = _step(request, lots, bindings, capsys,
                                       _root(tmp_path, request, value))
    assert again == [dict(request=request, programmer="claude", status="PROGRAMMER_ASSIGNMENT_CURRENT")]
    assert drafts == [] and calls == []


@pytest.mark.parametrize("plan", [p for p in PLANS if p[2].get("stage") == "LOTS_PLANNED"
                                  and pa.REQUEST.fullmatch(p[0])],
                         ids=lambda p: p[0])
def test_an_assignment_on_main_is_valid_and_current(plan, capsys):
    """With main as it is (with or without a merged assignment): a file on
    main validates and names only lots of the plan with their real ids; with
    the owner label, the sweep then finds it current or opens a draft only for
    open lots that are not yet Claude's."""
    request, lots, _state, bindings = plan
    value = pa.read(request, root=ROOT)
    out, drafts, completed, recoveries, _ = _step(request, lots, bindings, capsys, ROOT)
    if value is None:
        assert [o["status"] for o in out] in (["PROGRAMMER_ASSIGNMENT_DRAFT"],
                                              ["PROGRAMMER_ASSIGNMENT_CURRENT"])
        return
    plan_lots = {lot["id"] for lot in lots["lots"]}
    for task, entry in value["tasks"].items():
        lot = entry["lot_id"]
        assert lot in plan_lots
        assert task == (recoveries[lot]["successor_task"] if lot in recoveries
                        else bindings[lot]["task_name"])
    on_claude = {t for t, e in value["tasks"].items() if e["programmer"] == "claude"}
    missing = {(recoveries[lot]["successor_task"] if lot in recoveries else bindings[lot]["task_name"])
               for lot in plan_lots if lot in bindings and lot not in completed} - on_claude
    if not missing:
        assert [o["status"] for o in out] == ["PROGRAMMER_ASSIGNMENT_CURRENT"] and drafts == []
    else:
        (_, _, written, tasks), = drafts
        assert set(tasks) == missing and pa.validate(written, request) == written


def test_req1426_successor_goes_to_claude_with_its_real_lot(capsys, tmp_path):
    request, lots, state, bindings = next(p for p in PLANS if p[0] == "req-1426")
    if state.get("stage") != "LOTS_PLANNED":
        pytest.skip("req-1426 is no longer planned on main")
    out, drafts, completed, recoveries, _ = _step(request, lots, bindings, capsys,
                                                  _root(tmp_path, request))
    assert recoveries["SOL-K248c4ac37bd7"]["successor_task"] == "req1426backend22"
    if "SOL-K248c4ac37bd7" in completed:
        pytest.skip("the successor is already integrated on main")
    (_, _, value, _), = drafts
    assert value["tasks"]["req1426backend22"]["lot_id"] == "SOL-K248c4ac37bd7"
    assert "req1426backend2" not in value["tasks"]
    assert value["tasks"]["req1426backend22"]["since"] == EVENT["created_at"]


def test_rule8_no_label_no_claude_lot_is_still_zero_calls(capsys):
    """Every request without the label: nothing read, nothing written."""
    for request, lots, _state, bindings in PLANS:
        if not pa.REQUEST.fullmatch(request) or pa.read(request) is not None:
            continue
        issue = {"number": int(request[4:]), "labels": []}
        out = pl.step(request, lots, bindings, {}, {}, "0" * 40, issue,
                      api=None, api_list=None, runs_listing=None, pending_draft=None,
                      remote_branch=None, write_draft=None, root=chain_lots.ROOT)
        assert out == []
    assert "API_CALLS" not in capsys.readouterr().err
