"""CHG-1200 rehearsal driver (context-split): the side's context measure and
split of a request's lots in T7, in CP3.6 (just before the exam request) and
in the CP3.4 net, offline, in disposable clones of the side's tree.

Two requests with the case's text, each through the side's own T7 in its own
clone (the side's tree is never written):

  A  created at the case's date (``request_date``; default: now, after every
     cut). T7 plans it as the side's policy says for that date (CHG-1047:
     a lot that does not fit is split in T7). Then each lot with dependencies
     goes through what CP3.6 does before asking for its exam, as the side's
     ``chain_lots._context_fit_gate`` decides it without GitHub: ENFORCED and
     ``context_fit.published_split`` present: measure and, if it does not
     fit, split (or exact references); otherwise only the CHG-1046 line.
  B  created at ``2026-12-21T12:00:00Z``: after the UX stage's cut (the lot
     gets its visual material) and before the context split's (T7 only
     measures), so a lot that does not fit reaches CP3.6 whole, as a lot whose
     T7 measure was a lower bound would. Each lot T7 reported as not fitting
     (EXCEEDS, or UNMEASURED on a context code before CHG-1047) goes
     through ``published_split`` as CP3.6 (prefix CP36_CONTEXT_FIT) and as the
     CP3.4 net (CP34_CONTEXT_FIT, whose first line is the CP3.4 assembler's
     own verdict); a split (or references) is then applied with the side's
     ``pending_plan_refresh.split`` to B's plan: the task of the lot is kept
     and ``unsplit``/``reapply`` give the plans back. A side without
     ``published_split`` (before CHG-1048) gives only its CHG-1046 line.

A dependency is integrated by writing its files: an existing file stays as
it is, a missing one gets a one-line stub (so a measure counts its path; its
bytes are a lower bound of the real code). With ``visual_spec`` the ficha gets
the synthetic visual specification (synthetic_visual_spec.py) in each clone.
No GitHub call, no exam, no secret.

Usage: python -I context_split_rehearsal.py <tree> <case.json> <out.json>
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
T7_TIMEOUT = 540
SLUG_A, SLUG_B = "req-990002", "req-990003"
DATE_B = "2026-12-21T12:00:00Z"
ROUTE = re.compile(r"(T7_CONTEXT_[A-Z_]+|T7_UX|T7_BLOCKED|T7_DECISION_STOP|API_CALLS:T7_CONTEXT_[A-Z_]+):")
# A lot T7 reported as not fitting: EXCEEDS, or (a side before CHG-1047)
# UNMEASURED because the registration stopped on a context code.
EXCEEDS = re.compile(r"^T7_CONTEXT_FIT:[^:]+:([^:]+):[^:]+:(?:EXCEEDS|UNMEASURED:[A-Z_]+:"
                     r".*(?:EXCEDE|EXCEEDED|CONTEXT_BUDGET))")
STUB = {".java": "// ", ".ts": "// ", ".tsx": "// ", ".js": "// ", ".sql": "-- ",
        ".yaml": "# ", ".yml": "# ", ".py": "# ", ".md": ""}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def env() -> dict:
    out = {k: v for k, v in os.environ.items()
           if not k.startswith(("GH_", "GITHUB_", "LF_GH", "ACTIONS_", "PILOT_", "LF_DECISION",
                                "LF_FICHA", "LF_REQUEST_MEMORY"))}
    out.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    return out


def clone(tree: Path, work: Path) -> Path:
    """A shared clone at the tree's HEAD; its origin/main is the tree's (live) main."""
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(work)],
                   check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    git(work, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
    main = subprocess.run(["git", "-C", str(tree), "rev-parse", "--verify", "--quiet",
                           "refs/remotes/origin/main"], capture_output=True, text=True).stdout.strip()
    if main:
        git(work, "update-ref", "refs/remotes/origin/main", main)
    return work


def synthetic(repo: Path, fixture: str, size: str, out: Path) -> dict:
    result = subprocess.run([sys.executable, "-I", str(HERE / "synthetic_visual_spec.py"), str(repo),
                             fixture, size, str(out)], capture_output=True, text=True, timeout=300,
                            env=env(), stdin=subprocess.DEVNULL)
    return json.loads(out.read_text("utf-8")) if out.is_file() else {
        "status": "VISUAL_SYNTHETIC_FAILED:NO_REPORT", "rc": result.returncode}


def t7(repo: Path, slug: str, text: str, date: str, packets: Path) -> dict:
    from pilot.config.project_config import storage_path   # the side's code (run() put it first)
    folder = storage_path("requests_root", root=repo) / slug
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(text + "\n", "utf-8")
    (folder / "request_meta.json").write_text(json.dumps(
        {"author": "rehearsal", "date": date, "issue": int(slug[4:])}, indent=2) + "\n", "utf-8")
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
                           "--root", ".", "--request-id", slug, "--base-head-sha", git(repo, "rev-parse", "HEAD")],
                          cwd=repo, env={**env(), "LF_DECISION_PACKET_DIR": str(packets),
                                         "LF_FICHA_GAPS_REPORT_DIR": str(packets)},
                          capture_output=True, text=True, timeout=T7_TIMEOUT, stdin=subprocess.DEVNULL)
    lines = [x for x in done.stderr.splitlines() if ROUTE.match(x)]
    status = "T7_BLOCKED" if done.returncode else "T7_DONE"
    for line in reversed(done.stdout.strip().splitlines()):
        try:
            status = json.loads(line).get("status", status)
            break
        except ValueError:
            continue
    blocked = [x.split("T7_BLOCKED:", 1)[1] for x in lines if x.startswith("T7_BLOCKED:")]
    lots = json.loads((folder / "lots.json").read_text("utf-8")) if (folder / "lots.json").is_file() else None
    return {"rc": done.returncode, "status": status, "blocked": blocked[-1] if blocked else "",
            "date": date, "lines": lines, "seconds": round(time.monotonic() - started, 1),
            "lots": [lot["id"] for lot in (lots or {}).get("lots", [])],
            "split": [s.get("lot_id") for s in ((lots or {}).get("context_split") or {}).get("splits", [])],
            "_lots": lots, "_folder": folder}


def chain(repo: Path, slug: str, folder: Path) -> dict:
    from pilot.config.project_config import storage_path
    for path in (folder / "chain_plan.json", storage_path("chain_plans_root", root=repo) / (slug + ".json")):
        if path.is_file():
            return json.loads(path.read_text("utf-8"))
    raise FileNotFoundError("CHAIN_PLAN_MISSING")


def closure(lots: dict, lot_id: str) -> list[str]:
    by_id = {lot["id"]: lot for lot in lots["lots"]}
    seen, todo = [], list(by_id[lot_id].get("depends_on") or [])
    while todo:
        dep = todo.pop(0)
        if dep in by_id and dep not in seen:
            seen.append(dep)
            todo += list(by_id[dep].get("depends_on") or [])
    return seen


def integrate(repo: Path, lots: dict, deps: list[str]) -> dict:
    """The dependencies as integrated on main: their files exist (stubs where missing)."""
    head = git(repo, "rev-parse", "HEAD")
    by_id = {lot["id"]: lot for lot in lots["lots"]}
    completed = {}
    for dep in deps:
        files = sorted(by_id[dep].get("write_paths") or [])
        for rel in files:
            target = repo / rel
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                mark = STUB.get(target.suffix)
                target.write_text("" if mark is None else
                                  f"{mark}LF rehearsal CHG-1200: simulated integration of {dep}\n", "utf-8")
        completed[dep] = {"lot_id": dep, "merge_sha": head, "expected_files": files}
    return completed


def measure_leg(repo: Path, slug: str, lots: dict, plan: dict, lot_id: str, *, force: bool,
                prefix: str) -> dict:
    """What CP3.6 (or the CP3.4 net) decides for one lot, without GitHub."""
    from pilot.orchestrator import context_fit as cf
    lot = next(x for x in lots["lots"] if x["id"] == lot_id)
    binding = next(b for b in plan["bindings"] if b["lot_id"] == lot_id)
    completed = integrate(repo, lots, closure(lots, lot_id))
    started = time.monotonic()
    mode = "SHADOW"
    if hasattr(cf, "effective_mode"):
        try:
            mode = cf.effective_mode(repo, slug)
        except Exception:  # noqa: BLE001 - an unreadable policy is SHADOW, as the gate
            mode = "SHADOW"
    row = {"lot": lot_id, "task": binding["task_name"], "mode": mode}
    if hasattr(cf, "published_split") and (force or mode == "ENFORCED"):
        result = cf.published_split(repo, slug, lot, binding, completed, prefix=prefix)
        row.update(verdict=result["verdict"], lines=result["lines"],
                   reason=result.get("reason", ""), entry=result.get("entry"))
    else:
        lines = cf.cp36_line(repo, slug, lot, binding, set(completed))
        if prefix != "CP36_CONTEXT_FIT":
            lines = [x.replace("CP36_CONTEXT_FIT", prefix) for x in lines]
        row.update(verdict="MEASURED_ONLY", lines=lines, reason="", entry=None)
    row["seconds"] = round(time.monotonic() - started, 1)
    return row


def apply_split(repo: Path, slug: str, lots: dict, plan: dict, row: dict) -> dict:
    """The split (or references) applied to the plan as the T26 draft would."""
    from pilot.orchestrator import lot_split
    from pilot.orchestrator.pending_plan_refresh import split as plan_split
    entry = row["entry"]
    completed = integrate(repo, lots, closure(lots, row["lot"]))
    changed = plan_split(repo, slug, completed, entry)
    new = json.loads((row["_folder"] / "lots.json").read_text("utf-8"))
    new_plan = chain(repo, slug, row["_folder"])
    before = {b["lot_id"]: b["task_name"] for b in plan["bindings"]}
    after = {b["lot_id"]: b["task_name"] for b in new_plan["bindings"]}
    return {"changed": sorted(changed), "lots": [x["id"] for x in new["lots"]],
            "task_kept": after.get(row["lot"], after.get(row["lot"] + "P1")) == before[row["lot"]],
            "other_tasks_kept": all(after.get(k) == v for k, v in before.items() if k != row["lot"]),
            "unsplit_is_plan": lot_split.unsplit(new) == lots,
            "reapply_is_new": lot_split.reapply(lots, new) == new}


def public(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("_") and k != "entry"}


def run(tree: Path, case: dict, work: Path) -> dict:
    sys.path.insert(0, str(tree))
    from analysis.host.request_catalog import resolve
    text = case["request"]
    date_a = case.get("request_date") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _, source = resolve(tree, (text + "\n").encode("utf-8"))
    result = {"request": text, "fixture": source.name, "legs": {}}
    for label, slug, date in (("A", SLUG_A, date_a), ("B", SLUG_B, DATE_B)):
        repo = clone(tree, work / label)
        if case.get("visual_spec"):
            size = case["visual_spec"].split(":", 1)[1] if ":" in case["visual_spec"] else "auto"
            result["visual"] = synthetic(repo, source.name, size, work / f"visual-{label}.json")
        leg = t7(repo, slug, text, date, work / f"packets-{label}")
        result["legs"][label] = {"t7": public(leg), "cp36": [], "cp34": [], "applied": []}
        if leg["status"] != "LOTS_PLANNED" or not leg["_lots"]:
            continue
        plan = chain(repo, slug, leg["_folder"])
        lots = leg["_lots"]
        if label == "A":
            for lot in lots["lots"]:
                if lot.get("lot_kind") or not lot.get("depends_on"):
                    continue
                row = measure_leg(repo, slug, lots, plan, lot["id"], force=False, prefix="CP36_CONTEXT_FIT")
                result["legs"][label]["cp36"].append(public(row))
            continue
        over = [m.group(1) for x in leg["lines"] for m in [EXCEEDS.match(x)] if m]
        rows = []
        for lot_id in over:
            for prefix, key in (("CP36_CONTEXT_FIT", "cp36"), ("CP34_CONTEXT_FIT", "cp34")):
                row = measure_leg(repo, slug, lots, plan, lot_id, force=True, prefix=prefix)
                result["legs"][label][key].append(public(row))
                if key == "cp36" and row["verdict"] in ("SPLIT", "REFERENCES"):
                    rows.append(row)
        # Applied once every measure of B is done (the plan changes under it).
        for row in rows[:1]:
            row["_folder"] = leg["_folder"]
            result["legs"][label]["applied"].append(
                {"lot": row["lot"], **apply_split(repo, slug, lots, plan, row)})
    return result


def facts(result: dict) -> dict:
    out = {"status": "CONTEXT_SPLIT_DONE", "fixture": result.get("fixture", "")}
    if "visual" in result:
        out["visual"] = {k: result["visual"].get(k) for k in ("status", "per", "criteria", "spec_bytes",
                                                              "login_spec_bytes")}
        out["visual_status"] = result["visual"].get("status")   # CHG-1152: flat, for the self-test
    for label, leg in result.get("legs", {}).items():
        t = leg["t7"]
        out[f"{label}_t7"] = {"status": t["status"], "blocked": t["blocked"], "date": t["date"],
                              "lots": t["lots"], "split": t["split"],
                              "context": [x for x in t["lines"] if x.startswith(("T7_CONTEXT_", "T7_UX"))]}
        # Flat facts for the self-test's expectations (check_expectations reads top-level facts).
        out[f"{label}_t7_status"] = t["status"]
        out[f"{label}_t7_split"] = t["split"]
        for key in ("cp36", "cp34"):
            out[f"{label}_{key}_verdicts"] = [r["verdict"] for r in leg[key]]
            if leg[key]:
                out[f"{label}_{key}"] = [{"lot": r["lot"], "mode": r["mode"], "verdict": r["verdict"],
                                          "lines": [x for x in r["lines"] if not x.startswith("API_CALLS:")]}
                                         for r in leg[key]]
        if leg["applied"]:
            out[f"{label}_applied"] = leg["applied"]
    return out


def main(argv: list[str]) -> int:
    tree, case, out = Path(argv[0]).resolve(), json.loads(Path(argv[1]).read_text("utf-8")), Path(argv[2])
    work = Path(tempfile.mkdtemp(prefix="lf-context-split-"))
    try:
        result = run(tree, case, work)
        value = {"status": "CONTEXT_SPLIT_DONE", "result": result, "facts": facts(result)}
    except Exception as exc:  # noqa: BLE001 - reported as a typed failure
        value = {"status": "CONTEXT_SPLIT_FAILED", "error": f"{type(exc).__name__}:{str(exc)[:200]}",
                 "facts": {"status": "CONTEXT_SPLIT_FAILED", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    out.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1, default=str) + "\n", "utf-8")
    print(json.dumps(value["facts"], ensure_ascii=False, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
