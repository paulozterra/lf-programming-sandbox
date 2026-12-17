"""CHG-1054: a prototype image is compared with the repository's assets by
content before it is extracted (owner decision 17/12/2026, #1430).

The real case: the first run of the UX routine declared as a new asset a
mask that was ``sbx-saly-logo-light.png`` (686 x 430) centred with a
transparent margin on a 1600 x 600 canvas. Here that image is rebuilt from
the repository's own logo (no prototype is read)."""
from __future__ import annotations

import copy
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

Image = pytest.importorskip("PIL.Image")   # the CI step pins Pillow (CHG-1054)

from pilot import pinned_repo  # noqa: E402
from pilot.ux import asset_match, derive_spec, visual_spec, visual_tests  # noqa: E402

LIGHT = "frontend/public/brand/saly/sbx-saly-logo-light.png"
FICHA = "analysis/fixtures/sbx_saly_login"
FIX = ROOT / "pilot/ux/fixtures/synthetic_saly_login"
# CHG-1057: the fichas and brand files are read pinned to main once #1439
# (CHG-1054) was integrated, never from the live repository, so a later ficha,
# spec or asset in main does not change what these tests compare against.
PIN = "73758e40a6bd7ed5ef89fab1dd30e5e15c2742a1"


def _logo():
    with Image.open(io.BytesIO(pinned_repo.show(LIGHT, PIN))) as im:
        return im.convert("RGBA")


