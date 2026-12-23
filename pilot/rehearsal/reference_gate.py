#!/usr/bin/env python3
"""CHG-0961: rehearse the reference controls before an exam is published.

    reference_gate.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Every case
runs in a disposable shared clone of the tree (never in the tree; removed
afterwards), on main commits, with the real requests of the sandbox:

  fail_t7     req1338backend2 (req-1338, BACKEND), on the main commit the side
              starts from: a SYNTHETIC reference written here (never the real
              one) whose controller maps POST /api/auth/login, an endpoint the
              existing AuthController already serves. publish_exam's reference
              gate (the side's gate_source + check_reference_gates) and the
              T40's gate (exam_rehearsal.reference_gate_failure) on the same
              simulated registration;
  pass        req1338contrato1 (req-1338, CONTRATO), on 17466d6, the main
              commit its real registration started from: as the reference, the
              verified proposal that passed the Worker's T7/T8 in run
              49367511158 (a26067f, public). The real reference's own result
              is only quoted from its T40 (run 49358455488, REHEARSAL_PASS);
              nothing here decrypts or reads it. Plus the parity of the
              simulated registration with the real one (d113604) in what the
              gates read;
  selection   the T40 selection (exam_rehearsal.changed_tasks) on historical
              ranges: the registration PR of req1338contrato1 and an E2 retire
              (req1226frontend5) do not change; the exam branches of
              req1338contrato1 and req1338backend2 (skipped before) are now
              selected. Only file names are listed; no exam is read.

No exam, oracle, reference, secret or network; nothing is written to the tree
(checked: tree_clean).
"""
from __future__ import annotations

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
from types import SimpleNamespace

REQUEST = "req-1338"
FAIL_TASK = "req1338backend2"
FAIL_TEMPLATE = f"pilot/runs/{REQUEST}/templates/{FAIL_TASK}.task.json"


def fail_file(repo: Path) -> str:
    """The controller the task writes, from its own template (no path literal)."""
    spec = json.loads((repo / FAIL_TEMPLATE).read_text("utf-8"))
    spec = spec.get("task_spec", spec)
    return next(p for p in spec["write_path_patterns"]
                if p.endswith("Controller.java") and "*" not in p)


# Synthetic: a controller that maps an endpoint the sandbox already serves.
FAIL_REFERENCE = """package lf.sandbox.time.sbxsalylogin;

import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

/** Ensayo CHG-0961: referencia sintetica que duplica un componente existente. */
@RestController
public class SbxSalyLoginController {

  @PostMapping("/api/auth/login")
  public String login() {
    return "ensayo";
  }
}
"""
PASS_TASK = "req1338contrato1"
PASS_BASE = "17466d6541d756dcd35007fe4a2b805aa538496f"       # main before its registration
PASS_PROPOSAL = "a26067f1970e52e192714813c60db305f928354d"  # verified patch, run 49367511158
PASS_FILE = "contracts/sbx-saly-login.openapi.yaml"
PASS_REGISTRATION = "d1136048ca91ca1bc9cb38f1eb5d00ae8ff01ebe"  # CP3.6 native registration commit
# (name, data commit, base commit): historical T40 selections.
SELECTIONS = (
    ("registration_req1338contrato1", "1af182c224552aebcaff33dd353b322a72339981",
     "17466d6541d756dcd35007fe4a2b805aa538496f"),
    ("retire_req1226frontend5", "5ddf20e93a80bfc6fc5527e085b6da173c2b56ec",
     "0b227238c66ba001359ba33410f9627825c90454"),
    ("exam_req1338contrato1", "1ac19603f24b6b3f83909dd57c00020c82784da1",
     "3b7e23798d6077446133cf9010eacd452505d573"),
    ("exam_req1338backend2", "fc6e2817ec763eed9b53aeaaab75dd917cd7c607",
     "0341ae48297d102af825081a8868f06bc2b2554c"),
)
EKB_FILES = ("ekb.md", "ekb_manifest.json")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def load_side(tree: Path) -> dict:
    for sub in ("vendor/programming-agent/src", "pilot/orchestrator", "pilot/worker_v08", ""):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)
    import exam_rehearsal as rh
    from pilot.orchestrator import publish_exam as pe
    return {"rh": rh, "pe": pe, "gate": hasattr(pe, "gate_source") and hasattr(pe, "check_reference_gates")}


def clone(tree: Path, work: Path) -> Path:
    repo = work / "repo"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                   check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    # The clone's main is the tree's main (lot_preflight.base_tree, lot_recovery).
    git(repo, "update-ref", "refs/remotes/origin/main", git(tree, "rev-parse", "refs/remotes/origin/main"))
    return repo


