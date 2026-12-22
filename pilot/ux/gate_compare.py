"""CHG-1080: run one visual gate (the one of today, or an earlier one read
from a file) on a list of cases, in its own process, and write what it gave.

Used by test_chg1080_gate_speed.py to compare the gate before CHG-1080 with
today's, case by case: each run is a process of its own with a time limit, so
a gate that hangs (the one before CHG-1080 could) is stopped, the case where
it hung is recorded and the rest of the cases still run.

    python -m pilot.ux.gate_compare --gate new|<path> --cases <json> --out <json>
        [--latency-ms N] [--progress <file>]

The cases file is a list of cases as the gate loads them; a precondition
equal in several cases is given back as one object (the gate checks its guard
once per precondition, as with a suite file). Nothing is written to the
repository.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_gate(which: str):
    if which == "new":
        from pilot.worker_v08 import playwright_gate as gate
        return gate
    spec = importlib.util.spec_from_file_location("playwright_gate_compared", which)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    gate.SUITE_BUDGET_SECONDS = 10 ** 6   # compared without its time cap
    return gate


def share_preconditions(gate, cases: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for case in cases:
        pre = case.get(gate.CASE_PRECONDITION)
        if pre is not None:
            case[gate.CASE_PRECONDITION] = seen.setdefault(json.dumps(pre, sort_keys=True), pre)
    return cases


def context_for(gate, browser):
    if hasattr(gate, "new_context"):
        return gate.new_context(browser)
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.continue_() if gate.local_url(route.request.url)
                  else route.abort("blockedbyclient"))
    return context


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gate", required=True)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--progress", type=Path)
    parser.add_argument("--latency-ms", type=float, default=0)
    parser.add_argument("--timeout-ms", type=int, default=15000)
    args = parser.parse_args()
    gate = load_gate(args.gate)
    cases = share_preconditions(gate, json.loads(args.cases.read_text("utf-8")))
    stats = {"base_one_call": 0, "base_before": 0, "mutations_one_call": 0, "mutations_before": 0}

    real_case = gate.case_mismatches

    def case_mismatches(page, case, timeout_ms, reuse=False):
        if args.progress:
            with args.progress.open("a", encoding="utf-8") as out:
                out.write(case["id"] + "\n")
        return real_case(page, case, timeout_ms, reuse=reuse) if reuse else real_case(page, case, timeout_ms)
    gate.case_mismatches = case_mismatches
    if hasattr(gate, "passes_in_page"):
        real_pass, real_disc = gate.passes_in_page, gate.discriminates_in_page

        def passes(case, item):
            result = real_pass(case, item)
            stats["base_one_call" if result else "base_before"] += 1
            return result

        def disc(case, item, plan, probe):
            result = real_disc(case, item, plan, probe)
            if result:
                stats["mutations_one_call"] += len(plan)
            return result
        gate.passes_in_page, gate.discriminates_in_page = passes, disc
    real_verdict = gate._mutation_verdict

    def verdict(*a):
        stats["mutations_before"] += 1
        return real_verdict(*a)
    gate._mutation_verdict = verdict

    from playwright.sync_api import sync_playwright
    from pilot.ux import suite_page
    from pilot.ux import test_chg1075_visual_suite_time as timing
    timing.browsers_path()
    with sync_playwright() as p:
        browser = timing._browser(p)
        context = context_for(gate, browser)
        page = context.new_page()
        loads = []
        page.on("domcontentloaded", lambda _: loads.append(1))
        started = time.monotonic()
        if args.latency_ms:
            with suite_page.call_latency(args.latency_ms):
                failures, pending = gate.run_suite(page, cases, args.timeout_ms, True)
        else:
            failures, pending = gate.run_suite(page, cases, args.timeout_ms, True)
        seconds = time.monotonic() - started
        context.close()
        browser.close()
    args.out.write_text(json.dumps({
        "failures": [[f["id"], f["property"], f["expected"], f["observed"], f["code"]] for f in failures],
        "pending": pending, "navigations": len(loads), "seconds": round(seconds, 1), "stats": stats},
        ensure_ascii=False), "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
