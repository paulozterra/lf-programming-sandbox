"""CHG-0954 (point 1, D15): new requests pin the technical profile; without it they stop.

Owner decision 13/12/2026. A NEW request (no stored analysis) records the
technical profile it was analysed with (path and sha256) in its reuse receipt,
which the gate-less replays do not regenerate: its analysis.json stays what
PG-06 and the auto-integration content check rebuild (auto_integrate.py is not
touched). A stored receipt keeps what it pinned; a legacy one (no pin) is
replayed byte for byte. Without a current profile a new request stops with
REQUIRES_DECISION:PERFIL_TECNICO_AUSENTE through the same brake and decision
packet as CHG-0949..0951, and R1 resumes it once the profile is corrected.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from analysis.host import technical_profile as tp
from pilot.orchestrator import decision_packet as dp
from pilot.orchestrator import reuse_assessment as ra
from pilot.orchestrator import t7_entry
from pilot.orchestrator import t7_pending_reconcile as r1

ROOT = Path(__file__).resolve().parents[2]
COLAB = ROOT / "analysis/fixtures/sbx_colab_list"
SHA = "a" * 40
PIN = tp.check(ROOT)[0]


def _folder(tmp_path: Path, text: str, slug: str) -> Path:
    folder = tmp_path / "pilot/runs" / slug
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(text + "\n", "utf-8")
    (folder / "request_meta.json").write_text(json.dumps({"issue": int(slug[4:])}), "utf-8")
    return folder


def _no_profile(tmp_path: Path, monkeypatch) -> Path:
    empty = tmp_path / "no-profile"
    (empty / "analysis/profile").mkdir(parents=True)
    monkeypatch.setattr(tp, "ROOT", empty)
    return empty


class Captured(Exception):
    pass


def _process(monkeypatch, tmp_path: Path, folder: Path) -> dict:
    """process() up to the reuse receipt; returns the arguments it was given."""
    seen = {}

    def fake_write(root, slug, package, **kw):
        seen.update(kw)
        raise Captured
    monkeypatch.setattr(t7_entry, "write_assessment", fake_write)
    monkeypatch.setattr(t7_entry, "stored_finding_policy", lambda root, slug: (True, None))
    monkeypatch.setattr(t7_entry, "_registry_notice", lambda root: None)
    monkeypatch.setattr(t7_entry, "_DECISION_GATED", set())
    monkeypatch.setattr(t7_entry, "storage_path", lambda name, root=None, _f=folder: _f.parent)
    monkeypatch.setattr(t7_entry, "resolve", lambda r, raw: ("SBX-COLAB-LIST", COLAB))
    with pytest.raises(Captured):
        t7_entry.process(tmp_path, folder.name, SHA)
    return seen


def test_new_request_pins_the_profile_and_a_replay_keeps_what_was_stored(monkeypatch, tmp_path):
    folder = _folder(tmp_path, "modifica SBX-COLAB-LIST", "req-990054")
    assert _process(monkeypatch, tmp_path, folder)["technical_profile"] == PIN
    assert PIN["sha256"] == hashlib.sha256((ROOT / tp.PATH).read_bytes()).hexdigest()
    assert PIN["path"] == tp.PATH
    # The stored analysis makes the next run a replay (no gate).
    receipt = folder / "reuse_assessment.json"
    receipt.write_text(json.dumps({"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": [],
                                   "technical_profile": PIN}), "utf-8")
    assert _process(monkeypatch, tmp_path, folder)["technical_profile"] == PIN
    # A legacy receipt (admitted before D15) is replayed without a pin.
    receipt.write_text(json.dumps({"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": []}),
                       "utf-8")
    assert _process(monkeypatch, tmp_path, folder)["technical_profile"] is None


def test_a_replay_is_not_stopped_by_a_missing_profile(monkeypatch, tmp_path):
    folder = _folder(tmp_path, "modifica SBX-COLAB-LIST", "req-990055")
    _process(monkeypatch, tmp_path, folder)          # admitted with the profile
    (folder / "reuse_assessment.json").write_text(json.dumps(
        {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": []}), "utf-8")
    _no_profile(tmp_path, monkeypatch)
    assert _process(monkeypatch, tmp_path, folder)["technical_profile"] is None


def test_new_request_without_profile_stops_with_the_packet(monkeypatch, tmp_path, capsys):
    out = tmp_path / "reports"
    monkeypatch.setenv(dp.REPORT_DIR_ENV, str(out))
    _no_profile(tmp_path, monkeypatch)
    folder = _folder(tmp_path, "modifica SBX-COLAB-LIST", "req-990056")
    monkeypatch.setattr(t7_entry, "stored_finding_policy", lambda root, slug: (True, None))
    monkeypatch.setattr(t7_entry, "storage_path", lambda name, root=None, _f=folder: _f.parent)
    monkeypatch.setattr(t7_entry, "resolve", lambda r, raw: ("SBX-COLAB-LIST", COLAB))
    monkeypatch.setattr(t7_entry, "write_assessment", lambda *a, **k: pytest.fail("receipt written"))
    with pytest.raises(t7_entry.EntryBlocked, match=t7_entry.DECISION_BLOCKED):
        t7_entry.process(tmp_path, folder.name, SHA)
    assert sorted(p.name for p in folder.iterdir()) == ["request.md", "request_meta.json"]
    err = capsys.readouterr().err
    assert "T7_DECISION:" + tp.CODE in err
    assert "T7_DECISION_BLOCKING:" + tp.CODE in err
    doc = json.loads((out / f"{folder.name}.json").read_text("utf-8"))
    assert doc["status"] == "REQUIRES_DECISION" and doc["blocking_code"] == tp.CODE
    assert [d["code"] for d in doc["decisions"]] == [tp.CODE]
    block = doc["decisions"][0]
    assert block["reference"] == "perfil:" + tp.PATH
    assert "perfil técnico" in block["resume_condition"] and "SOURCE_PIN" not in block["resume_condition"]
    assert block["risk"] == dp.RISK[tp.CLASSIFICATION]
    assert doc["lots_planned"] == 0 and doc["attempts_spent"] == 0
    assert doc["resume_pin"] != doc["ficha"]["source_pin_sha256"]
    text = dp.body(doc)
    assert dp.marker(folder.name, doc["resume_pin"]) in text and "D15" in text


def test_receipt_bytes_without_pin_are_the_legacy_bytes(monkeypatch, tmp_path):
    (tmp_path / "pilot/registry").mkdir(parents=True)
    (tmp_path / "pilot/registry/implemented.json").write_text(json.dumps(
        {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1", "entries": []}), "utf-8")
    monkeypatch.setattr(ra, "index", lambda root: {})
    monkeypatch.setattr(ra, "assess", lambda *a, **k: {"schema_version": "T7_REUSE_ASSESSMENT_V1",
                                                       "obligations": []})
    legacy = _folder(tmp_path, "x", "req-990057")
    ra.write_assessment(tmp_path, legacy.name, {})
    raw = (legacy / "reuse_assessment.json").read_bytes()
    assert b"technical_profile" not in raw
    assert ra.stored_technical_profile(tmp_path, legacy.name) == (True, None)
    ra.write_assessment(tmp_path, legacy.name, {}, technical_profile=None)   # byte-identical replay
    with pytest.raises(ra.ReuseBlocked):
        ra.write_assessment(tmp_path, legacy.name, {}, technical_profile=PIN)
    new = _folder(tmp_path, "x", "req-990058")
    ra.write_assessment(tmp_path, new.name, {}, technical_profile=PIN)
    assert ra.stored_technical_profile(tmp_path, new.name) == (True, PIN)
    ra.write_assessment(tmp_path, new.name, {}, technical_profile=PIN)
    with pytest.raises(ra.ReuseBlocked):
        ra.write_assessment(tmp_path, new.name, {}, technical_profile=None)
    bad = _folder(tmp_path, "x", "req-990059")
    with pytest.raises(ra.ReuseBlocked, match="PERFIL_TECNICO"):
        ra.write_assessment(tmp_path, bad.name, {}, technical_profile={**PIN, "sha256": "x"})
    assert not (bad / "reuse_assessment.json").exists()
    assert ra.stored_technical_profile(tmp_path, "req-990060") == (False, None)


def test_resume_pin_is_the_ficha_pin_while_the_profile_is_current(monkeypatch, tmp_path):
    ficha = dp.pin_sha256(COLAB)
    assert dp.resume_pin(COLAB) == ficha
    empty = _no_profile(tmp_path, monkeypatch)
    missing = dp.resume_pin(COLAB)
    assert missing != ficha
    (empty / tp.PATH).write_text("{}", "utf-8")
    assert dp.resume_pin(COLAB) not in (ficha, missing)


def _r1(monkeypatch, tmp_path, comment):
    folder = tmp_path / "requests" / "req-990061"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "request.md").write_text("modifica SBX-COLAB-LIST\n", "utf-8")
    monkeypatch.setattr(r1.chain_lots, "api",
                        lambda path: {"labels": [{"name": "lf-request"}, {"name": r1.DECISION_LABEL}]})
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: [comment])
    monkeypatch.setattr("analysis.host.request_catalog.resolve", lambda root, raw: ("SBX-COLAB-LIST", COLAB))
    return folder / "request.md"


def test_r1_waits_without_profile_and_resumes_when_it_is_corrected(monkeypatch, tmp_path):
    real_root = tp.ROOT
    _no_profile(tmp_path, monkeypatch)
    stopped = {"user": {"login": dp.BOT}, "created_at": "2026-12-13T10:00:00Z",
               "body": dp.marker("req-990061", dp.resume_pin(COLAB))}
    request = _r1(monkeypatch, tmp_path, stopped)
    assert r1.decision_resume(ROOT, "req-990061", request, []) == "WAIT"
    monkeypatch.setattr(tp, "ROOT", real_root)          # the profile reaches main
    assert r1.decision_resume(ROOT, "req-990061", request, []) == "RESUME"


def test_packets_before_d15_keep_their_marker(monkeypatch, tmp_path):
    """A ficha packet published before this change carries the ficha pin: with
    the profile current R1 still waits on it (no spurious resume)."""
    old = {"user": {"login": dp.BOT}, "created_at": "2026-12-13T10:00:00Z",
           "body": dp.marker("req-990061", dp.pin_sha256(COLAB))}
    request = _r1(monkeypatch, tmp_path, old)
    assert r1.decision_resume(ROOT, "req-990061", request, []) == "WAIT"
    legacy = {"request": "req-990061", "ficha": {"source_pin_sha256": "b" * 64}, "decisions": []}
    assert dp.identity(legacy) == "b" * 64
