"""CHG-1082: a pinned Figma snapshot as a screen prototype (SBX_FIGMA_SNAPSHOT_V1).

Owner decisions of 28/12/2026: the prototypes of the next screens live in
Figma; the team has no paid Figma plan, so the design is taken **through the
browser** (no REST API, no MCP calls): a person opens the file with their own
Figma session, exports each frame as PNG at 1x and keeps the files outside the
repository. Figma never enters the route live: this tool turns those exports
into a snapshot folder that is registered encrypted like an HTML prototype:

    python3 -m pilot.ux.figma_snapshot build --map <export_map.json> --exports <folder> --out <folder>
    python3 -m pilot.ux.prototype_store register --folder <folder> --fixture <ficha> \\
        --bundle SBX_FIGMA_SNAPSHOT_V1

The HTML prototype path does not change (rule 8): this is a second source.

Export map (SBX_FIGMA_EXPORT_MAP_V1, private, written by that person):
{"map": "SBX_FIGMA_EXPORT_MAP_V1", "scale": 1,
 "version": {"label": "<named version in the file history>", "date": "YYYY-MM-DD"},
 "frames": [{"viewport": "DESKTOP", "theme": "LIGHT", "state": "DEFAULT", "variant"?: "<LABEL>",
             "file": "<exported file name>"}, ...]}
One frame per screen size x theme x state (or variant). Each PNG is exactly as
wide as its screen size in ``ux_stage_v1.json`` times ``scale`` and at least as
tall (a frame may be a whole scrolling page). The Starter plan keeps 30 days of
version history: the snapshot keeps the pixels, so nothing depends on Figma
keeping the version.

Snapshot folder (inside the encrypted store file, never in clear in the repo):
- figma_snapshot.json: {"snapshot": "SBX_FIGMA_SNAPSHOT_V1", "method": "BROWSER_EXPORT", "scale",
  "version": {"label", "date"}, "frames": [{"name", "viewport", "theme", "state", "variant"?,
  "png": "frames/<name>.png", "width", "height", "sha256"}]}
- frames/<name>.png. Names are made by this tool (``<VIEWPORT>-<THEME>-<STATE>[-<VARIANT>]``),
  never Figma's layer names, which can carry text of the design.

What a browser snapshot gives the UX routine: pixels, not styles. The canvas of
Figma is drawn, not a DOM, so no computed style can be read from it. It serves
the post-integration review (``review_crop``: the same screen size and state
of the integrated page, compared with ``ux_review.capture_diff``) and the
routine's own reading of the design; criteria that need exact values are
``REVIEW`` unless the ficha states them.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import struct
import sys
from pathlib import Path

SNAPSHOT = "SBX_FIGMA_SNAPSHOT_V1"
EXPORT_MAP = "SBX_FIGMA_EXPORT_MAP_V1"
MANIFEST = "figma_snapshot.json"
METHOD = "BROWSER_EXPORT"
CODE = re.compile(r"[A-Z][A-Z0-9_]{0,31}\Z")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
LABEL = re.compile(r"[^\x00-\x1f]{1,120}\Z")
EXPORT_NAME = re.compile(r"[^/\\\x00-\x1f]{1,200}\.png\Z", re.IGNORECASE)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
SCALES = (1, 2)
MAX_FRAMES = 200
MAX_PNG_BYTES = 16 * 1024 * 1024


class FigmaBlocked(ValueError):
    pass


def frame_name(frame: dict) -> str:
    parts = [frame["viewport"], frame["theme"], frame["state"]] + ([frame["variant"]] if frame.get("variant") else [])
    return "-".join(parts)


def png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from the PNG header, or None if it is not a PNG."""
    if len(data) < 24 or not data.startswith(PNG_MAGIC) or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def _stage(stage: dict | None) -> dict:
    if stage is None:
        from pilot.ux import ux_request
        stage = ux_request.config()
    if isinstance(stage["viewports"], dict):
        return stage
    return {"viewports": {v["code"]: v for v in stage["viewports"]}, "themes": set(stage["themes"])}


