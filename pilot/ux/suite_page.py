"""CHG-1080: a static page built from a visual suite, for measuring the visual
gate on the screen the suite describes (not on two simple elements).

What it builds, from the suite alone (visual_tests.json: its cases, setups and
precondition), for any screen:
- one node per hook the suite selects ([data-sbx-el="..."], [data-sbx-part=
  "..."]), with the styles each case expects (css, box, font, asset, round)
  in each viewport and colour scheme, and in each state its setups reach;
- the positions its relative assertions ask for (left, top, bottom, centres,
  above), solved from a grid, inside the viewport;
- the states: a click on a hook adds a class to <html> (a drawer, a dialog,
  a variant), hover and focus are the real ones; the elements a setup clicks,
  hovers or focuses are on top and inside the viewport, as a page's controls;
- the precondition: without the stored session the page goes where the guard
  says; with it, it asks for the precondition's answers (the gate answers);
- a framework's load: it asks for a number of small scripts on every load (a
  development server's chunks), so each load costs requests through the
  gate's routes, as a real screen does.

It is a test fixture: it is served by the test that uses it, never written to
the repository, and it contains no prototype content (only what the public
suite says). Nothing in the gate knows about it.
"""
from __future__ import annotations

import html
import json
import re
from collections import defaultdict

HOOK = re.compile(r'\[(data-sbx-el|data-sbx-part)="([A-Z0-9:_-]{1,120})"\]\Z')
DEFAULT_SIZE = {"width": 96, "height": 24}
CONTAINER_HEIGHT = 360
GAP = 6
SCRIPTS_PER_LOAD = 24
SCRIPT_PREFIX = "/__suite_page__/chunk-"


def _hook(selector: str):
    m = HOOK.match(selector or "")
    return (m.group(1), m.group(2)) if m else None


def _state_key(setup) -> str:
    """What a setup leaves on screen: the hooks it clicks, hovers and focuses
    (two setups that differ only in an answer or a filled value end in the
    same state of this page)."""
    acts = _actors(setup)
    steps = [{kind: sel} for kind in ("click", "hover", "focus") for sel in acts[kind]]
    return json.dumps(steps, sort_keys=True)


def _actors(setup) -> dict:
    """The hooks a setup acts on, by kind (click, hover, focus, fill)."""
    out = defaultdict(list)
    for step in setup or []:
        kind, value = next(iter(step.items()))
        if kind in ("click", "hover", "focus") and _hook(value):
            out[kind].append(value)
        elif kind == "fill" and isinstance(value, dict) and _hook(value.get("selector")):
            out["fill"].append(value["selector"])
    return out


def _scheme(case) -> str:
    return case.get("color_scheme") or "light"


def _width(case) -> int:
    return (case.get("viewport") or {"width": 1280})["width"]


def _height(case) -> int:
    return (case.get("viewport") or {"height": 720})["height"]


