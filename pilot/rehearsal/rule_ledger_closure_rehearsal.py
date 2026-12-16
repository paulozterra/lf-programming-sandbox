#!/usr/bin/env python3
"""CHG-0911 (rule ledger, cut 3): rehearse the closure of a request with the
side's own code, on a real request and on a synthetic new one.

    rule_ledger_closure_rehearsal.py <tree> <request> <out.json>

Everything runs in a disposable clone of <tree> (``tree_clean`` checks the
tree was not touched). Nothing is sent to GitHub: the CHAIN_COMPLETE draft is
recorded, never pushed. No exam, reference or oracle is read (rule 4): the
ledger reads only the public claude_meta of each exam, and the synthetic
request's exam declaration is built here (exam_rule_coverage.build).

The task each lot integrated with comes from the merge commit of its
registry entry ("Verified native <task> run ..."), standing for the attested
receipt (chain_contract.attest_merge needs the GitHub API).

Steps; the run stops at the first one that fails (``stopped_at``):

  1_real          the real request as it is: not a new request (no content
                  fingerprints), so no closure ledger, CHAIN_COMPLETE drafts
                  only state.json as before and T9 answers as before
  2_real_nueva    the same request planned as a new one (its
                  reuse_assessment.json with the fingerprint policy, in the
                  clone only): the ledger lists its pending rules,
                  CHAIN_COMPLETE does not draft (CHAIN_COMPLETE_LEDGER_PENDING)
                  and nothing is written
  3_sintetico     a synthetic new request (fictional rules R-CASE, R-NOEX,
                  R-REUSE, R-LATER): with its lot open the ledger is pending;
                  once integrated with an exam that declares R-NOEX not
                  examinable (REQUIERE_FALLA_INYECTADA), CHAIN_COMPLETE drafts
                  state.json with the ledger and the H_REPORT that shows it
                  rule by rule, T9 verifies the closure and the audit input
                  carries the focus on R-NOEX
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch

SYNTHETIC = "req-999911"
TASK = "req999911backend1"
SHA = "c" * 40


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True, timeout=120).stdout


def _status(root: Path) -> str:
    return _git(root, "status", "--porcelain", "--untracked-files=all")


def _integrated(root: Path, request: str) -> dict:
    """{lot: receipt} from the registry entries and their merge commits."""
    registry = json.loads((root / "pilot/registry/implemented.json").read_text("utf-8"))
    out = {}
    for entry in registry["entries"]:
        if entry.get("request") != request or entry.get("status") != "ATTESTED":
            continue
        message = _git(root, "log", "-1", "--format=%B", entry["merge_sha"])
        match = re.search(r"Verified native ([a-z][a-z0-9_-]*) run", message)
        if match:
            out[entry["lot"]] = {"lot_id": entry["lot"], "merge_sha": entry["merge_sha"],
                                 "task_name": match.group(1)}
    return out


def _reconcile(cl, root: Path, request: str, completed: dict) -> tuple[dict, list]:
    folder = cl.storage_path("requests_root", root=root) / request
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    state = json.loads((folder / "state.json").read_text("utf-8"))
    state = dict(state, stage="LOTS_PLANNED")
    drafted: list = []

    def draft(_root, _branch, _request, paths, *_args):
        drafted.append(list(paths))
        return {"number": 0, "recorded_only": True}

    with (patch.object(cl, "ROOT", root),
          patch.object(cl, "close_stale_drafts", return_value=[]),
          patch.object(cl, "pending_draft", return_value=False),
          patch.object(cl, "draft", side_effect=draft),
          patch.object(cl, "worktree", side_effect=lambda _h, _b, prepare: prepare(root))):
        result = cl.reconcile_complete_chain(request, state, lots, completed, "d" * 40, sweep=True)
    return result, drafted


def _synthetic(root: Path, erc, rule_ledger) -> Path:
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=root) / SYNTHETIC
    (folder / "claude_meta").mkdir(parents=True)
    rules = ("R-CASE", "R-NOEX", "R-REUSE")
    package = {"applicable_rules": [{"rule_code": c, "requirement_id": "REQ-" + c, "valor_config": {}}
                                    for c in rules],
               "requirements": [{"requirement_id": "REQ-" + c, "source_requirement_id": c,
                                 "scope_id": "ENSAYO-CIERRE-BACKEND", "outcome": "hace " + c} for c in rules],
               "deferred_items": [{"code": "DIFERIDO:ENSAYO-CIERRE:X", "owner_decision_date": "2026-12-16",
                                   "leaves_out": {"rules": ["R-LATER"]}}],
               "material_fronts": []}
    reuse = {"obligations": [{"requirement_id": "REQ-R-CASE", "decision": "BUILD_NEW", "evidence": {}},
                             {"requirement_id": "REQ-R-NOEX", "decision": "BUILD_NEW", "evidence": {}},
                             {"requirement_id": "REQ-R-REUSE", "decision": "REUSE_AS_IS",
                              "evidence": {"kind": "registered_rule"}}],
             "rule_content": {"version": rule_ledger.RULE_CONTENT_VERSION}}
    lots = {"lots": [{"id": "SOL-001", "area": "BACKEND", "depends_on": [],
                      "requirement_ids": ["REQ-R-CASE", "REQ-R-NOEX"]}]}
    for name, value in (("analysis.json", package), ("reuse_assessment.json", reuse), ("lots.json", lots),
                        ("state.json", {"stage": "LOTS_PLANNED", "request_id": SYNTHETIC}),
                        ("request_meta.json", {"issue": int(SYNTHETIC[4:])})):
        (folder / name).write_text(json.dumps(value), encoding="utf-8")
    sealed = erc.build(["REQ-R-CASE", "REQ-R-NOEX"], {"REQ-R-CASE": ["caso-sintetico"]},
                       {"REQ-R-NOEX": {"reason": "REQUIERE_FALLA_INYECTADA", "note": "base caida"}})
    (folder / "claude_meta" / (TASK + ".json")).write_text(
        json.dumps({"task_name": TASK, **erc.public(sealed)}), encoding="utf-8")
    return folder


def run(clone: Path, request: str, out: dict) -> None:
    sys.path.insert(0, str(clone))
    sys.path.insert(0, str(clone / "pilot" / "worker_v08"))
    import exam_rule_coverage as erc
    from pilot.audit import build_input
    from pilot.orchestrator import chain_lots as cl
    from pilot.orchestrator import pg37_evidence
    from pilot.orchestrator import request_finalize as fin
    from pilot.orchestrator import rule_ledger
    from pilot.orchestrator.lifecycle_test_support import evidence_fixture
    from pilot.config.project_config import storage_path

    steps = out["steps"]
    folder = storage_path("requests_root", root=clone) / request
    completed = _integrated(clone, request)

    def terminal(root, slug):
        try:
            outcome = fin.terminal_outcome(fin.LocalView(root), slug)
            return None if outcome is None else outcome["stage"]
        except fin.FinalizationError as exc:
            return "DENIED:" + str(exc)

    # 1_real
    reuse = json.loads((folder / "reuse_assessment.json").read_text("utf-8"))
    before = _status(clone)
    one = {"lots": sorted(completed), "tasks": {k: v["task_name"] for k, v in sorted(completed.items())},
           "new_request": rule_ledger.new_request(reuse),
           "ledger": cl.closure_rule_ledger(request, completed, root=clone),
           "terminal_today": terminal(clone, request)}
    result, drafted = _reconcile(cl, clone, request, completed)
    one.update(chain_complete=result["status"], drafted=drafted,
               state_has_ledger="rule_ledger" in json.loads((folder / "state.json").read_text("utf-8")))
    subprocess.run(["git", "-C", str(clone), "checkout", "-q", "--", "."], check=True)
    one["clone_restored"] = _status(clone) == before
    steps["1_real"] = one
    if one["new_request"] or one["ledger"] is not None or one["state_has_ledger"] or \
            drafted != [[(folder / "state.json").relative_to(clone).as_posix()]]:
        raise AssertionError("1_real")

    # 2_real_nueva
    (folder / "reuse_assessment.json").write_text(
        json.dumps({**reuse, "rule_content": {"version": rule_ledger.RULE_CONTENT_VERSION}}), encoding="utf-8")
    flipped = _status(clone)
    ledger = rule_ledger.closing(clone, request, {k: v["task_name"] for k, v in completed.items()})
    states: dict[str, int] = {}
    for row in ledger["rules"]:
        states[row["closure_state"]] = states.get(row["closure_state"], 0) + 1
    result, drafted = _reconcile(cl, clone, request, completed)
    steps["2_real_nueva"] = {"rules": len(ledger["rules"]), "states": dict(sorted(states.items())),
                             "closure_pending": ledger["closure_pending"],
                             "audit_focus": ledger["audit_focus"],
                             "chain_complete": result["status"], "pending_rules": result.get("pending_rules"),
                             "drafted": drafted, "nothing_written": _status(clone) == flipped}
    subprocess.run(["git", "-C", str(clone), "checkout", "-q", "--", "."], check=True)
    if result["status"] != "CHAIN_COMPLETE_LEDGER_PENDING" or drafted or _status(clone) != before:
        raise AssertionError("2_real_nueva")

    # 3_sintetico
    syn = _synthetic(clone, erc, rule_ledger)
    open_ledger = rule_ledger.closing(clone, SYNTHETIC, {})
    record = evidence_fixture(SYNTHETIC, "SOL-001", SHA)
    (syn / "evidence").mkdir()
    (syn / "evidence" / ("SOL-001-" + SHA[:12] + ".json")).write_text(json.dumps(record), encoding="utf-8")
    (syn / "H_REPORT.md").write_text(pg37_evidence.render(SYNTHETIC, [record]), encoding="utf-8")
    registry = clone / "pilot/registry/implemented.json"
    doc = json.loads(registry.read_text("utf-8"))
    doc["entries"].append({"request": SYNTHETIC, "lot": "SOL-001", "merge_sha": SHA, "status": "ATTESTED"})
    registry.write_text(json.dumps(doc), encoding="utf-8")
    terminal_before = terminal(clone, SYNTHETIC)
    result, drafted = _reconcile(cl, clone, SYNTHETIC, {"SOL-001": {"lot_id": "SOL-001", "merge_sha": SHA,
                                                                    "task_name": TASK}})
    state = json.loads((syn / "state.json").read_text("utf-8"))
    report = (syn / "H_REPORT.md").read_text("utf-8")
    snap = state.get("rule_ledger") or {}
    analysis = json.loads((syn / "analysis.json").read_text("utf-8"))
    criteria = build_input.rule_criteria(analysis, build_input.audit_focus(syn))
    three = {"open_lot_pending": open_ledger["closure_pending"],
             "terminal_without_ledger": terminal_before,
             "chain_complete": result["status"], "drafted": drafted,
             "ledger_states": {r["rule_code"]: r["state"] for r in snap.get("rules", [])},
             "closure_pending": snap.get("closure_pending"), "audit_focus": snap.get("audit_focus"),
             "report_has_ledger": "## Libro de reglas" in report,
             "report_matches_render": report == pg37_evidence.render(SYNTHETIC, [record], snap),
             "report_names_no_case": "caso-sintetico" not in report and "base caida" not in report,
             "terminal_with_ledger": terminal(clone, SYNTHETIC),
             "audit_criteria": [c for c in criteria if build_input.FOCUS in c]}
    steps["3_sintetico"] = three
    if (three["open_lot_pending"] != ["R-CASE", "R-NOEX"] or three["terminal_without_ledger"] is not None
            or three["chain_complete"] != "CHAIN_COMPLETE_DRAFT" or three["closure_pending"] != []
            or not three["report_has_ledger"] or not three["report_matches_render"]
            or not three["report_names_no_case"]
            or three["terminal_with_ledger"] != "CHAIN_COMPLETE_VERIFIED" or len(three["audit_criteria"]) != 1):
        raise AssertionError("3_sintetico")


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    tree, request, target = Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3])
    if not re.fullmatch(r"req-[1-9][0-9]*", request):
        return 2
    out: dict = {"kind": "rule-ledger-closure", "request": request,
                 "head": _git(tree, "rev-parse", "HEAD").strip(), "steps": {}, "stopped_at": None}
    tree_before = _status(tree)
    work = Path(tempfile.mkdtemp(prefix="ledger3-"))
    try:
        clone = work / "clone"
        subprocess.run(["git", "clone", "-q", "--shared", str(tree), str(clone)], check=True, timeout=300)
        subprocess.run(["git", "-C", str(clone), "config", "user.name", "rehearsal"], check=True)
        subprocess.run(["git", "-C", str(clone), "config", "user.email", "rehearsal@example.invalid"], check=True)
        try:
            run(clone, request, out)
        except Exception as exc:  # noqa: BLE001 - the report says where it stopped
            out["stopped_at"] = str(exc) if isinstance(exc, AssertionError) else "error"
            out["error"] = traceback.format_exc()[-2000:]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    out["tree_clean"] = _status(tree) == tree_before
    out["verdict"] = "DONE" if out["stopped_at"] is None and out["tree_clean"] else "STOPPED"
    target.write_text(json.dumps(out, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(out["verdict"], out["stopped_at"] or "")
    return 0 if out["verdict"] == "DONE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
