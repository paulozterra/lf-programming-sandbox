"""CHG-1000: measure a page in a real browser (UX routine).

Used twice, with the same probe format:
- on the decrypted prototype, in the routine's private temporary folder, to
  derive the visual spec (derive_spec.py);
- on the integrated FRONTEND, for the post-integration review (the probe then
  maps each element to its hook, [data-sbx-el="<code>"]).

Every viewport x theme x state: the box (x, y, width, height) and a fixed set of
computed styles of each mapped element and region. External requests are
blocked, so nothing leaves the machine and the measure does not depend on the
network. The output stays private (it is derived from the prototype): only the
spec derived from it, after the leak check, reaches the repository.

Probe (SBX_UX_PROBE_V1, private, written by the routine):
{"probe": "SBX_UX_PROBE_V1", "entry": "index.html" | "/route",
 "theme": {"mode": "media"} | {"mode": "attribute", "selector": "html",
           "attribute": "data-theme", "values": {"LIGHT": "light", "DARK": "dark"}},
 "elements": {"<element code>": "<selector>", ...},
 "regions": {"<REGION>": "<selector>", ...},
 "states": [{"state": "GENERAL_ERROR", "elements": ["<element code>", ...],
             "actions": [{"click": "<selector>"} | {"fill": "<selector>", "value": "x"}]}]}
A state measures only its "elements" (all of them if omitted).
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import socketserver
import sys
import threading
from pathlib import Path

STYLE_PROPS = ("font-family", "font-size", "font-weight", "line-height", "color", "background-color",
               "border-radius", "border-top-width", "border-top-color", "box-shadow", "padding-top",
               "padding-right", "padding-bottom", "padding-left", "gap", "opacity", "text-align",
               "display", "position", "justify-content", "align-items")
# background-image may carry a url of the prototype: only whether there is one.
STYLE_JS = """(el, props) => {
  const cs = getComputedStyle(el);
  const out = {};
  for (const p of props) out[p] = cs.getPropertyValue(p).trim();
  const bg = cs.getPropertyValue('background-image');
  out['background-image'] = bg === 'none' ? 'none' : (bg.includes('gradient') ? 'GRADIENT' : 'IMAGE');
  return out;
}"""


class MeasureBlocked(ValueError):
    pass


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):   # no request log: paths of the prototype stay private
        return


def _serve(folder: Path):
    handler = functools.partial(_Quiet, directory=str(folder))
    server = socketserver.TCPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _check_probe(probe: dict) -> None:
    if not isinstance(probe, dict) or probe.get("probe") != "SBX_UX_PROBE_V1" \
            or not isinstance(probe.get("elements"), dict) or not probe["elements"]:
        raise MeasureBlocked("UX_PROBE_INVALID")
    theme = probe.get("theme", {"mode": "media"})
    if theme.get("mode") not in ("media", "attribute"):
        raise MeasureBlocked("UX_PROBE_THEME_INVALID")


def _apply_theme(page, probe: dict, theme: str) -> None:
    spec = probe.get("theme", {"mode": "media"})
    if spec["mode"] == "attribute":
        page.evaluate("([s, a, v]) => document.querySelector(s).setAttribute(a, v)",
                      [spec["selector"], spec["attribute"], spec["values"][theme]])


def measure(page, base_url: str, probe: dict, viewports: list[dict], themes: list[str],
            timeout_ms: int = 15000, shots: Path | None = None) -> dict:
    """shots: private folder for one screenshot per viewport, theme and state
    (post-integration review); never inside the repository."""
    _check_probe(probe)
    entry = probe.get("entry", "/")
    url = base_url + ("/" + entry.lstrip("/"))
    samples = []
    states = [{"state": "DEFAULT", "actions": []}] + list(probe.get("states", []))
    for vp in viewports:
        page.set_viewport_size({"width": vp["width"], "height": vp["height"]})
        for theme in themes:
            page.emulate_media(color_scheme=theme.lower())
            for state in states:
                page.goto(url, wait_until="networkidle", timeout=timeout_ms)
                _apply_theme(page, probe, theme)
                for action in state.get("actions", []):
                    if "click" in action:
                        page.locator(action["click"]).first.click(timeout=timeout_ms)
                    elif "fill" in action:
                        page.locator(action["fill"]).first.fill(str(action.get("value", "")), timeout=timeout_ms)
                    elif "press" in action:
                        page.keyboard.press(action["press"])
                page.wait_for_timeout(150)
                if shots is not None:
                    page.screenshot(path=str(Path(shots) / f"{vp['code']}_{theme}_{state['state']}.png"))
                only = set(state.get("elements") or [])
                for target, mapping in (("element", probe["elements"]), ("region", probe.get("regions", {}))):
                    for code, selector in mapping.items():
                        if only and code not in only:
                            continue
                        found = page.locator(selector)
                        sample = {"viewport": vp["code"], "theme": theme, "state": state["state"],
                                  "target": target, "code": code}
                        if found.count() == 0 or not found.first.is_visible():
                            samples.append({**sample, "visible": False})
                            continue
                        item = found.first
                        rect = item.bounding_box()
                        samples.append({**sample, "visible": True,
                                        "rect": {k: round(rect[k], 1) for k in ("x", "y", "width", "height")},
                                        "styles": item.evaluate(STYLE_JS, list(STYLE_PROPS))})
    return {"measurements": "SBX_UX_MEASUREMENTS_V1", "viewports": viewports, "themes": themes,
            "samples": samples}


def run(folder_or_url: str, probe: dict, viewports: list[dict], themes: list[str],
        executable: str | None = None, shots: Path | None = None) -> dict:
    from playwright.sync_api import sync_playwright
    server = None
    if folder_or_url.startswith("http://127.0.0.1:") or folder_or_url.startswith("http://localhost:"):
        base = folder_or_url.rstrip("/")
    else:
        server, base = _serve(Path(folder_or_url))
    allowed = base.split("://", 1)[1].split("/", 1)[0]
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(**({"executable_path": executable} if executable else {}))
            context = browser.new_context()
            blocked = {"count": 0}

            def guard(route):
                host = route.request.url.split("://", 1)[-1].split("/", 1)[0]
                if route.request.url.startswith(("data:", "blob:")) or host == allowed:
                    return route.continue_()
                blocked["count"] += 1
                return route.abort()
            context.route("**/*", guard)
            page = context.new_page()
            result = measure(page, base, probe, viewports, themes, shots=shots)
            result["external_requests_blocked"] = blocked["count"]
            browser.close()
            return result
    finally:
        if server:
            server.shutdown()
            server.server_close()


def main(argv=None) -> int:
    from pilot.ux import ux_request
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", required=True, help="private prototype folder or local http URL")
    parser.add_argument("--probe", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--executable", help="pinned Chromium (examiner_env.sh) when not the default")
    a = parser.parse_args(argv)
    cfg = ux_request.config()
    result = run(a.target, json.loads(Path(a.probe).read_text("utf-8")), cfg["viewports"], cfg["themes"],
                 a.executable)
    Path(a.out).write_text(json.dumps(result, indent=1), "utf-8")
    print(f"UX_MEASURED:{len(result['samples'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
