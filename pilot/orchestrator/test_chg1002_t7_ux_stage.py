"""CHG-1002: the UX stage inside T7, its pause and its notices.

The ficha is read pinned to a main commit (CHG-0972) and copied to a
temporary folder; a prototype block is added there (no ficha on main declares
one yet). Nothing touches GitHub: the notice step runs against a fake API.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator import decision_packet, t7_entry
from pilot.ux import derive_spec, t7_stage, ux_notice, ux_request, visual_spec

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "pilot/ux/fixtures/synthetic_saly_login"
MAIN_106FC53 = "106fc53827037a749683dc8a2324a5a73aeaf203"  # main once #1402 (cut 3) was integrated
FICHA = "analysis/fixtures/sbx_saly_login"
SHA = "a" * 64
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": SHA,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
FRONT = {"lots": [{"area": "BACKEND"}, {"area": "FRONTEND"}]}
BACK = {"lots": [{"area": "BACKEND"}]}
BASE = "c" * 40
# CHG-1061: ENFORCED only for requests created after the committed cut.
NEW = "2026-12-18T09:00:00Z"      # a request created after it
OLD = "2026-12-17T05:50:41Z"      # req-1426's date: in flight, stays SHADOW


CONFIG = ux_request.config()   # the committed one (ENFORCED since CHG-1061), read once


def _cfg(mode="SHADOW"):
    cfg = copy.deepcopy(CONFIG)
    cfg["mode"] = mode
    return cfg


def _source(tmp_path: Path, *, prototype=True, spec=False) -> Path:
    """A copy of the pinned ficha (screen contract and pin), with a prototype."""
    folder = tmp_path / "sbx_saly_login"
    folder.mkdir()
    doc = pinned_repo.read_json(FICHA + "/screen_contract.json", MAIN_106FC53)
    if prototype:
        doc["contract"]["visual"]["prototype"] = dict(BLOCK)
    (folder / "screen_contract.json").write_text(json.dumps(doc), "utf-8")
    pin = pinned_repo.read_json(FICHA + "/SOURCE_PIN.json", MAIN_106FC53)
    (folder / "SOURCE_PIN.json").write_text(json.dumps(pin, sort_keys=True), "utf-8")
    if spec:
        (folder / "visual_spec.json").write_text(json.dumps(_spec(doc["contract"])), "utf-8")
    return folder


def _spec(contract: dict) -> dict:
    load = lambda name: json.loads((FIX / name).read_text("utf-8"))  # noqa: E731
    return derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=contract, fixture="sbx_saly_login", prototype=BLOCK, date="2026-12-16")


@pytest.fixture()
def enforced(monkeypatch):
    monkeypatch.setattr(ux_request, "config", lambda: _cfg("ENFORCED"))


def test_the_visual_class_is_the_same_in_both_modules():
    assert t7_stage.VISUAL_CLASS == decision_packet.VISUAL_CLASS


def test_evaluate_follows_the_plan_areas(tmp_path):
    source = _source(tmp_path)
    required = t7_stage.evaluate("req-2001", source, b"implementa SBX-SALY-LOGIN\n", FRONT, cfg=_cfg())
    assert (required["outcome"], required["reason"], required["gaps"], required["pauses"]) == \
        ("REQUIRED", "IMPLEMENTA_CON_PROTOTIPO", ["VISUAL_SPEC_MISSING"], False)
    assert required["plan_areas"] == ["BACKEND", "FRONTEND"] and required["request_kind"] == "IMPLEMENTA"
    assert required["issue"]["title"] == "UX_REQUEST: sbx_saly_login"
    assert f"`{SHA}`" in required["issue"]["body"]
    # No FRONTEND lot: the stage does not enter; nothing changed, so no notice.
    backend = t7_stage.evaluate("req-2001", source, b"modifica SBX-SALY-LOGIN", BACK, cfg=_cfg("ENFORCED"), request_created_at=NEW)
    assert (backend["outcome"], backend["reason"], backend["notice"], backend["pauses"]) == \
        ("NOT_APPLICABLE", "SIN_AREA_FRONTEND", None, False)
    # Everything reused (no lots): never a stop.
    assert t7_stage.evaluate("req-2001", source, b"modifica SBX-SALY-LOGIN", None,
                             cfg=_cfg("ENFORCED"), request_created_at=NEW)["pauses"] is False
    assert t7_stage.log_lines(required) == ["T7_UX:REQUIRED:IMPLEMENTA_CON_PROTOTIPO:SHADOW",
                                            "T7_UX_GAP:VISUAL_SPEC_MISSING"]


def test_a_complete_spec_satisfies_and_a_moved_prototype_without_front_lot_notices(tmp_path):
    source = _source(tmp_path, spec=True)
    done = t7_stage.evaluate("req-2002", source, b"implementa SBX-SALY-LOGIN", FRONT, cfg=_cfg("ENFORCED"), request_created_at=NEW)
    assert (done["outcome"], done["pauses"], "issue" in done) == ("SATISFIED", False, False)
    assert done["visual_spec_sha256"] == visual_spec.spec_sha256(
        json.loads((source / "visual_spec.json").read_text("utf-8")))
    doc = json.loads((source / "screen_contract.json").read_text("utf-8"))
    doc["contract"]["visual"]["prototype"]["content_sha256"] = "d" * 64
    (source / "screen_contract.json").write_text(json.dumps(doc), "utf-8")
    moved = t7_stage.evaluate("req-2002", source, b"modifica SBX-SALY-LOGIN", BACK, cfg=_cfg("ENFORCED"), request_created_at=NEW)
    assert (moved["outcome"], moved["notice"], moved["pauses"]) == \
        ("NOT_APPLICABLE", ux_request.NOTICE_PROTOTYPE_NOT_BUILT, False)
    assert "T7_UX_AVISO:PROTOTIPO_CAMBIO_SIN_LOTE_FRONTEND" in t7_stage.log_lines(moved)
    stale = t7_stage.evaluate("req-2002", source, b"modifica SBX-SALY-LOGIN", FRONT, cfg=_cfg("ENFORCED"), request_created_at=NEW)
    assert (stale["outcome"], stale["reason"], stale["pauses"]) == ("REQUIRED", "PROTOTIPO_CAMBIO", True)


def test_every_ficha_on_main_is_not_applicable(tmp_path):
    """Rule 8: no ficha declares a prototype, so T7 goes on as before."""
    seen = 0
    for path in pinned_repo.files("analysis/fixtures/", MAIN_106FC53):
        if not path.endswith("/screen_contract.json"):
            continue
        folder = tmp_path / str(seen)
        folder.mkdir()
        (folder / "screen_contract.json").write_text(
            json.dumps(pinned_repo.read_json(path, MAIN_106FC53)), "utf-8")
        report = t7_stage.evaluate("req-2003", folder, b"implementa X", FRONT, cfg=_cfg("ENFORCED"), request_created_at=NEW)
        assert (report["outcome"], report["reason"], report["pauses"], report["notice"]) == \
            ("NOT_APPLICABLE", "PANTALLA_SIN_PROTOTIPO", False, None), path
        seen += 1
    assert seen >= 4


def _stage(tmp_path, monkeypatch, source, lots, raw=b"implementa SBX-SALY-LOGIN", created=NEW):
    folder = tmp_path / "req-2004"
    folder.mkdir(exist_ok=True)
    # CHG-1061: T7 reads the request's date from its request_meta.json.
    from pilot.config.project_config import storage_path
    meta = storage_path("requests_root", root=tmp_path) / "req-2004" / "request_meta.json"
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text(json.dumps({"date": created}), "utf-8")
    monkeypatch.setenv(t7_stage.REPORT_DIR_ENV, str(tmp_path / "ux"))
    monkeypatch.setenv(decision_packet.REPORT_DIR_ENV, str(tmp_path / "packets"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (folder / "lots.json").write_text("{}", "utf-8")   # written by this run
    package = {"research_stop": {"blocking_code": None}, "request_context": {"target_ref": "SBX-SALY-LOGIN"}}
    t7_entry._visual_stage(folder, "req-2004", "SBX-SALY-LOGIN", package, lots, raw, source=source,
                           root=tmp_path, base_sha=BASE, entries_before=set())
    return folder


def test_shadow_reports_and_never_changes_t7(tmp_path, monkeypatch, capsys):
    # The committed config is ENFORCED; a request created before its cut
    # (in flight, CHG-1061) keeps the SHADOW stage exactly as before.
    folder = _stage(tmp_path, monkeypatch, _source(tmp_path), FRONT, created=OLD)
    assert (folder / "lots.json").exists()
    assert not (tmp_path / "packets").exists()
    report = json.loads((tmp_path / "ux/req-2004.json").read_text("utf-8"))
    assert (report["outcome"], report["mode"], report["pauses"]) == ("REQUIRED", "SHADOW", False)
    assert "T7_UX:REQUIRED:IMPLEMENTA_CON_PROTOTIPO:SHADOW" in capsys.readouterr().err


def test_enforced_stops_with_the_packet_and_resumes_on_the_new_ficha_pin(tmp_path, monkeypatch, enforced):
    source = _source(tmp_path)
    with pytest.raises(t7_entry.EntryBlocked, match=t7_entry.DECISION_BLOCKED):
        _stage(tmp_path, monkeypatch, source, FRONT)
    assert not (tmp_path / "req-2004/lots.json").exists()      # what this run wrote is removed
    packet = json.loads(next((tmp_path / "packets").glob("*.json")).read_text("utf-8"))
    (block,) = packet["decisions"]
    assert block["classification"] == decision_packet.VISUAL_CLASS
    assert block["code"] == "REQUIRES_DECISION:SBX-SALY-LOGIN:VISUAL_SPEC#ETAPA_UX"
    assert "visual_spec.json" in block["resume_condition"] and "SOURCE_PIN" not in block["resume_condition"]
    assert block["risk"] == decision_packet.RISK[decision_packet.VISUAL_CLASS]
    # CHG-1053: the UX routine's PR adds visual_spec.json and never touches
    # SOURCE_PIN.json; the ficha pin covers the spec, so
    # t7_pending_reconcile.decision_resume sees a different pin and resumes.
    assert packet["resume_pin"] == decision_packet.resume_pin(source)
    pin_bytes = (source / "SOURCE_PIN.json").read_bytes()
    assert decision_packet.pin_sha256(source) == hashlib.sha256(pin_bytes).hexdigest()   # no spec: as before
    (source / "visual_spec.json").write_text(json.dumps(_spec(json.loads(
        (source / "screen_contract.json").read_text("utf-8"))["contract"])), "utf-8")
    assert (source / "SOURCE_PIN.json").read_bytes() == pin_bytes
    assert decision_packet.resume_pin(source) != packet["resume_pin"]
    assert "etapa UX" in decision_packet.body(packet)


def test_enforced_with_a_complete_spec_or_without_front_lot_goes_on(tmp_path, monkeypatch, enforced):
    folder = _stage(tmp_path, monkeypatch, _source(tmp_path, spec=True), FRONT)
    assert (folder / "lots.json").exists()
    (tmp_path / "other").mkdir()
    folder = _stage(tmp_path, monkeypatch, _source(tmp_path / "other"), BACK)
    assert (folder / "lots.json").exists()


def test_a_failing_stage_warns_in_shadow_and_blocks_when_enforced(tmp_path, monkeypatch, capsys):
    broken = tmp_path / "broken"
    broken.mkdir()
    _stage(tmp_path, monkeypatch, broken, FRONT, created=OLD)
    assert "T7_UX:ETAPA_UX_NO_DISPONIBLE:FileNotFoundError" in capsys.readouterr().err
    monkeypatch.setattr(ux_request, "config", lambda: _cfg("ENFORCED"))
    with pytest.raises(t7_entry.EntryBlocked, match="ETAPA_UX_INDETERMINADA"):
        _stage(tmp_path, monkeypatch, broken, FRONT)


class FakeGitHub:
    def __init__(self, issue_labels=("lf-request",)):
        self.issues = {2005: {"number": 2005, "state": "open", "labels": [{"name": n} for n in issue_labels]}}
        self.comments: dict[int, list] = {}
        self.calls = []

    def __call__(self, args, payload=None):
        self.calls.append((tuple(args), payload))
        path = args[-1]
        if args[:2] == ["-X", "POST"] and path.endswith("/issues"):
            number = 3000 + len(self.issues)
            self.issues[number] = {"number": number, "state": "open", "title": payload["title"],
                                   "labels": [{"name": n} for n in payload["labels"]],
                                   "user": {"login": ux_notice.BOT}}
            return {"number": number}
        if args[:2] == ["-X", "POST"] and path.endswith("/comments"):
            number = int(path.split("/")[-2])
            self.comments.setdefault(number, []).append({"body": payload["body"],
                                                         "user": {"login": ux_notice.BOT}})
            return {}
        if "/comments?" in path:
            return [self.comments.get(int(path.split("/")[-2].split("?")[0]), [])]
        if "issues?state=open" in path:
            return [[x for x in self.issues.values() if x.get("title")]]
        return self.issues[int(path.rsplit("/", 1)[-1])]


def _notice_root(tmp_path: Path) -> Path:
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=tmp_path) / "req-2005"
    folder.mkdir(parents=True)
    (folder / "request_meta.json").write_text(json.dumps({"issue": 2005}), "utf-8")
    return tmp_path


def _report(tmp_path, report) -> Path:
    path = tmp_path / "reports/req-2005.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report), "utf-8")
    return path


def test_notice_opens_one_ux_request_per_ficha_and_links_it_once(tmp_path):
    root = _notice_root(tmp_path)
    report = t7_stage.evaluate("req-2005", _source(tmp_path), b"implementa SBX-SALY-LOGIN", FRONT, cfg=_cfg())
    path = _report(tmp_path, report)
    gh = FakeGitHub()
    assert ux_notice.notify(root, path, "o/r", gh) == "UX_NOTICE_REQUEST_OPENED"
    assert ux_notice.notify(root, path, "o/r", gh) == "UX_NOTICE_REQUEST_ALREADY_OPEN"
    created = [p for a, p in gh.calls if a[:2] == ("-X", "POST") and a[-1].endswith("/issues")]
    assert len(created) == 1 and created[0]["labels"] == ["ux-request"]
    assert len(gh.comments[2005]) == 1 and "UX_REQUEST" not in gh.comments[2005][0]["body"].split("\n")[0]
    assert "modo sombra" in gh.comments[2005][0]["body"]


def test_notice_posts_the_prototype_notice_once_and_ignores_the_rest(tmp_path):
    root = _notice_root(tmp_path)
    source = _source(tmp_path, spec=True)
    doc = json.loads((source / "screen_contract.json").read_text("utf-8"))
    doc["contract"]["visual"]["prototype"]["content_sha256"] = "d" * 64
    (source / "screen_contract.json").write_text(json.dumps(doc), "utf-8")
    path = _report(tmp_path, t7_stage.evaluate("req-2005", source, b"modifica X", BACK, cfg=_cfg()))
    gh = FakeGitHub()
    assert ux_notice.notify(root, path, "o/r", gh) == "UX_NOTICE_POSTED"
    assert ux_notice.notify(root, path, "o/r", gh) == "UX_NOTICE_ALREADY_POSTED"
    assert "el prototipo cambió y este pedido no lo implementa" in gh.comments[2005][0]["body"]
    closed = FakeGitHub(issue_labels=())
    assert ux_notice.notify(root, path, "o/r", closed) == "UX_NOTICE_ISSUE_NOT_OPEN"
    quiet = _report(tmp_path, t7_stage.evaluate("req-2005", source, b"modifica X", None, cfg=_cfg()) | {
        "notice": None})
    assert ux_notice.notify(root, quiet, "o/r", FakeGitHub()) == "UX_NOTICE_NOTHING_TO_PUBLISH"
    assert ux_notice.notify(root, _report(tmp_path, {"request": "req-2005"}), "o/r", gh) == \
        "UX_NOTICE_REPORT_INVALID"


def test_chg1061_the_committed_stage_is_enforced_only_after_its_cut(tmp_path, monkeypatch, capsys):
    """Owner decision 17/12/2026: mandatory from the Home request on; req-1426
    (created before the cut) and every older request stay SHADOW."""
    assert (CONFIG["mode"], CONFIG[ux_request.ENFORCED_AFTER]) == ("ENFORCED", "2026-12-17T17:00:00Z")
    assert CONFIG["applies_to_requests_created_after"] is None
    mode = lambda created: ux_request.effective_mode(CONFIG, created)  # noqa: E731
    assert [mode(OLD), mode("2026-12-17T17:00:00Z"), mode(NEW), mode(None), mode("ayer")] == \
        ["SHADOW", "SHADOW", "ENFORCED", "SHADOW", "SHADOW"]
    # The committed config, unpatched: a new request waits for its spec.
    with pytest.raises(t7_entry.EntryBlocked, match=t7_entry.DECISION_BLOCKED):
        _stage(tmp_path, monkeypatch, _source(tmp_path), FRONT)
    assert "T7_UX_PAUSA:" + t7_stage.VISUAL_CLASS in capsys.readouterr().err
    with pytest.raises(ux_request.UxBlocked, match="UX_STAGE_CONFIG_INVALID"):
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({**CONFIG, ux_request.ENFORCED_AFTER: None}), "utf-8")
        ux_request.config(bad)
