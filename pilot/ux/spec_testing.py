"""CHG-1077: test support only (never used by the route).

Before CHG-1077 a spec could leave its states and part of its criteria as
REVIEW without saying why; CHG-1077 made such a spec not ready
(visual_spec.enforcement_gaps), which was the defect the owner found in the
login (21/12/2026). Tests that pin the login's spec v2 (CHG-0972) to check
something else (a UX PR's class, a request answered in main) use this to read
it as a ready spec; the new rule has its own tests (test_chg1077_*).
"""
from __future__ import annotations

import copy

REASON = "CAPTURE_ONLY"


def as_enforceable(spec: dict) -> dict:
    out = copy.deepcopy(spec)
    for row in out["criteria"]:
        if row["check"] == "REVIEW" and "review_reason" not in row:
            row["review_reason"] = REASON
    gated = {(c["element"], c["state"]) for c in out["criteria"] if c["check"] == "GATE"}
    for comp in out["components"]:
        for state in comp["states"]:
            names = state.get("variants") or [state["state"]]
            if state["state"] != "DEFAULT" and any((comp["element"], n) not in gated for n in names):
                state["review_reason"] = REASON
    return out
