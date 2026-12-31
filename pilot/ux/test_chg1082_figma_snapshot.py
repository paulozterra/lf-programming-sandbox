"""CHG-1082: a Figma design taken through the browser (owner decisions of
28/12/2026: no paid Figma plan, so PNG exports, no API) becomes a pinned,
encrypted snapshot next to the HTML prototype, which does not change.

Everything here is synthetic: PNG made in the test, a throwaway key in
tmp_path, a fake repository root. No Figma file and no network."""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pilot.ux import figma_snapshot as fs  # noqa: E402
from pilot.ux import prototype_store as ps  # noqa: E402

STAGE = {"viewports": [{"code": "DESKTOP", "width": 40, "height": 20},
                       {"code": "MOBILE", "width": 12, "height": 18}],
         "themes": ["LIGHT", "DARK"]}


def _png(width: int, height: int, rgb=(8, 22, 49)) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (fs.PNG_MAGIC + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def _exports(tmp_path: Path, sizes=None) -> tuple[dict, Path]:
    sizes = sizes or {"Login Desktop.png": (40, 30), "Login Desktop Dark.png": (40, 20),
                      "Login Mobile.png": (12, 40), "Error modal.png": (40, 20)}
    folder = tmp_path / "exports"
    folder.mkdir(parents=True)
    for name, (w, h) in sizes.items():
        (folder / name).write_bytes(_png(w, h))
    export_map = {"map": fs.EXPORT_MAP, "scale": 1, "version": {"label": "Entrega 1", "date": "2026-12-28"},
                  "frames": [{"viewport": "DESKTOP", "theme": "LIGHT", "state": "DEFAULT", "file": "Login Desktop.png"},
                             {"viewport": "DESKTOP", "theme": "DARK", "state": "DEFAULT",
                              "file": "Login Desktop Dark.png"},
                             {"viewport": "MOBILE", "theme": "LIGHT", "state": "DEFAULT", "file": "Login Mobile.png"},
                             {"viewport": "DESKTOP", "theme": "LIGHT", "state": "OPEN", "variant": "ERROR_DIALOG",
                              "file": "Error modal.png"}]}
    return export_map, folder


def _snapshot(tmp_path: Path) -> Path:
    export_map, exports = _exports(tmp_path)
    out = tmp_path / "snapshot"
    fs.build(export_map, exports, out, tmp_path / "repo", STAGE)
    return out


def test_build_writes_only_tool_names_and_checks_clean(tmp_path):
    out = _snapshot(tmp_path)
    manifest = json.loads((out / fs.MANIFEST).read_text("utf-8"))
    assert [f["name"] for f in manifest["frames"]] == ["DESKTOP-LIGHT-DEFAULT", "DESKTOP-DARK-DEFAULT",
                                                       "MOBILE-LIGHT-DEFAULT", "DESKTOP-LIGHT-OPEN-ERROR_DIALOG"]
    assert sorted(p.name for p in (out / "frames").iterdir()) == sorted(f["name"] + ".png" for f in manifest["frames"])
    text = (out / fs.MANIFEST).read_text("utf-8")
    assert "Login" not in text and "modal" not in text   # the export (layer) names never enter the snapshot
    assert manifest["method"] == "BROWSER_EXPORT" and manifest["version"] == {"label": "Entrega 1",
                                                                               "date": "2026-12-28"}
    assert fs.check(out, STAGE) == []
    assert fs.snapshot_texts(out) == ["Entrega 1"]


@pytest.mark.parametrize("change, code", [
    (lambda m: m.update(map="X"), "FIGMA_EXPORT_MAP_INVALID"),
    (lambda m: m.update(scale=3), "FIGMA_SCALE_INVALID"),
    (lambda m: m["version"].update(date="28/12/2026"), "FIGMA_VERSION_INVALID"),
    (lambda m: m["frames"][0].update(viewport="TABLET"), "FIGMA_FRAME_OUTSIDE_STAGE:TABLET-LIGHT-DEFAULT"),
    (lambda m: m["frames"][0].update(theme="light"), "FIGMA_FRAME_CODE_INVALID"),
    (lambda m: m["frames"][1].update(theme="LIGHT"), "FIGMA_FRAME_DUPLICATE"),
    (lambda m: (m["frames"][3].pop("variant"), m["frames"][3].update(state="DEFAULT")), "FIGMA_FRAME_DUPLICATE"),
    (lambda m: m.update(frames=m["frames"][3:]), "FIGMA_DEFAULT_FRAME_MISSING"),
    (lambda m: m["frames"][0].update(file="../x.png"), "FIGMA_EXPORT_FILE_INVALID"),
    (lambda m: m["frames"][0].update(file=m["frames"][1]["file"]), "FIGMA_EXPORT_FILE_INVALID"),
])
def test_export_map_is_refused_when_wrong(tmp_path, change, code):
    export_map, _ = _exports(tmp_path)
    change(export_map)
    assert fs.map_problems(export_map, STAGE)[0] == code


@pytest.mark.parametrize("name, size, code", [
    ("Login Desktop.png", (41, 30), "FIGMA_FRAME_SIZE_MISMATCH:DESKTOP-LIGHT-DEFAULT"),   # not the screen width
    ("Login Mobile.png", (12, 17), "FIGMA_FRAME_SIZE_MISMATCH:MOBILE-LIGHT-DEFAULT"),     # shorter than the screen
])
def test_frames_must_measure_the_screen_size(tmp_path, name, size, code):
    export_map, exports = _exports(tmp_path)
    (exports / name).write_bytes(_png(*size))
    with pytest.raises(fs.FigmaBlocked, match=code):
        fs.build(export_map, exports, tmp_path / "snapshot", tmp_path / "repo", STAGE)


def test_build_refuses_bad_inputs_and_places(tmp_path):
    export_map, exports = _exports(tmp_path)
    (exports / "Login Mobile.png").write_bytes(b"<svg/>")
    with pytest.raises(fs.FigmaBlocked, match="FIGMA_FRAME_NOT_PNG:MOBILE-LIGHT-DEFAULT"):
        fs.build(export_map, exports, tmp_path / "a", tmp_path / "repo", STAGE)
    (exports / "Login Mobile.png").unlink()
    with pytest.raises(fs.FigmaBlocked, match="FIGMA_EXPORT_FILE_MISSING:MOBILE-LIGHT-DEFAULT"):
        fs.build(export_map, exports, tmp_path / "b", tmp_path / "repo", STAGE)
    with pytest.raises(fs.FigmaBlocked, match="FIGMA_SNAPSHOT_INSIDE_REPOSITORY"):
        fs.build(export_map, exports, tmp_path / "c", tmp_path, STAGE)        # out inside the repository
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "x").write_text("x")
    with pytest.raises(fs.FigmaBlocked, match="FIGMA_SNAPSHOT_TARGET_NOT_EMPTY"):
        fs.build(export_map, exports, busy, tmp_path / "repo", STAGE)