def _frame_problems(frame, stage: dict) -> list[str]:
    if not isinstance(frame, dict):
        return ["FIGMA_FRAME_INVALID"]
    keys = ("viewport", "theme", "state") + (("variant",) if "variant" in frame else ())
    if not all(CODE.fullmatch(str(frame.get(k, ""))) for k in keys):
        return ["FIGMA_FRAME_CODE_INVALID"]
    if frame["viewport"] not in stage["viewports"] or frame["theme"] not in stage["themes"]:
        return ["FIGMA_FRAME_OUTSIDE_STAGE:" + frame_name(frame)]
    return []


def _frames_problems(frames, stage: dict) -> list[str]:
    if not isinstance(frames, list) or not frames or len(frames) > MAX_FRAMES:
        return ["FIGMA_FRAMES_MISSING"]
    problems = [p for f in frames for p in _frame_problems(f, stage)]
    if problems:
        return problems
    names = [frame_name(f) for f in frames]
    if len(names) != len(set(names)):
        return ["FIGMA_FRAME_DUPLICATE"]
    if not any(f["state"] == "DEFAULT" for f in frames):
        return ["FIGMA_DEFAULT_FRAME_MISSING"]
    return []


def _version_problems(version) -> list[str]:
    if not isinstance(version, dict) or not LABEL.fullmatch(str(version.get("label", ""))) \
            or not DATE.fullmatch(str(version.get("date", ""))):
        return ["FIGMA_VERSION_INVALID"]
    return []


def _size_problem(name: str, size, frame: dict, scale: int, stage: dict) -> str | None:
    if size is None:
        return "FIGMA_FRAME_NOT_PNG:" + name
    viewport = stage["viewports"][frame["viewport"]]
    if size[0] != viewport["width"] * scale or size[1] < viewport["height"] * scale:
        return "FIGMA_FRAME_SIZE_MISMATCH:" + name
    return None


def map_problems(export_map, stage: dict | None = None) -> list[str]:
    stage = _stage(stage)
    if not isinstance(export_map, dict) or export_map.get("map") != EXPORT_MAP:
        return ["FIGMA_EXPORT_MAP_INVALID"]
    if export_map.get("scale", 1) not in SCALES:
        return ["FIGMA_SCALE_INVALID"]
    problems = _version_problems(export_map.get("version")) or _frames_problems(export_map.get("frames"), stage)
    if problems:
        return problems
    files = [f.get("file", "") for f in export_map["frames"]]
    if not all(isinstance(n, str) and EXPORT_NAME.fullmatch(n) for n in files) or len(files) != len(set(files)):
        return ["FIGMA_EXPORT_FILE_INVALID"]
    return []


def _manifest_frame_problems(folder: Path, frame: dict, scale: int, stage: dict) -> list[str]:
    name = frame_name(frame)
    if frame.get("name") != name or frame.get("png") != f"frames/{name}.png":
        return ["FIGMA_SNAPSHOT_FRAME_PATHS_INVALID:" + name]
    path = folder / frame["png"]
    if not path.is_file() or path.is_symlink():
        return ["FIGMA_SNAPSHOT_FILE_MISSING:" + name]
    data = path.read_bytes()
    size = png_size(data)
    if size is not None and [frame.get("width"), frame.get("height")] != list(size):
        return ["FIGMA_SNAPSHOT_FRAME_SIZE_INVALID:" + name]
    if hashlib.sha256(data).hexdigest() != frame.get("sha256"):
        return ["FIGMA_SNAPSHOT_FRAME_SHA_MISMATCH:" + name]
    problem = _size_problem(name, size, frame, scale, stage)
    return [problem] if problem else []