def _canvas(logo, size, scale=1.0, color=None):
    """The logo, optionally scaled and recoloured, centred on a transparent canvas."""
    if scale != 1.0:
        logo = logo.resize((round(logo.size[0] * scale), round(logo.size[1] * scale)), Image.LANCZOS)
    if color is not None:
        solid = Image.new("RGBA", logo.size, color + (255,))
        solid.putalpha(logo.getchannel("A"))
        logo = solid
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.paste(logo, ((size[0] - logo.size[0]) // 2, (size[1] - logo.size[1]) // 2))   # copies RGBA as is
    return canvas


@pytest.fixture()
def tmp_root(tmp_path) -> Path:
    """A root with every ficha's contract at PIN and the public files their
    brand_assets declare. Only those: an asset that a visual spec declares
    (for example a background photo) stays out, since these tests replace the spec."""
    root = tmp_path / "repo"
    for path in pinned_repo.files("analysis/fixtures/", PIN):
        if path.endswith("/screen_contract.json"):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(pinned_repo.show(path, PIN))
    for row in asset_match.declared_assets(root):
        (root / row["path"]).parent.mkdir(parents=True, exist_ok=True)
        (root / row["path"]).write_bytes(pinned_repo.show(row["path"], PIN))
    return root


def test_the_logo_with_a_transparent_margin_is_the_repository_logo(tmp_path, tmp_root):
    """The #1430 case: 686 x 430 logo centred on 1600 x 600 → REUSE, with its placement."""
    path = tmp_path / "mask.png"
    _canvas(_logo(), (1600, 600)).save(path)
    found = asset_match.find(path, tmp_root)
    assert found["decision"] == "REUSE" and found["match"] == "CONTENT"
    assert (found["code"], found["path"]) == ("SBX-SALY-ASSET-LOGO-LIGHT", LIGHT)
    assert found["placement"] == {"canvas": {"width": 1600, "height": 600},
                                  "content_box": {"x": 457, "y": 85, "width": 686, "height": 430}}
    assert found["difference"]["alpha"] <= 0.001 and found["difference"]["color"] <= 0.001


def test_a_scaled_copy_is_also_the_repository_logo(tmp_path, tmp_root):
    path = tmp_path / "small.png"
    _canvas(_logo(), (800, 300), scale=0.5).save(path)
    found = asset_match.find(path, tmp_root)
    assert found["decision"] == "REUSE" and found["code"] == "SBX-SALY-ASSET-LOGO-LIGHT"
    assert found["placement"]["content_box"]["width"] == 343


def test_a_mask_counts_only_the_shape(tmp_path, tmp_root):
    """mask-image reads alpha: the same silhouette in white is the logo as a mask, not as an image."""
    path = tmp_path / "white.png"
    _canvas(_logo(), (1600, 600), color=(255, 255, 255)).save(path)
    assert asset_match.find(path, tmp_root, as_mask=True)["code"] == "SBX-SALY-ASSET-LOGO-LIGHT"
    assert asset_match.find(path, tmp_root)["decision"] == "NEW"


def test_a_different_image_is_new(tmp_path, tmp_root):
    from PIL import ImageDraw
    photo = Image.new("RGBA", (941, 962), (12, 30, 60, 255))
    ImageDraw.Draw(photo).ellipse((100, 200, 700, 800), fill=(200, 120, 40, 255))
    path = tmp_path / "photo.png"
    photo.save(path)
    found = asset_match.find(path, tmp_root)
    assert found["decision"] == "NEW"
    assert found["placement"]["content_box"] == {"x": 0, "y": 0, "width": 941, "height": 962}
    other = tmp_path / "other-logo.png"
    shape = Image.new("RGBA", (1600, 600), (0, 0, 0, 0))
    ImageDraw.Draw(shape).rectangle((457, 85, 1142, 514), fill=(8, 22, 49, 255))   # same box, other content
    shape.save(other)
    assert asset_match.find(other, tmp_root)["decision"] == "NEW"
    assert asset_match.find(other, tmp_root, as_mask=True)["decision"] == "NEW"


def test_an_identical_file_matches_by_sha256(tmp_path, tmp_root):
    path = tmp_path / "copy.png"
    path.write_bytes(pinned_repo.show(LIGHT, PIN))
    assert asset_match.find(path, tmp_root)["match"] == "SHA256"


def _spec_with(asset: dict, region_asset: dict | None = None) -> dict:
    load = lambda name: json.loads((FIX / name).read_text("utf-8"))  # noqa: E731
    contract = pinned_repo.read_json(FICHA + "/screen_contract.json", PIN)["contract"]
    block = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "a" * 64,
             "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
    spec = derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=contract, fixture="sbx_saly_login", prototype=block, date="2026-12-17")
    spec["assets"] = [a for a in spec["assets"] if a["origin"] == "REPO"] + [asset]
    for layout in spec["composition"]:
        for region in layout["regions"]:
            if region.get("background") and region["background"] not in {a["code"] for a in spec["assets"]}:
                region.pop("background")
            if region_asset is not None and region_asset.get("element") in region["elements"]:
                region["assets"] = [region_asset]
    return spec


def test_ci_refuses_an_extracted_asset_that_the_repository_already_has(tmp_root):
    """check_fichas (CI, required check) over #1430's first version: the mask is a duplicate."""
    rel = "frontend/public/brand/saly/sbx-saly-login-logo-mask.png"
    _canvas(_logo(), (1600, 600)).save(tmp_root / rel)
    raw = (tmp_root / rel).read_bytes()
    import hashlib
    dup = {"code": "SBX-SALY-ASSET-LOGO-MASK", "kind": "IMAGE", "origin": "PROTOTYPE", "approval": "PENDING_OWNER",
           "path": rel, "sha256": hashlib.sha256(raw).hexdigest(), "usage": "Máscara del logo del panel"}
    spec = _spec_with(dup)
    assert visual_spec.validate(spec) == []
    assert asset_match.duplicates(tmp_root, spec) == [
        "VISUAL_ASSET_DUPLICATES_REPO:SBX-SALY-ASSET-LOGO-MASK:SBX-SALY-ASSET-LOGO-LIGHT"]
    (tmp_root / FICHA / "visual_spec.json").write_text(json.dumps(spec), "utf-8")
    (tmp_root / FICHA / "visual_tests.json").write_text(visual_tests.suite_text(visual_tests.generate(spec)))
    assert "VISUAL_ASSET_DUPLICATES_REPO:SBX-SALY-ASSET-LOGO-MASK:SBX-SALY-ASSET-LOGO-LIGHT:sbx_saly_login" in \
        visual_tests.check_fichas(tmp_root)


def test_the_reused_asset_carries_its_placement_in_the_composition(tmp_root):
    """The fix: declare the existing approved logo and keep the margin, size and position."""
    import hashlib
    reused = {"code": "SBX-SALY-ASSET-LOGO-LIGHT", "kind": "IMAGE", "origin": "REPO", "approval": "APPROVED",
              "approval_ref": "CHG-0939", "path": LIGHT,
              "sha256": hashlib.sha256(pinned_repo.show(LIGHT, PIN)).hexdigest(),
              "usage": "Máscara CSS del logo del panel de marca"}
    place = {"asset": "SBX-SALY-ASSET-LOGO-LIGHT", "use": "MASK", "element": "SBX-SALY-LOGIN-EL-LOGO",
             "canvas": {"width": 1600, "height": 600},
             "content_box": {"x": 457, "y": 85, "width": 686, "height": 430}}
    spec = _spec_with(reused, place)
    assert any("assets" in r for layout in spec["composition"] for r in layout["regions"])
    assert visual_spec.validate(spec) == []
    assert asset_match.duplicates(tmp_root, spec) == []
    (tmp_root / FICHA / "visual_spec.json").write_text(json.dumps(spec), "utf-8")
    (tmp_root / FICHA / "visual_tests.json").write_text(visual_tests.suite_text(visual_tests.generate(spec)))
    assert visual_tests.check_fichas(tmp_root) == []
    for bad, code in ((dict(place, content_box=dict(place["content_box"], x=1000)), "SPEC_COMPOSITION_ASSETS"),
                      (dict(place, asset="SBX-SALY-ASSET-OTHER"), "SPEC_COMPOSITION_ASSET_UNKNOWN"),
                      (dict(place, use="WATERMARK"), "SPEC_COMPOSITION_ASSETS"),
                      ({k: v for k, v in place.items() if k != "canvas"}, "SPEC_COMPOSITION_ASSETS")):
        broken = copy.deepcopy(spec)
        for layout in broken["composition"]:
            for region in layout["regions"]:
                if "assets" in region:
                    region["assets"] = [bad]
        assert any(e.startswith(code) for e in visual_spec.validate(broken)), (code, visual_spec.validate(broken))


def test_without_pillow_the_match_says_so(monkeypatch, tmp_path):
    (tmp_path / "logo.png").write_bytes(pinned_repo.show(LIGHT, PIN))
    import builtins
    real = builtins.__import__

    def no_pil(name, *args, **kwargs):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError(name)
        return real(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", no_pil)
    with pytest.raises(asset_match.AssetMatchBlocked, match="ASSET_MATCH_NEEDS_PILLOW"):
        asset_match.find(tmp_path / "logo.png", tmp_path)