def build(suite: dict, scripts: int = SCRIPTS_PER_LOAD) -> dict:
    """{"html": the page, "paths": what the server must answer}."""
    cases = [c for c in suite.get("cases", []) if _hook(c.get("selector"))]
    pre = suite.get("precondition") or {}
    hooks: dict[str, int] = {}
    triggers: set[str] = set()
    focusable: set[str] = set()
    inputs: set[str] = set()

    def index(selector: str) -> int:
        if selector not in hooks:
            hooks[selector] = len(hooks)
        return hooks[selector]

    for case in cases:
        index(case["selector"])
        for rel in case.get("relative") or []:
            if _hook(rel["selector"]):
                index(rel["selector"])
        acts = _actors(case.get("setup"))
        for sel in acts["click"] + acts["hover"] + acts["fill"]:
            triggers.add(sel)
            index(sel)
        for sel in acts["focus"]:
            focusable.add(sel)
            triggers.add(sel)
            index(sel)
        for sel in acts["fill"]:
            inputs.add(sel)
        for step in case.get("setup") or []:
            kind, value = next(iter(step.items()))
            if kind == "wait" and _hook(value):
                index(value)

    # groups: (viewport width, height, scheme, state key) -> cases measured there
    groups: dict[tuple, list] = defaultdict(list)
    for case in cases:
        groups[(_width(case), _height(case), _scheme(case), _state_key(case.get("setup")))].append(case)
    views = sorted({(w, h, sch) for (w, h, sch, _k) in groups})

    def size_of(sel: str, measured: list) -> dict:
        size = dict(DEFAULT_SIZE)
        for case in measured:
            if case["selector"] != sel:
                continue
            box = case.get("box") or {}
            for key in ("width", "height"):
                if key in box:
                    size[key] = box[key]
            if case.get("round"):
                side = size.get("height", size["width"])
                size["width"] = size["height"] = side
        return size

    def grid(view, measured: list) -> dict:
        width, height, _ = view
        order = sorted(hooks, key=lambda s: (s not in triggers, hooks[s]))
        boxes, x, y, row = {}, GAP, GAP, 0
        for sel in order:
            size = size_of(sel, measured)
            w, h = min(size["width"], width - 2 * GAP), size["height"]
            if x + w > width - GAP and x > GAP:
                x, y, row = GAP, y + row + GAP, 0
            boxes[sel] = {"x": x, "y": y, "w": size["width"], "h": h}
            x += w + GAP
            row = max(row, h)
        return boxes

    def pin(boxes: dict, measured: list) -> None:
        """Positions the suite gives in the page (box x/y) are where they are."""
        for case in measured:
            box = case.get("box") or {}
            for key, side in (("x", "x"), ("y", "y")):
                if key in box:
                    boxes[case["selector"]][side] = box[key]

    def solve(boxes: dict, measured: list, view) -> None:
        width, _, _ = view
        pin(boxes, measured)
        vertical = {c["selector"] for c in measured for rel in c.get("relative") or []
                    if any(k in rel for k in ("top", "bottom", "center_y", "center_y_top"))}
        for case in measured:
            for rel in case.get("relative") or []:
                other = boxes.get(rel["selector"])
                if other is not None and "bottom" in rel and not any(
                        c["selector"] == rel["selector"] and "height" in (c.get("box") or {})
                        for c in measured):
                    other["h"] = max(other["h"], CONTAINER_HEIGHT)   # a container: room inside
        for _ in range(4):
            pin(boxes, measured)
            for case in measured:
                me = boxes[case["selector"]]
                for rel in case.get("relative") or []:
                    other = boxes.get(rel["selector"])
                    if other is None:
                        continue
                    if "left" in rel and "right" in rel:   # it spans the anchor
                        me["w"] = other["w"] + rel["right"] - rel["left"]
                    if "top" in rel and "bottom" in rel:
                        me["h"] = other["h"] + rel["bottom"] - rel["top"]
                    if "left" in rel:
                        me["x"] = other["x"] + rel["left"]
                    if "right" in rel:
                        me["x"] = other["x"] + other["w"] + rel["right"] - me["w"]
                    if "center_x" in rel:
                        me["x"] = other["x"] + other["w"] / 2 + rel["center_x"] - me["w"] / 2
                    if "center_x_right" in rel:
                        me["x"] = other["x"] + other["w"] + rel["center_x_right"] - me["w"] / 2
                    if "top" in rel:
                        me["y"] = other["y"] + rel["top"]
                    if "bottom" in rel:
                        me["y"] = other["y"] + other["h"] + rel["bottom"] - me["h"]
                    if "center_y" in rel:
                        me["y"] = other["y"] + other["h"] / 2 + rel["center_y"] - me["h"] / 2
                    if "center_y_top" in rel:
                        me["y"] = other["y"] + rel["center_y_top"] - me["h"] / 2
        # "above" last, once the rest is in place: right above it, as a page
        # lays them out (a mutation that moves one of them then shows)
        for _ in range(8):   # chains: a above b above c ...
            for case in measured:
                me = boxes[case["selector"]]
                for rel in case.get("relative") or []:
                    other = boxes.get(rel["selector"])
                    if other is None or not rel.get("above"):
                        continue
                    if case["selector"] in vertical:
                        other["y"] = me["y"] + me["h"] + 2
                    else:
                        me["y"] = other["y"] - me["h"] - 2
        for case in measured:
            if case.get("inside_viewport") and not case.get("relative"):
                me = boxes[case["selector"]]
                me["x"] = max(0, min(me["x"], width - me["w"]))
        pin(boxes, measured)

    def media(view) -> str:
        width, height, scheme = view
        return f"(width: {width}px) and (height: {height}px) and (prefers-color-scheme: {scheme})"

    def prefix(state: str) -> str:
        setup = json.loads(state)   # the steps _state_key kept
        acts = _actors(setup)
        css = "html" + "".join(f".k{hooks[s]}" for s in acts["click"])
        css += "".join(f":has({s}:hover)" for s in acts["hover"])
        css += "".join(f":has({s}:focus)" for s in acts["focus"])
        return css

    def declarations(sel: str, box: dict, measured: list) -> str:
        decl = {"left": f"{box['x']}px", "top": f"{box['y']}px",
                "width": f"{box['w']}px", "height": f"{box['h']}px"}
        for case in measured:
            if case["selector"] != sel:
                continue
            decl.update(case.get("css") or {})
            if "font" in case:
                decl["font-family"] = f"{case['font']}, sans-serif"
            if "asset" in case:
                decl["background-image"] = f'url("{case["asset"]}")'
            if case.get("round"):
                decl["border-radius"] = "50%"
            if "alpha" in case:
                alpha = (case["alpha"]["min"] + case["alpha"]["max"]) / 2
                decl["background-color"] = f"rgba(10, 20, 30, {alpha})"
        return "; ".join(f"{k}: {v}" for k, v in decl.items())

    rules = []
    defaults = {}
    for view in views:
        default_cases = groups.get((*view, _state_key(None)), [])
        boxes = grid(view, default_cases)
        solve(boxes, default_cases, view)
        defaults[view] = boxes
        body = [f"{sel} {{ {declarations(sel, box, default_cases)} }}" for sel, box in boxes.items()]
        rules.append(f"@media {media(view)} {{\n" + "\n".join(body) + "\n}")
    for (width, height, scheme, state), measured in groups.items():
        if state == _state_key(None):
            continue
        view = (width, height, scheme)
        boxes = {sel: dict(box) for sel, box in defaults[view].items()}
        for case in measured:
            size = size_of(case["selector"], measured)
            boxes[case["selector"]].update(w=size["width"], h=size["height"])
        solve(boxes, measured, view)
        touched = {c["selector"] for c in measured} | {r["selector"] for c in measured
                                                         for r in c.get("relative") or []}
        body = [f"{prefix(state)} {sel} {{ {declarations(sel, boxes[sel], measured)} }}"
                for sel in sorted(touched) if sel in boxes]
        rules.append(f"@media {media(view)} {{\n" + "\n".join(body) + "\n}")

    nodes = []
    texts = {c["selector"]: c["text"] for c in cases if "text" in c}
    for sel, number in sorted(hooks.items(), key=lambda item: item[1]):
        attr, value = _hook(sel)
        extra = ' tabindex="0"' if sel in focusable else ""
        # no style attribute, as in a page built with classes: the gate must
        # restore an element that had none (CHG-1080)
        extra += ' class="trigger"' if sel in triggers else ""
        if sel in inputs:
            nodes.append(f'<input {attr}="{html.escape(value)}" data-k="{number}"{extra}>')
        else:
            tag = "button" if sel in triggers else "div"
            nodes.append(f'<{tag} {attr}="{html.escape(value)}" data-k="{number}"{extra}>'
                         f'{html.escape(texts.get(sel, ""))}</{tag}>')
    storage = pre.get("storage") or []
    guard = (pre.get("guard") or {}).get("redirects_to")
    gets = [r["path"] for r in pre.get("responses") or [] if r.get("method") == "GET"]
    script = f"""
const need = {json.dumps([[s["area"], s["key"]] for s in storage])};
const guard = {json.dumps(guard)};
const missing = need.some(([area, key]) => (area === 'LOCAL' ? localStorage : sessionStorage).getItem(key) === null);
if (missing && guard) {{ location.replace(guard); }}
else {{
  for (const p of {json.dumps(gets)}) fetch(p).catch(() => {{}});
  document.addEventListener('click', (e) => {{
    const node = e.target.closest('[data-k]');
    if (node) document.documentElement.classList.add('k' + node.dataset.k);
  }});
}}
"""
    chunks = "".join(f'<script src="{SCRIPT_PREFIX}{i}.js"></script>' for i in range(scripts))
    page = ("<!doctype html><html><head><meta charset=\"utf-8\"><title>suite page</title>"
            "<style>html, body { margin: 0; } #root { position: relative; width: 100vw; height: 100vh; "
            "overflow: clip; } [data-k] { position: absolute; box-sizing: border-box; margin: 0; padding: 0; "
            "border: 0; pointer-events: none; font: 400 14px/20px sans-serif; color: rgb(0, 0, 0); "
            "background: transparent; }\n[data-k].trigger { z-index: 1000 !important; pointer-events: auto !important; }\n"
            + "\n".join(rules) + "</style>" + chunks + "</head><body>"
            "<div id=\"root\">" + "".join(nodes) + "</div><script>" + script + "</script></body></html>")
    paths = sorted({c.get("path", "/").split("?")[0] for c in cases})
    return {"html": page, "paths": paths, "guard": guard, "hooks": len(hooks)}