def check(folder: Path, stage: dict | None = None) -> list[str]:
    """The snapshot folder is complete and only holds what this tool writes."""
    folder, stage = Path(folder), _stage(stage)
    try:
        manifest = json.loads((folder / MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return ["FIGMA_SNAPSHOT_MANIFEST_INVALID"]
    if not isinstance(manifest, dict) or manifest.get("snapshot") != SNAPSHOT or manifest.get("method") != METHOD \
            or manifest.get("scale") not in SCALES:
        return ["FIGMA_SNAPSHOT_MANIFEST_INVALID"]
    problems = _version_problems(manifest.get("version")) or _frames_problems(manifest.get("frames"), stage)
    if problems:
        return problems
    for frame in manifest["frames"]:
        problems = _manifest_frame_problems(folder, frame, manifest["scale"], stage)
        if problems:
            return problems
    expected = {MANIFEST} | {f["png"] for f in manifest["frames"]}
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir()}
    if present != expected:
        return ["FIGMA_SNAPSHOT_UNEXPECTED_FILE"]
    return []


def _outside(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return True
    return False


def build(export_map: dict, exports: Path, out: Path, root: Path, stage: dict | None = None) -> dict:
    """Write the snapshot folder from the browser exports; return its manifest.
    Both folders stay outside the repository."""
    stage = _stage(stage)
    problems = map_problems(export_map, stage)
    if problems:
        raise FigmaBlocked(problems[0])
    if not _outside(out, root) or not _outside(exports, root):
        raise FigmaBlocked("FIGMA_SNAPSHOT_INSIDE_REPOSITORY")
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise FigmaBlocked("FIGMA_SNAPSHOT_TARGET_NOT_EMPTY")
    (out / "frames").mkdir(parents=True, exist_ok=True)
    scale, listed = export_map.get("scale", 1), []
    for frame in export_map["frames"]:
        name = frame_name(frame)
        source = Path(exports) / frame["file"]
        if not source.is_file() or source.is_symlink() or source.stat().st_size > MAX_PNG_BYTES:
            raise FigmaBlocked("FIGMA_EXPORT_FILE_MISSING:" + name)
        data = source.read_bytes()
        size = png_size(data)
        problem = _size_problem(name, size, frame, scale, stage)
        if problem:
            raise FigmaBlocked(problem)
        shutil.copyfile(source, out / "frames" / f"{name}.png")
        listed.append({**{k: frame[k] for k in ("viewport", "theme", "state", "variant") if k in frame},
                       "name": name, "png": f"frames/{name}.png", "width": size[0], "height": size[1],
                       "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {"snapshot": SNAPSHOT, "method": METHOD, "scale": scale,
                "version": {"label": export_map["version"]["label"], "date": export_map["version"]["date"]},
                "frames": listed}
    (out / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8")
    problems = check(out, stage)
    if problems:
        raise FigmaBlocked(problems[0])
    return manifest


def snapshot_texts(folder: Path) -> list[str]:
    """What a spec must never copy from the snapshot (private leak check)."""
    manifest = json.loads((Path(folder) / MANIFEST).read_text("utf-8"))
    return [manifest["version"]["label"]]


def review_crop(png: bytes, viewport: dict, scale: int = 1) -> bytes:
    """The top of a frame, at the size of the screen at 1x: what a capture of
    the integrated page at that screen size shows (``ux_review.capture_diff``
    compares images of the same size only). Needs Pillow (routine only)."""
    from PIL import Image
    with Image.open(io.BytesIO(png)) as image:
        width, height = viewport["width"], viewport["height"]
        if image.size[0] != width * scale or image.size[1] < height * scale:
            raise FigmaBlocked("FIGMA_FRAME_SIZE_MISMATCH")
        top = image.convert("RGB").crop((0, 0, width * scale, height * scale))
        if scale != 1:
            top = top.resize((width, height), Image.LANCZOS)
        buf = io.BytesIO()
        top.save(buf, format="PNG")
        return buf.getvalue()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="snapshot folder from the PNG exported in the browser")
    b.add_argument("--map", required=True)
    b.add_argument("--exports", required=True, help="folder with the exported PNG, outside the repository")
    b.add_argument("--out", required=True, help="new private folder, outside the repository")
    c = sub.add_parser("check", help="the snapshot folder is complete")
    c.add_argument("--folder", required=True)
    a = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    try:
        if a.cmd == "build":
            manifest = build(json.loads(Path(a.map).read_text("utf-8")), Path(a.exports), Path(a.out), root)
            print(f"FIGMA_SNAPSHOT_READY:{len(manifest['frames'])}")   # never file or layer names
            return 0
        problems = check(Path(a.folder))
        for p in problems:
            print(p)
        print("FIGMA_SNAPSHOT_OK" if not problems else "FIGMA_SNAPSHOT_INVALID")
        return 0 if not problems else 1
    except FigmaBlocked as exc:
        print(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
