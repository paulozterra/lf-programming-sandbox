#!/usr/bin/env python3
"""CHG-0910: the one Chromium build that measures FRONTEND lots.

The route pins Playwright in pilot/worker_v08/python_runtime_requirements.txt;
that version installs exactly one chromium-headless-shell revision. The
Worker (worker-native.yml), the CI and the route rehearsals download it from
Playwright's CDN. The examiner's cloud session cannot reach that CDN, so it
fetches the same archive from a copy kept as a release asset of this
repository and checks it against chromium_pin.json (its sha256, its size and
the hash of every extracted file). Nobody measures layout with another build
without saying so:

    python3 chromium_pin.py check                    # manifest matches the pin (offline)
    python3 chromium_pin.py verify --browsers DIR    # installed build is the pinned one
    python3 chromium_pin.py fetch  --browsers DIR    # install it from the copy (examiner)
    python3 chromium_pin.py archive --out FILE       # download it from Playwright, checked
    python3 chromium_pin.py refresh                  # rewrite the manifest (Playwright bump)
    python3 chromium_pin.py probe  --browsers DIR    # verify + browser.version (needs playwright)

Every command prints one JSON line whose "status" is a typed code
(CHROMIUM_PIN_*) and exits 0 only when it is CHROMIUM_PIN_OK. Standard
library only, except probe and refresh, which import playwright.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = Path(__file__).with_name("chromium_pin.json")
REQUIREMENTS = ROOT / "pilot/worker_v08/python_runtime_requirements.txt"
SCHEMA = "LF_CHROMIUM_PIN_V1"
BROWSER = "chromium-headless-shell"
# Playwright's own install markers: never part of the build's bytes.
MARKERS = frozenset({"INSTALLATION_COMPLETE", "DEPENDENCIES_VALIDATED"})
PIN_LINE = re.compile(r"^playwright==([0-9][0-9A-Za-z.]*)\s*$", re.M)
TIMEOUT = 120
CHUNK = 1 << 20


class PinError(Exception):
    def __init__(self, status: str, detail: str = ""):
        super().__init__(status)
        self.status, self.detail = status, detail


def load(path: Path = MANIFEST) -> dict:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise PinError("CHROMIUM_PIN_MANIFEST_UNREADABLE", str(path)) from None
    keys = {"schema_version", "playwright", "browser", "revision", "browser_version", "platform",
            "official_url", "archive_sha256", "archive_size", "tree_sha256", "executable",
            "mirror", "license"}
    if not isinstance(data, dict) or set(data) != keys or data["schema_version"] != SCHEMA \
            or data["browser"] != BROWSER or not isinstance(data["mirror"], dict) \
            or set(data["mirror"]) != {"repository", "tag", "asset", "notice"}:
        raise PinError("CHROMIUM_PIN_MANIFEST_INVALID", str(path))
    if data["mirror"]["tag"] != mirror_tag(data["revision"]) \
            or data["mirror"]["asset"] != mirror_asset(data["revision"]):
        raise PinError("CHROMIUM_PIN_MANIFEST_INVALID", "mirror tag/asset do not follow the revision")
    return data


def mirror_tag(revision: str) -> str:
    return f"lf-chromium-headless-shell-{revision}"


def mirror_asset(revision: str) -> str:
    return f"chromium-headless-shell-linux-{revision}.zip"


def mirror_url(pin: dict, name: str | None = None) -> str:
    m = pin["mirror"]
    return f"https://github.com/{m['repository']}/releases/download/{m['tag']}/{name or m['asset']}"


def required_playwright(path: Path = REQUIREMENTS) -> str | None:
    match = PIN_LINE.search(path.read_text("utf-8"))
    return match.group(1) if match else None


def browser_dir(browsers: Path, pin: dict) -> Path:
    return browsers / f"chromium_headless_shell-{pin['revision']}"


# ------------------------------------------------------------------- hashes

def _line(executable: bool, digest: str, name: str) -> str:
    return f"{'x' if executable else '-'} {digest} {name}\n"


def tree_of_zip(archive: Path) -> str:
    """Hash of the extracted build, from the archive itself: one line per
    regular file (exec bit, sha256, path), sorted by path."""
    lines = []
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            digest = hashlib.sha256()
            with z.open(info) as handle:
                for chunk in iter(lambda: handle.read(CHUNK), b""):
                    digest.update(chunk)
            lines.append((info.filename, _line(bool((info.external_attr >> 16) & 0o111),
                                               digest.hexdigest(), info.filename)))
    return hashlib.sha256("".join(l for _, l in sorted(lines)).encode()).hexdigest()


def tree_of_dir(folder: Path) -> str:
    """Same hash, from an installed build. A symbolic link (the old
    CHROMIUM_FALLBACK) or anything that is not a regular file changes it."""
    lines = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if rel in MARKERS:
            continue
        if path.is_symlink():
            lines.append((rel, f"l {os.readlink(path)} {rel}\n"))
        elif path.is_dir():
            continue
        elif path.is_file():
            lines.append((rel, _line(bool(path.stat().st_mode & 0o111),
                                     file_sha256(path), rel)))
        else:
            lines.append((rel, f"? - {rel}\n"))
    return hashlib.sha256("".join(l for _, l in sorted(lines)).encode()).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------------ actions

def check(pin: dict, requirements: Path = REQUIREMENTS) -> dict:
    """Offline: the manifest describes the Playwright that the route pins and,
    when that Playwright is importable here, the revision it installs."""
    wanted = required_playwright(requirements)
    if wanted != pin["playwright"]:
        raise PinError("CHROMIUM_PIN_STALE",
                       f"requirements pin playwright=={wanted}, chromium_pin.json describes "
                       f"{pin['playwright']}: run `python3 pilot/orchestrator/chromium_pin.py refresh` "
                       "with that Playwright installed (it downloads the build from Playwright's CDN) "
                       "and commit chromium_pin.json; after the merge chromium-pin-mirror.yml "
                       "publishes the copy")
    browsers = bundled_browsers()
    if browsers is not None:
        version, entry = browsers
        if version == pin["playwright"] and (entry.get("revision") != pin["revision"]
                                             or entry.get("browserVersion") != pin["browser_version"]):
            raise PinError("CHROMIUM_PIN_STALE", f"playwright {version} installs {entry}")
    return {"status": "CHROMIUM_PIN_OK", "playwright": pin["playwright"], "revision": pin["revision"]}


def bundled_browsers() -> tuple[str, dict] | None:
    try:
        import playwright  # noqa: F401
        from importlib import metadata
    except ImportError:
        return None
    data = json.loads((Path(playwright.__file__).parent / "driver/package/browsers.json").read_text("utf-8"))
    entry = next(b for b in data["browsers"] if b["name"] == BROWSER)
    return metadata.version("playwright"), entry


def verify(pin: dict, browsers: Path) -> dict:
    folder = browser_dir(browsers, pin)
    base = {"revision": pin["revision"], "dir": str(folder), "expected_tree_sha256": pin["tree_sha256"]}
    if not (folder / pin["executable"]).exists() and not (folder / pin["executable"]).is_symlink():
        return {"status": "CHROMIUM_PIN_ABSENT", **base}
    tree = tree_of_dir(folder)
    status = "CHROMIUM_PIN_OK" if tree == pin["tree_sha256"] else "CHROMIUM_PIN_NOT_PINNED"
    return {"status": status, "tree_sha256": tree, **base}


def clear(pin: dict, browsers: Path) -> dict:
    """Remove a build at the pinned path that is not the pinned build (for
    example the old CHROMIUM_FALLBACK link), so nothing launches it."""
    result = verify(pin, browsers)
    if result["status"] == "CHROMIUM_PIN_NOT_PINNED":
        shutil.rmtree(browser_dir(browsers, pin))
        result["removed"] = True
    return result


def download(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "lf-chromium-pin"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response, target.open("wb") as out:
            shutil.copyfileobj(response, out, CHUNK)
    except urllib.error.HTTPError as exc:
        code = "CHROMIUM_PIN_MIRROR_MISSING" if exc.code == 404 else "CHROMIUM_PIN_DOWNLOAD_FAILED"
        raise PinError(code, f"{url}: HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise PinError("CHROMIUM_PIN_UNREACHABLE", f"{url}: {exc}") from None


def checked_archive(pin: dict, url: str, target: Path) -> None:
    download(url, target)
    size, digest = target.stat().st_size, file_sha256(target)
    if size != pin["archive_size"] or digest != pin["archive_sha256"]:
        raise PinError("CHROMIUM_PIN_HASH_MISMATCH",
                       f"{url}: {size} bytes sha256 {digest}, pinned {pin['archive_size']} {pin['archive_sha256']}")
    if tree_of_zip(target) != pin["tree_sha256"]:
        raise PinError("CHROMIUM_PIN_HASH_MISMATCH", f"{url}: extracted files differ from the pin")


def extract(archive: Path, folder: Path) -> None:
    staging = Path(tempfile.mkdtemp(prefix=".lf-pin-", dir=folder.parent))
    try:
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                name = info.filename
                if name.startswith("/") or ".." in Path(name).parts:
                    raise PinError("CHROMIUM_PIN_HASH_MISMATCH", f"unsafe path in archive: {name}")
                dest = staging / name
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out, CHUNK)
                dest.chmod(0o755 if (info.external_attr >> 16) & 0o111 else 0o644)
        (staging / "INSTALLATION_COMPLETE").write_text("", "utf-8")
        if folder.exists() or folder.is_symlink():
            shutil.rmtree(folder)
        staging.rename(folder)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def fetch(pin: dict, browsers: Path, url: str | None = None) -> dict:
    current = verify(pin, browsers)
    if current["status"] == "CHROMIUM_PIN_OK":
        return {**current, "source": "installed"}
    browsers.mkdir(parents=True, exist_ok=True)
    source = url or mirror_url(pin)
    with tempfile.TemporaryDirectory(prefix="lf-chromium-pin-") as tmp:
        archive = Path(tmp) / pin["mirror"]["asset"]
        checked_archive(pin, source, archive)
        extract(archive, browser_dir(browsers, pin))
    result = verify(pin, browsers)
    if result["status"] != "CHROMIUM_PIN_OK":
        raise PinError("CHROMIUM_PIN_HASH_MISMATCH", "installed build differs after extraction")
    return {**result, "source": source}


def archive(pin: dict, out: Path, url: str | None = None) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    checked_archive(pin, url or pin["official_url"], out)
    return {"status": "CHROMIUM_PIN_OK", "archive": str(out), "archive_sha256": pin["archive_sha256"],
            "tag": pin["mirror"]["tag"], "asset": pin["mirror"]["asset"]}


def probe(pin: dict, browsers: Path) -> dict:
    """verify() plus what the browser itself reports (browser.version)."""
    result = verify(pin, browsers)
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            result["browser_version"] = browser.version
            result["executable_path"] = p.chromium.executable_path
            browser.close()
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        result["browser_version"] = None
        result["launch_error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    result["pinned_browser_version"] = pin["browser_version"]
    return result


def refresh(path: Path = MANIFEST) -> dict:
    """Rewrite the manifest for the Playwright pinned in the requirements
    (installed here): revision and version from its browsers.json, the
    archive from Playwright's CDN, hashes computed from it."""
    old = json.loads(path.read_text("utf-8"))
    bundled = bundled_browsers()
    wanted = required_playwright()
    if bundled is None or bundled[0] != wanted:
        raise PinError("CHROMIUM_PIN_REFRESH_NEEDS_PLAYWRIGHT",
                       f"install playwright=={wanted} (the requirements pin) in this interpreter first")
    version, entry = bundled
    revision = entry["revision"]
    url = ("https://cdn.playwright.dev/dbazure/download/playwright/builds/chromium/"
           f"{revision}/chromium-headless-shell-linux.zip")
    with tempfile.TemporaryDirectory(prefix="lf-chromium-pin-") as tmp:
        target = Path(tmp) / "archive.zip"
        download(url, target)
        new = {**old, "playwright": version, "revision": revision, "browser_version": entry["browserVersion"],
               "official_url": url, "archive_sha256": file_sha256(target),
               "archive_size": target.stat().st_size, "tree_sha256": tree_of_zip(target),
               "mirror": {**old["mirror"], "tag": mirror_tag(revision), "asset": mirror_asset(revision)}}
    path.write_text(json.dumps(new, indent=2) + "\n", "utf-8")
    load(path)
    return {"status": "CHROMIUM_PIN_OK", "refreshed": str(path), "revision": revision}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("check", "verify", "clear", "fetch", "archive", "refresh", "probe"))
    parser.add_argument("--browsers", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--url", help="fetch/archive: another source of the same archive (tests, rehearsal)")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args(argv)
    try:
        if args.command == "refresh":
            result = refresh(args.manifest)
        else:
            pin = load(args.manifest)
            if args.command in ("verify", "clear", "fetch", "probe") and args.browsers is None:
                parser.error("--browsers is required")
            if args.command == "check":
                result = check(pin)
            elif args.command == "verify":
                result = verify(pin, args.browsers)
            elif args.command == "clear":
                result = clear(pin, args.browsers)
            elif args.command == "fetch":
                result = fetch(pin, args.browsers, args.url)
            elif args.command == "probe":
                result = probe(pin, args.browsers)
            else:
                if args.out is None:
                    parser.error("--out is required")
                result = archive(pin, args.out, args.url)
    except PinError as exc:
        result = {"status": exc.status, "detail": exc.detail}
    print(json.dumps(result, sort_keys=True))
    if args.command == "clear":
        return 0 if result["status"] in ("CHROMIUM_PIN_OK", "CHROMIUM_PIN_ABSENT", "CHROMIUM_PIN_NOT_PINNED") else 1
    if args.command == "probe":
        return 0 if result["status"] == "CHROMIUM_PIN_OK" and result.get("browser_version") else 1
    return 0 if result["status"] == "CHROMIUM_PIN_OK" else 1


if __name__ == "__main__":
    sys.exit(main())
