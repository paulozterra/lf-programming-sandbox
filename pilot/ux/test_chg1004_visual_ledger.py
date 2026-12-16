"""CHG-1004: visual requirements with content fingerprints and their ledger."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.ux import derive_spec, t7_stage, ux_request, visual_ledger, visual_spec

FIX = Path(__file__).resolve().parent / "fixtures/synthetic_saly_login"
MAIN = "106fc53827037a749683dc8a2324a5a73aeaf203"   # main once #1402 (cut 3) was integrated
FICHA = "analysis/fixtures/sbx_saly_login"
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "a" * 64,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
FRONT = {"lots": [{"area": "BACKEND"}, {"area": "FRONTEND"}]}
BACK = {"lots": [{"area": "BACKEND"}]}
CFG = ux_request.config()


@pytest.fixture()
def source(tmp_path) -> Path:
    folder = tmp_path / "sbx_saly_login"
    folder.mkdir()
    doc = pinned_repo.read_json(FICHA + "/screen_contract.json", MAIN)
    doc["contract"]["visual"]["prototype"] = dict(BLOCK)
    (folder / "screen_contract.json").write_text(json.dumps(doc), "utf-8")
    load = lambda name: json.loads((FIX / name).read_text("utf-8"))  # noqa: E731
    spec = derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=doc["contract"], fixture="sbx_saly_login", prototype=BLOCK,
                              date="2026-12-16")
    (folder / "visual_spec.json").write_text(json.dumps(spec), "utf-8")
    return folder


def _spec(source):
    return json.loads((source / "visual_spec.json").read_text("utf-8"))


def _registry(fingerprints, area="FRONTEND"):
    return {"entries": [{"area": area, "visual_fingerprints": fingerprints}]}


def test_registry_fingerprints_take_the_latest_frontend_entry():
    registry = {"entries": [
        {"area": "FRONTEND", "visual_fingerprints": {"X-VR-A": "1" * 64, "X-VR-B": "2" * 64}},
        {"area": "BACKEND", "visual_fingerprints": {"X-VR-A": "9" * 64}},
        {"area": "FRONTEND", "visual_fingerprints": {"X-VR-A": "3" * 64, "X-VR-C": "not-a-sha"}},
        {"area": "FRONTEND", "rule_fingerprints": {"R": "4" * 64}}]}
    assert visual_ledger.registry_fingerprints(registry) == {"X-VR-A": "3" * 64, "X-VR-B": "2" * 64}
    assert visual_ledger.registry_fingerprints(None) == {}


def test_plan_reuses_what_did_not_change_and_reprograms_what_changed(source):
    spec = _spec(source)
    reqs = visual_spec.requirements(spec)
    assert reqs and all(r["area"] == "FRONTEND" and r["id"].startswith("REQ-") for r in reqs)
    new = visual_ledger.plan(spec, FRONT, {})
    assert {r["state"] for r in new["requirements"]} == {visual_ledger.LOTE}
    assert {r["decision"] for r in new["requirements"]} == {"BUILD_NEW"}
    assert new["changed"] == sorted(r["requirement_code"] for r in reqs) and new["pending"] == []
    same = {r["requirement_code"]: r["content_sha256"] for r in reqs}
    kept = visual_ledger.plan(spec, BACK, same)
    assert {r["state"] for r in kept["requirements"]} == {visual_ledger.REUSO}
    assert kept["changed"] == [] and kept["pending"] == []
    assert {r["state"] for r in visual_ledger.plan(spec, FRONT, same)["requirements"]} == {
        visual_ledger.LOTE_Y_REUSO}
    moved = dict(same, **{reqs[0]["requirement_code"]: "f" * 64})
    one = visual_ledger.plan(spec, BACK, moved)
    assert one["changed"] == one["pending"] == [reqs[0]["requirement_code"]]
    assert one["requirements"][0]["decision"] == "EXTEND"
    assert one["requirements"][0]["state"] == visual_ledger.SIN_LOTE


def test_a_modify_with_unchanged_visuals_is_behaviour_only(source):
    spec = _spec(source)
    same = {r["requirement_code"]: r["content_sha256"] for r in visual_spec.requirements(spec)}
    quiet = t7_stage.evaluate("req-2020", source, b"modifica SBX-SALY-LOGIN", FRONT, cfg=CFG,
                              registry=_registry(same))
    assert (quiet["outcome"], quiet["reason"]) == ("NOT_APPLICABLE", "SOLO_COMPORTAMIENTO")
    assert quiet["visual_ledger"]["changed"] == []
    changed = t7_stage.evaluate("req-2020", source, b"modifica SBX-SALY-LOGIN", FRONT, cfg=CFG,
                                registry=_registry({}))
    assert (changed["outcome"], changed["reason"]) == ("SATISFIED", "MODIFICA_VISUAL")
    lines = t7_stage.log_lines(changed)
    assert sum(line.startswith("T7_VISUAL_LEDGER:") for line in lines) == len(same)
    assert all(":CUBIERTA:LOTE:BUILD_NEW" in line for line in lines if line.startswith("T7_VISUAL_LEDGER:"))


def test_no_ledger_without_a_valid_spec(source):
    (source / "visual_spec.json").unlink()
    report = t7_stage.evaluate("req-2021", source, b"implementa SBX-SALY-LOGIN", FRONT, cfg=CFG)
    assert "visual_ledger" not in report and report["outcome"] == "REQUIRED"
    broken = copy.deepcopy(_spec_doc := {"schema_version": "SBX_VISUAL_SPEC_V1"})
    (source / "visual_spec.json").write_text(json.dumps(broken), "utf-8")
    report = t7_stage.evaluate("req-2021", source, b"implementa SBX-SALY-LOGIN", FRONT, cfg=CFG)
    assert "visual_ledger" not in report and report["outcome"] == "REQUIRED"
