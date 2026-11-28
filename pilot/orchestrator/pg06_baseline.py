"""Read-only PG06 baseline command evidence from existing exact-main CI.

The existing build/lint command runs exactly once. Capture is diagnostic,
does not change the command's exit status, and never grants PG06 authority.
Only an authenticated Actions archive + matching exact run/job/step + historical
SHA/tree/time can be used for readback; no historical execution is dispatched.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pilot.orchestrator.pg37_evidence import canonical, digest
from pilot.train_handoff import REPO, main_ci_gate_config, main_ci_run

SCHEMA = "LF_PG06_CI_COMMAND_RECEIPT_V1"
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
# Exact existing CI steps, not a new list of executable acceptance commands.
# Deliberately exclude shadow checks whose runner may mask a failure.
COMMANDS = {
    "time-service-lint": ("backend", "backend (Maven verify)",
        "STD-BE-05 Spotless/Palantir (required for time-service)", ".",
        ["mvn", "-U", "-B", "-q", "-f", "apps/time-service/pom.xml", "spotless:check"]),
    "time-service-build": ("backend", "backend (Maven verify)",
        "Compile and run staged reminders visible tests (no model)", ".",
        ["mvn", "-U", "-B", "-q", "-f", "apps/time-service/pom.xml", "test"]),
    "next-lint": ("frontend", "frontend (lint, tipos, build)",
        "Run python3 ../standards/tools/stack_checks.py run --set nextjs --check-id next-lint", "frontend",
        ["python3", "../standards/tools/stack_checks.py", "run", "--set", "nextjs", "--check-id", "next-lint"]),
    "next-build": ("frontend", "frontend (lint, tipos, build)",
        "Run python3 ../standards/tools/stack_checks.py run --set nextjs --check-id next-build", "frontend",
        ["python3", "../standards/tools/stack_checks.py", "run", "--set", "nextjs", "--check-id", "next-build"]),
}
FIELDS = {"schema_version", "repository", "event", "ref", "workflow_ref",
          "workflow_sha", "run_id", "run_attempt", "job", "head_sha", "tree_sha",
          "head_after", "tree_after", "tracked_clean_before", "tracked_clean_after",
          "command_id", "argv", "cwd", "command_sha256", "exit_code",
          "stdout_sha256", "stderr_sha256", "environment", "started_at",
          "finished_at", "production_authority"}


def fail(code):
    raise ValueError("F1C_BASELINE_" + code)


def stamp(value):
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if t.tzinfo is None:
            fail("TIME_INVALID")
        return t.astimezone(timezone.utc)
    except (TypeError, ValueError, AttributeError):
        fail("TIME_INVALID")


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args],
                                   timeout=15, text=True, stderr=subprocess.PIPE).strip()


def snapshot(root):
    return (git(root, "rev-parse", "HEAD"),
            git(root, "rev-parse", "HEAD^{tree}"),
            git(root, "status", "--porcelain", "--untracked-files=no") == "")


def environment(job):
    # Only explicit non-secret runner metadata and tool version observations;
    # never serialize the process environment, PATH, tokens, or command output.
    tools = ([("java", ["java", "-version"]), ("maven", ["mvn", "-version"])]
             if job == "backend" else
             [("node", ["node", "--version"]), ("npm", ["npm", "--version"])])
    tools.append(("python", [sys.executable, "--version"]))
    versions = {}
    for name, argv in tools:
        try:
            p = subprocess.run(argv, capture_output=True, timeout=15)
            plain = re.sub(r"\x1b\[[0-9;]*m", "", (p.stdout+p.stderr).decode("utf-8","replace"))
            patterns = {"java": r'(?:java|openjdk) version "([^"]+)"',
                        "maven": r'Apache Maven ([0-9A-Za-z.+_-]+)',
                        "node": r'^v([0-9A-Za-z.+_-]+)\s*$',
                        "npm": r'^([0-9A-Za-z.+_-]+)\s*$',
                        "python": r'Python ([0-9A-Za-z.+_-]+)'}
            match = re.search(patterns[name], plain.strip(), re.MULTILINE)
            value = match.group(1) if match and re.fullmatch(r"[0-9A-Za-z.+_-]{1,80}",match.group(1)) else None
            versions[name] = {"exit_code": p.returncode, "reported_version":value,
                              "stdout_sha256": hashlib.sha256(p.stdout).hexdigest(),
                              "stderr_sha256": hashlib.sha256(p.stderr).hexdigest()}
        except (OSError, subprocess.SubprocessError):
            versions[name] = {"status": "UNAVAILABLE"}
    return {"runner_os": os.environ.get("RUNNER_OS", ""),
            "runner_arch": os.environ.get("RUNNER_ARCH", ""),
            "image_os": os.environ.get("ImageOS", ""),
            "image_version": os.environ.get("ImageVersion", ""),
            "tool_versions": versions}


def hash_file(path):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def capture(command_id, argv):
    """Run one existing command, preserving its result even if capture fails."""
    job, _, _, relative, expected = COMMANDS[command_id]
    env = os.environ
    root = Path(env.get("GITHUB_WORKSPACE", ".")).resolve()
    # PR and non-main workflow runs remain ordinary CI, with no receipt.
    if (env.get("GITHUB_REPOSITORY") != REPO or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_EVENT_NAME") not in ("push", "workflow_dispatch")
            or env.get("GITHUB_JOB") != job or argv != expected
            or Path.cwd().resolve() != (root / relative).resolve()):
        return subprocess.run(argv).returncode
    try:
        before = snapshot(root)
        if (before[0] != env["GITHUB_SHA"] or not before[2]
                or env["GITHUB_WORKFLOW_SHA"] != before[0]
                or env["GITHUB_WORKFLOW_REF"] != REPO + "/.github/workflows/ci.yml@refs/heads/main"):
            raise ValueError("SNAPSHOT_UNAVAILABLE")
        identity = {"schema_version": SCHEMA, "repository": REPO,
                    "event": env["GITHUB_EVENT_NAME"], "ref": env["GITHUB_REF"],
                    "workflow_ref": env["GITHUB_WORKFLOW_REF"],
                    "workflow_sha": env["GITHUB_WORKFLOW_SHA"],
                    "run_id": int(env["GITHUB_RUN_ID"]),
                    "run_attempt": int(env["GITHUB_RUN_ATTEMPT"]), "job": job,
                    "head_sha": before[0], "tree_sha": before[1],
                    "tracked_clean_before": before[2], "command_id": command_id,
                    "argv": argv, "cwd": relative,
                    "command_sha256": digest({"argv": argv, "cwd": relative}),
                    "environment": environment(job), "production_authority": False}
        tmp = tempfile.TemporaryDirectory(prefix="lf-pg06-command-")
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        print("::warning title=PG06::Baseline capture unavailable; executing original command once", flush=True)
        return subprocess.run(argv).returncode
    with tmp:
        out, err = Path(tmp.name)/"stdout", Path(tmp.name)/"stderr"
        try:
            stdout = out.open("wb")
            try:
                stderr = err.open("wb")
            except OSError:
                stdout.close()
                raise
        except OSError:
            print("::warning title=PG06::Capture setup unavailable", flush=True)
            return subprocess.run(argv).returncode
        with stdout, stderr:
            identity["started_at"] = now()
            # Do not retry a command that actually ran.
            try:
                rc = subprocess.run(argv, stdout=stdout, stderr=stderr).returncode
            except FileNotFoundError:
                rc = 127
            except PermissionError:
                rc = 126
            identity["finished_at"] = now()
        try:
            for path, stream in ((out, sys.stdout.buffer), (err, sys.stderr.buffer)):
                with path.open("rb") as raw:
                    shutil.copyfileobj(raw, stream)
                stream.flush()
            after = snapshot(root)
            identity.update(head_after=after[0], tree_after=after[1],
                            tracked_clean_after=after[2], exit_code=rc,
                            stdout_sha256=hash_file(out), stderr_sha256=hash_file(err))
            target = Path(env["RUNNER_TEMP"])/"pg06-baseline"/(command_id+".json")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as file:
                file.write(canonical(identity)+b"\n")
        except (KeyError, OSError, ValueError, subprocess.SubprocessError):
            print("::warning title=PG06::Command result preserved; baseline receipt unavailable", flush=True)
        return rc


def exact_receipt(row, *, command_id, run, job, step, sha, tree, cutoff):
    job_id, job_name, step_name, cwd, argv = COMMANDS[command_id]
    if (not isinstance(row, dict) or set(row) != FIELDS
            or row["schema_version"] != SCHEMA or row["production_authority"] is not False
            or row["repository"] != REPO or row["ref"] != "refs/heads/main"
            or row["event"] != run["event"]
            or row["workflow_ref"] != REPO+"/.github/workflows/ci.yml@refs/heads/main"
            or row["workflow_sha"] != sha or row["head_sha"] != sha or row["head_after"] != sha
            or row["tree_sha"] != tree or row["tree_after"] != tree
            or row["tracked_clean_before"] is not True or row["tracked_clean_after"] is not True
            or type(row["run_id"]) is not int or row["run_id"] != run["id"]
            or type(row["run_attempt"]) is not int or row["run_attempt"] != 1
            or row["job"] != job_id or job["name"] != job_name
            or step["name"] != step_name or row["command_id"] != command_id
            or row["argv"] != argv or row["cwd"] != cwd
            or row["command_sha256"] != digest({"argv": argv, "cwd": cwd})
            or type(row["exit_code"]) is not int
            or not all(isinstance(row[k], str) and SHA64.fullmatch(row[k])
                       for k in ("stdout_sha256", "stderr_sha256"))
            or step["status"] != "completed"
            or step["conclusion"] != ("success" if row["exit_code"] == 0 else "failure")):
        fail("RECEIPT_MISMATCH")
    start, finish = stamp(row["started_at"]), stamp(row["finished_at"])
    # GitHub step timestamps have second resolution. A same-second
    # completion is compatible with the step; the intake cutoff is strict.
    if not (stamp(run["created_at"]) <= stamp(job["started_at"]) <= stamp(step["started_at"])
            <= start <= finish and finish.replace(microsecond=0) <= stamp(step["completed_at"])
            <= stamp(job["completed_at"]) < cutoff and finish < cutoff):
        fail("RECEIPT_LATE_OR_STALE")
    env = row["environment"]
    if (not isinstance(env, dict) or set(env) != {"runner_os", "runner_arch", "image_os", "image_version", "tool_versions"}
            or any(not isinstance(env[k], str) or not env[k] or len(env[k]) > 100
                   for k in ("runner_os", "runner_arch", "image_os", "image_version"))
            or set(env["tool_versions"]) != ({"java", "maven", "python"} if job_id == "backend"
                                             else {"node", "npm", "python"})):
        fail("ENVIRONMENT_UNRESOLVED")
    for version in env["tool_versions"].values():
        if (not isinstance(version, dict) or set(version) != {"exit_code", "reported_version", "stdout_sha256", "stderr_sha256"}
                or type(version["exit_code"]) is not int or version["exit_code"] != 0
                or not isinstance(version["reported_version"],str)
                or not re.fullmatch(r"[0-9A-Za-z.+_-]{1,80}",version["reported_version"])
                or any(not isinstance(version[k], str) or not SHA64.fullmatch(version[k])
                       for k in ("stdout_sha256", "stderr_sha256"))):
            fail("ENVIRONMENT_UNRESOLVED")
    return row


def readback(root, sha, intake, *, api, archive_reader):
    """Fetch immutable Actions artifacts only; never rerun or dispatch CI.

    Earliest completed exact-main CI attempt is the historical observation,
    not the latest rerun. Failure receipts survive later successful attempts.
    Absence, ambiguity, expiry, missing API or incompatible legacy workflow
    is an unaccredited baseline rather than a replacement execution.
    """
    from pilot.orchestrator.native_verified_integration import extract_exact_zip
    from pilot.train_handoff import verify_merge
    from pilot.orchestrator.request_finalize import decode
    if not SHA40.fullmatch(sha) or not SHA40.fullmatch(intake):
        fail("SHA_INVALID")
    if git(root, "rev-parse", intake+"^1") != sha:
        fail("INTAKE_PREDECESSOR_MISMATCH")
    tree = git(root, "rev-parse", sha+"^{tree}")
    # A genuine historical workflow must already have been instrumented at the
    # baseline. Never use the current script to backfill an older CI run.
    try:
        workflow = git(root, "show", sha+":.github/workflows/ci.yml")
        git(root, "cat-file", "-e", sha+":pilot/orchestrator/pg06_baseline.py")
    except subprocess.CalledProcessError:
        return []
    if "pg06-baseline-" not in workflow:
        return []
    message = git(root, "show", "-s", "--format=%s", intake)
    match = re.fullmatch(r"Merge PR ([#][1-9][0-9]*) via sandbox-train", message)
    if not match:
        fail("INTAKE_PROVENANCE")
    number = int(match.group(1)[1:])
    pr, commit = api("pulls/"+str(number)), api("commits/"+intake)
    verify_merge(pr, commit, number, intake, first_parent=False)
    if commit["parents"][0]["sha"] != sha or not pr["head"]["ref"].startswith("lf/request/"):
        fail("INTAKE_PROVENANCE")
    cutoff = stamp(pr["merged_at"])
    config = main_ci_gate_config()
    path = "actions/workflows/ci.yml/runs?head_sha="+sha+"&per_page=100"
    listing = api(path)
    rows = listing["workflow_runs"]
    if (not isinstance(rows, list) or type(listing["total_count"]) is not int
            or listing["total_count"] != len(rows) or len(rows)>100):
        fail("RUN_HISTORY_INCOMPLETE")
    class OneRun:
        def __init__(self, row): self.row = row
        def call(self, method, path):
            if method != "GET": fail("READ_ONLY")
            return {"workflow_runs":[self.row],"total_count":1}
    eligible = [r for r in rows if isinstance(r, dict)
                and main_ci_run(OneRun(r), sha, config) is not None
                and stamp(r["created_at"]) < cutoff]
    if not eligible:
        return []
    chosen = min(eligible, key=lambda r:(stamp(r["created_at"]),r["id"]))
    run_id = chosen["id"]
    if type(run_id) is not int or run_id < 1:
        fail("RUN_ID")
    run = api(f"actions/runs/{run_id}/attempts/1")
    if (main_ci_run(OneRun(run), sha, config) is None or run["id"] != run_id
            or run["run_attempt"] != 1 or run["status"] != "completed"
            or run.get("head_repository",{}).get("full_name") != REPO
            or run["conclusion"] not in ("success","failure")
            or stamp(run["created_at"]) != stamp(chosen["created_at"])):
        fail("RUN_UNTRUSTED")
    jobs = api(f"actions/runs/{run_id}/attempts/1/jobs?per_page=100")
    artifacts = api(f"actions/runs/{run_id}/artifacts?per_page=100")
    for obj,key in ((jobs,"jobs"),(artifacts,"artifacts")):
        if (not isinstance(obj[key],list) or type(obj["total_count"]) is not int
                or obj["total_count"] != len(obj[key]) or len(obj[key])>100):
            fail("INVENTORY_INCOMPLETE")
    verified = []
    for ident,(job_key,job_name,step_name,_,_) in COMMANDS.items():
        if ("--capture "+ident+" -- "+" ".join(COMMANDS[ident][4]) not in workflow
                or "name: pg06-baseline-"+ident+"-a" not in workflow):
            continue
        name = "pg06-baseline-"+ident+"-a1"
        matches = [a for a in artifacts["artifacts"] if a.get("name") == name]
        if not matches:
            continue
        if len(matches)!=1:
            fail("ARTIFACT_DUPLICATE")
        a=matches[0]
        if (a.get("expired") is not False or type(a.get("id")) is not int
                or a.get("workflow_run",{}).get("id") != run_id
                or a.get("workflow_run",{}).get("head_sha") != sha
                or a.get("workflow_run",{}).get("head_branch") != "main"
                or a.get("workflow_run",{}).get("repository_id") != run.get("repository",{}).get("id")
                or a.get("workflow_run",{}).get("head_repository_id") != run.get("repository",{}).get("id")
                or type(run.get("repository",{}).get("id")) is not int
                or not isinstance(a.get("digest"),str)
                or not re.fullmatch(r"sha256:[a-f0-9]{64}",a["digest"])
                or not stamp(run["created_at"]) <= stamp(a["created_at"]) < cutoff):
            fail("ARTIFACT_UNTRUSTED")
        candidates=[j for j in jobs["jobs"] if j.get("name")==job_name]
        if len(candidates)!=1:
            fail("JOB_UNTRUSTED")
        job=candidates[0]
        steps=[s for s in job.get("steps",[]) if s.get("name")==step_name]
        upload=[s for s in job.get("steps",[]) if s.get("name")=="Publish PG06 baseline "+ident]
        if (len(steps)!=1 or len(upload)!=1 or job.get("run_id") != run_id
                or job.get("run_attempt") != 1 or job.get("status") != "completed"
                or job.get("head_sha") != sha
                or upload[0].get("conclusion")!="success"
                or not stamp(steps[0]["completed_at"]) <= stamp(a["created_at"]) <= stamp(job["completed_at"])):
            fail("STEP_UNTRUSTED")
        archive = archive_reader(f"actions/artifacts/{a['id']}/zip")
        if "sha256:"+hashlib.sha256(archive).hexdigest()!=a["digest"]:
            fail("ARTIFACT_DIGEST_MISMATCH")
        raw = extract_exact_zip(archive,ident+".json",32_000)
        row=exact_receipt(decode(raw),command_id=ident,run=run,job=job,
                          step=steps[0],sha=sha,tree=tree,cutoff=cutoff)
        verified.append({"receipt":row,"artifact_id":a["id"],"artifact_digest":a["digest"],
                         "job_id":job["id"],"receipt_ref":f"https://github.com/{REPO}/actions/runs/{run_id}/artifacts/{a['id']}"})
    return verified


def actions_archive(path):
    if not re.fullmatch(r"actions/artifacts/[1-9][0-9]*/zip",path):
        fail("ARCHIVE_PATH_INVALID")
    from pilot.orchestrator.native_verified_integration import gh_api
    return gh_api("repos/"+REPO+"/"+path)


def lot_receipts(lot, verified):
    """Map only exact component-owned lots; no invented BUILD/LINT for DATA,
    contract-only, mixed infra or legacy backend scope.
    """
    paths=lot["write_paths"]
    if (lot["area"]=="BACKEND" and paths
            and all(p.startswith("apps/time-service/") for p in paths)):
        mapping={"time-service-build":"BUILD","time-service-lint":"LINT"}
    elif (lot["area"]=="FRONTEND" and paths
            and all(p.startswith("frontend/") for p in paths)):
        mapping={"next-build":"BUILD","next-lint":"LINT"}
    else:
        mapping={}
    return [{"kind":mapping[item["receipt"]["command_id"]],
             "command_id":item["receipt"]["command_id"],
             "exit_code":item["receipt"]["exit_code"],
             "result":"PASS" if item["receipt"]["exit_code"]==0 else "FAIL",
             "command_sha256":item["receipt"]["command_sha256"],
             "stdout_sha256":item["receipt"]["stdout_sha256"],
             "stderr_sha256":item["receipt"]["stderr_sha256"],
             "head_sha":item["receipt"]["head_sha"],"tree_sha":item["receipt"]["tree_sha"],
             "run_id":item["receipt"]["run_id"],"run_attempt":item["receipt"]["run_attempt"],
             "job_id":item["job_id"],"receipt_ref":item["receipt_ref"],
             "artifact_digest":item["artifact_digest"],
             "environment":item["receipt"]["environment"]}
            for item in verified if item["receipt"]["command_id"] in mapping]


def observations_from_receipts(pg05_exit, lots, verified):
    target = pg05_exit.get("target_binding", {})
    if target.get("repo_full_name") != REPO:
        fail("PG05_TARGET")
    by_lot = {lot["id"]: lot for lot in lots}
    commands = []
    runs, trees = set(), set()
    for solution in pg05_exit.get("solutions", []):
        sid=solution["solution_id"]
        if sid not in by_lot:
            fail("LOT_BINDING")
        rows=lot_receipts(by_lot[sid],verified)
        if len(rows)!=2 or {row["kind"] for row in rows}!={"BUILD","LINT"}:
            fail("BUILD_LINT_COVERAGE")
        for row in rows:
            if row["head_sha"]!=target.get("base_head_sha"):
                fail("PG05_TARGET_DIFFERS_FROM_BASELINE")
            runs.add(row["run_id"])
            trees.add(row["tree_sha"])
            commands.append({
                "command_id":sid+"-"+row["command_id"],"solution_id":sid,
                "kind":row["kind"],
                "command_ref":f"https://github.com/{REPO}/blob/{row['head_sha']}/.github/workflows/ci.yml#{row['command_id']}",
                "command_sha256":row["command_sha256"],"result":row["result"],
                "exit_code":row["exit_code"],"stdout_sha256":row["stdout_sha256"],
                "stderr_sha256":row["stderr_sha256"],"violation_refs":[],
                "execution_receipt_ref":row["receipt_ref"]})
    if not commands or len(runs)!=1 or len(trees)!=1:
        fail("BASELINE_BINDING")
    run_ref=f"https://github.com/{REPO}/actions/runs/{next(iter(runs))}"
    return {"schema_version":"PG06_UNCHANGED_TARGET_BASELINE_OBSERVATION_CANDIDATE_V1",
            "target_repo":REPO,"base_head_sha":target["base_head_sha"],
            "observation_ref":run_ref,"execution_environment_ref":run_ref,
            "unchanged_target_claim":True,"command_results":commands}


def packet_with_observations(packet, lots, pg05_source, verified):
    """Keep the original CP3.7 evidence_inputs bytes and plan target intact.

    Only fill absent C4 observations from authenticated pre-intake commands;
    never manufacture C1-C3 inputs, rebind a planning SHA, overwrite a
    supplied observation, or turn partial evidence into functional authority.
    """
    from copy import deepcopy
    data=packet.get("producer_inputs",{}).get("PG-06")
    keys={"pg05_exit","pg01_currentness_binding","toolchain_catalog",
          "environment_observations","a7_material_front_coverage",
          "solution_reversibility_plans"}
    if (not verified or not isinstance(data,dict) or set(data)!=keys
            or not isinstance(pg05_source,dict)
            or pg05_source.get("pg05_exit")!=data["pg05_exit"]):
        return packet
    try:
        observed=observations_from_receipts(data["pg05_exit"],lots,verified)
    except (ValueError,KeyError,TypeError):
        return packet
    derived=deepcopy(packet)
    derived["producer_inputs"]["PG-06"]["baseline_observations"]=observed
    return derived


def candidate_receipt_match(candidate, lot, receipts):
    """Corroborate a C4 candidate for this solution with actual observations.
    Never edit pinned candidate flags or imply currentness/PG06 admission.
    """
    if not isinstance(candidate,dict) or candidate.get("target_binding",{}).get("repo_full_name")!=REPO:
        return False
    rows=lot_receipts(lot,receipts)
    if len(rows)!=2 or {r["kind"] for r in rows}!={"BUILD","LINT"}:
        return False
    reports=[r for r in candidate.get("command_reports",[])
             if r.get("solution_id")==lot["id"]]
    if len(reports)!=2 or {r.get("kind") for r in reports}!={"BUILD","LINT"}:
        return False
    for row in rows:
        report=next(r for r in reports if r["kind"]==row["kind"])
        if (candidate["target_binding"].get("base_head_sha")!=row["head_sha"]
                or report.get("command_sha256")!=row["command_sha256"]
                or report.get("reported_result")!=row["result"]
                or report.get("exit_code")!=row["exit_code"]
                or report.get("stdout_sha256")!=row["stdout_sha256"]
                or report.get("stderr_sha256")!=row["stderr_sha256"]
                or report.get("execution_receipt_ref")!=row["receipt_ref"]):
            return False
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--capture",choices=tuple(COMMANDS),required=True)
    parser.add_argument("command",nargs=argparse.REMAINDER)
    args=parser.parse_args()
    argv=args.command[1:] if args.command[:1]==["--"] else args.command
    if not argv:
        parser.error("original command required")
    rc=capture(args.capture,argv)
    return rc if rc>=0 else 128-rc


if __name__=="__main__":
    raise SystemExit(main())
