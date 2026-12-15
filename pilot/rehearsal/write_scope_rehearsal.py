#!/usr/bin/env python3
"""CHG-0967: rehearse point 5 (the ficha and the profile against what the lots
may write; reserved key names) with real cases.

    write_scope_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Everything
happens in a disposable shared clone of the tree (never in the tree; removed
afterwards), whose origin/main is the fixture's main on both sides (hermetic,
CHG-0953). The T7 runs plan the lots, so the side needs the disposable
selector (SELECTOR_KINDS). No exam, oracle, secret or network: GitHub is not
called (the resume probe serves the issue from memory).

saly        req-1338's text (``sbx_saly_login``, profile v1) as a NEW request
            through the side's T7: the profile's P2.1 and the ficha's
            parameter rule require ``application.properties``, which no lot of
            the plan may write. With the check: REQUIRES_DECISION with the
            PG-10 packet, the folder unadmitted, no lot kept, no attempt.
            Without it the request is planned with that contradiction.
resume      R1 with that packet waits (same ficha, profile and vocabulary);
            once the profile changes (IN THE CLONE ONLY) it resumes.
colab       req-1201's text (``sbx_colab_list``, no parameters) as a NEW
            request: planned as before, no obligation out of scope.
reserved    the colab ficha with ``operations`` used as a map (IN THE CLONE
            ONLY, re-pinned and committed there): a warning, not a stop.
historical  req-1338 through the side's T7 today: no file of it changes.
routes      CHG-0977: the T7 lines of the routes the ficha requires the
            FRONTEND lot to publish and the pages of the planned FRONTEND lot
            (saly, colab); the side's route control over req-1364 as it is
            on main (its FRONTEND lot named its page after the screen code);
            and the side's lot planner replaying the sealed atoms of real
            requests (req-1364, the B2B login req-1005 and req-1226, the
            collaborators list req-1095) in their sealed view, as PG-06 does.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "fixtures" / "write_scope" / "cases.json").read_text("utf-8"))
_FD = importlib.util.spec_from_file_location("_lf_ficha_decision", HERE / "ficha_decision.py")
fd = importlib.util.module_from_spec(_FD)
_FD.loader.exec_module(fd)   # clone, commit, request, packet and probe helpers (CHG-0952)
git, commit, clone, packet = fd.git, fd.commit, fd.clone, fd.packet
ADMITTED = ("analysis.json", "state.json", "lots.json", "reuse_assessment.json",
            "atomized_inputs.json")
PROFILE = "analysis/profile/sandbox_technical_profile_v1.json"   # before CHG-0968

def side_profile(repo: Path, default: str) -> str:
    """The profile the side's analysis checks and pins (its own
    technical_profile.PATH; CHG-0968 moved new requests to v1.1)."""
    source = repo / "analysis/host/technical_profile.py"
    found = (re.findall(r'^PATH = "(analysis/profile/[A-Za-z0-9_.-]+\.json)"$',
                        source.read_text("utf-8"), re.M) if source.is_file() else [])
    return found[-1] if found else default


def t7(repo: Path, slug: str, packets: Path, gaps: Path) -> dict:
    sha = git(repo, "rev-parse", "HEAD")
    done = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
                           "--root", ".", "--request-id", slug, "--base-head-sha", sha],
                          cwd=repo, env=fd.clean_env({"LF_DECISION_PACKET_DIR": str(packets),
                                                      "LF_FICHA_GAPS_REPORT_DIR": str(gaps)}),
                          capture_output=True, text=True, timeout=fd.T7_TIMEOUT, stdin=subprocess.DEVNULL)
    lines = done.stderr.splitlines()
    out = (done.stdout.strip().splitlines() or ["{}"])[-1]
    try:
        status = json.loads(out).get("status")
    except ValueError:
        status = None
    blocked = [x.split("T7_BLOCKED:", 1)[1] for x in lines if "T7_BLOCKED:" in x]
    return {"rc": done.returncode, "status": status, "blocked": blocked[-1] if blocked else None,
            "decision_stop": any("T7_DECISION_STOP:" in x for x in lines),
            "scope": [x.split("T7_WRITE_SCOPE:", 1)[1] for x in lines if "T7_WRITE_SCOPE:" in x],
            "reserved": [x.split("T7_RESERVED_KEY:", 1)[1] for x in lines if "T7_RESERVED_KEY:" in x],
            "routes": [x.split("T7_ROUTE:", 1)[1] for x in lines if "T7_ROUTE:" in x],
            "tail": [x[-200:] for x in lines[-3:]] if done.returncode else []}


def new_request(repo: Path, key: str, packets: Path, gaps: Path) -> dict:
    case = SPEC[key]
    folder = fd.request(repo, case)
    run = t7(repo, case["slug"], packets, gaps)
    doc = packet(packets, case["slug"])
    blocks = doc.get("decisions") or [] if doc else []
    return {
        f"{key}_rc": run["rc"], f"{key}_status": run["status"], f"{key}_blocked": run["blocked"],
        f"{key}_decision_stop": run["decision_stop"],
        f"{key}_admitted": sorted(n for n in ADMITTED if (folder / n).exists()),
        f"{key}_templates": (folder / "templates").is_dir(),
        f"{key}_packet_status": doc.get("status") if doc else None,
        f"{key}_decisions": [d["code"] for d in blocks],
        f"{key}_decision_classes": sorted({str(d.get("classification")) for d in blocks}),
        f"{key}_lots_planned": doc.get("lots_planned") if doc and "lots_planned" in doc else None,
        f"{key}_scope_lines": run["scope"], f"{key}_reserved_warnings": run["reserved"],
        f"{key}_route_lines": run["routes"],
        f"{key}_frontend_paths": frontend_paths(folder),
        f"{key}_receipt_profile": receipt_profile(folder),
        f"{key}_error_tail": run["tail"],
    }


def frontend_paths(folder: Path):
    """The write paths of the planned FRONTEND lots (None: no plan kept)."""
    lots = folder / "lots.json"
    if not lots.is_file():
        return None
    return sorted(p for lot in json.loads(lots.read_text("utf-8"))["lots"]
                  if lot.get("area") == "FRONTEND" for p in lot.get("write_paths") or [])


# Runs inside the clone with the side's own code (CHG-0977).
ROUTE_PROBE = r"""
import json, sys
from pathlib import Path
root = Path(sys.argv[1]); request = sys.argv[2]
sys.path.insert(0, str(root))
from pilot.orchestrator import write_scope
from pilot.config.project_config import storage_path
if not hasattr(write_scope, "routes"):
    print(json.dumps("NO_CONTROL")); raise SystemExit(0)
