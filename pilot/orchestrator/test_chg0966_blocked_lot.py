"""CHG-0966: a blocked lot of a stage BLOCKED request receives no attempts."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot import pinned_repo  # noqa: E402
from pilot.orchestrator import blocked_lot as bl  # noqa: E402

SHA = "a" * 40


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """CHG-0972: the real requests as they were on main at 7e5c611 (req-1323 and
    req-1306 BLOCKED, req-1338 LOTS_PLANNED), never the live tree: closing a
    request legitimately (req-1338, #1361) must not break these tests."""
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", pinned_repo.MAIN_7E5C611)


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def synthetic(tmp_path: Path, state: dict | None) -> Path:
    request = "req-990066"
    _write(tmp_path / "pilot/worker_v08/native_tasks/req990066lot1.json", {"task": "req990066lot1"})
    _write(tmp_path / "pilot/worker_v08/native_tasks/req990066lot2.json", {"task": "req990066lot2"})
    _write(tmp_path / f"pilot/runs/{request}/chain_plan.json", {
        "request_id": request, "bindings": [
            {"lot_id": "SOL-001", "task_name": "req990066lot1",
             "template_path": f"pilot/runs/{request}/templates/req990066lot1.task.json"},
            {"lot_id": "SOL-002", "task_name": "req990066lot2",
             "template_path": f"pilot/runs/{request}/templates/req990066lot2.task.json"}]})
    if state is not None:
        _write(tmp_path / f"pilot/runs/{request}/state.json", dict(state, request_id=request))
    return tmp_path


def test_real_requests_on_main(pinned):
    """req-1323 (owner decision) and req-1306 (attempts exhausted) are BLOCKED on
    main at 7e5c611 with their contract lot; req-1338 is LOTS_PLANNED there."""
    owner = bl.blocked_lot("req1323contrato1", root=pinned)
    assert owner["code"] == "REQUEST_LOT_BLOCKED:OWNER_DECISION_BLOCKED"
    assert owner["request"] == "req-1323" and owner["lot_id"] == "SOL-Cc30c7784b9bd"
    spent = bl.blocked_lot("req1306contrato2", root=pinned)
    assert spent["code"] == "REQUEST_LOT_BLOCKED:CP36_MAX_VERIFIED_ATTEMPTS_EXCEEDED"
    for task in ("req1338backend2", "req1338contrato1"):
        assert bl.blocked_lot(task, root=pinned) is None


@pytest.mark.parametrize("state, lot1, lot2", [
    (None, None, None),
    ({"stage": "LOTS_PLANNED"}, None, None),
    ({"stage": "CHAIN_COMPLETE_CANDIDATE"}, None, None),
    ({"stage": "BLOCKED", "reason_code": "OWNER_DECISION_BLOCKED", "blocked_lot_ids": ["SOL-002"]},
     None, "REQUEST_LOT_BLOCKED:OWNER_DECISION_BLOCKED"),
    ({"stage": "BLOCKED", "reason_code": "OWNER_DECISION_BLOCKED"},
     "REQUEST_LOT_BLOCKED:BLOCKED_LOT_IDS_MISSING", "REQUEST_LOT_BLOCKED:BLOCKED_LOT_IDS_MISSING"),
    ({"stage": "BLOCKED", "reason_code": "bad text <x>", "blocked_lot_ids": ["SOL-001"]},
     "REQUEST_LOT_BLOCKED:UNKNOWN", None),
])
def test_only_the_blocked_lots_of_a_blocked_request_close(tmp_path, state, lot1, lot2):
    root = synthetic(tmp_path, state)
    got = [(bl.blocked_lot(t, root=root) or {}).get("code") for t in ("req990066lot1", "req990066lot2")]
    assert got == [lot1, lot2]


def test_a_symlinked_state_fails_closed(tmp_path):
    root = synthetic(tmp_path, None)
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"stage": "LOTS_PLANNED"}))
    (root / "pilot/runs/req-990066/state.json").symlink_to(target)
    with pytest.raises(bl.BlockedLotError):
        bl.blocked_lot("req990066lot1", root=root)
    assert bl.main(["--control", str(root), "--task", "req990066lot1"]) == 1


