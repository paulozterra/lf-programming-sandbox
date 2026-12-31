#!/usr/bin/env python3
"""Temporary rehearsal of CHG-1246 (branch never merged; PLAN_ENSAYO_CHG-1246).

    tmp_suite_groups.py cases  <total>          write the fictitious cases (commit them)
    tmp_suite_groups.py check                   the cut of the folder, and the 1201-case refusal
    tmp_suite_groups.py exam   <out> <oracle>   publish_exam.rehearse, FRONTEND canary
    tmp_suite_groups.py worker <out> <oracle>   broken case, then the good suite (one step)

Runs the code of this checkout. Synthetic canary exam only; no secret, no write.
"""
from __future__ import annotations

import copy
import functools
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUITE = "frontend/visible-tests"
HOME = "sol-ka9cee7154ee4.json"
BROKEN = "ensayo-caso-roto"
PAGE = "frontend/src/app/page.tsx"
for extra in (ROOT / "pilot/orchestrator", ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src", ROOT):
    sys.path.insert(0, str(extra))


def save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n", "utf-8")
    print(json.dumps(value, sort_keys=True, ensure_ascii=False), flush=True)


def groups(root=ROOT):
    from pilot.worker_v08 import playwright_gate as gate
    from pilot.orchestrator.generate_chain import suite_group_count
    n = suite_group_count(root)
    return [[c["id"] for c in gate.suite_groups(root, SUITE, f"{k}/{n}")[0]] for k in range(1, n + 1)]


def write_cases(total):
    folder = ROOT / SUITE
    have = sum(len(json.loads(f.read_text("utf-8"))["cases"]) for f in folder.glob("*.json"))
    home, left, k = json.loads((folder / HOME).read_text("utf-8")), total - have, 0
    while left > 0:
        body = copy.deepcopy(home)
        body["cases"] = body["cases"][:left]
        for case in body["cases"]:
            case["id"] = f"e{k}-{case['id']}"[:96]
        (folder / f"zz-ensayo-{k}.json").write_text(json.dumps(body, ensure_ascii=False, indent=1) + "\n", "utf-8")
        left, k = left - len(body["cases"]), k + 1


def check():
    from pilot.worker_v08 import playwright_gate as gate
    cut = groups()
    ids = [i for g in cut for i in g]
    everything = [c["id"] for f in (ROOT / SUITE).glob("*.json")
                  for c in json.loads(f.read_text("utf-8"))["cases"]]
    assert sorted(ids) == sorted(everything) and len(set(ids)) == len(ids), "a case is missing or repeated"
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "s").mkdir()
        for k, n in enumerate((300, 300, 300, 300, 1)):
            (Path(tmp) / "s" / f"{k}.json").write_text(json.dumps({"cases": [
                {"id": f"x{k}-{i}", "path": "/", "selector": "main", "count": 1} for i in range(n)]}))
        try:
            gate.suite_groups(Path(tmp), "s", "1/4")
            refusal = None
        except gate.BrowserBlocked as exc:
            refusal = str(exc)
    assert refusal == "BROWSER_SUITE_TOO_MANY_CASES:1201:1200", refusal
    print(json.dumps({"groups": [len(g) for g in cut], "refusal": refusal}))


def parity():
    from pilot.rehearsal import exam_parity
    exam_parity.CANARY = "FRONTEND"
    exam_parity.load_tree(ROOT)
    return exam_parity


def exam(out, oracle):
    ep = parity()
    from pilot.orchestrator import exam_canary as ec
    from pilot.orchestrator import publish_exam as pe
    commands, budget = [], {}
    run, limit = pe._visible_command, pe.time_budget

    def timed(argv, *a, **k):
        started = time.monotonic()
        code = run(argv, *a, **k)
        commands.append({"argv": " ".join(map(str, argv))[-90:], "code": code,
                         "seconds": round(time.monotonic() - started, 1)})
        print(json.dumps(commands[-1]), flush=True)
        return code

    def measured(visible, hidden):
        budget.update(visible=round(visible, 1), hidden=round(hidden, 1),
                      needed=round(2 * (visible + hidden), 1),
                      allowed=pe.WORKER_STEP_BUDGET_SECONDS - pe.BUDGET_MARGIN_SECONDS)
        return limit(visible, hidden)
    pe._visible_command, pe.time_budget = timed, measured
    pe.VISIBLE_DIAGNOSTIC = lambda argv, ended, tail: print("VISIBLE_FAILURE", ended, tail[-2000:], flush=True)
    verdict, raw, seconds = ep.examiner(ROOT, ec.FIXTURES / "frontend", "/usr/local/bin/lf-python")
    if raw is not None:
        Path(oracle).write_bytes(raw)
    save(out, {"verdict": verdict, "seconds": seconds, "budget": budget, "commands": commands,
               "groups": [len(g) for g in groups()]})
    return 0 if verdict == "EXAM_READY_TO_PUBLISH" else 1


