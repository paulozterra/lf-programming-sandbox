#!/usr/bin/env python3
"""TEMPORARY (CHG-0797 rehearsal; removed with its workflow before the merge).
Log and step summary only. Never pushes, opens PRs or issues, uploads
artifacts or calls the GitHub API (GH_TOKEN/GITHUB_TOKEN are removed from
the T7 run). Everything runs in a throwaway local clone under $RUNNER_TEMP.

With the disposable selector of prepare_selector.sh on 127.0.0.1:5432:
  1. T7 of "implementa <code>" on this PR (the new fixture, code read from its
     SOURCE_PIN.json), committed as the clone's main as in production: the
     real PG05 selector assigns each lot's profile.
  2. The planned lots against the owner-approved plan (areas, write paths,
     BUILD_NEW, data_visible V2 and its prior chain, visible commands).
  3. Simulated registration (register_task_context, persist=False) of every
     lot after the T7 output is committed (contract stub for BE/FE, as the
     CONTRATO lot would have integrated it).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
sys.path.insert(0, str(ROOT))
from pilot.config.project_config import repo_storage  # noqa: E402

RUNS = repo_storage()["requests_root"].rstrip("/")
PLANS = repo_storage()["chain_plans_root"].rstrip("/")
TEMP = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "chg0797"
FIXTURE = ROOT / "analysis/fixtures/sbx_colab_list/SOURCE_PIN.json"
REQ = "req-990797"
MIGRATIONS = "apps/time-service/src/main/resources/db/migration"
ROLLBACKS = "apps/time-service/src/main/resources/db/rollback"
EXPECTED = {
    "DATA": [MIGRATIONS + "/V2__sbx_colab_list.sql", ROLLBACKS + "/U2__sbx_colab_list.sql"],
    "CONTRATO": ["contracts/sbx-colab-list.openapi.yaml"],
    "BACKEND": ["apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListController.java",
                "apps/time-service/src/main/java/lf/sandbox/time/sbxcolablist/SbxColabListService.java"],
    "FRONTEND": ["frontend/src/app/sbx-colab-list/page.tsx", "frontend/src/lib/sbx-colab-list.ts"],
}


def sh(*argv, cwd=ROOT, check=True, env=None, timeout=1200):
    done = subprocess.run(list(argv), cwd=cwd, capture_output=True, text=True, env=env, timeout=timeout)
    if check and done.returncode != 0:
        raise RuntimeError(" ".join(map(str, argv)) + "\n" + str(done.stderr)[-2000:])
    return done


def git(*argv, cwd):
    return sh("git", *argv, cwd=cwd).stdout.strip()


def log(title, value):
    print("CHG0797_REHEARSAL " + title + " " + json.dumps(value, sort_keys=True, ensure_ascii=False), flush=True)


def as_main(dest: Path, message: str) -> str:
    git("add", "-A", cwd=dest)
    git("-c", "user.name=chg0797-rehearsal", "-c", "user.email=chg0797-rehearsal@example.invalid",
        "commit", "-q", "--allow-empty", "-m", message, cwd=dest)
    head = git("rev-parse", "HEAD", cwd=dest)
    git("update-ref", "refs/remotes/origin/main", head, cwd=dest)
    git("update-ref", "refs/heads/main", head, cwd=dest)
    return head


def clone() -> Path:
    dest = TEMP / "pr"
    shutil.rmtree(dest, ignore_errors=True)
    sh("git", "clone", "-q", "--shared", "--no-checkout", str(ROOT), str(dest))
    git("-c", "advice.detachedHead=false", "checkout", "-q", "--detach",
        git("rev-parse", "HEAD", cwd=ROOT), cwd=dest)
    git("remote", "set-url", "origin", "https://github.com/paulozterra/lf-programming-sandbox.git", cwd=dest)
    return dest


def plan(dest: Path) -> dict:
    code = json.loads(FIXTURE.read_text("utf-8"))["fixture_id"]
    folder = dest / RUNS / REQ
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("implementa " + code, "utf-8")
    (folder / "request_meta.json").write_text(json.dumps(
        {"author": "paulozterra", "date": "2026-12-04T20:00:00Z", "issue": 990797}, indent=2) + "\n", "utf-8")
    base = as_main(dest, "rehearsal: request on main")
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN", "GITHUB_STEP_SUMMARY")}
    done = sh(sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
              "--root", ".", "--request-id", REQ, "--base-head-sha", base,
              cwd=dest, check=False, env=env)
    notes = [l for l in done.stderr.splitlines() if l.startswith(("T7_SCHEMA_INDEX:", "T7_BLOCKED:"))]
    outcome = (json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0
               else (notes or done.stderr.strip().splitlines()[-3:]))
    log("T7", {"code": code, "base": base, "returncode": done.returncode, "outcome": outcome, "notes": notes})
    return {"code": code, "base": base, "returncode": done.returncode, "outcome": outcome, "notes": notes}


def lots_view(dest: Path) -> dict:
    lots = json.loads((dest / RUNS / REQ / "lots.json").read_text("utf-8"))
    reuse = json.loads((dest / RUNS / REQ / "reuse_assessment.json").read_text("utf-8"))
    chain = json.loads((dest / PLANS / (REQ + ".json")).read_text("utf-8"))
    rows = []
    for lot in lots["lots"]:
        binding = next(b for b in chain["bindings"] if b["lot_id"] == lot["id"])
        spec = json.loads((dest / binding["template_path"]).read_text("utf-8"))["task_spec"]
        rows.append({"id": lot["id"], "area": lot["area"], "task": binding["task_name"],
                     "profile_code": lot["profile_code"],
                     "profile_assignment_sha256": lot.get("profile_assignment_sha256"),
                     "profile_currentness_sha256": lot.get("profile_currentness_sha256"),
                     "depends_on": lot["depends_on"], "write_paths": lot["write_paths"],
                     "requirement_ids": lot["requirement_ids"],
                     "data_visible": lot.get("data_visible"),
                     "data_prior_migrations": lot.get("data_prior_migrations"),
                     "visibles": [[c["name"], c["argv"]] for c in spec["acceptance_commands"]]})
    decisions = sorted({(r["decision"], r.get("evidence", {}).get("kind")) for r in reuse["obligations"]})
    checks = {
        "areas_in_order": [r["area"] for r in rows] == ["DATA", "CONTRATO", "BACKEND", "FRONTEND"],
        "write_paths": all(r["write_paths"] == EXPECTED[r["area"]] for r in rows),
        "all_build_new": decisions == [("BUILD_NEW", "sin coincidencias")],
        "obligations": len(reuse["obligations"]),
        "schema_index": reuse.get("schema_index"),
        "data_visible": [r["data_visible"] for r in rows if r["area"] == "DATA"] == ["V2"],
        "data_prior": [r["data_prior_migrations"] for r in rows if r["area"] == "DATA"]
                      == [[MIGRATIONS + "/V1__sbx_b2b_login.sql"]],
        "data_visibles": [[n for n, _ in r["visibles"]] for r in rows if r["area"] == "DATA"]
                         == [["data-classpath-migrations", "data-migration-visible", "data-rollback-visible"]],
        "profiles": {r["area"]: r["profile_code"] for r in rows},
        "topological_order": lots["topological_order"],
    }
    log("LOTS", rows)
    log("CHECKS", checks)
    return {"rows": rows, "checks": checks}


def registration(dest: Path) -> list:
    # The Worker registers after the T7 PR merges: T7 output is on main; the
    # CONTRATO lot is integrated before BACKEND/FRONTEND (a stub here).
    as_main(dest, "rehearsal: T7 output merged")
    stub = dest / "contracts/sbx-colab-list.openapi.yaml"
    out = []
    code = r'''
import json, subprocess, sys
from pathlib import Path
dest = Path(sys.argv[1]); req = sys.argv[2]; plans = sys.argv[3]; runs = sys.argv[4]; only = sys.argv[5]
sys.path[:0] = [str(dest), str(dest / "pilot/worker_v08"), str(dest / "pilot/orchestrator"),
                str(dest / "vendor/programming-agent/src")]
from register_task_context import register
from t4_admission import examinable_requirements
from programming_agent_runner.hashutil import source_snapshot_sha256
chain = json.loads((dest / plans / (req + ".json")).read_text("utf-8"))
lots = json.loads((dest / runs / req / "lots.json").read_text("utf-8"))
for b in chain["bindings"]:
    full = next(l for l in lots["lots"] if l["id"] == b["lot_id"])
    if (full["area"] == "DATA") != (only == "DATA"):
        continue
    template = json.loads((dest / b["template_path"]).read_text("utf-8"))
    spec = template["task_spec"]
    spec["base_head_sha"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dest, text=True).strip()
    spec["source_snapshot_sha256"] = source_snapshot_sha256(dest)
    try:
        output, artifacts = register(template, project="lf_java", area=full["area"],
                                     lot_paths=sorted(full["write_paths"]), task_name=b["task_name"],
                                     budget=spec.get("max_context_bytes", 240000), root=dest, persist=False,
                                     requirement_ids=examinable_requirements(full))
        e = output["task_spec"]
        print(json.dumps({"task": b["task_name"], "area": full["area"], "write": e["write_path_patterns"],
                          "context": e["context_path_patterns"],
                          "visibles": [c["name"] for c in e["acceptance_commands"]]}))
    except Exception as exc:
        print(json.dumps({"task": b["task_name"], "area": full["area"], "error": repr(exc)[:300]}))
'''
    for only in ("DATA", "OTHER"):
        if only == "OTHER":
            shutil.copyfile(dest / "contracts/sbx-rem-list.openapi.yaml", stub)
            as_main(dest, "rehearsal: contract stub (as if the CONTRATO lot integrated)")
        done = sh(sys.executable, "-c", code, str(dest), REQ, PLANS, RUNS, only, cwd=dest, check=False)
        for line in done.stdout.splitlines():
            if line.startswith("{"):
                out.append(json.loads(line))
        if done.returncode != 0:
            out.append({"error": done.stderr.strip().splitlines()[-3:]})
    log("REGISTRATION", out)
    return out


def main() -> int:
    TEMP.mkdir(parents=True, exist_ok=True)
    dest = clone()
    result = {"t7": plan(dest)}
    if result["t7"]["returncode"] == 0:
        result["lots"] = lots_view(dest)
        result["registration"] = registration(dest)
    lines = ["## CHG-0797 rehearsal: T7 with the real selector", "",
             "```json", json.dumps(result, indent=1, ensure_ascii=False)[:60000], "```"]
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