def test_an_unknown_task_fails_closed(tmp_path, capsys):
    root = synthetic(tmp_path, None)
    assert bl.main(["--control", str(root), "--task", "req990066lot9"]) == 1
    assert "REQUEST_LOT_BLOCKED_UNRESOLVED" in capsys.readouterr().err


class FakeApi:
    def __init__(self, state="open", comments=()):
        self.state, self.comments, self.posts = state, list(comments), []

    def api(self, method, path, body=None):
        if method == "GET":
            return {"number": 990066, "state": self.state}
        self.posts.append((path, body["body"]))
        self.comments.append({"user": {"login": "github-actions[bot]"}, "body": body["body"]})
        return {}

    def pages(self, path):
        return list(self.comments)


def test_gate_refuses_with_the_explicit_code_and_notifies_once(tmp_path, capsys):
    root = synthetic(tmp_path, {"stage": "BLOCKED", "reason_code": "OWNER_DECISION_BLOCKED",
                                "blocked_lot_ids": ["SOL-001"]})
    api = FakeApi()
    argv = ["--control", str(root), "--task", "req990066lot1", "--sha", SHA, "--notify", "worker"]
    assert bl.main(argv, api=api) == 1
    out = capsys.readouterr()
    assert "REQUEST_LOT_BLOCKED:OWNER_DECISION_BLOCKED" in out.err
    result = json.loads(out.out)
    assert result["charged"] is False and result["notice"] == "LOT_BLOCKED_NOTICE_PUBLISHED"
    assert len(api.posts) == 1
    path, body = api.posts[0]
    assert path == "/issues/990066/comments"
    assert body.startswith(f"<!-- LF_NATIVE_LOT_BLOCKED:worker:req990066lot1:{SHA} -->")
    assert "`REQUEST_LOT_BLOCKED:OWNER_DECISION_BLOCKED`" in body and "sin cobro" in body
    assert bl.main(argv, api=api) == 1
    assert json.loads(capsys.readouterr().out)["notice"] == "LOT_BLOCKED_NOTICE_ALREADY_PUBLISHED"
    assert len(api.posts) == 1
    # the precheck has its own marker
    assert bl.main(argv[:-1] + ["precheck"], api=api) == 1
    assert len(api.posts) == 2 and "La prueba previa no se corrió" in api.posts[1][1]


def test_notice_problems_never_open_the_lot(tmp_path, capsys):
    root = synthetic(tmp_path, {"stage": "BLOCKED", "reason_code": "X", "blocked_lot_ids": ["SOL-001"]})
    argv = ["--control", str(root), "--task", "req990066lot1", "--sha", SHA, "--notify", "worker"]
    closed = FakeApi(state="closed")
    assert bl.main(argv, api=closed) == 1 and not closed.posts
    assert json.loads(capsys.readouterr().out)["notice"] == "LOT_BLOCKED_NOTICE_ISSUE_NOT_OPEN"

    class Broken(FakeApi):
        def api(self, method, path, body=None):
            raise OSError("down")
    assert bl.main(argv, api=Broken()) == 1
    assert json.loads(capsys.readouterr().out)["notice"] == "LOT_BLOCKED_NOTICE_FAILED:OSError"
    assert bl.main(argv[:4] + ["--sha", "x", "--notify", "worker"], api=FakeApi()) == 1


def test_open_lot_passes_without_any_call(tmp_path, capsys):
    root = synthetic(tmp_path, {"stage": "BLOCKED", "reason_code": "X", "blocked_lot_ids": ["SOL-002"]})
    api = FakeApi()
    assert bl.main(["--control", str(root), "--task", "req990066lot1", "--sha", SHA,
                    "--notify", "worker"], api=api) == 0
    assert "REQUEST_LOT_OPEN_VERIFIED" in capsys.readouterr().out and not api.posts


