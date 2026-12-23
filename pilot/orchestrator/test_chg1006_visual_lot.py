"""CHG-1006: the screen's visual suite in its FRONTEND lots (ENFORCED only)."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot import pinned_repo  # noqa: E402
from pilot.orchestrator import generate_chain  # noqa: E402
from pilot.orchestrator.worker_template_contract import validate_template_worker  # noqa: E402
from pilot.ux import derive_spec, ux_request, visual_lot, visual_spec, visual_tests  # noqa: E402
from pilot.worker_v08 import playwright_gate as gate  # noqa: E402

MAIN = "106fc53827037a749683dc8a2324a5a73aeaf203"
FIX = ROOT / "pilot/ux/fixtures/synthetic_saly_login"
FICHA = "analysis/fixtures/sbx_saly_login"
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "a" * 64,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
CFG = ux_request.config()
# CHG-1061: ENFORCED names the request date it starts at.
ENFORCED = {**CFG, "mode": "ENFORCED", ux_request.ENFORCED_AFTER: "2026-12-16T00:00:00Z",
            "applies_to_requests_created_after": None}
RUN = "req-1364"   # Saly login, FRONTEND lot, generates offline on main
# CHG-1057: the tree the generator and check_fichas read is pinned to main once
# #1439 (CHG-1054) was integrated, never the live repository: a later suite,
# ficha or asset in main does not change what these tests compare against.
PINNED_TREE = "73758e40a6bd7ed5ef89fab1dd30e5e15c2742a1"


@pytest.fixture(scope="module")
def tree(tmp_path_factory) -> Path:
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "repo", PINNED_TREE, paths=None)


def _spec(contract: dict) -> dict:
    load = lambda name: json.loads((FIX / name).read_text("utf-8"))  # noqa: E731
    return derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=contract, fixture="sbx_saly_login", prototype=BLOCK, date="2026-12-16")


def _png(width: int, height: int, rgb: tuple) -> bytes:
    """A deterministic RGB PNG (CHG-1054: the synthetic background is a real image)."""
    import struct
    import zlib
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


SYNTHETIC_BG = _png(3, 2, (20, 40, 90))   # sha256 c755e65b… in the synthetic annotations


@pytest.fixture()
def repo(tmp_path) -> Path:
    """A minimal root: the ficha with prototype, spec and suite; one request."""
    root = tmp_path / "repo"
    ficha = root / FICHA
    ficha.mkdir(parents=True)
    (ficha / "SOURCE_PIN.json").write_text(json.dumps({"fixture_id": "SBX-SALY-LOGIN"}))
    doc = pinned_repo.read_json(FICHA + "/screen_contract.json", MAIN)
    doc["contract"]["visual"]["prototype"] = dict(BLOCK)
    (ficha / "screen_contract.json").write_text(json.dumps(doc))
    spec = _spec(doc["contract"])
    (ficha / "visual_spec.json").write_text(json.dumps(spec))
    (ficha / "visual_tests.json").write_text(visual_tests.suite_text(visual_tests.generate(spec)))
    # CHG-1053: the asset files the spec declares (the synthetic background's
    # sha256 is that of its placeholder bytes).
    for asset in spec["assets"]:
        target = root / asset["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        if asset["origin"] == "REPO":
            target.write_bytes(pinned_repo.show(asset["path"], MAIN))
        else:
            target.write_bytes(SYNTHETIC_BG)
    run = root / "pilot/runs/req-9"
    run.mkdir(parents=True)
    (run / "request.md").write_text("implementa SBX-SALY-LOGIN\n")
    (run / "request_meta.json").write_text(json.dumps({"date": "2026-12-17T10:00:00Z", "issue": 9}))
    return root


def test_shadow_and_old_requests_change_nothing(repo, tree):
    assert CFG["mode"] == "ENFORCED"                                       # CHG-1061
    assert visual_lot.binding(repo, "req-9") is None                       # created before the committed cut
    assert visual_lot.binding(repo, "req-9", {**ENFORCED, "mode": "SHADOW"}) is None
    old = {**ENFORCED, ux_request.ENFORCED_AFTER: "2026-12-18T00:00:00Z"}
    assert visual_lot.binding(repo, "req-9", old) is None                 # created before the cutoff
    legacy = {**ENFORCED, "applies_to_requests_created_after": "2026-12-18T00:00:00Z"}
    assert visual_lot.binding(repo, "req-9", legacy) is None              # LEGACY: no stage at all
    assert visual_lot.binding(tree, RUN) is None
    # today's generator over the pinned tree: the Saly login FRONTEND template is the stored one
    lots = json.loads((tree / f"pilot/runs/{RUN}/lots.json").read_text("utf-8"))
    out = generate_chain.generate(tree, RUN, lots, persist=False)
    for path, template in out["templates"].items():
        assert template == json.loads((tree / path).read_text("utf-8")), path


def test_enforced_binding_reads_the_ficha_suite(repo):
    bound = visual_lot.binding(repo, "req-9", ENFORCED)
    # CHG-1077: the synthetic spec's open dialog is GATE too (6 more cases).
    assert bound == {"fixture": "sbx_saly_login", "path": FICHA + "/visual_tests.json", "cases": 54}
    suite_file = repo / FICHA / "visual_tests.json"
    cases = gate.load_suite_file(repo, FICHA + "/visual_tests.json")
    assert len(cases) == 54 and all("color_scheme" in c and "viewport" in c for c in cases)
    # a stale suite (spec changed, suite not regenerated) stops planning
    suite_file.write_text(suite_file.read_text("utf-8").replace('"cases"', '"cases" ', 1))
    with pytest.raises(visual_tests.VisualTestsBlocked, match="VISUAL_TESTS_STALE:sbx_saly_login"):
        visual_lot.binding(repo, "req-9", ENFORCED)
    suite_file.unlink()
    assert visual_lot.binding(repo, "req-9", ENFORCED) is None            # no suite yet: T7 pauses earlier
    contract = json.loads((repo / FICHA / "screen_contract.json").read_text())
    contract["contract"]["visual"].pop("prototype")
    (repo / FICHA / "screen_contract.json").write_text(json.dumps(contract))
    assert visual_lot.binding(repo, "req-9", ENFORCED) is None            # no prototype: no stage


def test_enforced_lot_gets_the_suite_as_a_command_and_in_its_visual_material(monkeypatch, tree):
    lots = json.loads((tree / f"pilot/runs/{RUN}/lots.json").read_text("utf-8"))
    before = generate_chain.generate(tree, RUN, lots, persist=False)["templates"]
    suite = FICHA + "/visual_tests.json"
    monkeypatch.setattr(visual_lot, "binding", lambda root, run, cfg=None:
                        {"fixture": "sbx_saly_login", "path": suite, "cases": 48})
    after = generate_chain.generate(tree, RUN, lots, persist=False)["templates"]
    assert set(before) == set(after)
    changed = [p for p in after if after[p] != before[p]]
    assert changed and all("frontend" in p for p in changed)
    for path in changed:
        old, new = before[path]["task_spec"], after[path]["task_spec"]
        # CHG-1061: the suite file is not a context path; its cases travel,
        # compact, in especificacion_visual.json (business_context).
        assert new["context_path_patterns"] == old["context_path_patterns"]
        assert new["acceptance_commands"][:len(old["acceptance_commands"])] == old["acceptance_commands"] \
            or [c for c in new["acceptance_commands"] if c["name"] != visual_lot.COMMAND] == \
            old["acceptance_commands"]
        added = [c for c in new["acceptance_commands"] if c["name"] == visual_lot.COMMAND]
        assert added == [{"name": "frontend-visual-suite",
                          "argv": ["lf-python", "pilot/worker_v08/playwright_gate.py", "--suite-file", suite,
                                   "--mutation-check"],
                          "timeout_seconds": 420, "max_output_bytes": 32000}]
        assert suite in new["objective"] and "tema" in new["objective"]
        assert "especificacion_visual.json" in new["objective"]
        # CHG-1203: a FRONTEND lot with its visual suite gets the visual
        # lots' patch limit (120 000; 60 000 without it).
        assert (old["max_patch_bytes"], new["max_patch_bytes"]) == (60000, 120000)
        for key in set(new) - {"acceptance_commands", "objective", "max_patch_bytes"}:
            assert new[key] == old[key], key
        validate_template_worker(copy.deepcopy(after[path]), "FRONTEND", pending_shas=True)


def test_gate_suite_file_is_only_a_ficha_visual_suite(tmp_path):
    for bad in ("frontend/visible-tests/x.json", "analysis/fixtures/../x/visual_tests.json",
                "analysis/fixtures/sbx/visual_spec.json", "/abs/visual_tests.json", ""):
        with pytest.raises(gate.BrowserBlocked, match="BROWSER_SUITE_INVALID"):
            gate.load_suite_file(tmp_path, bad)
    with pytest.raises(gate.BrowserBlocked, match="BROWSER_SUITE_INVALID"):
        gate.load_suite_file(tmp_path, "analysis/fixtures/sbx/visual_tests.json")      # missing


def test_check_fichas(repo, tree, monkeypatch, tmp_path):
    assert visual_tests.check_fichas(tree) == []                            # pinned main (the live repo: CI step)
    assert visual_tests.check_fichas(repo) == []
    (repo / FICHA / "visual_tests.json").write_text("{}\n")
    assert visual_tests.check_fichas(repo) == ["VISUAL_TESTS_STALE:sbx_saly_login"]
    (repo / FICHA / "visual_tests.json").unlink()
    assert visual_tests.check_fichas(repo) == ["VISUAL_TESTS_MISSING:sbx_saly_login"]
    (repo / FICHA / "visual_tests.json").write_text(visual_tests.suite_text(visual_tests.generate(
        json.loads((repo / FICHA / "visual_spec.json").read_text()))))
    # CHG-1053: a declared asset with other bytes, and a public file no ficha declares.
    bg = repo / "frontend/public/brand/saly/sbx-saly-login-bg.png"
    bg.write_bytes(b"other")
    assert visual_tests.check_fichas(repo) == [
        "VISUAL_ASSET_FILE_SHA256:SBX-SALY-ASSET-LOGIN-BG:sbx_saly_login",
        "VISUAL_ASSET_UNDECLARED_SHA256:frontend/public/brand/saly/sbx-saly-login-bg.png"]
    bg.write_bytes(SYNTHETIC_BG)
    (repo / "frontend/public/brand/saly/sbx-saly-extra.png").write_bytes(b"x")
    assert visual_tests.check_fichas(repo) == ["VISUAL_ASSET_UNDECLARED:frontend/public/brand/saly/sbx-saly-extra.png"]
    (repo / "frontend/public/brand/saly/sbx-saly-extra.png").unlink()
    bg.unlink()
    assert visual_tests.check_fichas(repo) == ["VISUAL_ASSET_FILE_MISSING:SBX-SALY-ASSET-LOGIN-BG:sbx_saly_login"]
    (repo / FICHA / "visual_spec.json").unlink()
    (repo / FICHA / "visual_tests.json").write_text("{}\n")
    assert visual_tests.check_fichas(repo) == ["VISUAL_TESTS_ORPHAN:sbx_saly_login"]