def publish_gate(side: dict, repo: Path, task: str, reference: Path) -> tuple[str, str | None]:
    """(publish_exam's verdict, the T40 gate's verdict) on the same simulated registration."""
    pe, rh = side["pe"], side["rh"]
    a = SimpleNamespace(task=task, request=REQUEST, worktree=repo, reference=reference, project_ref=route_identity.PROJECT_REF)
    try:
        with pe.gate_source(repo, a) as (spec, source, _scratch):
            patch = pe.reference_patch(repo, reference)
            t40 = rh.reference_gate_failure(side["pe"].ROOT, source, spec, task, patch) or "PASS"
            try:
                pe.check_reference_gates(a, spec, source, patch)
                return "PASS", t40
            except pe.ExamBlocked as exc:
                return str(exc), t40
    except pe.ExamBlocked as exc:
        return str(exc), None


def parity(side: dict, repo: Path) -> dict:
    """The simulated registration of req1338contrato1 at its base against the
    real one, in what the gates read (EKB files apart: never a gate input)."""
    from pilot.orchestrator import exam_reference_gate as gate
    spec, artifacts = gate.simulated_registration(side["pe"].ROOT, repo, REQUEST, PASS_TASK, repo, PASS_BASE)
    real = json.loads(git(repo, "show", f"{PASS_REGISTRATION}:pilot/worker_v08/native_tasks/{PASS_TASK}.json"))
    real_spec = real["task_spec"]
    drop = lambda rows: sorted(p for p in rows if not p.endswith(EKB_FILES))  # noqa: E731
    receipt = f".lf/worker-context/{PASS_TASK}/lf_rules.receipt.json"
    return {
        "parity_context_without_ekb": drop(spec["context_path_patterns"]) == drop(real_spec["context_path_patterns"]),
        "parity_write_paths": sorted(spec["write_path_patterns"]) == sorted(real_spec["write_path_patterns"]),
        "parity_lf_rules_receipt": artifacts.get(receipt) == subprocess.run(
            ["git", "-C", str(repo), "show", f"{PASS_REGISTRATION}:{receipt}"],
            check=True, capture_output=True, timeout=60).stdout,
        "parity_acceptance_commands": spec["acceptance_commands"] == real_spec["acceptance_commands"],
    }


def selection(side: dict, repo: Path, work: Path) -> dict:
    rh = side["rh"]
    facts = {}
    for name, data_sha, base in SELECTIONS:
        data = work / ("sel-" + name)
        git(repo, "worktree", "add", "-q", "--detach", str(data), data_sha)
        try:
            facts["selection_" + name] = rh.changed_tasks(data, git(repo, "rev-parse", base))
        finally:
            git(repo, "worktree", "remove", "--force", str(data))
    return facts


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    side = load_side(tree)
    facts: dict = {"publish_gate": "PRESENT" if side["gate"] else "ABSENT"}
    with tempfile.TemporaryDirectory(prefix="lf-reference-gate-") as tmp:
        work = Path(tmp)
        repo = clone(tree, work)
        main = git(tree, "merge-base", "HEAD", "refs/remotes/origin/main")
        if side["gate"]:
            git(repo, "checkout", "-q", "--detach", main)
            reference = work / "ref-fail"
            target = reference / fail_file(repo)
            target.parent.mkdir(parents=True)
            target.write_text(FAIL_REFERENCE, "utf-8")
            facts["fail_t7_publish"], facts["fail_t7_t40"] = publish_gate(side, repo, FAIL_TASK, reference)
            git(repo, "checkout", "-q", "--detach", PASS_BASE)
            reference = work / "ref-pass"
            (reference / PASS_FILE).parent.mkdir(parents=True)
            (reference / PASS_FILE).write_bytes(subprocess.run(
                ["git", "-C", str(repo), "show", f"{PASS_PROPOSAL}:{PASS_FILE}"],
                check=True, capture_output=True, timeout=60).stdout)
            facts["pass_publish"], facts["pass_t40"] = publish_gate(side, repo, PASS_TASK, reference)
            facts.update(parity(side, repo))
            git(repo, "checkout", "-q", "--detach", main)
        facts.update(selection(side, repo, work))
        facts["historical_registered_uses_registration"] = (
            getattr(side["rh"], "pending_exam", lambda d, t: None)(tree, PASS_TASK) is None)
        shutil.rmtree(repo, ignore_errors=True)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_REFERENCE_GATE_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_REFERENCE_GATE_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