folder = storage_path("requests_root", root=root) / request
package = json.loads((folder / "analysis.json").read_text("utf-8"))
lots = json.loads((folder / "lots.json").read_text("utf-8"))
rows = write_scope.routes(package, lots, root=root)
print(json.dumps({"routes": [[r["kind"], r["route"], r["lots"]] for r in rows],
                  "decisions": [d["code"] for d in write_scope.route_decisions(sys.argv[3], rows)]}))
"""
REDERIVE_PROBE = r"""
import json, subprocess, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1]); request = sys.argv[2]
sys.path.insert(0, str(root))
from pilot.orchestrator import pg06_baseline
from pilot.config.project_config import repo_storage
def git(*a):
    return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, check=True).stdout
prefix = repo_storage(None)["requests_root"] + "/" + request + "/"
rel = prefix + "atomized_inputs.json"
seal = git("log", "--first-parent", "--diff-filter=A", "--format=%H", "--reverse", "--", rel).split()[0]
fixture = json.loads(git("show", f"{seal}:{rel}"))
package = json.loads(git("show", f"{seal}:{prefix}analysis.json"))
try:
    ledger = json.loads(git("show", f"{seal}:{prefix}reuse_assessment.json"))
except subprocess.CalledProcessError:
    ledger = None
source = fixture["target_binding"]["base_head_sha"]
with tempfile.TemporaryDirectory() as tmp:
    view = Path(tmp) / "view"
    pg06_baseline._historical_source_view(root, source, view)
    replay = pg06_baseline.replay_atomize(root, source, view, package, request, ledger)
fe = lambda d: sorted(p for a in d["atoms"] if a["area"] == "FRONTEND" for p in a["paths"])
others = lambda d: [a for a in d["atoms"] if a["area"] != "FRONTEND"]
print(json.dumps({"sealed_frontend": fe(fixture), "frontend": fe(replay),
                  "other_atoms_unchanged": others(replay) == others(fixture)}))
