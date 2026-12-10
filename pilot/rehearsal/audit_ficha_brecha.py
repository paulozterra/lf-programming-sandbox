#!/usr/bin/env python3
"""CHG-0917: rehearse "an audit finding that needs a decision of the ficha is
FICHA_BRECHA and does not reopen the obligation for Programming".

    audit_ficha_brecha.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Every
report and closure is synthetic, written in a throwaway git repository with a
copy of the login ficha (its error actions removed, then defined). No real
report, exam or reference is changed or read beyond the published reports
(rule 4). Facts:

  ficha_finding       a GOVERNANCE_GAP "[FICHA_BRECHA]" finding: open defects and notes
  defect_reopens      the same symptom as a DEFECT without closure (CHG-0788 unchanged)
  closure_gap_open    that DEFECT with an owner FICHA_BRECHA closure while the gap exists
  closure_defined     the same closure once the ficha defines the behavior
  validator_on_gap    validate_report.ficha_checks on a DEFECT that rests on the gap
  validator_backed    the same DEFECT citing a value the ficha defines
  published_reports   ficha_checks over every published audit report (expected: no change)
  repository_open     the side's own closures registry and published reports through
  repository_closed   T7's finding policy for the fixture's repository_rules (read-only)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FIXTURE = Path(__file__).with_name("fixtures") / "audit_ficha_brecha" / "case.json"
TIMEOUT = 300

PROBE = r"""
import json, subprocess, sys
from pathlib import Path
root, work, spec = Path(sys.argv[1]), Path(sys.argv[2]), json.loads(Path(sys.argv[3]).read_text("utf-8"))
sys.path[:0] = [str(root), str(root / "pilot/audit")]
from pilot.config.project_config import storage_path
from pilot.orchestrator import reuse_assessment as ra
import validate_report as vr
fixture, rule, gap = spec["fixture"], spec["rule_code"], spec["gap"]
runs = storage_path("requests_root", root=root).relative_to(root)

def write(rel, text):
    path = work / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")

def commit():
    subprocess.run(["git", "add", "-A"], cwd=work, check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.name=R", "-c", "user.email=r@example.invalid", "commit", "-q",
                    "--allow-empty", "-m", "c"], cwd=work, check=True, capture_output=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=work, text=True).strip()

def finding(fid, kind="DEFECT", defect="x", behavior=""):
    return {"id": fid, "kind": kind, "status": "CONFIRMED", "code": "RULE:" + rule,
            "location": {"file": spec["location"], "start_line": 1}, "defect": defect,
            "expected": {"behavior": behavior, "contract_refs": [fixture + "/screen_contract.json"]},
            "correction": {"code": "c", "targets": [spec["location"]], "proposed_only": True}}

def screen(defined):
    value = json.loads((root / fixture / "screen_contract.json").read_text("utf-8"))
    for error in value["contract"]["errors"]:
        error.pop("action", None)
        if defined:
            error["action"] = spec["defined_action"]
    write(fixture + "/screen_contract.json", json.dumps(value, ensure_ascii=False, indent=2))

def report(findings):
    write(str(runs / spec["source_request"] / "audit" / "report.json"),
          json.dumps({"schema_version": "X", "findings": findings}))

def closures(rows, version):
    write("pilot/registry/finding_closures.json", json.dumps({"schema_version": version, "closures": rows}))

def outcome():
    try:
        policy, notes = ra.finding_policy(ra.collect_findings(work, commit(), spec["consumer_request"]), {rule})
    except ra.ReuseBlocked as exc:
        return "BLOCKED:" + str(exc)
    return {"open": sorted(d["finding"] for d in policy["open_defects"]), "closed": policy["closed"],
            "informed": [i["finding"] for i in policy["informed"]], "notes": notes}

subprocess.run(["git", "init", "-q", "-b", "main"], cwd=work, check=True, capture_output=True)
write(fixture + "/direct_rules.json", (root / fixture / "direct_rules.json").read_text("utf-8"))
write(spec["location"], "export default function Page() { return null }\n")
screen(False)
closures([], "T7_FINDING_CLOSURES_V1")
src = spec["source_request"]
out = {}
report([finding("F-FICHA-CTA-BEHAVIOR", "GOVERNANCE_GAP", "[FICHA_BRECHA] x", gap)])
out["ficha_finding"] = outcome()
report([finding("F-CTA")])
out["defect_reopens"] = outcome()
row = {"finding": src + ":F-CTA", "rule_code": rule, "resolution": "FICHA_BRECHA", "fixture": fixture,
       "ficha_path": gap, "justification": "Sintético: la ficha no define la acción.",
       "approved_by": "owner", "approved_on": "2026-12-10"}
closures([row], "T7_FINDING_CLOSURES_V3")
out["closure_gap_open"] = outcome()
screen(True)
out["closure_defined"] = outcome()
if hasattr(vr, "ficha_checks"):
    out["validator_on_gap"] = vr.ficha_checks({"findings": [finding("F-CTA", behavior=gap + "/behavior")]}, [gap])
    out["validator_backed"] = vr.ficha_checks({"findings": [finding("F-CTA", behavior=spec["backed"])]}, [gap])
    changed = []
    for file in sorted((root / runs).glob("*/audit/report.json")):
        if vr.ficha_checks(json.loads(file.read_text("utf-8")), vr.request_gap_paths(file, root)):
            changed.append(file.parent.parent.name)
    out["published_reports"] = "UNCHANGED" if not changed else "CHANGED:" + ",".join(changed)
else:
    out["validator_on_gap"] = out["validator_backed"] = out["published_reports"] = "ABSENT"
head = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
try:
    policy, _ = ra.finding_policy(ra.collect_findings(root, head, spec["consumer_request"]),
                                  set(spec["repository_rules"]))
    out["repository_open"] = sorted(d["finding"] for d in policy["open_defects"])
    out["repository_closed"] = sorted(policy["closed"])
except ra.ReuseBlocked as exc:
    out["repository_open"] = out["repository_closed"] = "BLOCKED:" + str(exc)
print(json.dumps(out, ensure_ascii=False, sort_keys=True))
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def _flat(value) -> object:
    """Facts compare as strings or lists of strings."""
    if isinstance(value, dict):
        return [f"{k}={','.join(v) if isinstance(v, list) else v}" for k, v in sorted(value.items())]
    return value


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    with tempfile.TemporaryDirectory(prefix="lf-audit-ficha-") as tmp:
        work = Path(tmp)
        repo, synthetic = work / "repo", work / "synthetic"
        synthetic.mkdir()
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                       check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        git(repo, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GH_", "GITHUB_", "ACTIONS_", "PILOT_"))}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        done = subprocess.run([sys.executable, "-c", PROBE, str(repo), str(synthetic), str(FIXTURE)],
                              cwd=repo, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                              stdin=subprocess.DEVNULL)
        try:
            seen = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            seen = {"error": (done.stderr or "")[-400:]}
        shutil.rmtree(repo, ignore_errors=True)
    facts = {k: _flat(v) for k, v in seen.items()}
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_AUDIT_FICHA_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden
        facts = {"status": "REHEARSAL_AUDIT_FICHA_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