def test_check_refuses_a_changed_snapshot(tmp_path):
    out = _snapshot(tmp_path)
    (out / "notes.txt").write_text("x")
    assert fs.check(out, STAGE) == ["FIGMA_SNAPSHOT_UNEXPECTED_FILE"]
    (out / "notes.txt").unlink()
    (out / "frames/MOBILE-LIGHT-DEFAULT.png").write_bytes(_png(12, 40, (255, 255, 255)))
    assert fs.check(out, STAGE) == ["FIGMA_SNAPSHOT_FRAME_SHA_MISMATCH:MOBILE-LIGHT-DEFAULT"]
    (out / "frames/MOBILE-LIGHT-DEFAULT.png").unlink()
    assert fs.check(out, STAGE) == ["FIGMA_SNAPSHOT_FILE_MISSING:MOBILE-LIGHT-DEFAULT"]
    (out / fs.MANIFEST).write_text("{}")
    assert fs.check(out, STAGE) == ["FIGMA_SNAPSHOT_MANIFEST_INVALID"]


def test_html_prototypes_are_packed_and_hashed_as_before(tmp_path):
    """Rule 8: the default bundle still requires index.html, and a Figma
    snapshot is never accepted as an HTML prototype (nor the reverse)."""
    html = tmp_path / "html"
    html.mkdir()
    (html / "index.html").write_text("<p>x</p>")
    before = hashlib.sha256(b"index.html\0" + hashlib.sha256(b"<p>x</p>").hexdigest().encode() + b"\n").hexdigest()
    assert ps.content_sha256(html) == before == ps.content_sha256(html, ps.BUNDLE)
    assert ps.pack(html) == ps.pack(html, ps.BUNDLE)
    snapshot = _snapshot(tmp_path)
    with pytest.raises(ps.PrototypeBlocked, match="PROTOTYPE_BUNDLE_INVALID"):
        ps.tree_files(snapshot)
    with pytest.raises(ps.PrototypeBlocked, match="PROTOTYPE_BUNDLE_INVALID"):
        ps.tree_files(html, ps.FIGMA_BUNDLE)
    with pytest.raises(ps.PrototypeBlocked, match="PROTOTYPE_BUNDLE_UNKNOWN"):
        ps.tree_files(html, "SBX_OTHER")


