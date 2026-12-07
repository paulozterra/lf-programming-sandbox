"""CHG-0848: the PG-06 atom replay counts migration versions only in the
historical view of source_sha, never in the code checkout running it.

req-1095 sealed a DATA atom V2__sbx_colab_list.sql. Its own DATA lot later
put that migration on main, so a replay run from main counted it and planned
V3 (F1C_BASELINE_ATOM_SOURCE_REPLAY_DRIFT in the H_REPORT of PR #1152).
Every input is read from the fixed commits that sealed each plan; offline.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from pilot.orchestrator import atomize, pg06_baseline

ROOT = Path(__file__).resolve().parents[2]
# request -> fixed main commit that sealed its plan (first-parent add of
# atomized_inputs.json). Every input is read there; the test never follows main.
SEALS = {
    "req-1095": "8d386b543780b749102bcb570158741114e28d1c",
    "req-1005": "626d000788179719b65fd66325d2f32da50c30e6",
    "req-825": "d2181fc17f3f36397c7667bbb1280f905e31735b",
}


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout


def _sealed(request: str):
    seal = SEALS[request]
    prefix = f"pilot/runs/{request}/"
    fixture = json.loads(_git("show", f"{seal}:{prefix}atomized_inputs.json"))
    package = json.loads(_git("show", f"{seal}:{prefix}analysis.json"))
    try:
        ledger = json.loads(_git("show", f"{seal}:{prefix}reuse_assessment.json"))
    except subprocess.CalledProcessError:
        ledger = None
    return seal, fixture, package, ledger, fixture["target_binding"]["base_head_sha"]


def _view(tmp_path: Path, source_sha: str) -> Path:
    view = tmp_path / "view"
    pg06_baseline._historical_source_view(ROOT, source_sha, view)
    return view


def test_req_1095_replays_its_sealed_v2_atoms_without_drift(tmp_path):
    _, fixture, package, ledger, source_sha = _sealed("req-1095")
    paths = [p for a in fixture["atoms"] for p in a.get("paths", [])]
    assert any(p.endswith("/V2__sbx_colab_list.sql") for p in paths)   # the case is real
    replay = pg06_baseline.replay_atomize(ROOT, source_sha, _view(tmp_path, source_sha),
                                          package, "req-1095", ledger)
    assert replay == fixture


def test_without_the_fix_a_checkout_holding_v2_drifts_req_1095_to_v3(tmp_path, monkeypatch):
    """The cause, kept visible and independent of the live checkout: when the
    running checkout holds V2 (main after the req-1095 DATA lot), counting it
    plans V3."""
    checkout = tmp_path / "checkout"
    (checkout / atomize._migrations_root()).mkdir(parents=True)
    (checkout / atomize._migrations_root() / "V2__sbx_colab_list.sql").write_text("", encoding="utf-8")
    monkeypatch.setattr(atomize, "HERE", checkout / "pilot/orchestrator")
    monkeypatch.setattr(sys, "path", list(sys.path))   # _migrations_root() prepends HERE.parents[1]
    _, fixture, package, ledger, source_sha = _sealed("req-1095")
    monkeypatch.setattr(pg06_baseline, "_view_migration_version", lambda module: module._next_version)
    replay = pg06_baseline.replay_atomize(ROOT, source_sha, _view(tmp_path, source_sha),
                                          package, "req-1095", ledger)
    paths = [p for a in replay["atoms"] for p in a.get("paths", [])]
    assert any(p.endswith("/V3__sbx_colab_list.sql") for p in paths) and replay != fixture


@pytest.mark.parametrize("request_id", ["req-1005", "req-825"])
def test_requests_without_migration_atoms_replay_identically(tmp_path, request_id, monkeypatch):
    _, fixture, package, ledger, source_sha = _sealed(request_id)
    assert not any("/db/migration/" in p for a in fixture["atoms"] for p in a.get("paths", []))
    view = _view(tmp_path, source_sha)
    fixed = pg06_baseline.replay_atomize(ROOT, source_sha, view, package, request_id, ledger)
    monkeypatch.setattr(pg06_baseline, "_view_migration_version", lambda module: module._next_version)
    before = pg06_baseline.replay_atomize(ROOT, source_sha, view, package, request_id, ledger)
    assert fixed == before == fixture


def test_the_replay_restores_the_producer_and_counts_only_the_view(tmp_path):
    original = atomize._next_version
    migrations = tmp_path / atomize._migrations_root()
    migrations.mkdir(parents=True)
    for name in ("V1__a.sql", "V4__b.sql", "notes.txt"):
        (migrations / name).write_text("", encoding="utf-8")
    assert pg06_baseline._view_migration_version(atomize)(tmp_path) == 5
    assert pg06_baseline._view_migration_version(atomize)(tmp_path / "empty") == 1
    assert atomize._next_version is original
