#!/usr/bin/env python3
"""CHG-0952: rehearse the brake (owner decision 13/12/2026) with real cases.

    ficha_decision.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Everything
happens in a disposable shared clone of the tree (never in the tree; removed
afterwards). No exam, oracle, secret or network: GitHub is not called (the
resume probe serves the issue from memory).

blocked  the text of req-1323 (the ficha ``sbx_saly_login`` it pinned) as a
         NEW request through the side's T7: with the brake it stops with
         REQUIRES_DECISION, no lot, the folder unadmitted and the decision
         packet report (PG-10) with its pending values (fixture cases.json).
clear    the text of req-1201 (``sbx_colab_list``) as a NEW request: not
         stopped by a decision; its package stays READY_CANDIDATE and the
         packet report is CLEAR.
resume   R1 with the published packet: same ficha, it waits. One pending
         value of the ficha gets a synthetic value IN THE CLONE ONLY (re-pinned
         and committed there): R1 resumes the request and T7 analyses it again
         with the new ficha; only that decision leaves the packet, still no
         lot and no attempt.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SPEC = json.loads((Path(__file__).with_name("fixtures") / "ficha_decision" / "cases.json")
                  .read_text("utf-8"))   # real request ids and the synthetic value live in the fixture
T7_TIMEOUT = 540
ADMITTED = ("analysis.json", "state.json", "lots.json")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=rehearsal", "-c", "user.email=rehearsal@invalid",
        "commit", "-q", "--no-verify", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def clean_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GH_", "GITHUB_", "LF_GH", "ACTIONS_", "PILOT_", "LF_DECISION",
                                "LF_FICHA"))}
    env.update(extra or {})
    return env


def clone(tree: Path, work: Path) -> Path:
    repo = work / "repo"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                   check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    git(repo, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
    return repo


def requests_root(repo: Path) -> Path:
    sys.path.insert(0, str(repo))
    from pilot.config.project_config import storage_path   # the side's own storage layout
    return storage_path("requests_root", root=repo)


def request(repo: Path, case: dict) -> Path:
    root = requests_root(repo)
    folder = root / case["slug"]
    folder.mkdir(parents=True)
    (folder / "request.md").write_bytes((root / case["source_request"] / "request.md").read_bytes())
    (folder / "request_meta.json").write_text(json.dumps(
        {"author": "rehearsal", "date": "2026-12-13T00:00:00Z", "issue": int(case["slug"][4:])},
        indent=2) + "\n", "utf-8")
    commit(repo, f"ensayo CHG-0952: pedido nuevo {case['slug']} (texto de {case['source_request']})")
    return folder


def t7(repo: Path, slug: str, packets: Path, gaps: Path) -> dict:
    sha = git(repo, "rev-parse", "HEAD")
    done = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
                           "--root", ".", "--request-id", slug, "--base-head-sha", sha],
                          cwd=repo, env=clean_env({"LF_DECISION_PACKET_DIR": str(packets),
                                                   "LF_FICHA_GAPS_REPORT_DIR": str(gaps)}),
                          capture_output=True, text=True, timeout=T7_TIMEOUT, stdin=subprocess.DEVNULL)
    lines = done.stderr.splitlines()
    blocked = [x.split("T7_BLOCKED:", 1)[1] for x in lines if "T7_BLOCKED:" in x]
    return {"rc": done.returncode, "blocked": blocked[-1] if blocked else None,
            "decision_stop": any("T7_DECISION_STOP:" in x for x in lines)}


def packet(packets: Path, slug: str) -> dict | None:
    report = packets / f"{slug}.json"
    return json.loads(report.read_text("utf-8")) if report.is_file() else None


def readiness(folder: Path):
    analysis = folder / "analysis.json"
    if not analysis.is_file():
        return None
    return json.loads(analysis.read_text("utf-8")).get("package_readiness_candidate")


PROBE = r"""
import json, sys
from pathlib import Path
root, slug, report = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
sys.path[:0] = [str(root), str(root / "pilot/orchestrator")]
try:
    from pilot.orchestrator import decision_packet as dp
    from pilot.orchestrator import t7_pending_reconcile as r1
except ImportError:
    print(json.dumps("ABSENT")); raise SystemExit(0)
if not hasattr(r1, "decision_resume"):
    print(json.dumps("ABSENT")); raise SystemExit(0)