def serve(port: int, built: dict, delay_s: float = 0.0):
    """A threaded local server for the built page (a context manager)."""
    import contextlib
    import http.server
    import socketserver
    import threading
    import time

    pages = {path: built["html"] for path in built["paths"]}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = self.path.split("?")[0]
            if path.startswith(SCRIPT_PREFIX):
                if delay_s:
                    time.sleep(delay_s)
                body, kind = b"void 0;", "text/javascript"
            elif path in pages:
                body, kind = pages[path].encode("utf-8"), "text/html; charset=utf-8"
            else:
                body, kind = b"<!doctype html><title>other</title><main>other</main>", "text/html"
            try:
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass   # the browser moved on

        def log_message(self, *args):
            pass

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    @contextlib.contextmanager
    def running():
        server = Server(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield server
        finally:
            server.shutdown()
            server.server_close()
    return running()


def call_latency(ms: float):
    """A context manager that makes every Playwright protocol call take at
    least ``ms`` more (the examiner's session measured about 11 ms a call):
    the time of a suite then counts its calls as that session would."""
    import asyncio
    import contextlib
    from playwright._impl import _connection

    @contextlib.contextmanager
    def patched():
        original = _connection.Channel.send

        async def send(self, *args, **kwargs):
            await asyncio.sleep(ms / 1000)
            return await original(self, *args, **kwargs)
        _connection.Channel.send = send
        try:
            yield
        finally:
            _connection.Channel.send = original
    return patched()
