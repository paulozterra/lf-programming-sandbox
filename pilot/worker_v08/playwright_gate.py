#!/usr/bin/env python3
"""T5 trusted Worker browser acceptance: local backend + frontend + Chromium.

This is an ordinary AcceptanceCommand, so the existing verified Worker
runs it for either visible commands or an independent encrypted oracle.
No examiner material is read here. No model and no external browser traffic.
"""
from __future__ import annotations
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import re
import ipaddress
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import weakref
from urllib.parse import urlparse

# Fixed toolchain pin: installed only by trusted Worker CI, never by proposals.
PLAYWRIGHT_VERSION = "1.56.0"
BROWSERS_DIR = "/tmp/lf-playwright-browsers"
PYTHON_RUNTIME = Path("/tmp/lf-python-runtime/bin/python")
FRONTEND_PORT = 3000
BACKEND_PORT = 8080


class BrowserBlocked(RuntimeError):
    pass


# CHG-1080: the browser itself lets through only the two loopback app ports;
# every other URL goes to the gate's handler, which aborts it (or lets it
# through, if local_url says it is local after all: the pattern is narrower,
# never wider). Before, every request of the page, local or not, went through
# a Python handler only to be let through: one call each.
OUTSIDE = re.compile(r"^(?!https?://(?:localhost|127\.0\.0\.1|\[::1\]):(?:%d|%d)(?:[/?#]|$))"
                     % (FRONTEND_PORT, BACKEND_PORT))


# CHG-1080: and below the handlers, the network itself: the context sends
# everything through a proxy that does not exist, except the two app ports
# ("<-loopback>" removes Chromium's implicit bypass of loopback). A redirect
# from the app to another host or port (which Playwright does not pass to a
# route handler: before, it went out) and any socket the handlers do not see
# fail at the network.
def gate_proxy() -> dict:
    hosts = ("127.0.0.1", "localhost", "[::1]")
    return {"server": "http://127.0.0.1:9",
            "bypass": ",".join(["<-loopback>"] + [f"{h}:{port}" for h in hosts
                                                  for port in (FRONTEND_PORT, BACKEND_PORT)])}


def _web_socket(ws) -> None:
    # A socket outside the app is never connected: it is left to the page
    # unanswered. (Before, ws.close() was called here: it waits for an answer
    # the browser only sends once this handler returns, so the gate hung.)
    if local_url(ws.url):
        ws.connect_to_server()


def block_outside(context) -> None:
    """Network from Chromium never leaves the two loopback app ports."""
    context.route(OUTSIDE, lambda route:
                  route.continue_() if local_url(route.request.url)
                  else route.abort("blockedbyclient"))
    context.route_web_socket("**/*", _web_socket)


def new_context(browser):
    """The gate's browser context (service workers blocked, CHG-1080 network)."""
    context = browser.new_context(service_workers="block", proxy=gate_proxy())
    block_outside(context)
    return context


def local_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return (parsed.scheme in ("http", "https", "ws", "wss")
                and parsed.hostname in ("localhost", "127.0.0.1", "::1")
                and parsed.username is None and parsed.password is None
                and parsed.port in (FRONTEND_PORT, BACKEND_PORT))
    except ValueError:
        return False


def check_path(path: str) -> str:
    if (not isinstance(path, str) or not path.startswith("/")
            or path.startswith("//") or "\\" in path or "\r" in path or "\n" in path):
        raise BrowserBlocked("BROWSER_PATH_INVALID")
    return path


CASE_KEYS = {"id", "path", "selector", "text", "title", "count", "css", "box",
             "viewport", "derived_from", "pending_lot", "color_scheme",
             "setup", "font", "asset", "alpha", "relative", "round", "inside_viewport"}
# CHG-0761: "derived_from" is a provenance note (e.g. the contract token a
# corrected value comes from). Data only: never asserted, never executed.
# "pending_lot" names the native task whose lot implements the case (see
# pending_reason): data only, it can postpone a case, never weaken it.
BOX_KEYS = {"width", "height", "x", "y", "tolerance_px"}
# CHG-1000 (visual criteria of SBX_VISUAL_SPEC_V1, pilot/ux/visual_tests.py):
# "color_scheme" ("light" | "dark") emulates prefers-color-scheme before the
# page loads; box "x"/"y" are the element's position in the viewport, with the
# same tolerance as width/height. Both are optional: a case without them is
# checked exactly as before.
COLOR_SCHEMES = ("light", "dark")
BOX_SIZE = ("width", "height")
BOX_POSITION = ("x", "y")
CSS_PROPERTY = re.compile(r"[a-z-]{1,48}\Z")
CASE_ID = re.compile(r"[A-Za-z0-9_.-]{1,96}\Z")
MAX_CASES = 300          # CHG-1079 (owner 22/12/2026): 200 -> 300, the Home v3 with its variants
# CHG-1245: MAX_CASES is the cap of one file; one run over a suite folder has its
# own. 291 cases took up to 143 s of SUITE_BUDGET_SECONDS in CI: 450 is about
# 220 s of those 300 (600 does not fit).
MAX_SUITE_CASES = 450
# CHG-1246: the folder adds up every characterization ever integrated, so it is
# run in groups of MAX_SUITE_CASES, in suite order: "--group 2/3" is the second
# of three commands, each with its own app and time limit; "--group all" runs
# every group in turn (CI). The groups are cut over the whole folder, so no case
# is left out: a folder that needs more groups than declared is refused.
MAX_SUITE_GROUPS = 4
GROUP = re.compile(r"([1-9])/([1-9])\Z")
TOO_MANY_CASES = "BROWSER_SUITE_TOO_MANY_CASES"   # followed by :<cases>:<cap>
# CHG-1077 (owner 21/12/2026: what the visual spec defines must be enforceable).
# All optional; a case without them is checked exactly as before.
# - "setup": declarative steps, data only, that bring the page to a state
#   before the assertions (an open dialog, a field error, processing). A step is
#   one of {"mock": {method, path, status[, json]}} (a deterministic answer of a
#   local API path, e.g. the contract's error; the real backend is never needed),
#   {"hold": {method, path}} (the request never answers: processing state),
#   {"fill": {selector, value}}, {"click": sel}, {"wait": sel}, {"hover": sel},
#   {"focus": sel}, {"pause": ms} (at most 2000: lets a state change render).
# - "font": the first family of the computed font-family (the font the page asks
#   for, e.g. "Inter"), case-insensitive, quotes ignored.
# - "asset": a public path (e.g. /brand/x.jpg) that the element renders as its
#   CSS background-image (or as an <img> src).
# - "alpha": {"min", "max"}: effective opacity of the element's background
#   (background alpha times its own and its ancestors' opacity): a veil.
# - "relative": up to 4 {"selector", "tolerance_px", <keys>}: the element's box
#   against an anchor's box. Keys: left, right, top, bottom, center_x, center_y,
#   width (element minus anchor, same edge, in px), center_x_right (element's
#   center minus the anchor's right edge), center_y_top (element's center minus
#   the anchor's top edge) and "above": true (the element ends above the
#   anchor's top).
# - "round": true: a circle (square box, radius of at least half its side).
# - "inside_viewport": true: the element is fully inside the window width and
#   the page has no horizontal overflow (vertical scrolling is normal).
SETUP_STEPS = ("mock", "hold", "fill", "click", "wait", "hover", "focus", "pause")
SETUP_MAX_STEPS = 12
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
RELATIVE_KEYS = ("left", "right", "top", "bottom", "center_x", "center_y", "width",
                 "center_x_right", "center_y_top")
FONT_NAME = re.compile(r"[A-Za-z0-9 _-]{1,64}\Z")


