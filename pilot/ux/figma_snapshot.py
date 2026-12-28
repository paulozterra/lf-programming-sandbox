"""CHG-1082: a pinned Figma snapshot as a screen prototype (SBX_FIGMA_SNAPSHOT_V1).

Owner decision 28/12/2026: the prototypes of the next screens live in Figma.
Figma never enters the route live. A person with a Figma account (Dev or Full
seat) takes a snapshot of one named version of the file, outside the
repository, and registers it encrypted like an HTML prototype:

    python3 -m pilot.ux.figma_snapshot fetch --request <request.json> --out <folder outside the repo>
    python3 -m pilot.ux.prototype_store register --folder <folder> --fixture <ficha> \\
        --bundle SBX_FIGMA_SNAPSHOT_V1

The HTML prototype path does not change (rule 8): this is a second source.

Request (SBX_FIGMA_REQUEST_V1, private, written by that person):
{"request": "SBX_FIGMA_REQUEST_V1", "file_key": "<key>", "version_id": "<id>", "png_scale": 1,
 "frames": [{"viewport": "DESKTOP", "theme": "LIGHT", "state": "DEFAULT", "variant"?: "<LABEL>",
             "node_id": "1:2"}, ...]}
One top-level frame per screen size x theme x state (or variant), each as wide
as that screen size in ``ux_stage_v1.json``. The version is a named version of
the file (its version history): the snapshot is reproducible, the live file is
never read again.

Snapshot folder (inside the encrypted store file, never in clear in the repo):
- figma_snapshot.json: {"snapshot": "SBX_FIGMA_SNAPSHOT_V1", "file_key", "version": {"id", "label",
  "created_at"}, "frames": [{"name", "viewport", "theme", "state", "variant"?, "node_id",
  "nodes": "nodes/<name>.json", "png"?: "frames/<name>.png"}]}
- nodes/<name>.json: the node tree of the frame, as GET /v1/files/:key/nodes returns its "document";
- frames/<name>.png: the frame rendered by GET /v1/images/:key at that version.
Names are made by this tool (``<VIEWPORT>-<THEME>-<STATE>[-<VARIANT>]``), never Figma's.

The token (``PILOT_FIGMA_TOKEN``: personal access token, scopes
``file_content:read`` and ``file_versions:read``) is read from the environment,
sent only to api.figma.com, and never printed or written. No workflow of this
public repository has it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

SNAPSHOT = "SBX_FIGMA_SNAPSHOT_V1"
REQUEST = "SBX_FIGMA_REQUEST_V1"
MANIFEST = "figma_snapshot.json"
API = "https://api.figma.com"
TOKEN_ENV = "PILOT_FIGMA_TOKEN"
CODE = re.compile(r"[A-Z][A-Z0-9_]{0,31}\Z")
NODE_ID = re.compile(r"[0-9]+[:-][0-9]+(?:;[0-9]+[:-][0-9]+)*\Z")
FILE_KEY = re.compile(r"[A-Za-z0-9]{8,64}\Z")
VERSION_ID = re.compile(r"[0-9]{1,24}\Z")
MAX_VERSION_PAGES = 20
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class FigmaBlocked(ValueError):
    pass


def frame_name(frame: dict) -> str:
    parts = [frame["viewport"], frame["theme"], frame["state"]] + ([frame["variant"]] if frame.get("variant") else [])
    return "-".join(parts)


def _frame_problems(frame) -> list[str]:
    if not isinstance(frame, dict):
        return ["FIGMA_FRAME_INVALID"]
    keys = ("viewport", "theme", "state") + (("variant",) if "variant" in frame else ())
    if not all(CODE.fullmatch(str(frame.get(k, ""))) for k in keys):
        return ["FIGMA_FRAME_CODE_INVALID"]
    if not NODE_ID.fullmatch(str(frame.get("node_id", ""))):
        return ["FIGMA_NODE_ID_INVALID"]
    return []


def _frames_problems(frames) -> list[str]:
    if not isinstance(frames, list) or not frames:
        return ["FIGMA_FRAMES_MISSING"]
    problems = [p for f in frames for p in _frame_problems(f)]
    if problems:
        return problems
    names = [frame_name(f) for f in frames]
    if len(names) != len(set(names)):
        return ["FIGMA_FRAME_DUPLICATE"]
    if not any(f["state"] == "DEFAULT" for f in frames):
        return ["FIGMA_DEFAULT_FRAME_MISSING"]
    return []


def request_problems(request) -> list[str]:
    if not isinstance(request, dict) or request.get("request") != REQUEST:
        return ["FIGMA_REQUEST_INVALID"]
    if not FILE_KEY.fullmatch(str(request.get("file_key", ""))):
        return ["FIGMA_FILE_KEY_INVALID"]
    if not VERSION_ID.fullmatch(str(request.get("version_id", ""))):
        return ["FIGMA_VERSION_INVALID"]
    scale = request.get("png_scale", 1)
    if not isinstance(scale, (int, float)) or not 0.01 <= scale <= 4:
        return ["FIGMA_PNG_SCALE_INVALID"]
    return _frames_problems(request.get("frames"))


def check(folder: Path) -> list[str]:
    """The snapshot folder is complete and only holds what this tool writes."""
    folder = Path(folder)
    try:
        manifest = json.loads((folder / MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return ["FIGMA_SNAPSHOT_MANIFEST_INVALID"]
    if manifest.get("snapshot") != SNAPSHOT or not FILE_KEY.fullmatch(str(manifest.get("file_key", ""))) \
            or not VERSION_ID.fullmatch(str((manifest.get("version") or {}).get("id", ""))):
        return ["FIGMA_SNAPSHOT_MANIFEST_INVALID"]
    problems = _frames_problems(manifest.get("frames"))
    if problems:
        return problems
    expected = {MANIFEST}
    for frame in manifest["frames"]:
        name = frame_name(frame)
        if frame.get("name") != name or frame.get("nodes") != f"nodes/{name}.json" \
                or frame.get("png", f"frames/{name}.png") != f"frames/{name}.png":
            return ["FIGMA_SNAPSHOT_FRAME_PATHS_INVALID:" + name]
        expected |= {frame["nodes"]} | ({frame["png"]} if frame.get("png") else set())
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    if present - expected:
        return ["FIGMA_SNAPSHOT_UNEXPECTED_FILE"]
    if expected - present:
        return ["FIGMA_SNAPSHOT_FILE_MISSING"]
    return []


def load(folder: Path) -> tuple[dict, dict]:
    """(manifest, {frame name: node tree}) of a checked snapshot folder."""
    problems = check(folder)
    if problems:
        raise FigmaBlocked(problems[0])
    manifest = json.loads((Path(folder) / MANIFEST).read_text("utf-8"))
    trees = {f["name"]: json.loads((Path(folder) / f["nodes"]).read_text("utf-8")) for f in manifest["frames"]}
    return manifest, trees


def snapshot_texts(folder: Path) -> list[str]:
    """What a spec must never copy from the snapshot (private leak check):
    the file key, node ids, layer names and text contents."""
    manifest, trees = load(folder)
    out = [manifest["file_key"]] + [f["node_id"] for f in manifest["frames"]]
    stack = list(trees.values())
    while stack:
        node = stack.pop()
        out.extend(str(node[k]) for k in ("id", "name", "characters") if node.get(k))
        stack.extend(node.get("children") or [])
    return out


def _default_get(url: str, headers: dict) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
        return response.read()


class Client:
    """Figma REST reads. The token goes only to api.figma.com; the rendered
    images are downloaded from the URL Figma returns, without the token."""

    def __init__(self, token: str, get=_default_get):
        if not token.strip():
            raise FigmaBlocked("FIGMA_TOKEN_NOT_AVAILABLE")
        self._token, self._get = token.strip(), get

    def api(self, path: str, params: dict | None = None) -> dict:
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        try:
            return json.loads(self._get(url, {"X-Figma-Token": self._token}))
        except Exception as exc:   # never echo the URL or the token
            raise FigmaBlocked("FIGMA_API_FAILED:" + path.split("/")[2]) from exc

    def download(self, url: str) -> bytes:
        if not url.startswith("https://") or urllib.parse.urlparse(url).hostname in (None, "api.figma.com"):
            raise FigmaBlocked("FIGMA_IMAGE_URL_INVALID")
        try:
            return self._get(url, {})
        except Exception as exc:
            raise FigmaBlocked("FIGMA_IMAGE_DOWNLOAD_FAILED") from exc


def _version(client: Client, key: str, version_id: str) -> dict:
    page, path, params = 0, f"/v1/files/{key}/versions", None
    while page < MAX_VERSION_PAGES:
        data = client.api(path, params)
        for version in data.get("versions") or []:
            if str(version.get("id")) == version_id:
                return {"id": version_id, "label": str(version.get("label") or ""),
                        "created_at": str(version.get("created_at") or "")}
        nxt = (data.get("pagination") or {}).get("next_page")
        if not nxt:
            break
        query = urllib.parse.urlparse(nxt).query
        params = dict(urllib.parse.parse_qsl(query))
        page += 1
    raise FigmaBlocked("FIGMA_VERSION_NOT_FOUND")


def _outside(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return True
    return False


def fetch(request: dict, out: Path, client: Client, root: Path) -> dict:
    """Write the snapshot folder of one pinned version; return its manifest."""
    problems = request_problems(request)
    if problems:
        raise FigmaBlocked(problems[0])
    if not _outside(out, root):
        raise FigmaBlocked("FIGMA_SNAPSHOT_INSIDE_REPOSITORY")
    key, version_id, frames = request["file_key"], str(request["version_id"]), request["frames"]
    version = _version(client, key, version_id)
    ids = ",".join(f["node_id"] for f in frames)
    nodes = client.api(f"/v1/files/{key}/nodes", {"ids": ids, "version": version_id}).get("nodes") or {}
    images = client.api(f"/v1/images/{key}", {"ids": ids, "version": version_id, "format": "png",
                                              "scale": request.get("png_scale", 1)}).get("images") or {}
    out = Path(out)
    (out / "nodes").mkdir(parents=True, exist_ok=True)
    (out / "frames").mkdir(parents=True, exist_ok=True)
    listed = []
    for frame in frames:
        name = frame_name(frame)
        document = (nodes.get(frame["node_id"]) or {}).get("document")
        if not isinstance(document, dict):
            raise FigmaBlocked("FIGMA_NODE_NOT_FOUND:" + name)
        (out / "nodes" / f"{name}.json").write_text(json.dumps(document, ensure_ascii=False, sort_keys=True), "utf-8")
        entry = {**{k: frame[k] for k in ("viewport", "theme", "state", "variant", "node_id") if k in frame},
                 "name": name, "nodes": f"nodes/{name}.json"}
        png = client.download(images[frame["node_id"]]) if images.get(frame["node_id"]) else b""
        if png:
            if not png.startswith(PNG_MAGIC):
                raise FigmaBlocked("FIGMA_IMAGE_NOT_PNG:" + name)
            (out / "frames" / f"{name}.png").write_bytes(png)
            entry["png"] = f"frames/{name}.png"
        listed.append(entry)
    manifest = {"snapshot": SNAPSHOT, "file_key": key, "version": version, "frames": listed}
    (out / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), "utf-8")
    if not any((out / "frames").iterdir()):
        (out / "frames").rmdir()
    problems = check(out)
    if problems:
        raise FigmaBlocked(problems[0])
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="snapshot one named version (needs PILOT_FIGMA_TOKEN)")
    f.add_argument("--request", required=True)
    f.add_argument("--out", required=True, help="private folder, outside the repository")
    c = sub.add_parser("check", help="the snapshot folder is complete")
    c.add_argument("--folder", required=True)
    a = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    try:
        if a.cmd == "fetch":
            manifest = fetch(json.loads(Path(a.request).read_text("utf-8")), Path(a.out),
                             Client(os.environ.get(TOKEN_ENV, "")), root)
            print(f"FIGMA_SNAPSHOT_READY:{len(manifest['frames'])}")   # never names, keys or ids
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