doc = json.loads(report.read_text("utf-8"))
comment = {"user": {"login": dp.BOT}, "created_at": "2026-12-13T10:00:00Z", "body": dp.body(doc)}
r1.chain_lots.api = lambda path: {"labels": [{"name": "lf-request"}, {"name": r1.DECISION_LABEL}]}
r1.chain_lots.api_list = lambda path: [comment]
from pilot.config.project_config import storage_path
request_file = storage_path("requests_root", slug, root=root) / "request.md"
print(json.dumps(r1.decision_resume(root, slug, request_file, [])))
"""


def resume_probe(repo: Path, slug: str, report: Path):
    done = subprocess.run([sys.executable, "-c", PROBE, str(repo), slug, str(report)], cwd=repo,
                          env=clean_env(), capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return "ERROR:" + done.stderr[-200:]


def resolve_one(repo: Path) -> None:
    """The synthetic correction of ONE pending value, in the clone only."""
    spec, folder = SPEC["resolve"], repo / SPEC["blocked"]["fixture"]
    target = folder / spec["file"]
    data = json.loads(target.read_text("utf-8"))
    hits = [p for p in data["policy_objects"] if p.get("policy_code") == spec["policy_code"]]
    if len(hits) != 1:
        raise ValueError("REHEARSAL_DECISION_POLICY_NOT_FOUND")
    hits[0]["parameters"][spec["key"]] = spec["synthetic_value"]
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
    pin_file = folder / "SOURCE_PIN.json"
    pin = json.loads(pin_file.read_text("utf-8"))
    for row in pin["files"]:
        row["sha256"] = hashlib.sha256((folder / row["file"]).read_bytes()).hexdigest()
    pin_file.write_text(json.dumps(pin, ensure_ascii=False, indent=2) + "\n", "utf-8")
    commit(repo, "ensayo CHG-0952: PR que corrige un valor de la ficha (sintético, solo en el clon)")


def same_ficha_as_source(tree: Path) -> bool | str:
    """The side's ficha is the one the real request was admitted with."""
    case = SPEC["blocked"]
    try:
        root = requests_root(tree).relative_to(tree).as_posix()
        admitted = git(tree, "log", "-1", "--format=%H", "--", f"{root}/{case['source_request']}/analysis.json")
        return bool(admitted) and (git(tree, "rev-parse", f"{admitted}:{case['fixture']}")
                                   == git(tree, "rev-parse", f"HEAD:{case['fixture']}"))
    except (subprocess.SubprocessError, ValueError, OSError):
        return "UNKNOWN"


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    facts: dict = {"saly_same_ficha_as_req1323": same_ficha_as_source(tree)}
    with tempfile.TemporaryDirectory(prefix="lf-ficha-decision-") as tmp:
        work = Path(tmp)
        repo = clone(tree, work)
        packets, gaps = work / "packets", work / "gaps"
        blocked, clear = SPEC["blocked"], SPEC["clear"]
        # blocked: req-1323's ficha as a new request
        folder = request(repo, blocked)
        run_a = t7(repo, blocked["slug"], packets, gaps)
        doc = packet(packets, blocked["slug"])
        facts.update({
            "saly_rc": run_a["rc"], "saly_decision_stop": run_a["decision_stop"],
            "saly_blocked": run_a["blocked"],
            "saly_admitted": any((folder / n).exists() for n in ADMITTED),
            "saly_files": sorted(p.name for p in folder.iterdir()),
            "saly_packet_status": doc.get("status") if doc else None,
            "saly_decisions": [d["code"] for d in doc.get("decisions", [])] if doc else None,
            "saly_lots_planned": doc.get("lots_planned") if doc else None,
            "saly_attempts_spent": doc.get("attempts_spent") if doc else None,
        })
        # clear: req-1201's ficha (sbx_colab_list) as a new request
        other = request(repo, clear)
        run_b = t7(repo, clear["slug"], packets, gaps)
        doc_b = packet(packets, clear["slug"])
        facts.update({
            "colab_decision_stop": run_b["decision_stop"],
            "colab_blocked": run_b["blocked"],
            "colab_blocked_by_decision": "REQUIERE_DECISION" in (run_b["blocked"] or ""),
            "colab_readiness": readiness(other),
            "colab_packet_status": doc_b.get("status") if doc_b else None,
        })
        # resume: R1 waits on the same ficha, resumes after the ficha's PR
        if doc is not None:
            report = packets / f"{blocked['slug']}.json"
            kept = work / "first_packet.json"
            shutil.copyfile(report, kept)
            facts["resume_same_ficha"] = resume_probe(repo, blocked["slug"], kept)
            resolve_one(repo)
            facts["resume_after_ficha_pr"] = resume_probe(repo, blocked["slug"], kept)
            report.unlink()
            run_c = t7(repo, blocked["slug"], packets, gaps)
            again = packet(packets, blocked["slug"])
            codes = [d["code"] for d in again.get("decisions", [])] if again else []
            facts.update({
                "rerun_decision_stop": run_c["decision_stop"],
                "rerun_admitted": any((folder / n).exists() for n in ADMITTED),
                "rerun_decisions": codes,
                "rerun_left": sorted(set(facts["saly_decisions"] or []) - set(codes)),
                "rerun_pin_changed": bool(again) and (again["ficha"]["source_pin_sha256"]
                                                      != doc["ficha"]["source_pin_sha256"]),
                "rerun_lots_planned": again.get("lots_planned") if again else None,
            })
        else:
            facts.update({k: "ABSENT" for k in ("resume_same_ficha", "resume_after_ficha_pr",
                                                "rerun_decision_stop", "rerun_decisions")})
        shutil.rmtree(repo, ignore_errors=True)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_FICHA_DECISION_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_FICHA_DECISION_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