def _selector_ok(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 512


def check_setup(setup) -> None:
    if not isinstance(setup, list) or not 0 < len(setup) <= SETUP_MAX_STEPS:
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    for step in setup:
        if not isinstance(step, dict) or len(step) != 1 or next(iter(step)) not in SETUP_STEPS:
            raise BrowserBlocked("BROWSER_CASE_INVALID")
        kind, value = next(iter(step.items()))
        if kind in ("mock", "hold"):
            keys = {"method", "path", "status", "json"} if kind == "mock" else {"method", "path"}
            required = {"method", "path", "status"} if kind == "mock" else {"method", "path"}
            if (not isinstance(value, dict) or not required <= set(value) <= keys
                    or value["method"] not in HTTP_METHODS or "?" in str(value["path"])):
                raise BrowserBlocked("BROWSER_CASE_INVALID")
            check_path(value["path"])
            if kind == "mock" and not (type(value["status"]) is int and 100 <= value["status"] <= 599):
                raise BrowserBlocked("BROWSER_CASE_INVALID")
            if "json" in value and (not isinstance(value["json"], dict)
                                    or len(json.dumps(value["json"])) > 2048):
                raise BrowserBlocked("BROWSER_CASE_INVALID")
        elif kind == "fill":
            if (not isinstance(value, dict) or set(value) != {"selector", "value"}
                    or not _selector_ok(value["selector"]) or not isinstance(value["value"], str)
                    or len(value["value"]) > 128):
                raise BrowserBlocked("BROWSER_CASE_INVALID")
        elif kind == "pause":
            if not (type(value) is int and 0 < value <= 2000):
                raise BrowserBlocked("BROWSER_CASE_INVALID")
        elif not _selector_ok(value):
            raise BrowserBlocked("BROWSER_CASE_INVALID")


# CHG-1079: a screen that needs a session (or any client state) to show
# itself declares, once per suite file, what must exist BEFORE the page loads:
# fictitious entries of the browser's sessionStorage/localStorage and the local
# API answers the screen asks for. Data only, derived from the ficha by the UX
# routine (visual_spec.precondition). The gate applies it before each case's
# page load and clears it after, so nothing passes from one case to the next;
# a state's own "mock" answers over it. A suite without it runs exactly as
# before, with the same calls.
PRECONDITION_KEY = "precondition"
CASE_PRECONDITION = "_precondition"
STORAGE_AREAS = ("SESSION", "LOCAL")
STORAGE_KEY = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
STORAGE_VALUE = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
PRECONDITION_MAX_BYTES = 16384
# The empty same-origin page where the storage is written before the case's
# page loads: answered by the gate itself, it never reaches the app.
SEED_PATH = "/__sbx_gate_precondition__"
SEED_JS = """(items) => {
  window.sessionStorage.clear();
  window.localStorage.clear();
  for (const i of items) (i.area === 'LOCAL' ? window.localStorage : window.sessionStorage).setItem(i.key, i.value);
}"""
CLEAR_JS = """() => { window.sessionStorage.clear(); window.localStorage.clear(); }"""


def _precondition_path(path: str) -> None:
    try:
        check_path(path)
    except BrowserBlocked as exc:
        raise BrowserBlocked("BROWSER_PRECONDITION_INVALID") from exc


def check_precondition(pre) -> dict:
    """CHG-1079: {"storage": [{area, key, value}], "responses": [{method, path,
    status, json?}], "guard": {"redirects_to": path}?}, at least one storage
    entry or answer; unknown keys deny. The guard is the screen's own rule
    (e.g. without a session it goes to its login): the gate checks it once per
    suite with the storage empty, so the visual suite never passes on a page
    that dropped the rule to show itself."""
    if not isinstance(pre, dict) or not pre or not set(pre) <= {"storage", "responses", "guard"}:
        raise BrowserBlocked("BROWSER_PRECONDITION_INVALID")
    if "guard" in pre:
        guard = pre["guard"]
        if (not isinstance(guard, dict) or set(guard) != {"redirects_to"}
                or not isinstance(guard["redirects_to"], str) or "?" in guard["redirects_to"]):
            raise BrowserBlocked("BROWSER_PRECONDITION_INVALID")
        _precondition_path(guard["redirects_to"])
    storage, responses = pre.get("storage", []), pre.get("responses", [])
    if (not isinstance(storage, list) or not isinstance(responses, list)
            or len(storage) > 8 or len(responses) > 12 or not storage + responses):
        raise BrowserBlocked("BROWSER_PRECONDITION_INVALID")
    seen = set()
    for item in storage:
        if (not isinstance(item, dict) or set(item) != {"area", "key", "value"}
                or item["area"] not in STORAGE_AREAS
                or not isinstance(item["key"], str) or not STORAGE_KEY.fullmatch(item["key"])
                or not isinstance(item["value"], str) or not STORAGE_VALUE.fullmatch(item["value"])
                or (item["area"], item["key"]) in seen):
            raise BrowserBlocked("BROWSER_PRECONDITION_INVALID")
        seen.add((item["area"], item["key"]))
    for item in responses:
        if (not isinstance(item, dict) or not {"method", "path", "status"} <= set(item)
                or not set(item) <= {"method", "path", "status", "json"}
                or item["method"] not in HTTP_METHODS or not isinstance(item["path"], str)
                or "?" in item["path"] or item["path"] == SEED_PATH
                or not (type(item["status"]) is int and 100 <= item["status"] <= 599)
                or ("json" in item and not isinstance(item["json"], dict))
                or (item["method"], item["path"]) in seen):
            raise BrowserBlocked("BROWSER_PRECONDITION_INVALID")
        _precondition_path(item["path"])
        seen.add((item["method"], item["path"]))
    if len(json.dumps(pre, ensure_ascii=False)) > PRECONDITION_MAX_BYTES:
        raise BrowserBlocked("BROWSER_PRECONDITION_INVALID")
    return pre


def _check_new_assertions(case: dict) -> None:
    if "setup" in case:
        check_setup(case["setup"])
    if "font" in case and not (isinstance(case["font"], str) and FONT_NAME.fullmatch(case["font"])):
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    if "asset" in case:
        check_path(case["asset"])
        if "?" in case["asset"] or len(case["asset"]) > 200 or case["asset"] == "/":
            raise BrowserBlocked("BROWSER_CASE_INVALID")
    alpha = case.get("alpha")
    if alpha is not None and (not isinstance(alpha, dict) or set(alpha) != {"min", "max"}
                              or not _number(alpha["min"], 0, 1) or not _number(alpha["max"], 0, 1)
                              or alpha["min"] > alpha["max"]):
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    relative = case.get("relative")
    if relative is not None:
        if not isinstance(relative, list) or not 0 < len(relative) <= 4:
            raise BrowserBlocked("BROWSER_CASE_INVALID")
        for rel in relative:
            if (not isinstance(rel, dict) or not _selector_ok(rel.get("selector"))
                    or not set(rel) <= {"selector", "tolerance_px", "above", *RELATIVE_KEYS}
                    or not _number(rel.get("tolerance_px"), 0, 50)
                    or any(not _number(rel[k], -10000, 10000) for k in RELATIVE_KEYS if k in rel)
                    or ("above" in rel and rel["above"] is not True)
                    or not any(k in rel for k in (*RELATIVE_KEYS, "above"))):
                raise BrowserBlocked("BROWSER_CASE_INVALID")
    for key in ("round", "inside_viewport"):
        if key in case and case[key] is not True:
            raise BrowserBlocked("BROWSER_CASE_INVALID")


def _number(value, low, high):
    return (type(value) in (int, float) and low <= value <= high)


def check_case(case) -> dict:
    """Declarative browser case: data only, never code. Unknown keys deny."""
    if not isinstance(case, dict) or not set(case) <= CASE_KEYS:
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    if not isinstance(case.get("id"), str) or not CASE_ID.fullmatch(case["id"]):
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    check_path(case.get("path", "/"))
    selector = case.get("selector")
    if not isinstance(selector, str) or not selector or len(selector) > 512:
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    for key in ("text", "title", "derived_from"):
        if key in case and (not isinstance(case[key], str) or not case[key]
                            or len(case[key]) > 512):
            raise BrowserBlocked("BROWSER_CASE_INVALID")
    if "count" in case and not (type(case["count"]) is int and 0 <= case["count"] <= 500):
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    css = case.get("css", {})
    if (not isinstance(css, dict) or len(css) > 24
            or any(not isinstance(k, str) or not CSS_PROPERTY.fullmatch(k)
                   or not isinstance(v, str) or not v or len(v) > 128
                   for k, v in css.items())):
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    box = case.get("box", {})
    if (not isinstance(box, dict) or not set(box) <= BOX_KEYS
            or any(k in box and not _number(box[k], 0, 10000) for k in BOX_SIZE)
            or any(k in box and not _number(box[k], -10000, 10000) for k in BOX_POSITION)
            or ("tolerance_px" in box and not _number(box["tolerance_px"], 0, 50))):
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    _check_new_assertions(case)
    if (not any(k in case for k in ("text", "title", "count", "font", "asset", "alpha", "relative",
                                    "round", "inside_viewport")) and not css and not box):
        # Visibility alone does not characterize behavior.
        raise BrowserBlocked("BROWSER_CASE_WITHOUT_ASSERTION")
    if "color_scheme" in case and case["color_scheme"] not in COLOR_SCHEMES:
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    viewport = case.get("viewport")
    if viewport is not None and (not isinstance(viewport, dict)
                                 or set(viewport) != {"width", "height"}
                                 or not all(type(viewport[k]) is int and 200 <= viewport[k] <= 4000
                                            for k in viewport)):
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    return case


def _read_case_file(file: Path, cases: list, seen: set) -> None:
    if file.is_symlink() or not file.is_file():
        raise BrowserBlocked("BROWSER_SUITE_INVALID")
    try:
        data = json.loads(file.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise BrowserBlocked("BROWSER_SUITE_INVALID") from exc
    items = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items or set(data) - {"cases", "covers", PRECONDITION_KEY}:
        raise BrowserBlocked("BROWSER_SUITE_INVALID")
    pre = check_precondition(data[PRECONDITION_KEY]) if PRECONDITION_KEY in data else None
    for case in items:
        check_case(case)
        if case["id"] in seen:
            raise BrowserBlocked("BROWSER_SUITE_INVALID")
        seen.add(case["id"])
        if pre is not None:
            # CHG-1079: the file's precondition travels with each of its cases
            # in memory (one object per file, never written into a case file).
            case[CASE_PRECONDITION] = pre
        cases.append(case)


def load_suite(root: Path, suite: str, groups: int = 1) -> list[dict]:
    """All *.json case files of a repository-relative suite directory, up to
    what ``groups`` runs hold (CHG-1246)."""
    rel = Path(suite)
    if rel.is_absolute() or ".." in rel.parts:
        raise BrowserBlocked("BROWSER_SUITE_INVALID")
    folder = root / rel
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise BrowserBlocked("BROWSER_SUITE_INVALID")
    cases, seen = [], set()
    for file in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        before = len(cases)
        _read_case_file(file, cases, seen)
        _check_cap(len(cases) - before, MAX_CASES)
    _check_cap(len(cases), groups * MAX_SUITE_CASES)
    return cases


def groups_for(cases: int) -> int:
    return -(-cases // MAX_SUITE_CASES)


def suite_groups(root: Path, suite: str, group: str) -> list[list[dict]]:
    """CHG-1246: the cases of ``--group``: one list per run ("all": every one)."""
    match = GROUP.fullmatch(group)
    if group != "all" and (match is None or int(match[1]) > int(match[2])
                           or int(match[2]) > MAX_SUITE_GROUPS):
        raise BrowserBlocked("BROWSER_SUITE_GROUP_INVALID")
    cases = load_suite(root, suite, int(match[2]) if match else MAX_SUITE_GROUPS)
    cut = [cases[i:i + MAX_SUITE_CASES] for i in range(0, len(cases), MAX_SUITE_CASES)]
    if match is None:
        return cut or [[]]
    index = int(match[1]) - 1
    return [cut[index] if index < len(cut) else []]


def _check_cap(cases: int, cap: int) -> None:
    if cases > cap:
        raise BrowserBlocked(f"{TOO_MANY_CASES}:{cases}:{cap}")


# CHG-1006: the visual suite of a screen lives in its ficha, beside the visual
# spec it is generated from (written by the UX routine's PR, checked by CI).
VISUAL_SUITE_FILE = re.compile(r"analysis/fixtures/[a-z][a-z0-9_]{0,63}/visual_tests[.]json\Z")


def load_suite_file(root: Path, suite_file: str) -> list[dict]:
    """The cases of one ficha visual suite file (same checks as a suite folder)."""
    if not VISUAL_SUITE_FILE.fullmatch(suite_file or ""):
        raise BrowserBlocked("BROWSER_SUITE_INVALID")
    file = root / suite_file
    if any(p.is_symlink() for p in (file, *list(file.parents)[:3])) or not file.is_file():
        raise BrowserBlocked("BROWSER_SUITE_INVALID")
    cases, seen = [], set()
    _read_case_file(file, cases, seen)
    _check_cap(len(cases), MAX_CASES)
    return cases


# CHG-1047: a lot split by component (pilot/orchestrator/lot_split.py) runs
# the suite of its components only: ``--elements`` (its own elements and the
# earlier parts', already passing on main) keeps the cases whose selector is
# one of those elements' hooks; ``--part-elements`` (its own) only tells the
# lot's context which cases are its own, and must be among the run's. A
# filter that keeps no case, or names a malformed element, denies. Without
# them the whole suite runs, exactly as before.
ELEMENT = re.compile(r"SBX-[A-Z0-9-]{1,96}\Z")
# CHG-1077: a case on one part of an element's anatomy ([data-sbx-part=
# "<element>:<PART>"]) belongs to that element.
HOOK = re.compile(r'\[[a-z][a-z-]{0,47}="(SBX-[A-Z0-9-]{1,96})(?::[A-Z][A-Z0-9_]{0,47})?"\]\Z')


def element_list(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    items = raw.split(",")
    if not items or any(not ELEMENT.fullmatch(x) for x in items) or len(set(items)) != len(items):
        raise BrowserBlocked("BROWSER_SUITE_ELEMENTS_INVALID")
    return items


def filter_elements(cases: list[dict], elements: list[str] | None,
                    part_elements: list[str] | None = None) -> list[dict]:
    """The cases of ``elements`` (all of them when None), see above."""
    if part_elements is not None and elements is not None and not set(part_elements) <= set(elements):
        raise BrowserBlocked("BROWSER_SUITE_ELEMENTS_INVALID")
    if elements is None:
        return cases
    wanted = set(elements)
    kept = []
    for case in cases:
        hook = HOOK.fullmatch(case.get("selector", ""))
        if hook and hook.group(1) in wanted:
            kept.append(case)
    if not kept:
        raise BrowserBlocked("BROWSER_SUITE_ELEMENTS_UNMATCHED")
    return kept


# --- CHG-0761: cases pending for a lot ---------------------------------------
# A visible case corrected to the contract of a lot that is not integrated yet
# (e.g. 560 px for req1005frontend22 while main still measures 512) carries
# "pending_lot": <task>. It is REQUIRED when (a) this run belongs to that task
# (LF_WORKER_TASK, set by the trusted Worker bridge from the registered spec,
# and by publish_exam for the task being published) or (b) that lot is already
# integrated according to pilot/registry/implemented.json. It is postponed, and
# always reported, only in a verified other context: another task, or T5 on
# main (GitHub job t5-browser-visible). Anything malformed, ambiguous or
# unverifiable requires the case: it is never skipped by default.
TASK_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
MAIN_SUITE_JOB = "t5-browser-visible"
RECOVERY_POLICY = "pilot/orchestrator/lot_recovery.json"
REGISTRY = "pilot/registry/implemented.json"


def suite_context() -> tuple[str, str | None]:
    """("task", <task>) | ("main", None) | ("unknown", None)."""
    raw = os.environ.get("LF_WORKER_TASK")
    if raw is not None:
        return ("task", raw) if TASK_ID.fullmatch(raw) else ("unknown", None)
    if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GITHUB_JOB") == MAIN_SUITE_JOB:
        return ("main", None)
    return ("unknown", None)


def _json_file(root: Path, rel: str):
    path = root / rel
    if path.is_symlink():
        raise ValueError("PENDING_LOT_SOURCE_INVALID")
    return json.loads(path.read_text("utf-8")) if path.is_file() else None


def lot_of_task(root: Path, task: str) -> tuple[str, str] | None:
    """(request, lot) of a native task: a chain-plan binding, an enrolled
    recovery successor or (CHG-0984) a registration variant of a bound lot
    (lot_recovery.variant_binding). None if no trusted file names it yet."""
    from pilot.config.project_config import storage_path
    from pilot.orchestrator.lot_recovery import variant_binding
    found = set()
    policy = _json_file(root, RECOVERY_POLICY)
    if policy is not None:
        for row in policy["recoveries"]:
            if row["successor_task"] == task:
                found.add((row["request_id"], row["lot_id"]))
    runs = storage_path("requests_root", root=root)
    for plan_path in sorted(runs.glob("*/chain_plan.json")) if runs.is_dir() else []:
        plan = _json_file(root, plan_path.relative_to(root).as_posix())
        for binding in plan.get("bindings", []):
            if binding.get("task_name") == task:
                found.add((plan["request_id"], binding["lot_id"]))
        variant = variant_binding(root, plan["request_id"], task)
        if variant is not None:
            found.add((plan["request_id"], variant["lot_id"]))
    if len(found) > 1:
        raise ValueError("PENDING_LOT_AMBIGUOUS")
    return next(iter(found), None)


def lot_integrated(root: Path, task: str) -> bool | None:
    """True/False from the trusted registry; None if it cannot be verified."""
    try:
        lot = lot_of_task(Path(root), task)
        if lot is None:
            return False      # no trusted file binds the task: nothing integrated
        registry = _json_file(Path(root), REGISTRY)
        if registry is None:
            return None
        return any((row["request"], row["lot"]) == lot for row in registry["entries"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def variant_of(root: Path, task: str, lot: str) -> bool:
    """CHG-0984: whether the running task is a registration variant of the
    marked lot task (lot_recovery.variant_original, the rule of CHG-0982): the
    variant replaces its lot task, so the lot's case is its case. Anything
    else, or unverifiable: False (the case follows the rules of before)."""
    from pilot.orchestrator.lot_recovery import variant_original
    try:
        found = lot_of_task(Path(root), lot)
        return found is not None and variant_original(Path(root), found[0], task) == lot
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def pending_reason(case: dict, context: tuple[str, str | None], root: Path) -> str | None:
    """None: the case is required. Otherwise why it is postponed."""
    lot = case.get("pending_lot")
    if lot is None:
        return None
    if not isinstance(lot, str) or not TASK_ID.fullmatch(lot):
        return None                                   # malformed mark: required
    kind, task = context
    if kind == "unknown" or (kind == "task" and (task == lot or variant_of(root, task, lot))):
        return None
    if lot_integrated(root, lot) is not False:
        return None                                   # integrated or unverifiable: required
    return "OTRA_TAREA:" + task if kind == "task" else "MAIN_ANTES_DEL_LOTE"


def assert_case(page, case: dict, timeout_ms: int) -> None:
    if case_mismatches(page, case, timeout_ms):
        raise BrowserBlocked("BROWSER_ASSERTION_FAILED:" + case["id"])


def _short(value, limit: int = 80) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def case_mismatches(page, case: dict, timeout_ms: int, reuse: bool = False) -> list[dict]:
    """CHG-0761: every assertion of one case that does not hold, as
    (property, expected, observed). Same checks, order and early stops as
    before (count, visibility, then text/title/css/box); empty if it passes.
    CHG-1077 ``reuse``: a case with "setup" measures the page the previous case
    with the same page, viewport, scheme and setup left in that state."""
    http = ""
    if not reuse:
        if case.get("viewport"):
            page.set_viewport_size(case["viewport"])
        _color_scheme(page, case)
        _unroute(page)
        response = _load_page(page, case, timeout_ms)
        # Only the HTTP status, a fixed number, never page content: it tells a
        # page that did not render (e.g. 500) from an element that is missing.
        status = getattr(response, "status", None)
        http = f" (HTTP {status})" if type(status) is int and status != 200 else ""
        if "setup" in case:
            failed = run_setup(page, case["setup"], timeout_ms)
            if failed:
                return _gone(page, case) or [failed]
    found = page.locator(case["selector"])
    if "count" in case:
        if case["count"] == 0:
            observed = found.count()
            return [] if observed == 0 else [_miss("count", 0, observed)]
        try:
            found.first.wait_for(state="attached", timeout=timeout_ms)
        except Exception:
            return _gone(page, case) or [_miss("count", case["count"], f"0{http}")]
        if found.count() != case["count"]:
            return [_miss("count", case["count"], found.count())]
    item = found.first
    try:
        item.wait_for(state="visible", timeout=timeout_ms)
    except Exception:
        return _gone(page, case) or [_miss("visible", "visible", f"no visible en {timeout_ms} ms{http}")]
    if any(k in case for k in ("text", "title", "css", "box", *NEW_ASSERTIONS)) and passes_in_page(case, item):
        return []   # CHG-1080: every assertion proven in one call
    if "text" in case and _wait_text(page, case, item):
        # The text came later: the rest is measured on the page that has it.
        if "count" in case and found.count() != case["count"]:
            return [_miss("count", case["count"], found.count())]
    return _loaded_mismatches(page, case, item, timeout_ms)


# CHG-1246: a page may show another text first in the same place (a session
# check, a loading notice). A text that does not match yet is read again for a
# short time; the value that counts is still the case's own, and a text that
# never comes fails with the usual words. The waits that end without the text are
# capped per suite, so many failing cases cannot use up its time. A mutated page
# is never waited for (_assert_loaded); one loaded again to be mutated is, and
# must pass first (_load_item).
TEXT_WAIT_SECONDS = 3
SUITE_TEXT_WAIT_SECONDS = 30
_TEXT_WAIT = {"left": float(SUITE_TEXT_WAIT_SECONDS)}


def _wait_text(page, case: dict, item) -> bool:
    """True if the case's text was missing at first and then appeared."""
    started, waited = time.monotonic(), False
    deadline = started + min(TEXT_WAIT_SECONDS, _TEXT_WAIT["left"])
    while True:
        left = deadline - time.monotonic()
        try:
            if case["text"] in item.inner_text(timeout=max(1, int(left * 1000))):
                return waited
        except Exception:
            pass   # replaced while it was read: read again, or measured below
        if left <= 0:
            if waited:
                _TEXT_WAIT["left"] = max(0.0, _TEXT_WAIT["left"] - (time.monotonic() - started))
            return False
        waited = True
        page.wait_for_timeout(min(50, left * 1000))   # the gate's own answers keep going out


REDIRECT = "redirect"


def _gone(page, case: dict) -> list[dict]:
    """CHG-1079: a missing element on a page that is no longer the case's
    page is reported as the redirect it is, not as a missing element."""
    if CASE_PRECONDITION not in case:
        return []   # a suite without precondition reports exactly as before
    now = redirected(page, case)
    return [_miss(REDIRECT, case.get("path", "/"), now)] if now else []


def check_guard(page, case: dict, pre: dict, timeout_ms: int) -> dict | None:
    """CHG-1079: with the storage empty and no answers of the precondition,
    the case's page goes where its rule says (guard.redirects_to). A miss if
    it does not; None if it does or the suite declares no guard."""
    guard = pre.get("guard")
    if not guard:
        return None
    _unroute(page)
    apply_precondition(page, {"storage": []}, timeout_ms)   # empties both storages
    target = guard["redirects_to"]
    try:
        page.goto(f"http://127.0.0.1:{FRONTEND_PORT}{case.get('path', '/')}",
                  wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_url(lambda url: urlparse(url).path == target, timeout=timeout_ms)
        return None
    except Exception:
        return _miss("guard", f"sin sesión va a {target}", redirected(page, case) or case.get("path", "/"))
    finally:
        _unroute(page)


_EMULATED: dict[int, str] = {}


def _color_scheme(page, case: dict) -> None:
    """CHG-1000: emulate the case's color scheme; a case without one runs with
    the browser default ("light"), restored only if an earlier case changed it,
    so suites without color_scheme make exactly the same calls as before."""
    wanted = case.get("color_scheme")
    current = _EMULATED.get(id(page))
    if wanted is None and current in (None, "light"):
        return
    wanted = wanted or "light"
    if wanted != current:
        page.emulate_media(color_scheme=wanted)
        _EMULATED[id(page)] = wanted


def _miss(prop: str, expected, observed) -> dict:
    return {"property": prop, "expected": _short(expected), "observed": _short(observed)}


# --- CHG-1077: setup steps (states) --------------------------------------------
# CHG-1080: one route handler per page, registered the first time a case needs
# one (a precondition or a "mock"/"hold" step) and kept until the page closes.
# What it answers is the current case's (its precondition, then its steps, the
# latest first, as the handlers registered one by one answered before). Before,
# every case removed its handlers (unroute_all) and registered new ones: a
# request the page sent while they were being removed (an image a resize asks
# for) could be answered twice ("Route is already handled") or by no one, and
# the next call without a timeout (set_viewport_size) waited for it forever.
# The handler never raises: a route the browser already finished is let go.
# A suite with neither precondition nor steps registers nothing, as before.
# It is registered only for the paths it may answer (the seed page and each
# path of a precondition or a step, matched by the browser): every other
# request of the page (a framework's scripts, styles, fonts) no longer passes
# through Python, which cost one call each (CHG-1080).
_ROUTES: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_HELD: dict[int, list] = {}


def _path_pattern(path: str):
    """Any URL whose path is exactly ``path`` (any origin, any query)."""
    escaped = re.sub(r"([\\^$.|?*+()\[\]{}])", r"\\\1", path)
    return re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://[^/?#]*" + escaped + r"(?:;[^/?#]*)?(?:[?#].*)?$")


def _routes(page, *paths: str) -> dict:
    state = _ROUTES.get(page)
    if state is None:
        state = {"pre": None, "steps": [], "page": id(page), "paths": set()}
        _ROUTES[page] = state
    for path in paths:
        if path not in state["paths"]:
            page.route(_path_pattern(path), _dispatch(state))
            state["paths"].add(path)
    return state


def _unroute(page) -> None:
    """Drop the answers a previous case registered (only if any); a request a
    "hold" kept waiting is aborted first, so no handler is left pending."""
    for route in _HELD.pop(id(page), []):
        try:
            route.abort()
        except Exception:
            pass
    state = _ROUTES.get(page)
    if state is not None:
        state["pre"], state["steps"] = None, []


def _fulfill(route, status: int, body, ascii_json: bool) -> None:
    if body is _NO_BODY:
        route.fulfill(status=status, body="")
    else:
        route.fulfill(status=status, content_type="application/json",
                      body=json.dumps(body, ensure_ascii=ascii_json))


_NO_BODY = object()


def _dispatch(state: dict):
    def handler(route):
        try:
            request = route.request
            path = urlparse(request.url).path
            for kind, value in reversed(state["steps"]):
                if request.method != value["method"] or path != value["path"]:
                    continue
                if kind == "hold":
                    # not answered while the case measures: the page stays
                    # waiting (processing); _unroute aborts it before the next case
                    _HELD.setdefault(state["page"], []).append(route)
                    return
                _fulfill(route, value["status"], value.get("json", _NO_BODY), True)
                return
            pre = state["pre"]
            if pre is not None:
                if path == SEED_PATH and local_url(request.url):
                    route.fulfill(status=200, content_type="text/html",
                                  body="<!doctype html><title></title>")
                    return
                hit = pre.get((request.method, path))
                if hit is not None:
                    _fulfill(route, hit["status"], hit.get("json", _NO_BODY), False)
                    return
            route.fallback()
        except Exception:
            # the browser already finished this request (the page moved on):
            # there is nothing left to answer; never leave it unanswered
            try:
                route.fallback()
            except Exception:
                pass
    return handler


def run_setup(page, setup: list[dict], timeout_ms: int) -> dict | None:
    """Bring the loaded page to the case's state. None, or the failed step."""
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except Exception:
        pass   # a page that keeps a connection open: the steps still wait for their targets
    for index, step in enumerate(setup):
        kind, value = next(iter(step.items()))
        try:
            if kind in ("mock", "hold"):
                _routes(page, value["path"])["steps"].append((kind, value))
            elif kind == "fill":
                page.locator(value["selector"]).first.fill(value["value"], timeout=timeout_ms)
            elif kind == "click":
                page.locator(value).first.click(timeout=timeout_ms)
            elif kind == "wait":
                page.locator(value).first.wait_for(state="visible", timeout=timeout_ms)
            elif kind == "hover":
                page.locator(value).first.hover(timeout=timeout_ms)
            elif kind == "focus":
                page.locator(value).first.focus(timeout=timeout_ms)
            elif kind == "pause":
                page.wait_for_timeout(value)
        except Exception as exc:
            return _miss("setup", f"paso {index + 1}: {kind}", type(exc).__name__)
    return None


# --- CHG-1079: the suite's precondition ----------------------------------------
_SEEDED: dict[int, bool] = {}


def apply_precondition(page, pre: dict, timeout_ms: int, base: str | None = None) -> None:
    """Before the case's page loads: the base answers (a state's own "mock",
    registered later, answers over them) and the storage, written on an empty
    page of the same origin after clearing what any earlier case left.
    base: the app's origin (the gate's own port unless the UX review says)."""
    answers = pre.get("responses", [])
    _routes(page, SEED_PATH, *[r["path"] for r in answers])["pre"] = {
        (r["method"], r["path"]): r for r in answers}
    if "storage" in pre or _SEEDED.get(id(page)):
        page.goto(f"{base or f'http://127.0.0.1:{FRONTEND_PORT}'}{SEED_PATH}",
                  wait_until="domcontentloaded", timeout=timeout_ms)
        page.evaluate(SEED_JS, pre.get("storage", []))
        _SEEDED[id(page)] = bool(pre.get("storage"))


def clear_precondition(page) -> None:
    """After a case with a precondition, before one without (and at the end of
    the suite): the storage it wrote is gone. Only if one was written."""
    if _SEEDED.pop(id(page), False):
        try:
            page.evaluate(CLEAR_JS)
        except Exception:
            pass   # the page is not on the app's origin: nothing of the app is left


def _load_page(page, case: dict, timeout_ms: int):
    """The case's page, with its precondition first (CHG-1079)."""
    pre = case.get(CASE_PRECONDITION)
    if pre is not None:
        apply_precondition(page, pre, timeout_ms)
    else:
        clear_precondition(page)
    return page.goto(f"http://127.0.0.1:{FRONTEND_PORT}{case.get('path', '/')}",
                     wait_until="domcontentloaded", timeout=timeout_ms)


def redirected(page, case: dict) -> str | None:
    """CHG-1079: the path the browser ended on, if not the case's page (a
    screen that sent the gate elsewhere, e.g. to its login); None otherwise.
    Only the path: never a query, a fragment or page content."""
    try:
        now = urlparse(page.url).path
    except Exception:
        return None
    return now if now and now != urlparse(case.get("path", "/")).path else None


FONT_JS = """(el) => getComputedStyle(el).getPropertyValue('font-family')"""
ASSET_JS = """(el, p) => {
  const bg = getComputedStyle(el).getPropertyValue('background-image');
  if (bg.includes(p)) return true;
  if (el.tagName === 'IMG') {
    try { return decodeURIComponent(el.currentSrc || el.src).includes(p); } catch (e) { return false; }
  }
  return false;
}"""
ALPHA_JS = """(el) => {
  const m = getComputedStyle(el).getPropertyValue('background-color').match(/rgba?\\(([^)]*)\\)/);
  if (!m) return null;
  const parts = m[1].split(/[\\s,\\/]+/).filter(Boolean);
  let a = parts.length > 3 ? parseFloat(parts[3]) : 1;
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) a *= parseFloat(getComputedStyle(n).opacity);
  return Math.round(a * 1000) / 1000;
}"""
ROUND_JS = """(el) => {
  const r = el.getBoundingClientRect();
  return {w: r.width, h: r.height, r: getComputedStyle(el).getPropertyValue('border-top-left-radius')};
}"""
FIT_JS = """(el) => {
  const r = el.getBoundingClientRect(), d = document.documentElement;
  return {left: r.left, right: r.right, vw: d.clientWidth, scroll: d.scrollWidth};
}"""


def _first_family(value: str) -> str:
    return str(value).split(",")[0].strip().strip("'\"").strip().lower()


def _is_round(shape: dict) -> bool:
    w, h, radius = shape["w"], shape["h"], str(shape["r"]).split()[0] if shape["r"] else "0px"
    if w <= 0 or abs(w - h) > 1.5:
        return False
    if radius.endswith("%"):
        return float(radius[:-1]) >= 50
    return radius.endswith("px") and float(radius[:-2]) >= min(w, h) / 2 - 1


def _relative_misses(page, rect, rel: dict, timeout_ms: int) -> list[dict]:
    anchor = page.locator(rel["selector"]).first
    try:
        anchor.wait_for(state="visible", timeout=timeout_ms)
        other = anchor.bounding_box()
    except Exception:
        other = None
    name = "relative:" + _short(rel["selector"], 60)
    if rect is None or other is None:
        return [_miss(name, "ancla visible", "no visible")]
    edges = {"left": rect["x"] - other["x"],
             "right": (rect["x"] + rect["width"]) - (other["x"] + other["width"]),
             "top": rect["y"] - other["y"],
             "bottom": (rect["y"] + rect["height"]) - (other["y"] + other["height"]),
             "center_x": (rect["x"] + rect["width"] / 2) - (other["x"] + other["width"] / 2),
             "center_y": (rect["y"] + rect["height"] / 2) - (other["y"] + other["height"] / 2),
             "width": rect["width"] - other["width"],
             "center_x_right": (rect["x"] + rect["width"] / 2) - (other["x"] + other["width"]),
             "center_y_top": (rect["y"] + rect["height"] / 2) - other["y"]}
    tol, misses = rel["tolerance_px"], []
    for key in RELATIVE_KEYS:
        if key in rel and abs(edges[key] - rel[key]) > tol:
            misses.append(_miss(f"{name}:{key}", f"{rel[key]} ± {tol}", round(edges[key], 1)))
    if rel.get("above") and rect["y"] + rect["height"] > other["y"] + tol:
        misses.append(_miss(f"{name}:above", "termina arriba del ancla",
                            f"{round(rect['y'] + rect['height'] - other['y'], 1)} px debajo"))
    return misses


def _new_misses(page, case: dict, item, timeout_ms: int) -> list[dict]:
    misses = []
    if "font" in case:
        got = item.evaluate(FONT_JS)
        if _first_family(got) != case["font"].lower():
            misses.append(_miss("font", case["font"], got))
    if "asset" in case and not item.evaluate(ASSET_JS, case["asset"]):
        misses.append(_miss("asset", case["asset"], "no lo muestra como fondo ni imagen"))
    if "alpha" in case:
        got = item.evaluate(ALPHA_JS)
        if got is None or not case["alpha"]["min"] <= got <= case["alpha"]["max"]:
            misses.append(_miss("alpha", f"{case['alpha']['min']} a {case['alpha']['max']}", got))
    if case.get("relative"):
        rect = item.bounding_box()
        for rel in case["relative"]:
            misses.extend(_relative_misses(page, rect, rel, timeout_ms))
    if case.get("round"):
        shape = item.evaluate(ROUND_JS)
        if not _is_round(shape):
            misses.append(_miss("round", "círculo", f"{round(shape['w'], 1)}x{round(shape['h'], 1)} r={shape['r']}"))
    if case.get("inside_viewport"):
        fit = item.evaluate(FIT_JS)
        if fit["left"] < -1 or fit["right"] > fit["vw"] + 1 or fit["scroll"] > fit["vw"] + 1:
            misses.append(_miss("inside_viewport", f"dentro de {fit['vw']} px",
                                f"izq {round(fit['left'], 1)} der {round(fit['right'], 1)} "
                                f"desborde {fit['scroll']}"))
    return misses


def _loaded_mismatches(page, case: dict, item, timeout_ms: int) -> list[dict]:
    misses = []
    if "text" in case:
        got = item.inner_text(timeout=timeout_ms)
        if case["text"] not in got:
            misses.append(_miss("text", case["text"], got))
    if "title" in case:
        got = page.title()
        if case["title"] not in got:
            misses.append(_miss("title", case["title"], got))
    for prop, want in case.get("css", {}).items():
        got = item.evaluate("(el, p) => getComputedStyle(el).getPropertyValue(p)", prop)
        if str(got).strip() != want:
            misses.append(_miss("css:" + prop, want, str(got).strip()))
    box = case.get("box")
    if box:
        rect = item.bounding_box()
        tol = box.get("tolerance_px", 1)
        for key in BOX_SIZE + BOX_POSITION:
            if key not in box:
                continue
            got = None if rect is None else round(rect[key], 1)
            if got is None or abs(got - box[key]) > tol:
                misses.append(_miss("box:" + key, f"{box[key]} ± {tol}", got))
    if any(k in case for k in NEW_ASSERTIONS):
        misses.extend(_new_misses(page, case, item, timeout_ms))
    return misses


NEW_ASSERTIONS = ("font", "asset", "alpha", "relative", "round", "inside_viewport")


def _assert_loaded(page, case: dict, item, timeout_ms: int) -> None:
    if _loaded_mismatches(page, case, item, timeout_ms):
        raise BrowserBlocked("BROWSER_ASSERTION_FAILED:" + case["id"])


# Applies the first candidate value that really changes the computed style;
# returns false if none does (the assertion then cannot be proven to matter).
MUTATION_JS = """(el, m) => {
  for (const [prop, candidates] of Object.entries(m)) {
    const before = getComputedStyle(el).getPropertyValue(prop);
    let changed = false;
    for (const value of candidates) {
      el.style.setProperty(prop, value, 'important');
      if (getComputedStyle(el).getPropertyValue(prop) !== before) { changed = true; break; }
    }
    if (!changed) return false;
  }
  return true;
}"""
CSS_CANDIDATES = ("777px", "rgb(1, 2, 3)", "none", "block", "inline", "hidden",
                  "0.37", "italic", "900", "100", "line-through", "uppercase",
                  "center", "right", "column", "wrap", "space-between", "3", "fixed")


def mutations(case: dict) -> list[dict]:
    """Mechanical in-page mutations of each asserted CSS value and box size.
    A discriminating case must fail under every one of them."""
    result = [{prop: list(CSS_CANDIDATES)} for prop in case.get("css", {})]
    box = case.get("box", {})
    for key in ("width", "height"):
        if key in box:
            target = f"{max(1, round(box[key] * 1.25 + 10 + 2 * box.get('tolerance_px', 1)))}px"
            # CHG-1000: flex-shrink first. A flex item that shrinks (e.g. a card
            # at width:100% on a phone) keeps its used size when only the size
            # changes, so a discriminating case was reported NOT_MUTABLE. With
            # flex-shrink fixed the size mutation applies as before.
            # CHG-1077: max-<size> before the size. A box capped by
            # max-width: 100% (a dialog on a phone) kept its used size when
            # only the size was set, so MUTATION_JS saw no change and the case
            # was reported NOT_MUTABLE. The page ends mutated exactly as before.
            result.append({"flex-shrink": ["0", "0.0001"], "max-" + key: [target], key: [target],
                           "min-" + key: [target]})
    # CHG-1000: a position moves with the individual translate property (it
    # replaces any translate the page sets), farther than any tolerance.
    shift = 120
    if "x" in box:
        result.append({"translate": [f"{shift}px", f"-{shift}px"]})
    if "y" in box:
        result.append({"translate": [f"0px {shift}px", f"0px -{shift}px"]})
    # CHG-1077: one mutation per new assertion, each farther than its tolerance.
    if "font" in case:
        result.append({"font-family": ["monospace", "serif"]})
    if "asset" in case:
        result.append({"background-image": ["none"]})
    if "alpha" in case:
        if case["alpha"]["max"] < 1:
            result.append({"background-color": ["rgb(1, 2, 3)"], "opacity": ["1", "0.999"]})
        else:
            result.append({"background-color": ["rgba(0, 0, 0, 0)", "rgba(1, 2, 3, 0)"]})
    for rel in case.get("relative") or []:
        if any(k in rel for k in RELATIVE_KEYS if k != "width") or rel.get("above"):
            result.append({"translate": [f"{shift}px {shift}px", f"-{shift}px {shift}px"]})
        if "width" in rel:
            result.append({"flex-shrink": ["0", "0.0001"], "max-width": ["1777px"], "width": ["1777px"],
                           "min-width": ["1777px"]})
    if case.get("round"):
        result.append({"border-radius": ["0px", "1px"]})
    if case.get("inside_viewport"):
        result.append({"translate": ["4000px", "-4000px"]})
    # The same mutation twice proves nothing more.
    unique, seen = [], set()
    for mutation in result:
        key = json.dumps(mutation, sort_keys=True)
        if key not in seen:
            seen.add(key)
            unique.append(mutation)
    return unique


# CHG-1076: the mutation check runs in the page the case just passed in and
# undoes each mutation, instead of loading the page again for every mutation
# (the visual suite of the login went from 647 navigations to 92). The page
# must come back exactly: same style attribute, same DOM (a hash of the whole
# document), same scroll, and the same computed value of every property the
# case asserts or a mutation touches, and the same box. Otherwise the next
# mutation runs on a freshly loaded page, as before. A case that the in-page
# check would reject is checked again on fresh pages, as before, and only that
# verdict counts: the in-page path never fails a case the old one passes.
SNAPSHOT_JS = """(el, a) => {
  const s = getComputedStyle(el), r = el.getBoundingClientRect();
  const html = document.documentElement.outerHTML;
  let h = 0;
  for (let i = 0; i < html.length; i++) h = (Math.imul(h, 31) + html.charCodeAt(i)) | 0;
  return {attr: el.getAttribute('style'), css: a.props.map(p => s.getPropertyValue(p)),
          box: [r.x, r.y, r.width, r.height], scroll: [window.scrollX, window.scrollY],
          html: [html.length, h], text: a.text ? el.innerText : null,
          title: a.title ? document.title : null};
}"""
RESTORE_JS = """(el, attr) => {
  if (attr === null) el.removeAttribute('style'); else el.setAttribute('style', attr);
}"""


def _load_item(page, case: dict, timeout_ms: int):
    if "setup" in case or CASE_PRECONDITION in case:
        _unroute(page)
    _load_page(page, case, timeout_ms)
    if "setup" in case and run_setup(page, case["setup"], timeout_ms):
        raise BrowserBlocked("BROWSER_CASE_SETUP_FAILED:" + case["id"])
    item = page.locator(case["selector"]).first
    item.wait_for(state="visible", timeout=timeout_ms)
    if "text" in case:
        # CHG-1246: the case must pass here before it is mutated; without its
        # text it would fail under any mutation and count as discriminating.
        _wait_text(page, case, item)
        _assert_loaded(page, case, item, timeout_ms)
    return item


def _mutation_verdict(page, case: dict, item, mutation: dict, timeout_ms: int) -> str | None:
    """None if the case fails under the mutation (it discriminates), else the
    code that rejects it."""
    if not item.evaluate(MUTATION_JS, mutation):
        return "BROWSER_CASE_NOT_MUTABLE:" + case["id"]
    try:
        _assert_loaded(page, case, item, timeout_ms)
    except BrowserBlocked:
        return None
    return "BROWSER_CASE_NOT_DISCRIMINATING:" + case["id"]


def _discriminates_fresh(page, case: dict, timeout_ms: int, plan: list[dict]) -> None:
    """Before CHG-1076: each mutation on a freshly loaded page."""
    for mutation in plan:
        item = _load_item(page, case, timeout_ms)
        verdict = _mutation_verdict(page, case, item, mutation, timeout_ms)
        if verdict:
            raise BrowserBlocked(verdict)


def discriminates(page, case: dict, timeout_ms: int, item=None) -> bool:
    """Re-run a passing case under each mutation; it must fail every time.
    ``item``: the case's element in the page it just passed in (run_suite);
    without it the page is loaded first, as before. Returns whether the page
    is left as the case found it (CHG-1077: the next case with the same
    setup can measure it without loading it again)."""
    plan = mutations(case)
    if not plan:
        return True
    probe = {"props": sorted({prop for mutation in plan for prop in mutation} | set(case.get("css", {}))),
             "text": "text" in case, "title": "title" in case}
    if item is None:
        item = _load_item(page, case, timeout_ms)
    else:
        proven = discriminates_in_page(case, item, plan, probe)
        if proven:
            return True   # CHG-1080: proven in one call; the page is as it was
        if proven is False:
            item = _load_item(page, case, timeout_ms)   # in doubt: a fresh page, as before
    baseline = item.evaluate(SNAPSHOT_JS, probe)
    for index, mutation in enumerate(plan):
        if item is None:
            item = _load_item(page, case, timeout_ms)
            baseline = item.evaluate(SNAPSHOT_JS, probe)
        if _mutation_verdict(page, case, item, mutation, timeout_ms):
            _discriminates_fresh(page, case, timeout_ms, plan[index:])
            return False
        item.evaluate(RESTORE_JS, baseline["attr"])
        if item.evaluate(SNAPSHOT_JS, probe) != baseline:
            item = None
    return item is not None


# CHG-1080: the whole mutation check of a case in one call. The steps of
# CHG-1076 (mutate, measure every assertion, undo, compare the page with how
# it was) cost one browser call each, several per mutation: with about 11 ms a
# call the Home's 2016 mutations took some 215 s. Here the page does them all
# and returns, for each mutation, the raw values the assertions read; Python
# compares them with the case exactly as _loaded_mismatches does. Only a
# verdict that is beyond doubt is taken from it: every mutation applied, every
# one makes an assertion fail clearly (a box or a position by more than its
# tolerance plus 1 px, since the page measures with getBoundingClientRect and
# the gate with bounding_box), every anchor found with a CSS selector, and the
# page back exactly as it was after each one. Anything else is decided by the
# CHG-1076 path, as before: it never rejects a case the old check passes, nor
# passes one it rejects.
IN_PAGE_JS = r"""(el, a) => {
  const fns = {};
  for (const [name, src] of Object.entries(a.fns)) fns[name] = eval('(' + src + ')');
  const snap = () => fns.snapshot(el, a.probe);
  const rect = (node) => {
    if (!node || node.getClientRects().length === 0) return null;
    const r = node.getBoundingClientRect();
    return {x: r.x, y: r.y, width: r.width, height: r.height};
  };
  const anchors = [];
  for (const sel of a.anchors) {
    let node = null;
    try { node = document.querySelector(sel); } catch (e) { return {doubt: 'anchor-selector'}; }
    if (!node) return {doubt: 'anchor-missing'};
    anchors.push(node);
  }
  const measure = () => {
    const s = getComputedStyle(el), out = {css: a.css.map(p => s.getPropertyValue(p)), rect: rect(el)};
    if (a.text) out.text = el.innerText;
    if (a.title) out.title = document.title;
    if (a.font) out.font = fns.font(el);
    if (a.asset !== null) out.asset = fns.asset(el, a.asset);
    if (a.alpha) out.alpha = fns.alpha(el);
    if (a.round) out.round = fns.round(el);
    if (a.fit) out.fit = fns.fit(el);
    out.anchors = anchors.map(rect);
    out.shown = anchors.map(n => { const r = n.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(n).visibility !== 'hidden'; });
    return out;
  };
  if (a.baseline) return {base: measure()};
  const same = (x, y) => JSON.stringify(x) === JSON.stringify(y);
  const before = snap(), results = [];
  for (const m of a.plan) {
    if (!fns.mutate(el, m)) return {doubt: 'not-mutable', results};
    results.push(measure());
    // Chromium writes an inline style set through el.style to the attribute
    // only when the attribute is read; removed before that, it comes back as
    // style="" (an element that had no style would never count as restored).
    el.getAttribute('style');
    fns.restore(el, before.attr);
    if (!same(snap(), before)) return {doubt: 'not-restored', results};
  }
  return {results};
}"""


def _robust_misses(case: dict, raw: dict) -> bool:
    """Whether the values measured under one mutation make the case fail
    beyond doubt (the same comparisons as _loaded_mismatches and _new_misses,
    with 1 px more for what the page measured with getBoundingClientRect)."""
    if "text" in case and case["text"] not in raw["text"]:
        return True
    if "title" in case and case["title"] not in raw["title"]:
        return True
    for prop, got in zip(case.get("css", {}), raw["css"]):
        if str(got).strip() != case["css"][prop]:
            return True
    box, rect = case.get("box"), raw["rect"]
    if box:
        tol = box.get("tolerance_px", 1)
        if rect is None:
            return True
        for key in BOX_SIZE + BOX_POSITION:
            if key in box and abs(round(rect[key], 1) - box[key]) > tol + 1:
                return True
    if "font" in case and _first_family(raw["font"]) != case["font"].lower():
        return True
    if "asset" in case and not raw["asset"]:
        return True
    if "alpha" in case:
        got = raw["alpha"]
        if got is None or not case["alpha"]["min"] <= got <= case["alpha"]["max"]:
            return True
    for rel, other in zip(case.get("relative") or [], raw["anchors"]):
        if rect is None or other is None:
            return True
        edges = {"left": rect["x"] - other["x"],
                 "right": (rect["x"] + rect["width"]) - (other["x"] + other["width"]),
                 "top": rect["y"] - other["y"],
                 "bottom": (rect["y"] + rect["height"]) - (other["y"] + other["height"]),
                 "center_x": (rect["x"] + rect["width"] / 2) - (other["x"] + other["width"] / 2),
                 "center_y": (rect["y"] + rect["height"] / 2) - (other["y"] + other["height"] / 2),
                 "width": rect["width"] - other["width"],
                 "center_x_right": (rect["x"] + rect["width"] / 2) - (other["x"] + other["width"]),
                 "center_y_top": (rect["y"] + rect["height"] / 2) - other["y"]}
        tol = rel["tolerance_px"] + 1
        if any(key in rel and abs(edges[key] - rel[key]) > tol for key in RELATIVE_KEYS):
            return True
        if rel.get("above") and rect["y"] + rect["height"] > other["y"] + tol:
            return True
    if case.get("round") and not _is_round(raw["round"]):
        return True
    if case.get("inside_viewport"):
        fit = raw["fit"]
        if fit["left"] < -1 or fit["right"] > fit["vw"] + 1 or fit["scroll"] > fit["vw"] + 1:
            return True
    return False


def _robust_pass(case: dict, raw: dict) -> bool:
    """Whether the values measured in one call make every assertion of the
    case hold beyond doubt: the comparisons of _loaded_mismatches, with 1 px
    less of tolerance for what the page measured with getBoundingClientRect,
    and every anchor already visible (the gate would not wait for it)."""
    if "text" in case and case["text"] not in raw["text"]:
        return False
    if "title" in case and case["title"] not in raw["title"]:
        return False
    for prop, got in zip(case.get("css", {}), raw["css"]):
        if str(got).strip() != case["css"][prop]:
            return False
    box, rect = case.get("box"), raw["rect"]
    if box:
        tol = box.get("tolerance_px", 1) - 1
        if rect is None:
            return False
        for key in BOX_SIZE + BOX_POSITION:
            if key in box and abs(round(rect[key], 1) - box[key]) > tol:
                return False
    if "font" in case and _first_family(raw["font"]) != case["font"].lower():
        return False
    if "asset" in case and not raw["asset"]:
        return False
    if "alpha" in case:
        got = raw["alpha"]
        if got is None or not case["alpha"]["min"] <= got <= case["alpha"]["max"]:
            return False
    for rel, other, shown in zip(case.get("relative") or [], raw["anchors"], raw["shown"]):
        if rect is None or other is None or not shown:
            return False
        edges = {"left": rect["x"] - other["x"],
                 "right": (rect["x"] + rect["width"]) - (other["x"] + other["width"]),
                 "top": rect["y"] - other["y"],
                 "bottom": (rect["y"] + rect["height"]) - (other["y"] + other["height"]),
                 "center_x": (rect["x"] + rect["width"] / 2) - (other["x"] + other["width"] / 2),
                 "center_y": (rect["y"] + rect["height"] / 2) - (other["y"] + other["height"] / 2),
                 "width": rect["width"] - other["width"],
                 "center_x_right": (rect["x"] + rect["width"] / 2) - (other["x"] + other["width"]),
                 "center_y_top": (rect["y"] + rect["height"] / 2) - other["y"]}
        tol = rel["tolerance_px"] - 1
        if any(key in rel and abs(edges[key] - rel[key]) > tol for key in RELATIVE_KEYS):
            return False
        if rel.get("above") and rect["y"] + rect["height"] > other["y"] + tol:
            return False
    if case.get("round") and not _is_round(raw["round"]):
        return False
    if case.get("inside_viewport"):
        fit = raw["fit"]
        if fit["left"] < -1 or fit["right"] > fit["vw"] + 1 or fit["scroll"] > fit["vw"] + 1:
            return False
    return True


def _in_page_args(case: dict, plan: list[dict], probe: dict, baseline: bool = False) -> dict:
    return {"fns": {"snapshot": SNAPSHOT_JS, "mutate": MUTATION_JS, "restore": RESTORE_JS,
                    "font": FONT_JS, "asset": ASSET_JS, "alpha": ALPHA_JS, "round": ROUND_JS,
                    "fit": FIT_JS},
            "probe": probe, "plan": plan, "baseline": baseline, "css": list(case.get("css", {})),
            "text": "text" in case, "title": "title" in case, "font": "font" in case,
            "asset": case.get("asset"), "alpha": "alpha" in case, "round": bool(case.get("round")),
            "fit": bool(case.get("inside_viewport")),
            "anchors": [rel["selector"] for rel in case.get("relative") or []]}


def passes_in_page(case: dict, item) -> bool:
    """CHG-1080: True only if one call proves that every assertion of the case
    holds; otherwise the assertions are measured one by one, as before (and a
    failure is always reported from that path, with its usual words)."""
    try:
        out = item.evaluate(IN_PAGE_JS, _in_page_args(case, [], {"props": []}, baseline=True))
    except Exception:
        return False
    return bool(out.get("base")) and _robust_pass(case, out["base"])


def discriminates_in_page(case: dict, item, plan: list[dict], probe: dict) -> bool | None:
    """CHG-1080: True only if the in-page check proves that every mutation
    makes the case fail and the page came back as it was after each one.
    Otherwise the CHG-1076 path decides: None, the page is as the case left it
    (it can go on there); False, it may not be (it starts on a fresh page)."""
    try:
        out = item.evaluate(IN_PAGE_JS, _in_page_args(case, plan, probe))
    except Exception:
        return False
    if out.get("doubt") in ("anchor-selector", "anchor-missing"):
        return None    # nothing was touched
    if out.get("doubt") or len(out.get("results", [])) != len(plan):
        return False   # a mutation that did not apply, or a page that did not come back
    return True if all(_robust_misses(case, raw) for raw in out["results"]) else None


# CHG-0761: the suite runs every case (it used to stop at the first failure)
# while it fits; the cases it could not reach are reported as pending.
SUITE_BUDGET_SECONDS = 300
REPORT_MAX_CHARS = 3200   # the Worker's feedback excerpt is the last 4000 chars


# CHG-1080: no wait of the gate is left without a limit. A few browser calls
# take no timeout (set_viewport_size, emulate_media, evaluate, bounding_box): if
# one never answers, the suite would wait forever. A watchdog stops the gate
# when the suite is still running SUITE_BUDGET_SECONDS + STALL_GRACE_SECONDS
# after it started (run_suite stops starting cases at the budget; the grace is
# for the case that was running then): it reports what was measured, the case
# that did not end and the code BROWSER_SUITE_STALLED:<case>, stops the apps
# and exits with 1. A suite that ends in time never sees it.
STALL_GRACE_SECONDS = 120
PROGRESS: dict = {"case": None, "failures": [], "total": 0, "done": 0}


def watch_stall(running: list, budget: float | None = None, exit_fn=None) -> threading.Event:
    """Start the watchdog; set the returned event when the suite ends."""
    finished = threading.Event()
    limit = SUITE_BUDGET_SECONDS + STALL_GRACE_SECONDS if budget is None else budget

    def watch():
        if finished.wait(limit):
            return
        case = PROGRESS.get("case") or "-"
        try:
            report(list(PROGRESS.get("failures") or []),
                   max(0, PROGRESS.get("total", 0) - PROGRESS.get("done", 0)), PROGRESS.get("total", 0))
        except Exception:
            pass
        print(f"BROWSER_SUITE_STALLED: el caso {case} no terminó; la compuerta se detuvo a los "
              f"{int(limit)} s (tope {SUITE_BUDGET_SECONDS} s y {STALL_GRACE_SECONDS} s de gracia)",
              file=sys.stderr)
        print("BROWSER_SUITE_STALLED:" + case, file=sys.stderr, flush=True)
        for proc in reversed(running):
            try:
                _stop(proc)
            except Exception:
                pass
        (exit_fn or os._exit)(1)
    threading.Thread(target=watch, name="gate-stall-watch", daemon=True).start()
    return finished


def run_suite(page, cases: list[dict], timeout_ms: int, mutate: bool) -> tuple[list[dict], int]:
    """Failures of every case, in suite order, and how many were not run."""
    failures, deadline = [], time.monotonic() + SUITE_BUDGET_SECONDS
    _TEXT_WAIT["left"] = float(SUITE_TEXT_WAIT_SECONDS)   # CHG-1246
    PROGRESS.update(case=None, failures=failures, total=len(cases), done=0)
    ready = None   # CHG-1077: (page key) of a setup state the page is still in
    # CHG-1079: a page that sent the gate elsewhere despite its precondition
    # does it again for every case of that page and precondition: those cases
    # are reported as redirected without loading it again (one wait, not one
    # per case). Cases without precondition are always measured, as before.
    gone: dict[tuple, str] = {}
    guarded: set[int] = set()
    guard_due = None
    for index, case in enumerate(cases):
        PROGRESS.update(case=case["id"], done=index)
        if time.monotonic() > deadline:
            _unroute(page)
            clear_precondition(page)
            return failures, len(cases) - index
        key = (json.dumps([case.get("path", "/"), case.get("viewport"), case.get("color_scheme"),
                           case["setup"]], sort_keys=True) if "setup" in case else None)
        reuse = key is not None and key == ready
        ready = None
        where = {"id": case["id"], "path": case.get("path", "/"),
                 "selector": _short(case["selector"], 160),
                 "viewport": (f"{case['viewport']['width']}x{case['viewport']['height']}"
                              if case.get("viewport") else "default")
                 + (f" {case['color_scheme']}" if case.get("color_scheme") else "")}
        if guard_due is not None:
            # CHG-1079: the guard runs once per precondition, after its first
            # case loaded the page (a dev server compiles it on first load).
            _guard(page, guard_due, timeout_ms, failures)
            guard_due = None
            reuse = False   # the guard left the page: the case loads it again
        pre = case.get(CASE_PRECONDITION)
        page_key = (case.get("path", "/"), id(pre)) if pre is not None else None
        if pre is not None and id(pre) not in guarded:
            guarded.add(id(pre))
            guard_due = (case, where)
        if page_key in gone:
            failures.append({**where, **_miss(REDIRECT, case.get("path", "/"), gone[page_key] + " (no medido)"),
                             "code": "BROWSER_PAGE_REDIRECTED:" + case["id"]})
            continue
        try:
            misses = (case_mismatches(page, case, timeout_ms, reuse=True) if reuse
                      else case_mismatches(page, case, timeout_ms))
        except BrowserBlocked:
            raise
        except Exception as exc:
            misses = [_miss("navigation", "página cargada", type(exc).__name__)]
            key = None
        if misses and pre is not None and not any(m["property"] == REDIRECT for m in misses):
            # the same selector may exist on the page it went to (a login's h1)
            misses = _gone(page, case) or misses
        if misses:
            moved = [m for m in misses if m["property"] == REDIRECT]
            if moved:
                if page_key is not None and not reuse and "setup" not in case:
                    gone[page_key] = moved[0]["observed"]
                failures.extend({**where, **miss, "code": "BROWSER_PAGE_REDIRECTED:" + case["id"]}
                                for miss in moved)
                key = None
                continue
            failures.extend({**where, **miss, "code": "BROWSER_ASSERTION_FAILED:" + case["id"]}
                            for miss in misses)
            if not any(m["property"] in ("setup", "navigation") for m in misses):
                ready = key
            continue
        clean = True
        if mutate and (case.get("css") or case.get("box") or any(k in case for k in NEW_ASSERTIONS)):
            try:
                clean = discriminates(page, case, timeout_ms, page.locator(case["selector"]).first)
            except BrowserBlocked as exc:
                clean = False
                failures.append({**where, **_miss("mutation-check", "falla con cada mutación", str(exc)),
                                 "code": str(exc)})
        if clean:
            ready = key
    if guard_due is not None:
        _guard(page, guard_due, timeout_ms, failures)
    _unroute(page)
    clear_precondition(page)
    return failures, 0


def _guard(page, due, timeout_ms: int, failures: list) -> None:
    case, where = due
    try:
        miss = check_guard(page, case, case[CASE_PRECONDITION], timeout_ms)
    except BrowserBlocked:
        raise
    except Exception as exc:
        miss = _miss("guard", "sin sesión va a su destino", type(exc).__name__)
    if miss:
        failures.append({**where, "id": "precondition-guard", "selector": "-", **miss,
                         "code": "BROWSER_PRECONDITION_GUARD_FAILED"})


def report(failures: list[dict], pending: int, total: int, pending_lot: int = 0) -> None:
    """Public visible tests: id, path, selector, viewport, property, expected
    and observed of each failure, compact, within the Worker's excerpt."""
    ids = list(dict.fromkeys(item["id"] for item in failures))
    moved = list(dict.fromkeys((item["path"], item["observed"].replace(" (no medido)", ""))
                               for item in failures if item.get("property") == REDIRECT))
    # CHG-1079: a redirect is said once, first, as what it is.
    lines = [f"BROWSER_PAGE_REDIRECTED: {path} fue a {to} "
             f"({sum(1 for i in failures if i.get('property') == REDIRECT and i['path'] == path)} casos)"
             for path, to in moved]
    lines += [f"BROWSER_SUITE_FAILED: {len(ids)} de {total} casos fallan"
             + (f"; {pending} sin ejecutar por tiempo" if pending else "")
             + (f"; {pending_lot} PENDING_LOT" if pending_lot else "")]
    shown = 0
    for item in failures:
        line = "BROWSER_CASE_FAILED " + json.dumps(
            {k: item[k] for k in ("id", "path", "viewport", "selector", "property", "expected", "observed")},
            ensure_ascii=False, separators=(",", ":"))
        if sum(len(x) + 1 for x in lines) + len(line) > REPORT_MAX_CHARS:
            break
        lines.append(line)
        shown += 1
    if shown < len(failures):
        lines.append(f"BROWSER_CASE_FAILED_MORE: {len(failures) - shown}")
    print("\n".join(lines), file=sys.stderr)


def available() -> None:
    """Fail closed before launching the app if the browser runtime is absent."""
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = BROWSERS_DIR
    try:
        from importlib.metadata import version
        if version("playwright") != PLAYWRIGHT_VERSION:
            raise BrowserBlocked("NAVEGADOR_NO_DISPONIBLE")
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            b.close()
    except BrowserBlocked:
        raise
    except Exception as exc:
        raise BrowserBlocked("NAVEGADOR_NO_DISPONIBLE") from exc


def _spawn(argv: list[str], root: Path) -> subprocess.Popen:
    import tempfile
    log = None
    try:
        log = tempfile.TemporaryFile()
        proc = subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True,
                                env={**os.environ, "CI": "true", "NEXT_TELEMETRY_DISABLED": "1"})
        proc._lf_log = log  # type: ignore[attr-defined]
        return proc
    except OSError as exc:
        if log is not None:
            log.close()
        print("APP_NO_ARRANCA_DETALLE: SPAWN_FAILED", file=sys.stderr)
        raise BrowserBlocked("APP_NO_ARRANCA") from exc


# Emit only fixed diagnostic categories, never arbitrary child-controlled text.
# pread avoids altering the shared write offset while the process is alive.
_DIAG_TAIL_BYTES = 64 * 1024
_DIAG_PATTERNS = (
    ("MAVEN_DEPENDENCY_TRANSFER", rb"downloading (?:from |spring-boot-maven-plugin)|could not (?:transfer|resolve)|non-resolvable parent pom"),
    ("DATABASE_CONNECTION", rb"connection refused|failed to obtain jdbc connection|unable to obtain connection from database"),
    ("PORT_IN_USE", rb"address already in use|port [0-9]+ was already in use|eaddrinuse"),
    ("JAVA_START_FAILURE", rb"application failed to start|could not find or load main class|unsupportedclassversionerror"),
    ("NODE_START_FAILURE", rb"cannot find module|module not found|next: not found"),
)


MAVEN_WATCH_BUDGET = 30


def _maven_watch(name: str, proc: subprocess.Popen) -> None:
    """CHG-0782 (diagnostic only, CI): when the backend start times out and
    LF_MAVEN_WATCH_DIR is set, dump the threads of that Maven JVM (and of the
    app JVM, if forked) before it is killed. Without the variable nothing is
    imported or run: the Worker's path is unchanged. Never changes the verdict."""
    out = os.environ.get("LF_MAVEN_WATCH_DIR")
    if not out or name != "BACKEND":
        return
    try:
        from pilot.tools import maven_watch
        dump_file, lines = maven_watch.gate_dump(proc.pid, out, budget=MAVEN_WATCH_BUDGET)
    except Exception as exc:
        print(f"APP_NO_ARRANCA_VOLCADO: {name} NO_DISPONIBLE {type(exc).__name__}", file=sys.stderr)
        return
    print(f"APP_NO_ARRANCA_VOLCADO: {name} {dump_file}", file=sys.stderr)
    for line in lines:
        print(f"APP_NO_ARRANCA_{line}", file=sys.stderr)


def _start_diagnosis(name: str, proc: subprocess.Popen, seconds: int) -> None:
    code = proc.poll()
    cause = f"TIMEOUT_{seconds}S" if code is None else f"EXIT_{code}"
    print(f"APP_NO_ARRANCA_DETALLE: {name} {cause}", file=sys.stderr)
    if code is None:
        _maven_watch(name, proc)
    log = getattr(proc, "_lf_log", None)
    if log is None:
        return
    try:
        size = os.fstat(log.fileno()).st_size
        raw = os.pread(log.fileno(), min(size, _DIAG_TAIL_BYTES),
                       max(0, size - _DIAG_TAIL_BYTES)).lower()
    except (OSError, ValueError):
        return
    for category, pattern in _DIAG_PATTERNS:
        if re.search(pattern, raw):
            print(f"APP_NO_ARRANCA_INDICIO: {name} {category}", file=sys.stderr)


def wait_local(port: int, proc: subprocess.Popen, seconds: int = 90, name: str = "APP") -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            _start_diagnosis(name, proc, seconds)
            raise BrowserBlocked("APP_NO_ARRANCA")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.3)
    _start_diagnosis(name, proc, seconds)
    raise BrowserBlocked("APP_NO_ARRANCA")


def _stop(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    finally:
        log = getattr(proc, "_lf_log", None)
        if log is not None:
            log.close()


APP_START_ATTEMPTS = 2


def verify(root: Path, **kwargs) -> None:
    """Retry only when the local app did not start (a known runner flake);
    never retry a failing browser assertion."""
    for attempt in range(1, APP_START_ATTEMPTS + 1):
        try:
            return _verify_once(root, **kwargs)
        except BrowserBlocked as exc:
            if str(exc) != "APP_NO_ARRANCA" or attempt == APP_START_ATTEMPTS:
                raise
            print("APP_NO_ARRANCA: reintento de arranque " + str(attempt + 1), file=sys.stderr)
            time.sleep(5)


def _verify_once(root: Path, *, path: str, selector: str, text: str | None,
           title: str | None, timeout_ms: int = 15000, cases: list | None = None,
           mutate: bool = False, pending_lot: int = 0) -> None:
    path = check_path(path)
    from pilot.config import project_config as _project
    pom = _project.area_component("BACKEND", "maven")["build_file"]
    web = _project.area_component("FRONTEND", "npm")
    if not root.is_dir() or not (root / pom).is_file() \
            or not (root / web["build_file"]).is_file():
        raise BrowserBlocked("APP_NO_ARRANCA")
    if not selector or len(selector) > 512 or timeout_ms < 1000 or timeout_ms > 30000:
        raise BrowserBlocked("BROWSER_CASE_INVALID")
    available()
    running = []
    try:
        # CHG-0787: no Resolver prefixes filter (its .meta/prefixes-* fetch
        # slept on 429 retries past the 90 s start budget).
        backend = _spawn(["mvn", "-B", "-q", "-f", pom,
                          "spring-boot:run", "-Dspring-boot.run.arguments=--server.address=127.0.0.1",
                          "-Daether.remoteRepositoryFilter.prefixes=false"],
                         root)
        running.append(backend)
        wait_local(BACKEND_PORT, backend, name="BACKEND")
        frontend = _spawn(["npm", "--prefix", web["root"], "run", "dev",
                           "--", "--hostname", "127.0.0.1", "--port", str(FRONTEND_PORT)], root)
        running.append(frontend)
        wait_local(FRONTEND_PORT, frontend, name="FRONTEND")
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except Exception as exc:
                raise BrowserBlocked("NAVEGADOR_NO_DISPONIBLE") from exc
            try:
                context = new_context(browser)
                page = context.new_page()
                if cases is not None:
                    finished = watch_stall(running)
                    try:
                        failures, pending = run_suite(page, cases, timeout_ms, mutate)
                        context.close()
                    finally:
                        finished.set()
                    if failures or pending:
                        report(failures, pending, len(cases), pending_lot)
                        raise BrowserBlocked(failures[0]["code"] if failures
                                             else "BROWSER_SUITE_INCOMPLETE")
                    return
                page.goto(f"http://127.0.0.1:{FRONTEND_PORT}{path}",
                          wait_until="domcontentloaded", timeout=timeout_ms)
                item = page.locator(selector).first
                item.wait_for(state="visible", timeout=timeout_ms)
                if text is not None and text not in item.inner_text(timeout=timeout_ms):
                    raise BrowserBlocked("BROWSER_ASSERTION_FAILED")
                if title is not None and title not in page.title():
                    raise BrowserBlocked("BROWSER_ASSERTION_FAILED")
                context.close()
            finally:
                browser.close()
    except BrowserBlocked:
        raise
    except Exception as exc:
        raise BrowserBlocked("BROWSER_ASSERTION_FAILED") from exc
    finally:
        for proc in reversed(running):
            _stop(proc)


def run_cases(args, cases: list[dict]) -> None:
    """One run of the suite: its own app and its own time limit."""
    if not cases:
        print("BROWSER_SUITE_NO_CASES")
        return
    # CHG-0761: a postponed case is reported, never run, never mutated
    # (so it never counts as discriminating) and never silent.
    context = suite_context()
    postponed = [(case, pending_reason(case, context, args.root)) for case in cases]
    postponed = [(case, why) for case, why in postponed if why is not None]
    skipped = {case["id"] for case, _ in postponed}
    for case, why in postponed:
        print("BROWSER_CASE_PENDING " + json.dumps(
            {"id": case["id"], "pending_lot": case["pending_lot"], "motivo": why},
            ensure_ascii=False, separators=(",", ":")))
    required = [case for case in cases if case["id"] not in skipped]
    if required:
        _EMULATED.clear()   # CHG-1246: a new run's page may get a closed page's id
        verify(args.root, path="/", selector="body", text=None, title=None,
               timeout_ms=args.timeout_ms, cases=required, mutate=args.mutation_check,
               pending_lot=len(postponed))
    print(f"BROWSER_SUITE: {len(required)} PASS, {len(postponed)} PENDING_LOT")
    print("BROWSER_SUITE_PASS:" + str(len(required)))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--path", default="/")
    parser.add_argument("--selector")
    parser.add_argument("--suite", help="repository-relative folder of *.json cases")
    parser.add_argument("--group", help="CHG-1246: <n>/<total> or all: the group of --suite to run")
    parser.add_argument("--suite-file", help="CHG-1006: a ficha's visual_tests.json")
    parser.add_argument("--mutation-check", action="store_true",
                        help="each css/box case must fail under in-page mutations")
    parser.add_argument("--elements", help="CHG-1047: run only these elements' cases")
    parser.add_argument("--part-elements", help="CHG-1047: the lot's own elements (context only)")
    parser.add_argument("--text")
    parser.add_argument("--title")
    parser.add_argument("--timeout-ms", type=int, default=15000)
    args = parser.parse_args()
    try:
        if args.suite is not None and args.suite_file is not None:
            raise BrowserBlocked("BROWSER_SUITE_INVALID")
        if args.suite is not None or args.suite_file is not None:
            if args.group is not None and args.suite is None:
                raise BrowserBlocked("BROWSER_SUITE_GROUP_INVALID")
            runs = (suite_groups(args.root, args.suite, args.group) if args.group is not None
                    else [load_suite(args.root, args.suite)] if args.suite is not None
                    else [load_suite_file(args.root, args.suite_file)])
            if args.elements is not None or args.part_elements is not None:
                if args.suite_file is None:
                    raise BrowserBlocked("BROWSER_SUITE_ELEMENTS_INVALID")
                runs = [filter_elements(runs[0], element_list(args.elements),
                                        element_list(args.part_elements))]
            blocked = None
            for number, cases in enumerate(runs, 1):
                if args.group is not None:
                    print(f"BROWSER_SUITE_GROUP:{args.group}:{number}:{len(cases)}", flush=True)
                try:
                    run_cases(args, cases)
                except BrowserBlocked as exc:
                    if len(runs) > 1:
                        print(str(exc), file=sys.stderr)
                    blocked = blocked or exc   # the other groups are still reported
            if blocked is not None:
                raise blocked
            return 0
        if not args.selector:
            raise BrowserBlocked("BROWSER_CASE_INVALID")
        verify(args.root, path=args.path, selector=args.selector,
               text=args.text, title=args.title, timeout_ms=args.timeout_ms)
    except BrowserBlocked as exc:
        # The failing case id is safe to show: it is visible repository data.
        print(str(exc), file=sys.stderr)
        return 1
    print("BROWSER_VISIBLE_CHECK_PASS")
    return 0


if __name__ == "__main__":
    # Vendored command execution intentionally strips the runner's PATH.
    # Re-exec in the trusted pinned Python venv, not whichever python3 is
    # installed in /usr/local/bin or selected by a proposal.
    if not PYTHON_RUNTIME.is_file():
        print("NAVEGADOR_NO_DISPONIBLE", file=sys.stderr)
        raise SystemExit(1)
    try:
        if Path(sys.executable).absolute() != PYTHON_RUNTIME.absolute():
            os.execv(str(PYTHON_RUNTIME), [str(PYTHON_RUNTIME), __file__, *sys.argv[1:]])
    except OSError:
        print("NAVEGADOR_NO_DISPONIBLE", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(main())
