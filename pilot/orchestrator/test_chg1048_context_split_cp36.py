"""CHG-1048: a lot of a PUBLISHED plan that does not fit is split before its
exam (CP3.6) or at its registration (CP3.4 net); an exam written for the
whole lot is retired by E2.

Hermetic: plans, chain plans and git histories are built in temporary
folders; the measure and the GitHub writes are replaced where a test only
checks the decisions around them. No network, no EKB, no exams (the "exam"
of the git test is an empty placeholder file), no claude_meta.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
from pilot.orchestrator import lot_split as ls  # noqa: E402
from pilot.orchestrator import stale_exam  # noqa: E402


def _doc() -> dict:
    lots = [{"id": "SOL-001", "area": "DATA", "depends_on": [], "requirement_ids": ["REQ-D"],
             "write_paths": ["V4.sql"]},
            {"id": "SOL-003", "area": "FRONTEND", "depends_on": ["SOL-001"],
             "requirement_ids": ["REQ-A", "REQ-B", "REQ-C"], "write_paths": ["page.tsx"]},
            {"id": "SOL-009", "area": "FRONTEND", "depends_on": [], "requirement_ids": ["REQ-Z"],
             "write_paths": ["other.tsx"]},
            {"id": "SOL-010", "area": "FRONTEND", "depends_on": ["SOL-003"],
             "requirement_ids": ["REQ-Y"], "write_paths": ["y.tsx"]}]
    return {"lots": lots, "topological_order": [lot["id"] for lot in lots]}


def _entry(lot_id="SOL-003", append=True):
    parts = [{"id": lot_id + "P1", "components": ["HEADER"], "elements": ["SBX-X-EL-H"],
              "requirement_ids": ["REQ-A"]},
             {"id": lot_id + "P2", "components": ["MAIN"], "elements": ["SBX-X-EL-M"],
              "requirement_ids": ["REQ-B", "REQ-C"]}]
    lot = next(x for x in _doc()["lots"] if x["id"] == lot_id)
    return ls.split_entry(lot, parts, "CP36_CONTEXT_FIT:x", append=append)


# ------------------------------------------------------------ placement

def test_append_keeps_every_planned_task_position():
    doc = ls.apply(_doc(), [_entry()])
    ids = [lot["id"] for lot in doc["lots"]]
    # part 1 keeps the lot's place (its task); part 2 goes after every lot
    assert ids == ["SOL-001", "SOL-003P1", "SOL-009", "SOL-010", "SOL-003P2"]
    # the topological order stays a real one (parts in place)
    assert doc["topological_order"] == ["SOL-001", "SOL-003P1", "SOL-003P2", "SOL-009", "SOL-010"]
    by = {lot["id"]: lot for lot in doc["lots"]}
    assert by["SOL-003P2"]["depends_on"] == ["SOL-001", "SOL-003P1"]
    assert by["SOL-010"]["depends_on"] == ["SOL-003P1", "SOL-003P2"]
    assert ls.unsplit(doc) == _doc()


def test_in_place_split_is_unchanged_by_the_new_key():
    entry = _entry(append=False)
    assert "placement" not in entry
    doc = ls.apply(_doc(), [entry])
    assert [lot["id"] for lot in doc["lots"]] == ["SOL-001", "SOL-003P1", "SOL-003P2", "SOL-009", "SOL-010"]


def test_an_unknown_placement_is_refused():
    entry = dict(_entry(), placement="SOMEWHERE")
    with pytest.raises(ls.SplitBlocked):
        ls.apply(_doc(), [entry])


def test_add_split_composes_with_an_earlier_split_and_replays_exactly():
    first = _entry("SOL-003", append=False)
    t7 = ls.apply(_doc(), [first])
    second = ls.split_entry(
        next(x for x in _doc()["lots"] if x["id"] == "SOL-010"),
        [{"id": "SOL-010P1", "components": ["A"], "elements": ["SBX-X-EL-A"], "requirement_ids": ["REQ-Y"]},
         {"id": "SOL-010P2", "components": ["B"], "elements": ["SBX-X-EL-B"], "requirement_ids": ["REQ-Y2"]}],
        "CP36", append=True)
    # SOL-010 has one rule: give it two for a valid split
    base = _doc()
    base["lots"][3]["requirement_ids"] = ["REQ-Y", "REQ-Y2"]
    t7 = ls.apply(base, [first])
    both = ls.add_split(t7, second)
    assert [lot["id"] for lot in both["lots"]] == [
        "SOL-001", "SOL-003P1", "SOL-003P2", "SOL-009", "SOL-010P1", "SOL-010P2"]
    assert ls.unsplit(both) == base
    # plan_lots' replay of the stored plan reproduces it byte for byte
    assert ls.reapply(base, both) == both
    with pytest.raises(ls.SplitBlocked):
        ls.add_split(both, second)                 # the same lot twice


def test_a_part_is_never_split_again():
    doc = ls.apply(_doc(), [_entry()])
    part = next(x for x in doc["lots"] if x["id"] == "SOL-003P1")
    assert ls.splittable(part, {"path": "x/visual_tests.json"}) is False


# ------------------------------------------------------------ E2 after a split

def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _commit(root, message):
    _git(root, "add", "--all")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@invalid", "-c", "commit.gpgsign=false",
         "commit", "--quiet", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _write_plan(root, doc, bindings):
    folder = root / "pilot/runs/req-77"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "lots.json").write_text(json.dumps(doc, sort_keys=True, separators=(",", ":")))
    (folder / "chain_plan.json").write_text(json.dumps({"request_id": "req-77", "bindings": bindings}))


def _bindings(doc):
    return [{"lot_id": lot["id"], "task_name": f"req77{lot['area'].lower()}{i}"}
            for i, lot in enumerate(doc["lots"], 1)]


@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "--quiet", "-b", "main")
    (root / "pilot/holdouts").mkdir(parents=True)
    return root


def test_an_exam_published_before_the_split_is_retired_once(repo):
    plain = _doc()
    _write_plan(repo, plain, _bindings(plain))
    _commit(repo, "plan")
    # the "exam" of the lot task (an empty placeholder: nothing is read)
    (repo / "pilot/holdouts/req77frontend2.oracle.json.age").write_bytes(b"")
    _commit(repo, "exam")
    assert stale_exam.split_after_exam(repo, "req-77", "req77frontend2") is None
    split = ls.apply(plain, [_entry()])
    bindings = _bindings(plain)          # part 1 keeps the task; part 2 is new
    bindings[1]["lot_id"] = "SOL-003P1"
    bindings.append({"lot_id": "SOL-003P2", "task_name": "req77frontend5"})
    _write_plan(repo, split, bindings)
    _commit(repo, "split (CP3.4 net)")
    assert stale_exam.split_after_exam(repo, "req-77", "req77frontend2") == "SOL-003P1"
    # the new part never had an exam; another lot is not a part
    assert stale_exam.split_after_exam(repo, "req-77", "req77frontend5") is None
    assert stale_exam.split_after_exam(repo, "req-77", "req77data1") is None
    # retired, then rewritten after the split: never stale again (no loop)
    (repo / "pilot/holdouts/req77frontend2.oracle.json.age").unlink()
    _commit(repo, "E2 retire")
    (repo / "pilot/holdouts/req77frontend2.oracle.json.age").write_bytes(b"")
    _commit(repo, "new exam of part 1")
    assert stale_exam.split_after_exam(repo, "req-77", "req77frontend2") is None


def test_a_split_before_the_exam_never_retires_it(repo):
    split = ls.apply(_doc(), [_entry(append=False)])
    _write_plan(repo, split, _bindings(split))
    _commit(repo, "T7 plan, already split")
    (repo / "pilot/holdouts/req77frontend2.oracle.json.age").write_bytes(b"")
    _commit(repo, "exam of part 1")
    assert stale_exam.split_after_exam(repo, "req-77", "req77frontend2") is None


def test_a_split_retirement_spends_no_rehearsal_budget():
    assert stale_exam.REASON.fullmatch("LOT_SPLIT:SOL-003P1")
    assert stale_exam.SPLIT_REASON_PREFIX == "LOT_SPLIT:"
    source = (HERE / "stale_exam.py").read_text("utf-8")
    assert "(OWNER_REASON_PREFIX, SPLIT_REASON_PREFIX)" in source


def test_policy_c_accepts_the_split_retirement_from_trusted_main():
    source = (ROOT / "pilot/auto_integrate.py").read_text("utf-8")
    i = source.index("def verify_exam_retire")
    body = source[i:source.index("\ndef ", i + 10)]
    assert "split_after_exam(root, request, bound)" in body
    assert body.index("is_stale(root, task, deps)") < body.index("split_after_exam")


# ------------------------------------------------------------ CP3.6 / CP3.4 decisions

@pytest.fixture()
def chain(monkeypatch):
    import chain_lots
    calls = []
    monkeypatch.setattr(chain_lots, "pending_draft", lambda prefix: False)
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: "")
    monkeypatch.setattr(chain_lots, "exam_notice",
                        lambda request, key, reason, number=None: calls.append(("notice", key, reason)))
    monkeypatch.setattr(chain_lots, "publish_context_split",
                        lambda request, binding, completed, head, entry:
                        calls.append(("split", entry["lot_id"])) or {"status": "PLAN_SPLIT_DRAFT"})
    monkeypatch.setattr(chain_lots, "_context_fit_notice",
                        lambda request, binding, lot: calls.append(("shadow", lot["id"])))
    chain_lots.calls = calls
    return chain_lots


def _fit(monkeypatch, mode, result):
    from pilot.orchestrator import context_fit
    monkeypatch.setattr(context_fit, "effective_mode", lambda root, run, cfg=None: mode)
    monkeypatch.setattr(context_fit, "published_split",
                        lambda root, run, lot, binding, completed, prefix="CP36_CONTEXT_FIT": result)


BINDING = {"task_name": "req77frontend2", "lot_id": "SOL-003"}
LOT = _doc()["lots"][1]


def test_cp36_shadow_or_no_context_only_reports(chain, monkeypatch):
    _fit(monkeypatch, "SHADOW", {"verdict": "EXCEEDS", "lines": []})
    assert chain._context_fit_gate("req-77", BINDING, LOT, ({}, "a" * 40)) is None
    _fit(monkeypatch, "ENFORCED", {"verdict": "EXCEEDS", "lines": []})
    assert chain._context_fit_gate("req-77", BINDING, LOT, None) is None
    assert chain.calls == [("shadow", "SOL-003"), ("shadow", "SOL-003")]


def test_cp36_fits_requests_the_exam(chain, monkeypatch):
    _fit(monkeypatch, "ENFORCED", {"verdict": "FITS", "lines": ["CP36_CONTEXT_FIT:..."]})
    assert chain._context_fit_gate("req-77", BINDING, LOT, ({}, "a" * 40)) is None
    _fit(monkeypatch, "ENFORCED", {"verdict": "UNMEASURED", "lines": []})
    assert chain._context_fit_gate("req-77", BINDING, LOT, ({}, "a" * 40)) is None
    assert chain.calls == []


def test_cp36_exceeds_splits_instead_of_requesting_the_exam(chain, monkeypatch):
    _fit(monkeypatch, "ENFORCED", {"verdict": "SPLIT", "entry": _entry(), "lines": []})
    assert chain._context_fit_gate("req-77", BINDING, LOT, ({}, "a" * 40)) == {"status": "PLAN_SPLIT_DRAFT"}
    assert chain.calls == [("split", "SOL-003")]


def test_cp36_insufficient_is_the_owners_decision(chain, monkeypatch):
    _fit(monkeypatch, "ENFORCED", {"verdict": "INSUFFICIENT", "reason": "NO_DIVISIBLE", "lines": []})
    out = chain._context_fit_gate("req-77", BINDING, LOT, ({}, "a" * 40))
    assert out["reason_code"] == "REPARTO_INSUFICIENTE:SOL-003:NO_DIVISIBLE"
    assert chain.calls == [("notice", "LF_CONTEXT_SPLIT:req-77:req77frontend2",
                            "REPARTO_INSUFICIENTE:SOL-003:NO_DIVISIBLE")]


def test_cp36_a_pending_split_draft_is_not_measured_again(chain, monkeypatch):
    monkeypatch.setattr(chain, "pending_draft", lambda prefix: prefix.startswith(
        "lf/native-registration/plan-req77frontend2-"))
    _fit(monkeypatch, "ENFORCED", None)          # never called
    out = chain._context_fit_gate("req-77", BINDING, LOT, ({}, "a" * 40))
    assert out == {"status": "BLOCKED", "reason_code": "PLAN_SPLIT_PENDING", "task": "req77frontend2"}


def test_cp36_a_failed_measure_never_blocks_the_exam(chain, monkeypatch):
    from pilot.orchestrator import context_fit
    monkeypatch.setattr(context_fit, "effective_mode", lambda root, run, cfg=None: "ENFORCED")
    def broken(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(context_fit, "published_split", broken)
    assert chain._context_fit_gate("req-77", BINDING, LOT, ({}, "a" * 40)) is None


def test_cp34_net_only_for_a_context_stop_of_an_enforced_request(chain, monkeypatch):
    _fit(monkeypatch, "ENFORCED", {"verdict": "SPLIT", "entry": _entry(), "lines": []})
    other = "COMMAND_FAILED:prepare_native_lot.py:CP35_BLOCKED:LOTE_CONTEXTO_FALTANTE"
    assert chain.context_net("req-77", BINDING, LOT, {}, "a" * 40, other) is None
    code = "COMMAND_FAILED:prepare_native_lot.py:CP35_BLOCKED:CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES"
    assert chain.context_net("req-77", BINDING, LOT, {}, "a" * 40, code) == {"status": "PLAN_SPLIT_DRAFT"}
    _fit(monkeypatch, "SHADOW", {"verdict": "SPLIT", "entry": _entry(), "lines": []})
    assert chain.context_net("req-77", BINDING, LOT, {}, "a" * 40, code) is None


def test_the_sweep_wires_the_gate_the_net_and_the_split_retirement():
    source = (HERE / "chain_lots.py").read_text("utf-8")
    assert "gate = _context_fit_gate(request, binding, lot," in source
    assert "None if owner_row is not None else split_context" in source
    assert "context_net(request, chosen, lot, completed, head, str(exc))" in source
    assert 'reason="LOT_SPLIT:" + split_part' in source
    # E2 for a split comes after the dependency rule, before any admission
    i = source.index("split_part = split_after_exam(ROOT, request, candidate)")
    assert source.index("if own_exam and is_stale(ROOT, candidate, dependency_tasks)") < i
    assert i < source.index("admission = admit_registration(request, chosen, lot, head,")
