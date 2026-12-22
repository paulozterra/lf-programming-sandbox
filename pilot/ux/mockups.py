"""CHG-1062: prototype captures (mockups) of a screen, as visual reference.

Owner decision 17/12/2026 (CLAUDE.md rule 3): the UX routine saves PNG
captures of the decrypted prototype in the ficha, as a visual reference only:
never its HTML, texts as files, fonts or other assets. The owner accepted that
this publishes the design; the PR that brings or changes them enters only with
the owner's label (ux_policy: OWNER_REQUIRED "MAQUETAS").

  analysis/fixtures/<fixture>/mockups/index.json   SBX_PROTOTYPE_MOCKUPS_V1
  analysis/fixtures/<fixture>/mockups/<viewport>-<theme>-<state>.png

Index:
{"schema_version": "SBX_PROTOTYPE_MOCKUPS_V1", "fixture": "<fixture>",
 "prototype": {"content_sha256": "<the ficha's prototype content sha256>"},
 "device_scale_factor": 1,
 "captures": [{"file": "desktop-light-default.png", "viewport": "DESKTOP",
               "theme": "LIGHT", "state": "DEFAULT", "width": 1440, "height": 900,
               "bytes": 123, "sha256": "..."},
              {"file": "desktop-light-dialog-open.png", ..., "state": "DIALOG_OPEN",
               "element": "<dialog element code>"}, ...]}

Required: one DEFAULT capture per viewport x theme of the spec, and one
DIALOG_OPEN capture per viewport x theme for each component of the spec with
an OPEN state (the error dialog). The visual spec references the index by its
sha256 ("mockups"), so every change of a capture changes the spec.

Checked in CI (visual_tests --check-fichas): a PNG not in the index, an index
entry without its file or with another sha256, size or dimensions, a missing
required capture, a stale prototype sha256, or captures the spec does not
reference.

  python3 -m pilot.ux.mockups capture --target <private clear folder> --probe <probe.json>
      --spec <visual_spec.json> --out analysis/fixtures/<fixture>/mockups [--executable <chromium>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

SCHEMA = "SBX_PROTOTYPE_MOCKUPS_V1"
FOLDER = "mockups"
INDEX = "index.json"
STATES = ("DEFAULT", "DIALOG_OPEN", "VARIANT")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_FILE_BYTES = 4_000_000
MAX_TOTAL_BYTES = 40_000_000
MAX_CAPTURES = 96        # CHG-1079: plus one capture per viewport for each named state variant
FILE = re.compile(r"(desktop|tablet|mobile)-(light|dark)-(?:(?:default|dialog-open)(?:-[a-z0-9]{1,24})?"
                  r"|variant-[a-z0-9-]{1,64})\.png\Z")
VARIANT_KEY = re.compile(r"[A-Z][A-Z_]{0,31}\.[A-Z][A-Z0-9_]{0,31}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
CODE = re.compile(r"SBX-[A-Z0-9]+(?:-[A-Z0-9]+)*\Z")


class MockupsBlocked(ValueError):
    pass


def index_path(fixture: str) -> str:
    return f"analysis/fixtures/{fixture}/{FOLDER}/{INDEX}"


def file_name(viewport: str, theme: str, state: str, element: str | None = None) -> str:
    """element: the dialog of a DIALOG_OPEN capture, or (CHG-1079) the
    "<STATE>.<VARIANT>" of a VARIANT capture."""
    base = f"{viewport.lower()}-{theme.lower()}-{state.lower().replace('_', '-')}"
    if element and state == "VARIANT":
        base += "-" + element.lower().replace("_", "-").replace(".", "-")
    elif element:
        base += "-" + element.rsplit("-EL-", 1)[-1].lower().replace("-", "")[:24]
    return base + ".png"


def variants(spec: dict) -> list[str]:
    """CHG-1079: "<STATE>.<VARIANT>" of each named variant of the spec's states."""
    return sorted(f"{r['state']}.{r['variant']}" for r in spec.get("states") or [] if r.get("variant"))


