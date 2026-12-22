"""CHG-1080: the visual gate fits its time cap, never hangs, and gives the
same verdict as before, case by case.

The gate as it was before CHG-1080 (playwright_gate.py read from main at PRE,
pinned, run WITHOUT its time cap) and the gate of today run the same suites on
the same pages with --mutation-check; they must give the same failures, case
by case (id, property, expected, observed, code):

- the visual suites of the Home (294 cases, with its session precondition) and
  of the login (178 cases, with filled fields and mocked answers), each on a
  page built from the suite itself (pilot/ux/suite_page.py: every hook, every
  style, size, position and state the suite asks for), correct and defective
  (styles, sizes and elements the suite does not expect), plus weak cases the
  mutation check must reject and cases at the edge of their tolerance;
- the synthetic login pages of CHG-1000 and main's real login page (Next dev
  server) with the repository's visible suite;
- a screen with a session: a case that erases or changes the session does not
  reach the next case, and the guard (without a session it goes to its
  login) is still checked, passing and failing.

Each comparison prints how many base checks and how many mutations went by the
one-call path and how many by the path of before.

Also: the network outside the two app ports stays blocked (another local port,
a redirect from the app to it, a WebSocket to it), a page that asks for
images on every resize does not hang the gate, and the Home suite with
mutation fits in half the cap with 11 ms per browser call (the examiner's
session).

Runs only in a route-rehearsal side job (GITHUB_JOB base/ref, suites-diff) or
with LF_GATE_EQUIVALENCE=1. Nothing is written to the repository.
"""
from __future__ import annotations

import copy
import http.server
import importlib.util
import json
import os
import socketserver
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot import pinned_repo  # noqa: E402
from pilot.ux import suite_page  # noqa: E402
from pilot.ux.test_chg1076_gate_equivalence import frontend  # noqa: E402,F401 (fixture)

# main just before CHG-1080 (Merge PR #1598).
PRE = "62557bf324901661a611115cd7ce12737c2b9e1e"
GATE = "pilot/worker_v08/playwright_gate.py"
HOME = "analysis/fixtures/sbx_saly_home/visual_tests.json"
LOGIN = "analysis/fixtures/sbx_saly_login/visual_tests.json"
ENABLED = (os.environ.get("LF_GATE_EQUIVALENCE") == "1"
           or (os.environ.get("GITHUB_ACTIONS") == "true"
               and os.environ.get("GITHUB_JOB") in ("base", "ref")))
pytestmark = pytest.mark.skipif(not ENABLED, reason="solo en route-rehearsal (suites-diff) "
                                                    "o con LF_GATE_EQUIVALENCE=1")
TIMEOUT_MS = 15000
EXAMINER_MS_PER_CALL = 11
HALF_CAP = 150


