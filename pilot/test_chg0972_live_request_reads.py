"""CHG-0972 (TEST_BOUND_TO_REPO_STATE): tests read real requests pinned to a
commit; a new live read of request data fails here."""
from __future__ import annotations

import json
import subprocess

import pytest

from pilot import live_request_reads as lr
from pilot import pinned_repo

REAL = frozenset({"req-1338", "req1338backend2", "req-1323"})
API = frozenset({"blocked_lot", "attempt_live"})


def _keys(source: str) -> list[str]:
    return lr.scan_source("t/test_x.py", source, REAL, API)


def test_every_live_read_of_real_request_data_is_a_reviewed_exemption():
    found, exempt = lr.scan(), lr.exemptions()
    new = sorted(set(found) - set(exempt))
    assert not new, ("CHG-0972: these tests read real request data from the live tree; read it "
                     "pinned to a commit with pilot/pinned_repo.py (show/read_json/checkout): "
                     + "; ".join(new))
    stale = sorted(set(exempt) - set(found))
    assert not stale, "CHG-0972: exemptions that no longer match any read: " + "; ".join(stale)
    for key, row in exempt.items():
        assert set(row) == {"key", "reason"} and len(row["reason"]) >= 40, key


@pytest.mark.parametrize("source, key", [
    # CHG-0966 as it was on main: the route function's root defaults to ROOT
    ('bl.blocked_lot("req1338backend2")', "t/test_x.py::F2::blocked_lot(req1338backend2)"),
    ('chain_lots.attempt_live("req1338backend2", lambda t: True)',
     "t/test_x.py::F2::attempt_live(req1338backend2)"),
    # the live root passed explicitly
    ('gate.template_binding(ROOT, "req-1338", "req1338backend2")',
     "t/test_x.py::F2::template_binding(req-1338, req1338backend2)"),
    ('f(x, root=ROOT, request="req-1323")', "t/test_x.py::F2::f(req-1323)"),
    # paths to request data built from the live root (glob or file)
    ('(ROOT / "pilot/runs").glob("req-*/reuse_assessment.json")', "t/test_x.py::F1::pilot/runs"),
    ('(ROOT / "pilot/runs/req-1338/state.json").read_text()', "t/test_x.py::F1::pilot/runs/req-1338/state.json"),
    ('REPO / "pilot/worker_v08/native_tasks/x.json"', "t/test_x.py::F1::pilot/worker_v08/native_tasks/x.json"),
])
def test_the_scan_finds_live_reads(source, key):
    assert _keys(source) == [key]


@pytest.mark.parametrize("source", [
    'bl.blocked_lot("req1338backend2", root=pinned)',
    'chain_lots.attempt_live("req1338backend2", lambda t: True, root=pinned)',
    'gate.template_binding(pinned, "req-1338", "req1338backend2")',
    'pinned_repo.read_json("pilot/runs/req-1338/lots.json", pinned_repo.MAIN_7E5C611)',
    '(tmp_path / "pilot/runs/req-990066/state.json").write_text("{}")',
    'bl.blocked_lot("req990066lot1", root=root)',
    'fr.document("req-1", package)',          # not a real request
    'other("req1338backend2")',               # not a route storage function, no live root
])
def test_the_scan_leaves_pinned_and_synthetic_reads_alone(source):
    assert _keys(source) == []


def test_the_scan_would_have_caught_the_chg0966_tests_on_main():
    old = pinned_repo.show("pilot/orchestrator/test_chg0966_blocked_lot.py", pinned_repo.MAIN_7E5C611)
    keys = lr.scan_source("pilot/orchestrator/test_chg0966_blocked_lot.py", old.decode("utf-8"),
                          lr.real_names(), lr.storage_api())
    assert "pilot/orchestrator/test_chg0966_blocked_lot.py::F2::blocked_lot(req1323contrato1)" in keys
    assert "pilot/orchestrator/test_chg0966_blocked_lot.py::F2::attempt_live(req1338backend2)" in keys


def test_the_route_storage_functions_are_found_in_the_code():
    assert {"blocked_lot", "request_blocked", "lot_closed", "lot_of_task", "attempt_live",
            "request_for_task"} <= lr.storage_api()
    assert {"req-1338", "req1338backend2", "req-1323", "req1323contrato1"} <= lr.real_names()


def test_a_pinned_checkout_is_main_at_7e5c611(tmp_path):
    root = pinned_repo.checkout(tmp_path / "pin")
    sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                         text=True, check=True).stdout.strip()
    assert sha == pinned_repo.MAIN_7E5C611
    state = json.loads((root / "pilot/runs/req-1338/state.json").read_text("utf-8"))
    assert state["stage"] == "LOTS_PLANNED"
    assert state == pinned_repo.read_json("pilot/runs/req-1338/state.json")
    assert not (root / "apps").exists()                    # only the request data
    assert "pilot/runs/req-1338/state.json" in pinned_repo.files("pilot/runs/req-1338")
    assert (pinned_repo.checkout(tmp_path / "full", paths=None) / "apps").is_dir()


@pytest.mark.parametrize("sha", ["7e5c611", "z" * 40, "0" * 40])
def test_a_pin_must_be_a_full_commit_sha(sha):
    with pytest.raises(pinned_repo.PinnedRepoError):
        pinned_repo.show("pilot/runs/req-1338/state.json", sha)
