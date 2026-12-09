"""CHG-0893: the lot's EKB rendered within a byte budget (offline, synthetic entries)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT / "pilot/rehearsal"):
    sys.path.insert(0, str(extra))
import route_ekb as r  # noqa: E402
import context_budget  # noqa: E402
from register_task_context import check_ekb_manifest  # noqa: E402


def found():
    return context_budget.standin_found({"ekb": r}, "BACKEND", ["SPRINGBOOT_EXP"])


def size(pair):
    return len(pair[0] or b"") + len(pair[1])


def test_without_budget_or_within_it_the_files_are_the_same_as_before():
    full = r.render_lot_context(found())
    assert full[2] == "EKB_CONTEXT_ADDED:24"
    assert r.render_lot_context(found(), max_bytes=size(full)) == full
    assert r.render_lot_context(found(), max_bytes=10 ** 6) == full


def test_lot_context_is_the_lookup_rendered_once():
    calls = []

    def lookup(*a, **k):
        calls.append(a)
        return found()
    original = r.lot_lookup_context
    try:
        r.lot_lookup_context = lookup
        assert r.lot_context("BACKEND", ["SPRINGBOOT_EXP"], ["a.java"]) == r.render_lot_context(found())
    finally:
        r.lot_lookup_context = original
    assert len(calls) == 1


def test_budget_trims_from_the_unfiltered_text_section_upwards():
    full = r.render_lot_context(found())
    budget = size(full) - 5000
    md, manifest, status = r.render_lot_context(found(), max_bytes=budget)
    assert len(md) + len(manifest) <= budget
    kept, cut = (int(x) for x in status.split(":")[1:])
    assert status.startswith("EKB_CONTEXT_TRIMMED:") and kept + cut == 24 and cut > 0
    check_ekb_manifest(manifest, md)
    doc = json.loads(manifest)
    assert doc["status"] == "ADDED" and doc["omission_reason"] is None
    reasons = {k: [o["codigo"] for o in s["omitted"] if o["reason"] == r.BUDGET_OMISSION]
               for k, s in doc["sections"].items()}
    assert reasons["codes"] == [] and reasons["route_text"] == []
    expected = [f"LF-ROUTE-ENSAYO-TEXT-UNFILTERED-{n:02d}" for n in range(9 - cut, 9)]
    assert reasons["text_unfiltered"] == expected
    returned = [x["codigo"] for x in doc["sections"]["text_unfiltered"]["returned"]]
    assert returned == [f"LF-ROUTE-ENSAYO-TEXT-UNFILTERED-{n:02d}" for n in range(1, 9 - cut)]


def test_deeper_budget_reaches_route_text_before_codes():
    md, manifest, status = r.render_lot_context(found(), max_bytes=12000)
    doc = json.loads(manifest)
    assert doc["sections"]["text_unfiltered"]["returned"] == []
    cut_codes = [o for o in doc["sections"]["codes"]["omitted"] if o["reason"] == r.BUDGET_OMISSION]
    if cut_codes:
        assert doc["sections"]["route_text"]["returned"] == []
    assert len(md) + len(manifest) <= 12000


def test_no_room_leaves_the_manifest_with_the_reason():
    md, manifest, status = r.render_lot_context(found(), max_bytes=0)
    assert md is None and status == "EKB_CONTEXT_SKIPPED:CONTEXT_BUDGET"
    doc = json.loads(manifest)
    assert (doc["status"], doc["omission_reason"], doc["ekb_md_sha256"]) == (
        "SKIPPED", "CONTEXT_BUDGET", None)
    check_ekb_manifest(manifest, None)
    cut = sum(1 for s in doc["sections"].values() for o in s["omitted"]
              if o["reason"] == r.BUDGET_OMISSION)
    assert cut == 24


def test_trimming_is_deterministic_and_never_mutates_the_lookup():
    shared = found()
    before = json.dumps(shared["result"], sort_keys=True)
    a = r.render_lot_context(shared, max_bytes=20000)
    b = r.render_lot_context(shared, max_bytes=20000)
    assert a == b and json.dumps(shared["result"], sort_keys=True) == before


def test_skips_stay_what_they_were():
    for reason in ("SECRET_MISSING", "ROUTE_EKB_UNAVAILABLE:NETWORK"):
        shaped = dict(found(), result=None, skipped=(reason, "SKIPPED"))
        md, manifest, status = r.render_lot_context(shaped, max_bytes=0)
        assert md is None and status == "EKB_CONTEXT_SKIPPED:" + reason
        assert json.loads(manifest)["omission_reason"] == reason