def _store(tmp_path: Path, block: dict | None = None) -> Path:
    root = tmp_path / "repo"
    (root / "pilot/prototypes").mkdir(parents=True)
    (root / "analysis/fixtures/sbx_demo").mkdir(parents=True)
    if block is not None:
        (root / "analysis/fixtures/sbx_demo/screen_contract.json").write_text(
            json.dumps({"contract": {"visual": {"prototype": block}}}))
    return root


def test_verify_accepts_both_bundles_and_nothing_else(tmp_path):
    payload = b"age-encryption.org/v1\n-> mlkem768x25519 AAAA\nBBBB\n--- CCCC\n\x00x"
    for bundle, expected in ((ps.BUNDLE, []), (ps.FIGMA_BUNDLE, []), ("SBX_OTHER", ["PROTOTYPE_BLOCK_INVALID:sbx_demo",
                                                                                   "PROTOTYPE_UNREFERENCED:" + ps.ref_for("sbx_demo")])):
        block = {"ref": ps.ref_for("sbx_demo"), "content_sha256": "1" * 64,
                 "ciphertext_sha256": hashlib.sha256(payload).hexdigest(), "bundle": bundle}
        root = _store(tmp_path / bundle, block)
        (root / block["ref"]).write_bytes(payload)
        assert ps.verify(root) == expected, bundle