def png_size(raw: bytes) -> tuple[int, int] | None:
    """(width, height) from the IHDR chunk, or None if not a PNG."""
    if len(raw) < 33 or raw[:8] != PNG_SIGNATURE or raw[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", raw[16:24])


def dialog_elements(spec: dict) -> list[str]:
    return sorted(c["element"] for c in spec.get("components") or []
                  if any(s.get("state") == "OPEN" for s in c.get("states") or []))


def required(spec: dict) -> set[tuple]:
    """(viewport, theme, state, element) the index must cover.
    CHG-1079: a named variant of a state ("VARIANT", "<STATE>.<VARIANT>"), once
    per viewport in the spec's first theme (a reference of the layout it
    opens; its colors are in the spec's criteria)."""
    out = set()
    for vp in spec["viewports"]:
        for theme in spec["themes"]:
            out.add((vp["code"], theme, "DEFAULT", None))
            for element in dialog_elements(spec):
                out.add((vp["code"], theme, "DIALOG_OPEN", element))
        for variant in variants(spec):
            out.add((vp["code"], spec["themes"][0], "VARIANT", variant))
    return out


def validate_index(index, spec: dict, prototype_sha256: str | None) -> list[str]:
    err = []
    if not isinstance(index, dict) or set(index) != {"schema_version", "fixture", "prototype",
                                                     "device_scale_factor", "captures"} \
            or index.get("schema_version") != SCHEMA:
        return ["MOCKUPS_INDEX_INVALID"]
    if index["fixture"] != spec.get("fixture"):
        err.append("MOCKUPS_FIXTURE_MISMATCH")
    proto = index["prototype"]
    if not isinstance(proto, dict) or set(proto) != {"content_sha256"} \
            or not SHA256.fullmatch(str(proto.get("content_sha256"))):
        err.append("MOCKUPS_INDEX_INVALID")
    elif proto["content_sha256"] != prototype_sha256:
        err.append("MOCKUPS_PROTOTYPE_STALE")
    dsf = index["device_scale_factor"]
    if dsf not in (1, 2):
        err.append("MOCKUPS_INDEX_INVALID")
        dsf = 1
    captures = index["captures"]
    if not isinstance(captures, list) or not captures or len(captures) > MAX_CAPTURES:
        return sorted(set(err + ["MOCKUPS_INDEX_INVALID"]))
    sizes = {vp["code"]: (vp["width"], vp["height"]) for vp in spec.get("viewports") or []}
    seen, files = set(), set()
    for row in captures:
        keys = {"file", "viewport", "theme", "state", "width", "height", "bytes", "sha256"}
        if (not isinstance(row, dict) or not keys <= set(row) <= keys | {"element", "variant"}
                or not FILE.fullmatch(str(row.get("file"))) or row.get("state") not in STATES
                or not SHA256.fullmatch(str(row.get("sha256")))
                or not all(isinstance(row.get(k), int) and row[k] > 0 for k in ("width", "height", "bytes"))
                or row["bytes"] > MAX_FILE_BYTES
                or ("element" in row) != (row.get("state") == "DIALOG_OPEN")
                or ("variant" in row) != (row.get("state") == "VARIANT")
                or ("variant" in row and not VARIANT_KEY.fullmatch(str(row["variant"])))
                or ("element" in row and not CODE.fullmatch(str(row["element"])))):
            err.append("MOCKUPS_INDEX_INVALID")
            continue
        if row["file"] != file_name(row["viewport"], row["theme"], row["state"],
                                    row.get("element") or row.get("variant")):
            err.append("MOCKUPS_FILE_NAME:" + row["file"])
        if row["viewport"] not in sizes or row["theme"] not in (spec.get("themes") or []):
            err.append("MOCKUPS_VIEWPORT_UNKNOWN:" + row["file"])
        elif (row["width"], row["height"]) != tuple(dsf * v for v in sizes[row["viewport"]]):
            err.append("MOCKUPS_SIZE:" + row["file"])
        key = (row["viewport"], row["theme"], row["state"], row.get("element") or row.get("variant"))
        if key in seen or row["file"] in files:
            err.append("MOCKUPS_DUPLICATE:" + row["file"])
        seen.add(key)
        files.add(row["file"])
    if sum(r.get("bytes", 0) for r in captures if isinstance(r, dict) and isinstance(r.get("bytes"), int)) \
            > MAX_TOTAL_BYTES:
        err.append("MOCKUPS_TOO_LARGE")
    for key in sorted(required(spec) - seen, key=str):
        err.append("MOCKUPS_MISSING:" + file_name(*key))
    for key in sorted(seen - required(spec), key=str):
        err.append("MOCKUPS_NOT_REQUIRED:" + file_name(*key))
    return sorted(set(err))


def check(root: Path, fixture: str, spec: dict | None, prototype_sha256: str | None) -> list[str]:
    """Problems of a ficha's mockups folder (CI, check_fichas)."""
    folder = Path(root) / "analysis/fixtures" / fixture / FOLDER
    ref = (spec or {}).get("mockups")
    if not folder.exists():
        return ["MOCKUPS_REFERENCE_WITHOUT_FOLDER:" + fixture] if ref else []
    if folder.is_symlink() or not folder.is_dir():
        return ["MOCKUPS_FOLDER_INVALID:" + fixture]
    if spec is None:
        return ["MOCKUPS_WITHOUT_SPEC:" + fixture]
    index_file = folder / INDEX
    if index_file.is_symlink() or not index_file.is_file():
        return ["MOCKUPS_INDEX_MISSING:" + fixture]
    raw_index = index_file.read_bytes()
    problems = []
    if not ref or ref.get("sha256") != hashlib.sha256(raw_index).hexdigest():
        problems.append("MOCKUPS_NOT_REFERENCED_BY_SPEC")
    try:
        index = json.loads(raw_index.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return [f"MOCKUPS_INDEX_INVALID:{fixture}"]
    problems += validate_index(index, spec, prototype_sha256)
    listed = {row["file"]: row for row in index.get("captures") or []
              if isinstance(row, dict) and isinstance(row.get("file"), str)}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if rel == INDEX:
            continue
        if path.is_dir() and not path.is_symlink():
            problems.append("MOCKUPS_FILE_NOT_IN_INDEX:" + rel)
            continue
        if path.is_symlink() or rel not in listed:
            problems.append("MOCKUPS_FILE_NOT_IN_INDEX:" + rel)
            continue
        row = listed[rel]
        raw = path.read_bytes()
        if len(raw) != row.get("bytes") or hashlib.sha256(raw).hexdigest() != row.get("sha256"):
            problems.append("MOCKUPS_FILE_SHA256:" + rel)
        elif png_size(raw) != (row.get("width"), row.get("height")):
            problems.append("MOCKUPS_FILE_NOT_PNG:" + rel)
    for rel in sorted(listed):
        if not (folder / rel).is_file():
            problems.append("MOCKUPS_FILE_MISSING:" + rel)
    return [f"{p}:{fixture}" for p in sorted(set(problems))]


def build_index(folder: Path, spec: dict, prototype_sha256: str, device_scale_factor: int,
                rows: list[dict]) -> dict:
    captures = []
    for row in rows:
        raw = (Path(folder) / row["file"]).read_bytes()
        width, height = png_size(raw)
        captures.append({**row, "width": width, "height": height, "bytes": len(raw),
                         "sha256": hashlib.sha256(raw).hexdigest()})
    return {"schema_version": SCHEMA, "fixture": spec["fixture"],
            "prototype": {"content_sha256": prototype_sha256},
            "device_scale_factor": device_scale_factor,
            "captures": sorted(captures, key=lambda r: r["file"])}


def index_text(index: dict) -> str:
    return json.dumps(index, indent=1, ensure_ascii=False) + "\n"


def capture(target: str, probe: dict, spec: dict, out: Path, executable: str | None = None,
            device_scale_factor: int = 1, timeout_ms: int = 15000) -> list[dict]:
    """Screenshot the private prototype (viewport size, not full page) for every
    required capture; external requests blocked (as measure.py). The dialog
    is opened with the probe's state whose "elements" include it."""
    from playwright.sync_api import sync_playwright
    from pilot.ux import measure
    measure._check_probe(probe)
    dialogs = dialog_elements(spec)
    openers = {}
    for element in dialogs:
        state = next((s for s in probe.get("states", []) if element in (s.get("elements") or [])), None)
        if state is None:
            raise MockupsBlocked("MOCKUPS_DIALOG_STATE_MISSING:" + element)
        openers[element] = state.get("actions", [])
    # CHG-1079: each named variant is opened with the probe state of the same
    # state and variant.
    variant_openers = {}
    for key in variants(spec):
        state_name, label = key.split(".", 1)
        state = next((s for s in probe.get("states", [])
                      if s.get("state") == state_name and s.get("variant") == label), None)
        if state is None:
            raise MockupsBlocked("MOCKUPS_VARIANT_STATE_MISSING:" + key)
        variant_openers[key] = state.get("actions", [])
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    server = None
    if target.startswith(("http://127.0.0.1:", "http://localhost:")):
        base = target.rstrip("/")
    else:
        server, base = measure._serve(Path(target))
    allowed = base.split("://", 1)[1].split("/", 1)[0]
    url = base + "/" + str(probe.get("entry", "/")).lstrip("/")
    rows = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(**({"executable_path": executable} if executable else {}))
            for vp in spec["viewports"]:
                context = browser.new_context(viewport={"width": vp["width"], "height": vp["height"]},
                                              device_scale_factor=device_scale_factor)
                context.route("**/*", lambda route: route.continue_()
                              if route.request.url.startswith(("data:", "blob:"))
                              or route.request.url.split("://", 1)[-1].split("/", 1)[0] == allowed
                              else route.abort())
                page = context.new_page()
                for theme in spec["themes"]:
                    page.emulate_media(color_scheme=theme.lower())
                    shots = [("DEFAULT", None, [], None)] + [("DIALOG_OPEN", e, openers[e], None) for e in dialogs]
                    if theme == spec["themes"][0]:
                        shots += [("VARIANT", None, variant_openers[v], v) for v in variants(spec)]
                    for state, element, actions, variant in shots:
                        page.goto(url, wait_until="networkidle", timeout=timeout_ms)
                        measure._apply_theme(page, probe, theme)
                        for action in actions:
                            if "click" in action:
                                page.locator(action["click"]).first.click(timeout=timeout_ms)
                            elif "fill" in action:
                                page.locator(action["fill"]).first.fill(str(action.get("value", "")),
                                                                        timeout=timeout_ms)
                            elif "press" in action:
                                page.keyboard.press(action["press"])
                            elif "hover" in action:
                                page.locator(action["hover"]).first.hover(timeout=timeout_ms)
                            elif "focus" in action:
                                page.locator(action["focus"]).first.focus(timeout=timeout_ms)
                        page.wait_for_timeout(300)
                        name = file_name(vp["code"], theme, state, element or variant)
                        page.screenshot(path=str(out / name), animations="disabled")
                        row = {"file": name, "viewport": vp["code"], "theme": theme, "state": state}
                        if element:
                            row["element"] = element
                        if variant:
                            row["variant"] = variant
                        rows.append(row)
                context.close()
            browser.close()
    finally:
        if server:
            server.shutdown()
            server.server_close()
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--target", required=True, help="private prototype folder or local http URL")
    c.add_argument("--probe", required=True)
    c.add_argument("--spec", required=True, help="the derived visual_spec.json (viewports, themes, dialogs)")
    c.add_argument("--prototype-sha256", required=True, help="the ficha's prototype content_sha256")
    c.add_argument("--out", required=True, help="analysis/fixtures/<fixture>/mockups")
    c.add_argument("--executable")
    c.add_argument("--device-scale-factor", type=int, default=1, choices=(1, 2))
    a = parser.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text("utf-8"))
    out = Path(a.out)
    for old in out.glob("*.png") if out.is_dir() else []:
        old.unlink()
    try:
        rows = capture(a.target, json.loads(Path(a.probe).read_text("utf-8")), spec, out, a.executable,
                       a.device_scale_factor)
    except MockupsBlocked as exc:
        print(str(exc))
        return 1
    index = build_index(out, spec, a.prototype_sha256, a.device_scale_factor, rows)
    problems = validate_index(index, spec, a.prototype_sha256)
    (out / INDEX).write_text(index_text(index), "utf-8")
    raw = (out / INDEX).read_bytes()
    print(f"MOCKUPS_CAPTURED:{len(rows)}")
    print(json.dumps({"index": index_path(spec["fixture"]), "sha256": hashlib.sha256(raw).hexdigest()}))
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
