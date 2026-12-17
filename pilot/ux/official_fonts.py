"""CHG-1062: fonts the FRONTEND may ship, from their official distribution only.

Owner decision 17/12/2026 (CLAUDE.md rule 3): the Inter font (OFL) goes into
the frontend as is. A visual spec declares it as a FONT asset with
``"origin": "OFFICIAL"`` and ``"source": <registry code>``; its path and sha256
are the registry's (official_fonts.json). A font is never taken from the
prototype: visual_spec refuses a FONT asset of any other origin.

The UX routine fetches the files with ``fetch``: it downloads the official
archive, checks its size and sha256, and writes only the registry's members
(the woff2 and its license), each checked by sha256. Nothing else of the
archive reaches the repository.

  python3 -m pilot.ux.official_fonts fetch --code INTER_4_1 [--archive <zip>]
  python3 -m pilot.ux.official_fonts asset --code INTER_4_1 --asset <código del activo> --usage "..."
  python3 -m pilot.ux.official_fonts check
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

SCHEMA = "SBX_OFFICIAL_FONTS_V1"
REGISTRY = Path(__file__).with_name("official_fonts.json")
ROOT = Path(__file__).resolve().parents[2]
CODE = re.compile(r"[A-Z][A-Z0-9_]{0,47}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
FONT_FILE = re.compile(r"public/fonts/[a-z0-9.-]{1,32}/[A-Za-z0-9-]{1,64}\.(?:woff2|txt)\Z")
ROLES = ("FONT", "LICENSE")
LICENSES = ("OFL-1.1",)
ARCHIVE_URL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/download/"
                         r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.zip\Z")


class FontBlocked(ValueError):
    pass


def _public_font(path: str) -> bool:
    """A file in the public fonts folder of the project's FRONTEND component
    (pilot/config), e.g. <root>/public/fonts/<family>-<version>/<file>."""
    from pilot.config import project_config
    root = project_config.area_component("FRONTEND", "npm")["root"].rstrip("/")
    return path.startswith(root + "/") and bool(FONT_FILE.fullmatch(path[len(root) + 1:]))


def validate(doc) -> list[str]:
    err = []
    if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA or not isinstance(doc.get("fonts"), list):
        return ["FONT_REGISTRY_INVALID"]
    codes, paths = set(), set()
    for font in doc["fonts"]:
        archive = font.get("archive") if isinstance(font, dict) else None
        if (not isinstance(font, dict) or not CODE.fullmatch(str(font.get("code")))
                or font.get("license") not in LICENSES
                or not re.fullmatch(r"CHG-[0-9]{4,}", str(font.get("approval_ref")))
                or not isinstance(archive, dict) or not ARCHIVE_URL.fullmatch(str(archive.get("url")))
                or not SHA256.fullmatch(str(archive.get("sha256")))
                or not isinstance(archive.get("bytes"), int) or not isinstance(font.get("files"), list)):
            err.append("FONT_REGISTRY_INVALID")
            continue
        if font["code"] in codes:
            err.append("FONT_REGISTRY_DUPLICATE:" + font["code"])
        codes.add(font["code"])
        roles = []
        for row in font["files"]:
            if (not isinstance(row, dict) or row.get("role") not in ROLES
                    or not isinstance(row.get("member"), str) or ".." in row["member"]
                    or not _public_font(str(row.get("path")))
                    or not SHA256.fullmatch(str(row.get("sha256"))) or not isinstance(row.get("bytes"), int)
                    or (row["role"] == "FONT") != row["path"].endswith(".woff2")):
                err.append("FONT_REGISTRY_INVALID:" + font["code"])
                continue
            if row["path"] in paths:
                err.append("FONT_REGISTRY_DUPLICATE:" + row["path"])
            paths.add(row["path"])
            roles.append(row["role"])
        # OFL: the license always travels with the font.
        if roles.count("FONT") != 1 or roles.count("LICENSE") != 1:
            err.append("FONT_REGISTRY_LICENSE:" + font["code"])
    return sorted(set(err))


def registry(path: Path = REGISTRY) -> dict:
    doc = json.loads(Path(path).read_text("utf-8"))
    problems = validate(doc)
    if problems:
        raise FontBlocked(";".join(problems))
    return {font["code"]: font for font in doc["fonts"]}


def font_file(font: dict, role: str = "FONT") -> dict:
    return next(row for row in font["files"] if row["role"] == role)


def public_files(path: Path = REGISTRY) -> dict[str, str]:
    """{public path: sha256} of every registry file (font and license)."""
    return {row["path"]: row["sha256"] for font in registry(path).values() for row in font["files"]}


def asset_problems(asset: dict, path: Path = REGISTRY) -> list[str]:
    """A FONT asset of a visual spec is exactly a registry font: its source,
    path, sha256 and approval are the registry's."""
    code = str(asset.get("code"))
    try:
        fonts = registry(path)
    except (OSError, ValueError):
        return ["SPEC_ASSET_FONT_REGISTRY:" + code]
    font = fonts.get(str(asset.get("source")))
    if font is None:
        return ["SPEC_ASSET_FONT_SOURCE:" + code]
    row = font_file(font)
    if asset.get("path") != row["path"] or asset.get("sha256") != row["sha256"] \
            or asset.get("approval") != "APPROVED" or asset.get("approval_ref") != font["approval_ref"]:
        return ["SPEC_ASSET_FONT_NOT_OFFICIAL:" + code]
    return []