"""


def probe(repo: Path, script: str, request: str, *extra: str):
    done = subprocess.run([sys.executable, "-c", script, str(repo), request, *extra], cwd=repo,
                          env=fd.clean_env(), capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": (done.stderr.strip().splitlines() or ["?"])[-1][-200:]}


def receipt_profile(folder: Path):
    """The profile path a reuse receipt pinned (None: no receipt or no pin)."""
    receipt = folder / "reuse_assessment.json"
    if not receipt.is_file():
        return None
    pin = json.loads(receipt.read_text("utf-8")).get("technical_profile")
    return pin.get("path") if isinstance(pin, dict) else None


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


def reserved_variant(repo: Path) -> None:
    """The colab ficha with ``operations`` used as a map, in the clone only."""
    spec = SPEC["reserved"]
    folder = repo / spec["fixture"]
    for name, key, field in (("effective_rules.json", "rules", "config"),
                             ("direct_rules.json", "valor_config", "valor_config")):
        doc = json.loads((folder / name).read_text("utf-8"))
        rows = [r for r in doc[key] if r.get("code") == spec["rule"]]
        if len(rows) != 1:
            raise ValueError("REHEARSAL_WRITE_SCOPE_RULE_NOT_FOUND")
        rows[0][field][spec["key"]] = spec["value"]
        write_json(folder / name, doc)
    pin_file = folder / "SOURCE_PIN.json"
    pin = json.loads(pin_file.read_text("utf-8"))
    for row in pin["files"]:
        row["sha256"] = hashlib.sha256((folder / row["file"]).read_bytes()).hexdigest()
    write_json(pin_file, pin)
    commit(repo, "ensayo CHG-0967: la ficha usa la clave reservada operations con otro sentido (solo en el clon)")


def changed(repo: Path, folder: Path) -> list[str]:
    status = git(repo, "status", "--porcelain", "--untracked-files=all", "--", str(folder))
    return sorted(line[3:] for line in status.splitlines())


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    facts: dict = {}
    with tempfile.TemporaryDirectory(prefix="lf-write-scope-") as tmp:
        work = Path(tmp)
        repo = clone(tree, work)
        git(repo, "update-ref", "refs/remotes/origin/main", SPEC["main"])   # hermetic (CHG-0953)
        packets, gaps = work / "packets", work / "gaps"
        facts["module_present"] = (repo / "pilot/orchestrator/write_scope.py").is_file()
        profile_path = side_profile(repo, PROFILE)
        facts["profile_path"] = profile_path
        facts["profile_p21_names_application_properties"] = "`application.properties`" in next(
            p["text"] for p in json.loads((repo / profile_path).read_text("utf-8"))["points"] if p["id"] == "P2.1")
        # historical: req-1338 as admitted, through the side's T7 today
        hist = fd.requests_root(repo) / SPEC["historical"]["request"]
        run_h = t7(repo, SPEC["historical"]["request"], packets, gaps)
        facts.update({"historical_rc": run_h["rc"], "historical_blocked": run_h["blocked"],
                      "historical_decision_stop": run_h["decision_stop"],
                      "historical_scope_lines": run_h["scope"],
                      "historical_files_changed": changed(repo, hist),
                      "historical_receipt_profile": receipt_profile(hist)})
        git(repo, "checkout", "-q", "--", ".")
        git(repo, "clean", "-qfd", "--", str(hist))
        # saly: the real contradiction, as a new request
        facts.update(new_request(repo, "saly", packets, gaps))
        facts["saly_expected_decisions"] = facts["saly_decisions"] == SPEC["expected_decisions"]
        report = packets / f"{SPEC['saly']['slug']}.json"
        if facts["saly_packet_status"] == "REQUIRES_DECISION":
            facts["resume_same_inputs"] = fd.resume_probe(repo, SPEC["saly"]["slug"], report)
            profile = repo / profile_path
            original = profile.read_bytes()
            profile.write_bytes(original + b"\n")
            commit(repo, "ensayo CHG-0967: PR que corrige el perfil técnico (solo en el clon)")
            facts["resume_after_profile_change"] = fd.resume_probe(repo, SPEC["saly"]["slug"], report)
            # back to the real profile (commit() sets its own identity: CI has none)
            profile.write_bytes(original)
            commit(repo, "ensayo CHG-0967: el perfil vuelve a su versión real (solo en el clon)")
        else:
            facts["resume_same_inputs"] = facts["resume_after_profile_change"] = "NO_PACKET"
        # colab: no parameters, nothing applies
        facts.update(new_request(repo, "colab", packets, gaps))
        # reserved: a key the controls read, used with another shape
        reserved_variant(repo)
        facts.update(new_request(repo, "reserved", packets, gaps))
        # routes (CHG-0977): the side's control on req-1364 as on main, and
        # its lot planner replaying the sealed atoms of real requests
        routes = SPEC.get("routes") or {}
        if routes:
            facts["route_control_" + routes["control"].replace("-", "")] = probe(
                repo, ROUTE_PROBE, routes["control"], routes["screen"])
            for request in routes["rederive"]:
                facts["rederive_" + request.replace("-", "")] = probe(repo, REDERIVE_PROBE, request)
        shutil.rmtree(repo, ignore_errors=True)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_WRITE_SCOPE_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_WRITE_SCOPE_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