@pytest.fixture(scope="module")
def gates(tmp_path_factory):
    from pilot.worker_v08 import playwright_gate as new
    folder = tmp_path_factory.mktemp("pre") / "a" / "b"
    folder.mkdir(parents=True)
    (folder / "playwright_gate.py").write_bytes(pinned_repo.show(GATE, PRE))
    spec = importlib.util.spec_from_file_location("playwright_gate_pre_chg1080", folder / "playwright_gate.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    assert not hasattr(old, "IN_PAGE_JS") and hasattr(new, "IN_PAGE_JS")
    old.SUITE_BUDGET_SECONDS = 10 ** 6   # the gate of before, without its time cap
    return {"old": old, "new": new, "old_file": str(folder / "playwright_gate.py")}


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    from pilot.ux import test_chg1075_visual_suite_time as timing
    timing.browsers_path()
    with sync_playwright() as p:
        b = timing._browser(p)
        try:
            yield b
        finally:
            b.close()


GROUP_CASES = 100            # each run of a gate stays well under 10 minutes
RUN_LIMIT_SECONDS = 540


def run_process(gate_ref: str, cases: list[dict], tmp: Path, latency_ms: float = 0,
                limit: int = RUN_LIMIT_SECONDS, timeout_ms: int = TIMEOUT_MS) -> dict:
    """One gate on ``cases`` in its own process (pilot/ux/gate_compare.py).
    {"failures", "pending", "navigations", "seconds", "stats", "hung"}: a run
    still going at RUN_LIMIT_SECONDS is stopped; the case it was measuring is
    recorded as hung and the cases after it run in a new process."""
    total = {"failures": [], "pending": 0, "navigations": 0, "seconds": 0.0, "hung": [],
             "stats": {"base_one_call": 0, "base_before": 0, "mutations_one_call": 0, "mutations_before": 0}}
    rest = list(cases)
    while rest:
        n = len(list(tmp.glob("run-*.json")))
        cases_file, out, progress = tmp / f"run-{n}.json", tmp / f"out-{n}.json", tmp / f"progress-{n}.txt"
        cases_file.write_text(json.dumps(rest, ensure_ascii=False), "utf-8")
        argv = [sys.executable, "-m", "pilot.ux.gate_compare", "--gate", gate_ref, "--cases", str(cases_file),
                "--out", str(out), "--progress", str(progress), "--timeout-ms", str(timeout_ms)]
        if latency_ms:
            argv += ["--latency-ms", str(latency_ms)]
        try:
            subprocess.run(argv, cwd=ROOT, timeout=limit, check=True,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            seen = progress.read_text("utf-8").split() if progress.is_file() else []
            hung = seen[-1] if seen else rest[0]["id"]
            total["hung"].append(hung)
            total["failures"].append([hung, "hang", "termina", f"colgada a los {limit} s", "HANG"])
            total["seconds"] += limit
            index = [c["id"] for c in rest].index(hung)
            rest = rest[index + 1:]
            continue
        result = json.loads(out.read_text("utf-8"))
        for key in ("failures",):
            total[key] += result[key]
        for key in ("pending", "navigations", "seconds"):
            total[key] += result[key]
        for key, value in result["stats"].items():
            total["stats"][key] += value
        rest = []
    return total


def run_groups(gate_ref: str, cases: list[dict], tmp: Path, timeout_ms: int = TIMEOUT_MS) -> dict:
    total = None
    for start in range(0, len(cases), GROUP_CASES):
        part = run_process(gate_ref, cases[start:start + GROUP_CASES], tmp, timeout_ms=timeout_ms)
        if total is None:
            total = part
            continue
        for key in ("failures", "hung"):
            total[key] += part[key]
        for key in ("pending", "navigations", "seconds"):
            total[key] += part[key]
        for key, value in part["stats"].items():
            total["stats"][key] += value
    return total


def _jsonable(cases: list[dict]) -> list[dict]:
    return json.loads(json.dumps(cases))


def compare(name, gates, cases, tmp: Path, timeout_ms: int = TIMEOUT_MS) -> dict:
    """The gate before CHG-1080 and today's, case by case. A case where the
    one before failed with a navigation error (the route race this change
    removes: it differs from run to run on the same page) or hung is measured
    again on its own with the gate before, where nothing of an earlier case is
    still loading, and that verdict is the one compared."""
    cases = _jsonable(cases)
    old = run_groups(gates["old_file"], cases, tmp, timeout_ms)
    new = run_groups("new", cases, tmp, timeout_ms)
    raced = sorted({f[0] for f in old["failures"] if f[1] in ("navigation", "hang")})
    by_id = {c["id"]: c for c in cases}
    remeasured = {}
    for case_id in raced:
        alone = run_process(gates["old_file"], [by_id[case_id]], tmp, timeout_ms=timeout_ms)
        remeasured[case_id] = [f for f in alone["failures"] if f[0] == case_id]
    old_failures = []
    for item in old["failures"]:
        if item[0] in remeasured:
            if remeasured[item[0]] is not None:
                old_failures += remeasured[item[0]]
                remeasured[item[0]] = None
        else:
            old_failures.append(item)
    order = {c["id"]: i for i, c in enumerate(cases)}
    key = lambda f: (order.get(f[0], -1), f[0])  # noqa: E731
    old_failures.sort(key=key)
    new_failures = sorted(new["failures"], key=key)
    s = new["stats"]
    print(f"GATE_EQUIVALENCE_1080 {name}: {len(cases)} casos; antes {round(old['seconds'], 1)} s "
          f"{old['navigations']} navegaciones {old['stats']['mutations_before']} mutaciones; ahora "
          f"{round(new['seconds'], 1)} s {new['navigations']} navegaciones; base en una llamada "
          f"{s['base_one_call']}, base como antes {s['base_before']}; mutaciones en una llamada "
          f"{s['mutations_one_call']}, mutaciones como antes {s['mutations_before']}; fallas "
          f"{len(new_failures)}; carrera o cuelgue de la de antes {len(raced)} "
          f"{json.dumps(raced)}; colgadas {json.dumps(old['hung'])}")
    assert old["pending"] == new["pending"] == 0 and new["hung"] == []
    assert new_failures == old_failures
    return {"old": {**old, "failures": old_failures}, "new": {**new, "failures": new_failures}}


# --- suites on pages built from them ---------------------------------------------
def suite_cases(gate, rel: str) -> list[dict]:
    return gate.load_suite_file(ROOT, rel)


def weak_and_edge(gate, cases: list[dict]) -> list[dict]:
    """Weak cases (the mutation check must reject them: a property no value
    changes, a position measured against itself) and cases right at the
    edge of their tolerance (they pass: the one-call check cannot prove it and
    the path of before decides). Copies of the suite's own cases."""
    extra, keep = [], ("path", "selector", "viewport", "color_scheme", "setup", gate.CASE_PRECONDITION)
    base = lambda c: {k: c[k] for k in keep if k in c}  # noqa: E731
    with_css = [c for c in cases if c.get("css")][:3]
    with_box = [c for c in cases if c.get("box") and "width" in c["box"]][:3]
    with_rel = [c for c in cases if c.get("relative")][:3]
    for i, c in enumerate(with_css):
        extra.append({**base(c), "id": f"weak-not-mutable-{i}", "css": {"direction": "ltr"}})
    for i, c in enumerate(with_box):
        tol = c["box"].get("tolerance_px", 1)
        extra.append({**base(c), "id": f"edge-box-{i}",
                      "box": {"width": c["box"]["width"] + tol, "tolerance_px": tol}})
    for i, c in enumerate(with_rel):
        # its position measured against itself: every move moves both
        extra.append({**base(c), "id": f"weak-self-relative-{i}",
                      "relative": [{"selector": c["selector"], "tolerance_px": 3, "left": 0, "top": 0}]})
    out = []
    for case in extra:
        pre = case.pop(gate.CASE_PRECONDITION, None)
        checked = gate.check_case(case)
        if pre is not None:
            checked[gate.CASE_PRECONDITION] = pre
        out.append(checked)
    return out


def defective(suite: dict) -> dict:
    """The page a programmer could have written: some styles, sizes and
    positions not as the suite says, and one element missing."""
    broken = copy.deepcopy(suite)
    cases = broken["cases"]
    for i, case in enumerate(cases):
        if case.get("css") and i % 7 == 0:
            case["css"] = {**case["css"], **{k: "rgb(9, 9, 9)" for k in case["css"] if "color" in k}}
        if case.get("box") and "width" in case["box"] and i % 11 == 3:
            case["box"] = {**case["box"], "width": case["box"]["width"] + 37}
        if case.get("relative") and i % 9 == 5:
            case["relative"] = [{**case["relative"][0], "left": case["relative"][0].get("left", 0) + 60}]
    gone = cases[len(cases) // 2]["selector"]
    broken["cases"] = [c for c in cases if c["selector"] != gone]
    return broken


def _built(rel: str, broken: bool = False) -> dict:
    suite = json.loads((ROOT / rel).read_text("utf-8"))
    return suite_page.build(defective(suite) if broken else suite)


# --- a screen with a session (point 2 of the review) -----------------------------------
SESSION_PAGE = b"""<!doctype html><html><head><meta charset="utf-8"><title>s</title>
<style>main{display:block;width:300px} #who{display:block;width:280px;height:24px}
button{display:block;width:120px;height:30px}</style></head><body><main>
<span id="who">...</span><button id="wipe">wipe</button><button id="swap">swap</button></main>
<script>
const token = localStorage.getItem('sbx-demo-token');
if (!token && GUARD) { location.replace('/demo-login'); }
else {
  fetch('/api/demo/me').then(r => r.json()).then(j => {
    document.getElementById('who').textContent = (localStorage.getItem('sbx-demo-token') || 'none') + ':' + j.name;
  });
  document.getElementById('wipe').onclick = () => { localStorage.clear(); sessionStorage.clear();
    document.getElementById('who').textContent = 'none'; };
  document.getElementById('swap').onclick = () => { localStorage.setItem('sbx-demo-token', 'otro');
    document.getElementById('who').textContent = 'otro'; };
}
</script></body></html>"""


@contextmanager
def session_server(port: int, guard: bool):
    page = SESSION_PAGE.replace(b"GUARD", b"true" if guard else b"false")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = self.path.split("?")[0]
            body = page if path == "/demo" else b"<!doctype html><title>login</title><main>login</main>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True
    server = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()


def session_cases(gate) -> list[dict]:
    pre = gate.check_precondition({
        "storage": [{"area": "LOCAL", "key": "sbx-demo-token", "value": "abc"}],
        "responses": [{"method": "GET", "path": "/api/demo/me", "status": 200, "json": {"name": "Ana"}}],
        "guard": {"redirects_to": "/demo-login"}})
    who = {"path": "/demo", "selector": "#who", "viewport": {"width": 800, "height": 600}}
    raw = [
        {**who, "id": "s1-session", "text": "abc:Ana"},
        {**who, "id": "s2-wipes", "setup": [{"click": "#wipe"}, {"pause": 100}], "text": "none"},
        {**who, "id": "s3-after-wipe", "text": "abc:Ana"},
        {**who, "id": "s4-swaps", "setup": [{"click": "#swap"}, {"pause": 100}], "text": "otro"},
        {**who, "id": "s5-after-swap", "text": "abc:Ana"},
        {**who, "id": "s6-box", "css": {"display": "block"}, "box": {"width": 280, "tolerance_px": 2}},
    ]
    out = []
    for case in raw:
        checked = gate.check_case(case)
        checked[gate.CASE_PRECONDITION] = pre
        out.append(checked)
    return out


def test_session_never_passes_from_one_case_to_the_next(gates, tmp_path):
    new = gates["new"]
    with session_server(new.FRONTEND_PORT, guard=True):
        result = compare("sesion_entre_casos", gates, session_cases(new), tmp_path)
    assert result["new"]["failures"] == []    # s3 and s5 see the session again; the guard holds
    with session_server(new.FRONTEND_PORT, guard=False):
        result = compare("sesion_sin_guarda", gates, session_cases(new), tmp_path)
    assert [f[4] for f in result["new"]["failures"]] == ["BROWSER_PRECONDITION_GUARD_FAILED"]


# --- the network outside the two app ports (point 1 of the review) ---------------------
NET_PAGE = b"""<!doctype html><title>net</title><main id=m>net</main><script>
const out = {};
const tryit = async (k, f) => { try { await f(); out[k] = 'ok'; } catch (e) { out[k] = 'blocked'; } };
(async () => {
  await tryit('fetch_other_port', () => fetch('http://127.0.0.1:OTHER/f'));
  await tryit('fetch_redirect_out', () => fetch('/redirect-out'));
  await tryit('fetch_backend_port', () => fetch('http://127.0.0.1:BACKEND/b'));
  await tryit('fetch_outside', () => fetch('https://example.com/x'));
  const img = new Image(); img.src = 'http://127.0.0.1:OTHER/img.png';
  const ws = (url) => new Promise(res => { const s = new WebSocket(url); s.onopen = () => res('open');
    s.onerror = () => res('error'); setTimeout(() => res('timeout'), 3000); });
  out.ws_other = await ws('ws://127.0.0.1:OTHER/w');
  out.ws_app = await ws('ws://127.0.0.1:APP/w');
  document.title = 'done ' + JSON.stringify(out);
})();
</script>"""


def test_network_outside_the_app_ports_stays_blocked(gates, browser):
    gate = gates["new"]
    other_port = gate.FRONTEND_PORT + 1
    hits = {"other": [], "app": []}
    page_html = (NET_PAGE.replace(b"OTHER", str(other_port).encode())
                 .replace(b"BACKEND", str(gate.BACKEND_PORT).encode())
                 .replace(b"APP", str(gate.FRONTEND_PORT).encode()))

    class App(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits["app"].append(self.path + (" UPGRADE" if self.headers.get("Upgrade") else ""))
            if self.path == "/redirect-out":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{other_port}/after-redirect")
                self.end_headers()
                return
            body = page_html if self.path == "/" else b"x"
            self.send_response(400 if self.headers.get("Upgrade") else 200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Other(socketserver.BaseRequestHandler):
        def handle(self):
            hits["other"].append(self.request.recv(2048).split(b"\r\n")[0].decode(errors="replace"))
            try:
                self.request.sendall(b"HTTP/1.1 200 OK\r\nAccess-Control-Allow-Origin: *\r\n"
                                     b"Content-Length: 1\r\n\r\nx")
            except OSError:
                pass

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True
    servers = [Server(("127.0.0.1", port), handler) for port, handler in
               ((gate.FRONTEND_PORT, App), (other_port, Other), (gate.BACKEND_PORT, App))]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        context = gate.new_context(browser)
        page = context.new_page()
        page.goto(f"http://127.0.0.1:{gate.FRONTEND_PORT}/", timeout=TIMEOUT_MS)
        page.wait_for_function("document.title.startsWith('done')", timeout=30000)
        seen = json.loads(page.title()[5:])
        context.close()
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
    print("GATE_NETWORK_1080", json.dumps(seen), "otro_puerto:", hits["other"])
    assert hits["other"] == []          # nothing reached another local port, not even by a redirect
    assert seen["fetch_other_port"] == seen["fetch_redirect_out"] == seen["fetch_outside"] == "blocked"
    assert seen["fetch_backend_port"] == "ok"
    assert any(h.endswith("UPGRADE") for h in hits["app"])   # the app's own socket still connects


# --- the hang (finding 2 of the examiner) -----------------------------------------------
RESIZE_PAGE = b"""<!doctype html><html><head><meta charset="utf-8"><title>r</title>
<style>main{display:block;width:300px;height:40px;color:rgb(10, 20, 30)}</style></head>
<body><main id="m">r</main><script>
if (!localStorage.getItem('sbx-demo-token')) location.replace('/demo-login');
fetch('/api/demo/me');
let n = 0;
addEventListener('resize', () => { for (let i = 0; i < 20; i++) { const img = new Image();
  img.src = '/img/' + (n++) + '.png'; } fetch('/api/demo/me'); });
</script></body></html>"""


def test_requests_on_resize_never_hang_the_gate(gates, tmp_path):
    gate = gates["new"]

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.startswith("/img/"):
                time.sleep(0.02)
            body = RESIZE_PAGE if self.path.split("?")[0] == "/r" else b"x"
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True
    pre = gate.check_precondition({
        "storage": [{"area": "LOCAL", "key": "sbx-demo-token", "value": "abc"}],
        "responses": [{"method": "GET", "path": "/api/demo/me", "status": 200, "json": {"name": "Ana"}}]})
    sizes = [{"width": 1440, "height": 900}, {"width": 834, "height": 1112}, {"width": 390, "height": 844}]
    cases = []
    for i in range(45):
        case = gate.check_case({"id": f"r{i}", "path": "/r", "selector": "#m", "viewport": sizes[i % 3],
                                "css": {"color": "rgb(10, 20, 30)"}})
        case[gate.CASE_PRECONDITION] = pre
        cases.append(case)
    server = Server(("127.0.0.1", gate.FRONTEND_PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = run_process("new", json.loads(json.dumps(cases)), tmp_path,
                             latency_ms=EXAMINER_MS_PER_CALL, limit=180)
    finally:
        server.shutdown()
        server.server_close()
    assert result["hung"] == [], "GATE_HANG"
    print(f"GATE_RESIZE_1080: {len(cases)} casos en {result['seconds']} s, fallas {len(result['failures'])}")
    assert result["failures"] == [] and result["pending"] == 0


# --- time (finding 1 of the examiner) ----------------------------------------------------
# The suite is measured once per latency; its time bands in the real CI are in
# test_chg1080_gate_time_examiner.py and test_chg1080_gate_time_native.py.
_measured: dict = {}


def home_time(gates, tmp_path_factory, latency_ms: float) -> dict:
    if latency_ms not in _measured:
        gate = gates["new"]
        cases = suite_cases(gate, HOME)
        with suite_page.serve(gate.FRONTEND_PORT, _built(HOME)):
            result = run_process("new", json.loads(json.dumps(cases)), tmp_path_factory.mktemp("time"),
                                 latency_ms=latency_ms)
        s = result["stats"]
        print(f"GATE_TIME_1080 home: {len(cases)} casos con mutación y {latency_ms} ms más por llamada: "
              f"{round(result['seconds'], 1)} s (tope {gate.SUITE_BUDGET_SECONDS} s, objetivo {HALF_CAP} s); "
              f"mutaciones en una llamada {s['mutations_one_call']}, como antes {s['mutations_before']}")
        _measured[latency_ms] = result
    return _measured[latency_ms]


def test_home_suite_with_mutation_fits_half_the_cap(gates, tmp_path_factory):
    """294 cases with mutation, 11 ms more per browser call (the examiner's
    session), on a page that has the Home's elements and states."""
    assert gates["new"].SUITE_BUDGET_SECONDS == 300
    result = home_time(gates, tmp_path_factory, EXAMINER_MS_PER_CALL)
    assert result["failures"] == [] and result["pending"] == 0 and result["hung"] == []
    assert result["seconds"] <= HALF_CAP