def _age_ready() -> bool:
    if not shutil.which("age") or not shutil.which("age-keygen"):
        return False
    keygen = subprocess.run(["age-keygen", "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
    if tuple(int(x) for x in (keygen.split("-")[0].split(".") + ["0", "0"])[:2] if x.isdigit()) < (1, 3):
        return False   # -pq needs age-keygen >= 1.3
    try:
        ps.require_age()
    except ps.PrototypeBlocked:
        return False
    return True


@pytest.mark.skipif(not _age_ready(), reason="needs age >= 1.3 (the CI step installs the pinned one)")
def test_register_and_decrypt_a_figma_snapshot(tmp_path, monkeypatch):
    key = tmp_path / "throwaway.key"
    done = subprocess.run(["age-keygen", "-pq", "-o", str(key)], capture_output=True, text=True, check=True)
    pub = [line.split(": ", 1)[1] for line in (done.stderr + key.read_text()).splitlines()
           if line.startswith(("Public key: ", "# public key: "))][0]
    root = _store(tmp_path)
    (root / ps.RECIPIENT).write_text(pub + "\n")
    monkeypatch.setattr(fs, "_stage", lambda stage=None: {"viewports": {v["code"]: v for v in STAGE["viewports"]},
                                                          "themes": set(STAGE["themes"])})
    snapshot = _snapshot(tmp_path)
    block = ps.register(snapshot, "sbx_demo", root=root, bundle=ps.FIGMA_BUNDLE)
    assert block["bundle"] == ps.FIGMA_BUNDLE and block["ref"] == ps.ref_for("sbx_demo")
    (root / "analysis/fixtures/sbx_demo/screen_contract.json").write_text(
        json.dumps({"contract": {"visual": {"prototype": block}}}))
    assert ps.verify(root) == []
    clear = ps.decrypt(block["ref"], tmp_path / "clear", root=root, identity=key,
                       expected_content_sha256=block["content_sha256"], bundle=ps.FIGMA_BUNDLE)
    assert fs.check(clear, STAGE) == []
    assert ps.content_sha256(clear, ps.FIGMA_BUNDLE) == block["content_sha256"]
    (snapshot / "frames/MOBILE-LIGHT-DEFAULT.png").write_bytes(_png(12, 40, (1, 2, 3)))
    with pytest.raises(ps.PrototypeBlocked, match="FIGMA_SNAPSHOT_FRAME_SHA_MISMATCH"):
        ps.register(snapshot, "sbx_demo", root=root, bundle=ps.FIGMA_BUNDLE)   # a broken snapshot never registers


def test_review_crop_compares_with_a_capture_of_the_screen():
    pytest.importorskip("PIL.Image")
    from pilot.ux import ux_review
    viewport = STAGE["viewports"][0]
    frame = _png(40, 30)                                           # a taller frame (scrolling page)
    capture_same, capture_other = _png(40, 20), _png(40, 20, (255, 255, 255))
    top = fs.review_crop(frame, viewport)
    assert fs.png_size(top) == (40, 20)
    assert ux_review.capture_diff(top, capture_same) == 0.0
    assert ux_review.capture_diff(top, capture_other) == 1.0
    assert fs.png_size(fs.review_crop(_png(80, 40), viewport, scale=2)) == (40, 20)
    with pytest.raises(fs.FigmaBlocked, match="FIGMA_FRAME_SIZE_MISMATCH"):
        fs.review_crop(_png(39, 30), viewport)


# --- the spec from the ficha's values (owner decision 31/12/2026) -------------------------------

PIN = "e5bac29279c43371aedcedc4efcb2137b41c6b9a"   # main when this was written (CHG-0972: fichas are read pinned, never live)


def _home_contract(bundle: str) -> dict:
    from pilot import pinned_repo
    contract = json.loads(pinned_repo.show("analysis/fixtures/sbx_saly_home/screen_contract.json", PIN))["contract"]
    contract["visual"]["prototype"]["bundle"] = bundle
    return contract


def _home_spec(contract: dict) -> dict:
    from pilot.ux import ficha_spec, ux_request
    cfg = ux_request.config()
    return ficha_spec.derive(contract, "sbx_saly_home", "2026-12-31", cfg["viewports"], cfg["themes"])


def test_css_color_matches_the_browser_format():
    from pilot.ux import ficha_spec
    assert ficha_spec.css_color("#008200") == "rgb(0, 130, 0)"
    assert ficha_spec.css_color("#081631FF") == "rgb(8, 22, 49)"
    assert ficha_spec.css_color("#08163173") == "rgba(8, 22, 49, 0.451)"
    assert ficha_spec.css_color("red") is None and ficha_spec.css_color(None) is None


def test_a_real_ficha_gives_a_complete_spec_for_a_figma_snapshot():
    from pilot.ux import visual_spec, visual_tests
    contract = _home_contract(ps.FIGMA_BUNDLE)
    spec = _home_spec(contract)
    assert spec["derived"]["source"] == "FICHA_TOKENS"
    assert visual_spec.validate(spec) == [] and visual_spec.completeness(spec, contract) == []
    assert {c["kind"] for c in spec["criteria"]} == {"CSS", "FONT"}           # no boxes: the ficha has none
    assert {c["check"] for c in spec["criteria"]} == {"GATE"}
    assert {(c["viewport"], c["theme"]) for c in spec["criteria"]} == {
        (v, t) for v in ("DESKTOP", "TABLET", "MOBILE") for t in ("LIGHT", "DARK")}
    cta = [e["code"] for e in contract["context"]["elements"] if e.get("component_token") == "saly_cta_primary"]
    bg = {c["theme"]: c["expected"] for c in spec["criteria"]
          if c["element"] == cta[0] and c["property"] == "background-color" and c["viewport"] == "DESKTOP"}
    assert bg["LIGHT"] == "rgb(0, 130, 0)"                                    # saly_cta #008200, from the ficha
    assert len(visual_tests.generate(spec)["cases"]) > 0


def test_the_ficha_route_is_only_for_figma_snapshots_and_checks_every_token():
    from pilot.ux import ficha_spec, visual_spec
    with pytest.raises(ficha_spec.FichaSpecBlocked, match="FICHA_SPEC_ONLY_FOR_FIGMA_SNAPSHOT"):
        _home_spec(_home_contract(ps.BUNDLE))
    contract = _home_contract(ps.FIGMA_BUNDLE)
    spec = _home_spec(contract)
    assert visual_spec.completeness(spec, _home_contract(ps.BUNDLE)) == ["VISUAL_SPEC_SOURCE_NOT_ALLOWED"]
    first = spec["criteria"][0]["element"]
    spec["criteria"] = [c for c in spec["criteria"] if c["element"] != first]
    assert visual_spec.completeness(spec, contract) == ["VISUAL_SPEC_TOKEN_UNCHECKED:" + first]
    spec["derived"]["source"] = "OTHER"
    assert visual_spec.validate(spec)
