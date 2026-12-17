"""Run-local, read-only GitHub query reuse and phase counters for CP3.6 sweeps.

Only actions workflow-run inventories and per-run artifact inventories are
memoized. No admission writes, concurrency controls, or failure responses are
cached. GitHub CLI PR listings are shared in one fully typed 100-row snapshot;
writes invalidate it before a subsequent read.

CHG-0877: budget and quota signals. A sweep over ``LF_SWEEP_API_BUDGET``
calls emits SWEEP_API_BUDGET_EXCEEDED as a warning, never a failure. The
remaining hourly quota is read from the X-RateLimit-Remaining header of the
REST reads the sweep already makes (no extra call); under
``LF_SWEEP_QUOTA_FLOOR`` the non-urgent recovery phases are deferred.

CHG-1011: a file read pinned to a commit (``contents/<path>?ref=<40-hex sha>``)
cannot change, so it is read once per session. The live inputs of a lifecycle
decision (main's ref, the issue, its events, the D22 control at ``ref=main``)
stay unmemoized. An event (non-sweep) run opens a counting-only session: it
prints its ``API_CALLS`` lines but reuses nothing, exactly as before.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import json
import os
import re

_ACTIVE = ContextVar("cp36_api_budget", default=None)
_PHASE = ContextVar("cp36_api_phase", default="PREFLIGHT")
_RUNS = re.compile(r"actions/workflows/[a-z0-9_-]+[.]yml/runs[?]")
_ARTIFACTS = re.compile(r"actions/runs/[1-9][0-9]*/artifacts[?]")
# CHG-1011: immutable, commit-pinned file reads.
_PINNED = re.compile(r"contents/[A-Za-z0-9._/-]+[?]ref=[0-9a-f]{40}")
_FIELDS = "number,headRefName,headRefOid,author,isDraft,title"
DEFAULT_BUDGET = 400
DEFAULT_QUOTA_FLOOR = 500
_REMAINING = re.compile(r"(?im)^x-ratelimit-remaining:[ \t]*([0-9]{1,9})[ \t]*\r?$")
_HEAD_END = re.compile(r"\r?\n\r?\n")


def _setting(name, default):
    """A positive integer from the environment; anything else is the default."""
    value = os.environ.get(name, "")
    return int(value) if re.fullmatch(r"[1-9][0-9]{0,6}", value) else default


class Session:
    def __init__(self, *, reuse: bool = True):
        # CHG-1011: reuse=False counts and reports, never reuses a read.
        self.reuse = reuse
        self.calls = Counter()
        self.hits = Counter()
        self.cache = {}
        self.open_prs = None
        self.remaining = None
        self.budget = _setting("LF_SWEEP_API_BUDGET", DEFAULT_BUDGET)
        self.floor = _setting("LF_SWEEP_QUOTA_FLOOR", DEFAULT_QUOTA_FLOOR)
        self.deferred = []
        self.notes = []   # CHG-1014: P2 shadow counters

    def record(self):
        self.calls[_PHASE.get()] += 1

    def report(self):
        for phase, n in sorted(self.calls.items()):
            print(f"API_CALLS:{phase}:{n}", flush=True)
        print(f"API_CALLS:TOTAL:{sum(self.calls.values())}", flush=True)
        for phase, n in sorted(self.hits.items()):
            print(f"API_CACHE_HITS:{phase}:{n}", flush=True)
        total = sum(self.calls.values())
        if self.remaining is not None:
            print(f"API_RATE_REMAINING:{self.remaining}", flush=True)
        if total > self.budget:
            print(f"::warning::SWEEP_API_BUDGET_EXCEEDED:{total}:{self.budget}", flush=True)
        for note in self.notes:
            print(note, flush=True)
        for phase in self.deferred:
            print(f"::warning::SWEEP_PHASE_DEFERRED_LOW_QUOTA:{phase}:{self.remaining}",
                  flush=True)


@contextmanager
def session(*, reuse: bool = True):
    active = Session(reuse=reuse)
    token = _ACTIVE.set(active)
    try:
        yield active
    finally:
        active.report()
        _ACTIVE.reset(token)


@contextmanager
def phase(name):
    token = _PHASE.set(name)
    try:
        yield
    finally:
        _PHASE.reset(token)


def current():
    return _ACTIVE.get()


def wants_headers(args):
    """Only a plain `gh api <route>` read inside a sweep asks for headers."""
    return (current() is not None and len(args) == 3
            and tuple(args[:2]) == ("gh", "api") and not str(args[2]).startswith("-"))


def split_headers(raw):
    """Body of a `gh api --include` response; records X-RateLimit-Remaining.

    Output without a status line (an injected test transport) is the body."""
    if not raw.startswith("HTTP/"):
        return raw
    end = _HEAD_END.search(raw)
    head, body = (raw[:end.start()], raw[end.end():]) if end else (raw, "")
    match = _REMAINING.search(head)
    active = current()
    if match and active is not None:
        active.remaining = int(match.group(1))
    return body


def note(line):
    """CHG-1014: a line printed with the API_CALLS report (shadow counters)."""
    active = current()
    if active is not None:
        active.notes.append(line)


def spent():
    """Calls recorded so far in this session (0 outside one)."""
    active = current()
    return sum(active.calls.values()) if active is not None else 0


def low_quota():
    active = current()
    return (active is not None and active.remaining is not None
            and active.remaining < active.floor)


def defer(phase):
    active = current()
    if active is not None:
        active.deferred.append(phase)


def read(path, fetch):
    active = current()
    if (active is None or not active.reuse
            or not (_RUNS.match(path) or _ARTIFACTS.match(path) or _PINNED.fullmatch(path))):
        return fetch()
    if path in active.cache:
        active.hits[_PHASE.get()] += 1
        return deepcopy(active.cache[path])
    result = fetch()
    # Do not cache unsuccessful or malformed API responses.
    active.cache[path] = deepcopy(result)
    return result


def is_open_pr_list(args):
    return (len(args) >= 10 and args[:3] == ("gh", "pr", "list")
            and "--state" in args and args[args.index("--state") + 1] == "open"
            and "--limit" in args and args[args.index("--limit") + 1] == "100"
            and "--json" in args)


def pr_list(args, fetch):
    active = current()
    if active is None or not active.reuse or not is_open_pr_list(args):
        return None
    wanted = args[args.index("--json") + 1].split(",")
    if not set(wanted).issubset(_FIELDS.split(",")):
        return None
    if active.open_prs is None:
        query = list(args)
        query[query.index("--json") + 1] = _FIELDS
        raw = fetch(tuple(query))
        rows = json.loads(raw)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("PENDING_DRAFT_LIST_INVALID")
        active.open_prs = rows
    else:
        active.hits[_PHASE.get()] += 1
    return json.dumps([{k: row.get(k) for k in wanted} for row in active.open_prs])


def invalidate_prs(args):
    active = current()
    if (active is not None and len(args) >= 3 and
            args[:2] == ("gh", "pr") and args[2] in ("close", "create", "edit")):
        active.open_prs = None
