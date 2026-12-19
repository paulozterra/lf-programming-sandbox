#!/usr/bin/env python3
"""CHG-1028: who programs each lot (continuity design CHG-1025, section 3).

The route has two native programmers that write the same envelope on the same
branch: GPT (``GPT_NATIVE``, the default) and a Claude session on the owner's
plan (``CLAUDE_NATIVE``). The owner decides per lot; the route only reads.

Where the assignment lives: ``pilot/runs/<request>/programmer_assignment.json``,
next to ``state.json`` and not inside it. ``state.json`` is sealed by PG-06,
its stage changes only through owner-verified transitions (request_lifecycle)
and CP3.6 checks it against ``lots.json``; a per-lot field there would make
every assignment a request-state transition. A file of its own keeps
``state.json`` byte for byte and is still written only by a route PR merged by
the Train (PG-06 reproducible).

No file means every lot is ``gpt``: every request on main today is read
exactly as before. A file that exists but is invalid fails closed
(``PROGRAMMER_ASSIGNMENT_INVALID``): the route never guesses an author.

Shape (``LF_PROGRAMMER_ASSIGNMENT_V1``)::

    {"schema_version": "LF_PROGRAMMER_ASSIGNMENT_V1",
     "request_id": "req-N",
     "tasks": {"<task>": {"programmer": "claude", "lot_id": "SOL-K248c4ac37bd7",
                          "since": "<UTC Z>", "requested_by": "<login>",
                          "source": "OWNER_LABEL:lf-programmer-claude"}},
     "history": [{"task": "<task>", "from": "gpt", "to": "claude",
                  "at": "<UTC Z>", "requested_by": "<login>",
                  "source": "OWNER_LABEL:lf-programmer-claude"}]}

A task missing from ``tasks`` is ``gpt``. ``history`` only grows. This module
reads and validates; the writer (owner label, CP3.6) comes in CHG-1029.

Zero GitHub API calls: it reads files of the trusted checkout it is given.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCHEMA = "LF_PROGRAMMER_ASSIGNMENT_V1"
FILE = "programmer_assignment.json"
DEFAULT = "gpt"
# The envelope author each programmer writes. PG-08 already admits both.
AUTHORS = {"gpt": "GPT_NATIVE", "claude": "CLAUDE_NATIVE"}
ADMITTED_AUTHORS = frozenset(AUTHORS.values())
PROGRAMMER_OF = {author: name for name, author in AUTHORS.items()}
# Receipt labels by author (vendor worker.py copies them into the receipt).
# GPT keeps exactly the labels it always had.
RECEIPT_LABELS = {
    "GPT_NATIVE": {"provider": "native-subscription", "model": "gpt-native",
                   "resolved_model": "gpt-native:chat-subscription"},
    "CLAUDE_NATIVE": {"provider": "native-subscription", "model": "claude-native",
                      "resolved_model": "claude-native:owner-subscription"},
}
# Human line of the S2 verdict and the H_REPORT.
DISPLAY = {"GPT_NATIVE": "GPT", "CLAUDE_NATIVE": "Claude"}
OWNER_LABEL = "lf-programmer-claude"

REQUEST = re.compile(r"req-[1-9][0-9]*\Z")
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
# CHG-1036: the one lot id pattern of the programmer pieces. Real plans carry
# hashed ids from plan_lots (SOL-K248c4ac37bd7, SOL-Cc30c7784b9bd,
# SOL-Icb7267b7c8c3) beside PG-04's SOL-001; the former pattern
# ([A-Z][A-Z0-9_-]{0,31}) refused every hashed id. Lower case is now admitted
# after the first character: every id it admitted is still admitted, and so is
# every lot_recovery.LOT id (SOL-[A-Za-z0-9]+) of a real plan.
LOT = re.compile(r"[A-Z][A-Za-z0-9_-]{0,31}\Z")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\Z")
SOURCE = re.compile(r"(?:OWNER_LABEL:lf-programmer-claude|OWNER_LABEL_REMOVED:lf-programmer-claude)\Z")
ENTRY_FIELDS = frozenset({"programmer", "lot_id", "since", "requested_by", "source"})
HISTORY_FIELDS = frozenset({"task", "from", "to", "at", "requested_by", "source"})


class AssignmentError(ValueError):
    pass


def _deny(detail: str):
    raise AssignmentError("PROGRAMMER_ASSIGNMENT_INVALID:" + detail)


def path_for(request: str, *, root: Path = ROOT) -> Path:
    if not isinstance(request, str) or not REQUEST.fullmatch(request):
        _deny("REQUEST")
    from pilot.config.project_config import storage_path
    return storage_path("requests_root", request, FILE, root=root)


def validate(value, request: str) -> dict:
    """The parsed file, or AssignmentError. Closed shape, no extra keys."""
    if (not isinstance(value, dict)
            or set(value) != {"schema_version", "request_id", "tasks", "history"}
            or value["schema_version"] != SCHEMA or value["request_id"] != request
            or not isinstance(value["tasks"], dict) or not isinstance(value["history"], list)):
        _deny("SHAPE")
    for task, entry in value["tasks"].items():
        if (not isinstance(task, str) or not TASK.fullmatch(task) or not isinstance(entry, dict)
                or set(entry) != ENTRY_FIELDS):
            _deny("TASK")
        if not isinstance(entry["lot_id"], str) or not LOT.fullmatch(entry["lot_id"]):
            _deny("LOT")
        if (entry["programmer"] not in AUTHORS
                or not isinstance(entry["since"], str) or not STAMP.fullmatch(entry["since"])
                or not isinstance(entry["requested_by"], str) or not LOGIN.fullmatch(entry["requested_by"])
                or not isinstance(entry["source"], str) or not SOURCE.fullmatch(entry["source"])):
            _deny("TASK")
    for row in value["history"]:
        if (not isinstance(row, dict) or set(row) != HISTORY_FIELDS
                or not isinstance(row["task"], str) or not TASK.fullmatch(row["task"])
                or row["from"] not in AUTHORS or row["to"] not in AUTHORS or row["from"] == row["to"]
                or not isinstance(row["at"], str) or not STAMP.fullmatch(row["at"])
                or not isinstance(row["requested_by"], str) or not LOGIN.fullmatch(row["requested_by"])
                or not isinstance(row["source"], str) or not SOURCE.fullmatch(row["source"])):
            _deny("HISTORY")
    stamps = [row["at"] for row in value["history"]]
    if stamps != sorted(stamps):
        _deny("HISTORY_ORDER")
    return value


def read(request: str, *, root: Path = ROOT) -> dict | None:
    """The validated assignment of ``request``, or None when there is none.
    Only issue requests (``req-N``) can carry one; other run folders (samples,
    fixtures, legacy pilots such as ``f5-login``) are always GPT."""
    if isinstance(request, str) and not REQUEST.fullmatch(request):
        return None
    return read_file(path_for(request, root=root), request)


def read_file(path: Path, request: str) -> dict | None:
    """``read`` for a known request folder file (no storage lookup)."""
    return parse(read_bytes(path), request)


def read_bytes(path: Path) -> bytes | None:
    """CHG-1043: the raw file of a request folder, or None when there is none."""
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        _deny("SYMLINK")
    if not path.exists():
        return None
    if not path.is_file():
        _deny("NOT_A_FILE")
    try:
        return path.read_bytes()
    except OSError:
        _deny("JSON")


def parse(raw: bytes | None, request: str) -> dict | None:
    """CHG-1043: the validated assignment from its raw bytes (a working tree
    or a pinned main revision), None when there is no file."""
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (AttributeError, UnicodeError, ValueError):
        _deny("JSON")
    return validate(value, request)


def programmer(request: str, task: str, *, root: Path = ROOT) -> str:
    """``gpt`` or ``claude`` for ``task`` of ``request``."""
    if not isinstance(task, str) or not TASK.fullmatch(task):
        _deny("TASK")
    value = read(request, root=root)
    if value is None:
        return DEFAULT
    entry = value["tasks"].get(task)
    return DEFAULT if entry is None else entry["programmer"]


def author_for(request: str, task: str, *, root: Path = ROOT) -> str:
    """The envelope author the route expects for ``task``."""
    return AUTHORS[programmer(request, task, root=root)]


def assigned_author(task: str, *, root: Path = ROOT) -> str:
    """Expected envelope author of a registered ``task`` from trusted main.

    Resolves the request from the chain plans (``request_for_task``, never
    proposal data). A task whose request has no assignment file is GPT.
    With no assignment file on the checkout at all, nothing is resolved: the
    answer is GPT_NATIVE, exactly what every caller did before CHG-1028."""
    if not isinstance(task, str) or not TASK.fullmatch(task):
        _deny("TASK")
    from pilot.config.project_config import storage_path
    runs = storage_path("requests_root", root=root)
    if not runs.is_dir() or not any(runs.glob("*/" + FILE)):
        return AUTHORS[DEFAULT]
    from pilot.orchestrator.request_lifecycle import request_for_task
    return author_for(request_for_task(task, root=root), task, root=root)


def history_by_task(request: str, *, root: Path = ROOT, value: dict | None = None) -> dict[str, list[dict]]:
    """Programmer changes per task, oldest first (H_REPORT)."""
    value = read(request, root=root) if value is None else value
    rows: dict[str, list[dict]] = {}
    for row in (value or {}).get("history", []):
        rows.setdefault(row["task"], []).append(row)
    return rows


def any_claude(request: str, *, root: Path = ROOT, value: dict | None = None) -> bool:
    """True when some lot of ``request`` is or was assigned to Claude."""
    value = read(request, root=root) if value is None else value
    if value is None:
        return False
    return (any(e["programmer"] == "claude" for e in value["tasks"].values())
            or any("claude" in (r["from"], r["to"]) for r in value["history"]))
