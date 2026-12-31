"""CHG-1247: which inherited defects come from the UX review, not from an audit.

The post-integration UX review of a closed request leaves its record in

    pilot/ux/reviews/<request>.json        (pilot/ux/ux_review_record.py)

with one finding per visual requirement and state that differs, in the shape of
an audit finding, so T7 hands them to the next request of the screen exactly as
it hands the audit's open DEFECTs. What is different:

* only the newest review of a screen counts: each review measures every
  criterion of the spec again, so what it no longer lists is corrected;
* a hidden exam and the auditor do not measure the visual spec (AUDITOR.md
  3.4): these defects ask neither for an exam case nor for a verification, and
  the closure of a request, which runs before its review, does not wait for them.
"""
from __future__ import annotations

import re

FOLDER = "pilot/ux/reviews/"
PREFIX = "F-UXREV-"
PATH = re.compile(re.escape(FOLDER) + r"(req-[1-9][0-9]*)[.]json\Z")
FINDING = re.compile(r"(req-[1-9][0-9]*):" + PREFIX + r"[A-Z0-9][A-Z0-9_-]{0,119}\Z")
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


def is_visual(finding) -> bool:
    return isinstance(finding, str) and FINDING.fullmatch(finding) is not None


def record_path(request: str) -> str:
    return f"{FOLDER}{request}.json"


def shorten(row: dict) -> None:
    """The lot's row of a visual defect when its context has no room: how many
    criteria, requirement, state and what is expected; each value stays in ``report``."""
    if isinstance(row.get("defect"), str):
        row["defect"] = row["defect"].partition(". ")[0].rstrip(".") + "."
    row.update(root_cause=None, proposed_correction=None, auditor_test=None)


def current(paths, load) -> tuple[list[str], list[str]]:
    """(newest record of each screen, earlier ones) among the tracked ``paths``.

    A record that does not say its screen is returned as current: the caller
    reports it as invalid, and it never hides another one."""
    newest: dict[str, tuple[int, str]] = {}
    unread, earlier = [], []
    for path in paths:
        match = PATH.fullmatch(path)
        if match is None:
            continue
        data = load(path)
        fixture = data.get("fixture") if isinstance(data, dict) else None
        if not isinstance(fixture, str) or not FIXTURE.fullmatch(fixture):
            unread.append(path)
            continue
        row = (int(match.group(1)[4:]), path)
        held = newest.get(fixture)
        if held is None or row > held:
            if held is not None:
                earlier.append(held[1])
            newest[fixture] = row
        else:
            earlier.append(path)
    return sorted(unread + [p for _, p in newest.values()]), sorted(earlier)
