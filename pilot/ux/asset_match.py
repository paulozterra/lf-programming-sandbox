"""CHG-1054: is a prototype image an asset the repository already has?

Owner decision 17/12/2026 (#1430): before the UX routine extracts an image
from the prototype, it compares it with the repository's public assets BY
CONTENT, not only by sha256. The first real run declared as new a mask that
was ``sbx-saly-logo-light.png`` (686 x 430) centred with a transparent
margin on a 1600 x 600 canvas.

The comparison, for every image file in the FRONTEND public folder that a
ficha declares (``visual.brand_assets`` of its contract or its visual spec):

1. crop the fully transparent margin of both images (alpha 0);
2. the two crops must have the same aspect ratio (``ASPECT_TOLERANCE``);
3. scale the candidate's crop to the repository crop's size and compare the
   pixels: the mean absolute difference of the alpha channel (the shape) and
   of the colour premultiplied by alpha must be at most ``tolerance``
   (0..1). For an image used as a CSS mask only the shape counts
   (``as_mask``): ``mask-image`` reads alpha.

A match is ``REUSE``: the spec declares the existing (approved) asset and
carries the margin, the size and the position in its composition
(``placement``: the canvas and the content box, in canvas pixels). No match
is ``NEW``: the routine extracts the file (RUTINA_UX.md 2.4). The same check
runs in CI over every asset a visual spec declares as extracted
(``duplicates``, via ``visual_tests --check-fichas``).

Needs Pillow (pinned in the routine's environment and in the CI step).
Reads only public repository files and the candidate it is given.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ALPHA_CUT = 0               # only fully transparent pixels are margin (alpha 0)
ASPECT_TOLERANCE = 0.02     # crops must agree in width/height within 2%
TOLERANCE = 0.03            # mean absolute pixel difference, 0..1
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".avif")


class AssetMatchBlocked(ValueError):
    pass


def _pil():
    try:
        from PIL import Image  # noqa: F401
    except ImportError as exc:     # the routine and the CI step pin Pillow
        raise AssetMatchBlocked("ASSET_MATCH_NEEDS_PILLOW") from exc
    from PIL import Image
    return Image


def _open(path: Path):
    Image = _pil()
    try:
        with Image.open(path) as im:
            im.load()
            return im.convert("RGBA")
    except (OSError, ValueError) as exc:
        raise AssetMatchBlocked("ASSET_MATCH_IMAGE_INVALID:" + Path(path).name) from exc


def content_box(image) -> dict:
    """The box of the non-transparent content, in the image's pixels."""
    box = image.getchannel("A").point(lambda a: 255 if a > ALPHA_CUT else 0).getbbox()
    if box is None:
        raise AssetMatchBlocked("ASSET_MATCH_IMAGE_EMPTY")
    x0, y0, x1, y1 = box
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def _crop(image, box):
    return image.crop((box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"]))


def difference(candidate, reference) -> dict | None:
    """{"alpha", "color"} mean absolute differences (0..1) of the two
    content crops, the candidate scaled to the reference; None when their
    aspect ratios differ."""
    Image = _pil()
    a_box, b_box = content_box(candidate), content_box(reference)
    a_ratio = a_box["width"] / a_box["height"]
    b_ratio = b_box["width"] / b_box["height"]
    if abs(a_ratio - b_ratio) / b_ratio > ASPECT_TOLERANCE:
        return None
    ref = _crop(reference, b_box)
    cand = _crop(candidate, a_box)
    if cand.size != ref.size:
        cand = cand.resize(ref.size, Image.LANCZOS)
    pixels = ref.size[0] * ref.size[1]
    alpha = color = 0
    def pixels_of(img):    # Pillow 13 renames getdata (removed in 14)
        return getattr(img, "get_flattened_data", img.getdata)()
    for (r1, g1, b1, a1), (r2, g2, b2, a2) in zip(pixels_of(cand), pixels_of(ref)):
        alpha += abs(a1 - a2)
        color += (abs(r1 * a1 - r2 * a2) + abs(g1 * a1 - g2 * a2) + abs(b1 * a1 - b2 * a2)) / 255
    return {"alpha": round(alpha / (255 * pixels), 5), "color": round(color / (3 * 255 * pixels), 5)}


def declared_assets(root: Path) -> list[dict]:
    """{code, path, sha256} of every public image a ficha declares as
    approved: its contract's brand_assets and its spec's APPROVED assets."""
    rows, seen = [], set()
    for folder in sorted((Path(root) / "analysis/fixtures").iterdir()):
        found = []
        try:
            contract = json.loads((folder / "screen_contract.json").read_text("utf-8")).get("contract") or {}
            found += (contract.get("visual") or {}).get("brand_assets") or []
        except (OSError, ValueError, AttributeError):
            pass
        try:
            spec = json.loads((folder / "visual_spec.json").read_text("utf-8"))
            found += [a for a in spec.get("assets") or [] if isinstance(a, dict) and a.get("approval") == "APPROVED"]
        except (OSError, ValueError, AttributeError):
            pass
        for row in found:
            path = row.get("path") if isinstance(row, dict) else None
            if (isinstance(path, str) and path.lower().endswith(IMAGE_SUFFIXES) and row.get("code")
                    and (row["code"], path) not in seen):
                seen.add((row["code"], path))
                rows.append({"code": row["code"], "path": path, "sha256": row.get("sha256")})
    return rows


def find(candidate_path: Path, root: Path, *, as_mask: bool = False, tolerance: float = TOLERANCE,
         exclude: set | None = None) -> dict:
    """REUSE (best match, with its placement) or NEW."""
    raw = Path(candidate_path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    candidate = _open(Path(candidate_path))
    placement = {"canvas": {"width": candidate.size[0], "height": candidate.size[1]},
                 "content_box": content_box(candidate)}
    best = None
    for row in declared_assets(root):
        if exclude and row["path"] in exclude:
            continue
        path = Path(root) / row["path"]
        if path.is_symlink() or not path.is_file():
            continue
        if row.get("sha256") == digest:
            return {"decision": "REUSE", "match": "SHA256", **row, "placement": placement,
                    "difference": {"alpha": 0.0, "color": 0.0}}
        diff = difference(candidate, _open(path))
        if diff is None or diff["alpha"] > tolerance or (not as_mask and diff["color"] > tolerance):
            continue
        score = diff["alpha"] + (0 if as_mask else diff["color"])
        if best is None or score < best[0]:
            best = (score, {"decision": "REUSE", "match": "MASK_SHAPE" if as_mask else "CONTENT", **row,
                            "placement": placement, "difference": diff})
    return best[1] if best else {"decision": "NEW", "sha256": digest, "placement": placement}


def duplicates(root: Path, spec: dict) -> list[str]:
    """CHG-1054 (CI): an asset the spec extracts from the prototype
    (origin PROTOTYPE) must not be, by content, one the repository already
    declares as approved."""
    problems = []
    for asset in spec.get("assets") or []:
        if not isinstance(asset, dict) or asset.get("origin") != "PROTOTYPE" or asset.get("kind") != "IMAGE":
            continue
        path = Path(root) / str(asset.get("path"))
        if path.is_symlink() or not path.is_file():
            continue          # visual_spec.asset_problems reports it
        found = find(path, root, as_mask=False, exclude={asset.get("path")})
        if found["decision"] == "NEW":
            found = find(path, root, as_mask=True, exclude={asset.get("path")})
        if found["decision"] == "REUSE":
            problems.append(f"VISUAL_ASSET_DUPLICATES_REPO:{asset.get('code')}:{found['code']}")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("image", help="the image taken from the prototype (private, /tmp/ux/...)")
    parser.add_argument("--as-mask", action="store_true", help="the prototype uses it as a CSS mask (shape only)")
    parser.add_argument("--tolerance", type=float, default=TOLERANCE)
    a = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    try:
        result = find(Path(a.image), root, as_mask=a.as_mask, tolerance=a.tolerance)
    except AssetMatchBlocked as exc:
        print(str(exc))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
