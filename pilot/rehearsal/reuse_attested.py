#!/usr/bin/env python3
"""CHG-0913: rehearse reuse of a file an earlier lot of the same request changed.

    reuse_attested.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Synthetic
request req-990013 with two lots, built in a disposable shared clone of the
tree (never in the tree; removed afterwards):

  T7       the report pins the reused file F as it is: the Java file that
           req1226frontend5's real template reuses (AuthController.java);
  lot 1    (BACKEND, writes F) changes F and is integrated: merge commit M,
           then the registry entry ATTESTED (req-990013, SOL-001, F, sha(F'));
  lot 2    (FRONTEND, the write scope of req1226frontend5) reuses F.

Scenarios, each on its own branch of the clone:

  attested      lot 1 changed F and the registry attests it;
  unattested    lot 1 changed F, no registry entry (change without evidence);
  other_request the entry that attests sha(F') belongs to another request;
  writable      a BACKEND lot writes F and also lists it as reused context.

For each: the side's register_task_context.register (persist=False) for lot 2,
and the side's Worker gate native_run._reuse_gate with a benign patch on a
lot 2 file (the gate the T40 control also runs). Then, read-only on the tree
itself, the real req1226frontend5 lot of req-1226 (register + gate).

No exam, oracle, secret or network; nothing is written to the tree (checked).
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REQUEST = "req-990013"
REAL_REQUEST, REAL_LOT, REAL_TASK = "req-1226", "SOL-001", "req1226frontend5"
TEMPLATE = f"pilot/runs/{REAL_REQUEST}/templates/{REAL_TASK}.task.json"
REGISTRY = "pilot/registry/implemented.json"
TASK = "req990013frontend2"
REUSED = ""  # F, set by run() from the real template (reused_file)


def reused_file(template: dict) -> str:
    """F: the one Java component the real req1226frontend5 template reuses."""
    spec = template["task_spec"]
    found = sorted(p for p in spec["context_path_patterns"]
                   if p.endswith(".java") and p not in spec["write_path_patterns"])
    if len(found) != 1:
        raise ValueError("REHEARSAL_REUSE_TEMPLATE_CHANGED")
    return found[0]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=rehearsal", "-c", "user.email=rehearsal@invalid",
        "commit", "-q", "--no-verify", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def load_side(tree: Path) -> dict:
    for sub in ("vendor/programming-agent/src", "pilot/orchestrator", "pilot/worker_v08", ""):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)
    import register_task_context as rtc
    import native_run
    return {"rtc": rtc, "gate": native_run._reuse_gate}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def benign_patch(root: Path, target: str) -> str:
    first = (root / target).read_text("utf-8").splitlines()[0]
    return (f"diff --git a/{target} b/{target}\n--- a/{target}\n+++ b/{target}\n"
            f"@@ -1,1 +1,2 @@\n {first}\n+// ensayo CHG-0913\n")


def attempt(side: dict, root: Path, template: dict, task: str, area: str,
            target: str | None = None) -> dict:
    """The side's registration (persist=False) and Worker gate, on root's HEAD."""
    rtc = side["rtc"]
    spec = copy.deepcopy(template)
    spec["task_spec"]["base_head_sha"] = git(root, "rev-parse", "HEAD")
    writes = sorted(spec["task_spec"]["write_path_patterns"])
    row = {}
    try:
        _, artifacts = rtc.register(spec, project=route_identity.PROJECT_REF, area=area, lot_paths=writes,
                                    task_name=task, budget=spec["task_spec"].get("max_context_bytes", 240000),
                                    root=root, persist=False)
        receipt = json.loads(artifacts[f".lf/worker-context/{task}/receipt.json"])
        row["register"] = "OK"
        row["attested_changes"] = sorted(receipt.get("reuse_context_attested_changes", {}))
    except rtc.ContextBlocked as exc:
        row["register"] = str(exc)
    target = target or next(p for p in writes if p != REUSED)
    applies, failure = side["gate"](root, spec["task_spec"], benign_patch(root, target))
    row["gate"] = "NOT_APPLIED" if not applies else (failure or "PASS")
    return row


def build(tree: Path, work: Path) -> tuple[Path, dict]:
    repo = work / "repo"
    git(tree, "rev-parse", "HEAD")  # the tree is a repository
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                   check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    git(repo, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
    template = json.loads((repo / TEMPLATE).read_text("utf-8"))
    writes = sorted(template["task_spec"]["write_path_patterns"])
    from pilot.config.project_config import storage_path   # the side's own storage layout
    folder = storage_path("requests_root", REQUEST, root=repo)
    folder.mkdir(parents=True)
    lots = {"lots": [{"id": "SOL-001", "area": "BACKEND", "write_paths": [REUSED]},
                     {"id": "SOL-002", "area": "FRONTEND", "write_paths": writes}]}
    (folder / "lots.json").write_text(json.dumps(lots, indent=1) + "\n", "utf-8")
    report = {"schema_version": "T7_REUSE_ASSESSMENT_V1",
              "obligations": [{"requirement_id": "REQ-ENSAYO-CHG0913", "decision": "EXTEND",
                               "reuse_context": [{"path": REUSED, "sha256": sha(repo / REUSED),
                                                  "role": "DEPENDENCIA"}]}]}
    (folder / "reuse_assessment.json").write_text(json.dumps(report, indent=1) + "\n", "utf-8")
    t7 = commit(repo, "ensayo CHG-0913: T7 de req-990013")
    lot2 = copy.deepcopy(template)
    lot2["task_spec"]["context_path_patterns"] = [
        f"pilot/runs/{REQUEST}/reuse_assessment.json" if p.endswith("/reuse_assessment.json") else p
        for p in template["task_spec"]["context_path_patterns"]]
    if REUSED not in lot2["task_spec"]["context_path_patterns"]:
        lot2["task_spec"]["context_path_patterns"].append(REUSED)
    return repo, {"t7": t7, "lot2": lot2}


def integrate(repo: Path, t7: str, branch: str, entry: dict | None) -> None:
    """Lot 1 changes REUSED (merge M); then, if given, the registry entry for M."""
    git(repo, "checkout", "-q", "-B", branch, t7)
    path = repo / REUSED
    path.write_text(path.read_text("utf-8") + "// ensayo CHG-0913: cambio del lote 1\n", "utf-8")
    merge = commit(repo, "ensayo CHG-0913: integración del lote 1")
    if entry is not None:
        registry = json.loads((repo / REGISTRY).read_text("utf-8"))
        registry["entries"].append({**entry, "merge_sha": merge,
                                    "files": [{"path": REUSED, "sha256": sha(path)}]})
        (repo / REGISTRY).write_text(json.dumps(registry, indent=1) + "\n", "utf-8")
        commit(repo, "ensayo CHG-0913: registro generado")
    # Disposable clone: its main is the scenario (lot_preflight.base_tree).
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def run(tree: Path) -> dict:
    global REUSED
    tree = tree.resolve()
    REUSED = reused_file(json.loads((tree / TEMPLATE).read_text("utf-8")))
    before = git(tree, "status", "--porcelain")
    side = load_side(tree)
    attested = {"request": REQUEST, "lot": "SOL-001", "area": "BACKEND", "status": "ATTESTED",
                "endpoints": [], "reasons": [], "requirement_ids": ["REQ-ENSAYO-CHG0913"],
                "rule_codes": []}
    facts: dict = {}
    with tempfile.TemporaryDirectory(prefix="lf-reuse-attested-") as tmp:
        repo, base = build(tree, Path(tmp))
        lot2 = base["lot2"]
        for name, entry in (("attested", attested), ("unattested", None),
                            ("other_request", {**attested, "request": "req-990014"})):
            integrate(repo, base["t7"], "scenario-" + name, entry)
            row = attempt(side, repo, lot2, TASK, "FRONTEND")
            facts[name + "_register"], facts[name + "_gate"] = row["register"], row["gate"]
            if name == "attested":
                facts["attested_changes"] = row.get("attested_changes")
        integrate(repo, base["t7"], "scenario-writable", attested)
        # A BACKEND lot that writes F and also lists it as reused context.
        writable = copy.deepcopy(lot2)
        writable["task_spec"]["write_path_patterns"] = [REUSED]
        row = attempt(side, repo, writable, "req990013backend3", "BACKEND", target=REUSED)
        facts["writable_register"], facts["writable_gate"] = row["register"], row["gate"]
        shutil.rmtree(repo, ignore_errors=True)
    # The real lot, read-only on the tree (its base: the main commit it starts from).
    real = json.loads((tree / TEMPLATE).read_text("utf-8"))
    head = git(tree, "merge-base", "HEAD", "refs/remotes/origin/main")
    real["task_spec"]["base_head_sha"] = head
    rtc = side["rtc"]
    writes = sorted(real["task_spec"]["write_path_patterns"])
    try:
        rtc.register(copy.deepcopy(real), project=route_identity.PROJECT_REF, area="FRONTEND", lot_paths=writes,
                     task_name=REAL_TASK, budget=real["task_spec"]["max_context_bytes"],
                     root=tree, persist=False)
        facts["frontend5_register"] = "OK"
    except rtc.ContextBlocked as exc:
        facts["frontend5_register"] = str(exc)
    applies, failure = side["gate"](tree, real["task_spec"], benign_patch(tree, writes[0]))
    facts["frontend5_gate"] = "NOT_APPLIED" if not applies else (failure or "PASS")
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_REUSE_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_REUSE_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