def _steps(name: str) -> list[dict]:
    import yaml
    data = yaml.safe_load((ROOT / ".github/workflows" / name).read_text("utf-8"))
    (job,) = data["jobs"].values()
    return job["steps"]


def _index(steps, prefix):
    return next(i for i, s in enumerate(steps) if str(s.get("name", "")).startswith(prefix))


def test_worker_refuses_before_attempt_accounting_and_before_execution():
    steps = _steps("worker-native.yml")
    gates = [i for i, s in enumerate(steps) if "pilot/orchestrator/blocked_lot.py" in str(s.get("run", ""))]
    assert len(gates) == 2
    assert _index(steps, "Admit live request before native attempt accounting") < gates[0] \
        < _index(steps, "Determine and gate attempt from trusted GitHub history")
    # T49.1 keeps the request recheck adjacent to the Worker step: the lot
    # recheck goes right before it, after the attempt history and the oracle.
    assert _index(steps, "Determine and gate attempt from trusted GitHub history") < gates[1] \
        == _index(steps, "Recheck request lifecycle") - 1
    for i in gates:
        run = steps[i]["run"]
        assert "--notify worker" in run and "--sha" in run and "--control control" in run
        assert "if" not in steps[i] and steps[i].get("continue-on-error") is not True


def test_precheck_refuses_before_running_anything():
    steps = _steps("worker-native-precheck.yml")
    (gate,) = [i for i, s in enumerate(steps) if "pilot/orchestrator/blocked_lot.py" in str(s.get("run", ""))]
    assert _index(steps, "Admit live request") < gate < _index(steps, "Checkout untrusted envelope commit")
    assert "--notify precheck" in steps[gate]["run"]


def test_sweep_recoveries_that_start_attempts_treat_blocked_lots_as_closed(pinned):
    """R1 pending, T20 infra and T23 route start a new Worker attempt: they use
    attempt_task_live; feedback, verdicts and integration replay keep task_live."""
    source = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    body = source.split("def attempt_task_live(task: str) -> bool:", 1)[1].split("\n    def ", 1)[0]
    assert "return attempt_live(task, task_live, request=" in body
    import chain_lots
    # CHG-0972: the real requests as on main at 7e5c611 (fixture ``pinned``)
    assert chain_lots.attempt_live("req1323contrato1", lambda t: True, root=pinned) is False
    assert chain_lots.attempt_live("req1306contrato2", lambda t: True, root=pinned) is False
    assert chain_lots.attempt_live("req1338backend2", lambda t: True, root=pinned) is True
    assert chain_lots.attempt_live("req1338backend2", lambda t: False, root=pinned) is False
    assert chain_lots.attempt_live("nosuchtask", lambda t: True, root=pinned) is False
    # a request that is not BLOCKED resolves no lot (synthetic tasks stay live)
    assert chain_lots.attempt_live("req901backend1", lambda t: True, request="req-901", root=pinned) is True
    assert chain_lots.attempt_live("req1323contrato1", lambda t: True, request="req-1323", root=pinned) is False
    pending = source.split("def pending_task_live(task: str) -> bool:", 1)[1].split("\n    def ", 1)[0]
    assert pending.rstrip().endswith("return attempt_task_live(task)")
    for phase, call in (("T20_NATIVE_INFRA", "retry_native_infra("), ("T23_ROUTE", "recover_route_defects(")):
        block = source.split(f'("{phase}",', 1)[1].split("),\n", 1)[0]
        assert call in block and "allowed_task=attempt_task_live" in block, phase
    assert 'allowed_task=pending_task_live' in source.split('("R1_WORKER_PENDING",', 1)[1].split("),\n", 1)[0]
    for phase in ("T22_FEEDBACK", "S2_VERDICT"):
        assert "attempt_task_live" not in source.split(f'("{phase}",', 1)[1].split("),\n", 1)[0]