def one_worker(ep, tree, raw):
    """The original Worker on this tree, with what each visible command said."""
    import programming_agent_runner.verified_worker as verified
    seen, original = [], verified.run_worker

    def collect(*a, **k):
        result = original(*a, **k)
        seen.append(result.receipt)
        return result
    verified.run_worker = collect
    try:
        page = (ROOT / PAGE).read_bytes() + b"\n// Rehearsal (CHG-1246): no-op change.\n"
        verdict, seconds = ep.worker(tree, raw, {PAGE: page})
    finally:
        verified.run_worker = original
    attempts = seen[0].get("attempts") if seen else None
    items = (attempts[-1].get("acceptance") if attempts else None) or []
    rows = [{"name": i["name"], "status": i["status"], "reason": i["reason"],
             "seconds": round(i["duration_ms"] / 1000, 1),
             "group": next((w for w in i["stdout_excerpt"].split() if w.startswith("BROWSER_SUITE_GROUP:")), None),
             "tail": "" if i["status"] == "PASS" else (i["stdout_excerpt"] + i["stderr_excerpt"])[-600:]}
            for i in items]
    return {"verdict": verdict, "seconds": seconds, "commands": rows,
            "proposal_reason": (attempts[-1].get("proposal_reason") if attempts else None)}


def worker(out, oracle):
    ep = parity()
    import native_exam_control as nec
    # The Worker's own control never re-runs the visible part (detail=False).
    nec.run_reference = functools.partial(nec.run_reference, detail=False)
    raw, started, result = Path(oracle).read_bytes(), time.monotonic(), {}
    with tempfile.TemporaryDirectory(prefix="lf-ensayo-") as tmp:
        broken = Path(tmp) / "broken"
        ep.git(ROOT, "worktree", "add", "-q", "--detach", str(broken), "HEAD")
        cut = groups()
        last = max(k for k, g in enumerate(cut) if g)
        victim = cut[last][-1]
        for file in (broken / SUITE).glob("*.json"):
            body = json.loads(file.read_text("utf-8"))
            for n, case in enumerate(body["cases"]):
                if case["id"] == victim:
                    body["cases"][n] = {"id": BROKEN, "path": "/", "selector": "main",
                                        "text": "Este texto no existe (ensayo)"}
                    file.write_text(json.dumps(body, ensure_ascii=False, indent=1) + "\n", "utf-8")
        ep.git(broken, "commit", "-qam", "ensayo: caso roto",
               env={**__import__("os").environ, **ep.IDENTITY})
        result["broken"] = one_worker(ep, broken, raw)
        print(json.dumps(result["broken"], ensure_ascii=False), flush=True)
        subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(broken)], check=False)
    result["good"] = one_worker(ep, ROOT, raw)
    bad = [r for r in result["broken"]["commands"] if r["status"] != "PASS"]
    expected = "frontend-visible-suite" + (f"-{last + 1}" if last else "")
    result.update(step_seconds=round(time.monotonic() - started, 1), step_limit=35 * 60,
                  twice_good=round(2 * result["good"]["seconds"], 1), expected_failure=expected,
                  broken_stops_the_lot=(result["broken"]["verdict"] != "PASS" and len(bad) == 1
                                        and bad[0]["name"] == expected and BROKEN in bad[0]["tail"]
                                        and result["broken"]["commands"][-1] is bad[0]))
    save(out, result)
    return 0 if result["good"]["verdict"] == "PASS" and result["broken_stops_the_lot"] else 1


if __name__ == "__main__":
    what, rest = sys.argv[1], sys.argv[2:]
    raise SystemExit({"cases": lambda: write_cases(int(rest[0])), "check": check,
                      "exam": lambda: exam(*rest), "worker": lambda: worker(*rest)}[what]() or 0)