def tree_problems(root: Path, source: str, path: Path = REGISTRY) -> list[str]:
    """The font and its license are in the tree, byte for byte the registry's."""
    problems = []
    for row in registry(path)[source]["files"]:
        file = Path(root) / row["path"]
        if file.is_symlink() or not file.is_file():
            problems.append(f"VISUAL_FONT_FILE_MISSING:{source}:{row['role']}")
        elif hashlib.sha256(file.read_bytes()).hexdigest() != row["sha256"]:
            problems.append(f"VISUAL_FONT_FILE_SHA256:{source}:{row['role']}")
    return problems


def extract(archive: bytes, font: dict) -> dict[str, bytes]:
    """{public path: bytes} of the registry members, checked; nothing else."""
    if len(archive) != font["archive"]["bytes"] or hashlib.sha256(archive).hexdigest() != font["archive"]["sha256"]:
        raise FontBlocked("FONT_ARCHIVE_SHA256:" + font["code"])
    out = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        names = set(zf.namelist())
        for row in font["files"]:
            if row["member"] not in names:
                raise FontBlocked("FONT_MEMBER_MISSING:" + row["member"])
            raw = zf.read(row["member"])
            if len(raw) != row["bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
                raise FontBlocked("FONT_MEMBER_SHA256:" + row["member"])
            out[row["path"]] = raw
    return out


def _download(url: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "archive.zip"
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--max-time", "300",
                        url, "--output", str(target)], check=True, timeout=330)
        return target.read_bytes()


def fetch(code: str, root: Path = ROOT, archive: Path | None = None) -> list[str]:
    font = registry().get(code)
    if font is None:
        raise FontBlocked("FONT_UNKNOWN:" + code)
    raw = Path(archive).read_bytes() if archive else _download(font["archive"]["url"])
    files = extract(raw, font)
    for rel, data in files.items():
        target = Path(root) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return sorted(files)


def asset_row(code: str, asset: str, usage: str) -> dict:
    font = registry()[code]
    row = font_file(font)
    return {"code": asset, "kind": "FONT", "origin": "OFFICIAL", "source": code, "approval": "APPROVED",
            "approval_ref": font["approval_ref"], "path": row["path"], "sha256": row["sha256"], "usage": usage}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--code", required=True)
    f.add_argument("--archive", help="the official archive already downloaded (checked by sha256)")
    s = sub.add_parser("asset")
    s.add_argument("--code", required=True)
    s.add_argument("--asset", required=True)
    s.add_argument("--usage", required=True)
    sub.add_parser("check")
    a = parser.parse_args(argv)
    try:
        if a.cmd == "fetch":
            for rel in fetch(a.code, ROOT, Path(a.archive) if a.archive else None):
                print("FONT_WRITTEN:" + rel)
        elif a.cmd == "asset":
            print(json.dumps(asset_row(a.code, a.asset, a.usage), ensure_ascii=False))
        else:
            registry()
            print("FONT_REGISTRY_OK")
    except (FontBlocked, KeyError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print(f"FONT_BLOCKED:{type(exc).__name__}:{str(exc)[:200]}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
