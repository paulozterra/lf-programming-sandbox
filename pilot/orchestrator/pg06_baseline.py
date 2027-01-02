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
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

# CHG-1213 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pilot.orchestrator.pg37_evidence import canonical, digest
from pilot.train_handoff import REPO, main_ci_gate_config, main_ci_run
from pilot.config import project_config

BACKEND_AREA="BACKEND"
FRONTEND_AREA="FRONTEND"
BACKEND_JOB=BACKEND_AREA.lower()
FRONTEND_JOB=FRONTEND_AREA.lower()
# CHG-1148: this evidence is of this repository's own CI, whichever project is active.
ROUTE_PROJECT=project_config.LEGACY_COMMANDS_PROJECT
BACKEND_COMPONENT=project_config.area_component(BACKEND_AREA,"maven",ROUTE_PROJECT)
FRONTEND_COMPONENT=project_config.area_component(FRONTEND_AREA,"npm",ROUTE_PROJECT)
BACKEND_ROOT=BACKEND_COMPONENT["root"]
FRONTEND_ROOT=FRONTEND_COMPONENT["root"]
# Public product source only; no private metadata, worker/exams or provider
# operations. The component roots come from the existing project policy.
PUBLIC_PREFIXES=tuple(sorted({BACKEND_ROOT+"/",FRONTEND_ROOT+"/",
    *project_config.area_project_roots(BACKEND_AREA,ROUTE_PROJECT),
    *project_config.area_project_roots(FRONTEND_AREA,ROUTE_PROJECT),
    "db/","contracts/","infra/","docker/",".github/workflows/"}))

def public_path(name):
    return (isinstance(name,str) and re.fullmatch(r"[A-Za-z0-9_./-]+",name)
            and ".." not in Path(name).parts and not Path(name).is_absolute()
            and any(name.startswith(prefix) for prefix in PUBLIC_PREFIXES))

SCHEMA = "LF_PG06_CI_COMMAND_RECEIPT_V1"
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
# Exact existing CI steps, not a new list of executable acceptance commands.
# Deliberately exclude shadow checks whose runner may mask a failure.
COMMANDS = {
    "time-service-lint": ("backend", route_identity.REQUIRED_PR_CHECKS[0],
        "STD-BE-05 Spotless/Palantir (required for time-service)", ".",
        ["mvn", "-U", "-B", "-q", "-f", BACKEND_COMPONENT["build_file"], "spotless:check"]),
    "time-service-build": ("backend", route_identity.REQUIRED_PR_CHECKS[0],
        "Compile and run staged reminders visible tests (no model)", ".",
        ["mvn", "-U", "-B", "-q", "-f", BACKEND_COMPONENT["build_file"], "test"]),
    "next-lint": (FRONTEND_JOB, f"{FRONTEND_JOB} (lint, tipos, build)",
        "Run python3 ../standards/tools/stack_checks.py run --set nextjs --check-id next-lint", FRONTEND_ROOT,
        ["python3", "../standards/tools/stack_checks.py", "run", "--set", "nextjs", "--check-id", "next-lint"]),
    "next-build": (FRONTEND_JOB, f"{FRONTEND_JOB} (lint, tipos, build)",
        "Run python3 ../standards/tools/stack_checks.py run --set nextjs --check-id next-build", FRONTEND_ROOT,
        ["python3", "../standards/tools/stack_checks.py", "run", "--set", "nextjs", "--check-id", "next-build"]),
}
FIELDS = {"schema_version", "repository", "event", "ref", "workflow_ref",
          "workflow_sha", "run_id", "run_attempt", "job", "head_sha", "tree_sha",
          "head_after", "tree_after", "tracked_clean_before", "tracked_clean_after",
          "command_id", "argv", "cwd", "command_sha256", "exit_code",
          "stdout_sha256", "stderr_sha256", "environment", "started_at",
          "finished_at", "production_authority", "workflow_blob_sha", "capture_blob_sha"}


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


def run_once(argv, **kwargs):
    """Return the original command's exit/signal without retrying."""
    try:
        return subprocess.run(argv, **kwargs).returncode
    except FileNotFoundError:
        return 127
    except PermissionError:
        return 126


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
        return run_once(argv)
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
                    "workflow_blob_sha": git(root,"rev-parse",before[0]+":.github/workflows/ci.yml"),
                    "capture_blob_sha": git(root,"rev-parse",before[0]+":pilot/orchestrator/pg06_baseline.py"),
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
        return run_once(argv)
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
            return run_once(argv)
        with stdout, stderr:
            identity["started_at"] = now()
            # Do not retry a command that actually ran.
            rc = run_once(argv, stdout=stdout, stderr=stderr)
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


def exact_receipt(row, *, command_id, run, job, step, sha, tree, cutoff, workflow_blob, capture_blob):
    job_id, job_name, step_name, cwd, argv = COMMANDS[command_id]
    if (not isinstance(row, dict) or set(row) != FIELDS
            or row["schema_version"] != SCHEMA or row["production_authority"] is not False
            or row["repository"] != REPO or row["ref"] != "refs/heads/main"
            or row["event"] != run["event"]
            or row["workflow_ref"] != REPO+"/.github/workflows/ci.yml@refs/heads/main"
            or row["workflow_sha"] != sha or row["head_sha"] != sha or row["head_after"] != sha
            or row["workflow_blob_sha"] != workflow_blob or row["capture_blob_sha"] != capture_blob
            or row["tree_sha"] != tree or row["tree_after"] != tree
            or row["tracked_clean_before"] is not True or row["tracked_clean_after"] is not True
            or type(row["run_id"]) is not int or row["run_id"] != run["id"]
            or type(row["run_attempt"]) is not int or row["run_attempt"] != run["run_attempt"]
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
    if not (stamp(run.get("run_started_at") or run["created_at"]) <= stamp(job["started_at"]) <= stamp(step["started_at"])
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


def merge_readback(root, sha, api, *, branch_pattern=None):
    """Read platform merge identity; never call an admission/dispatch function."""
    from pilot.train_handoff import verify_merge
    if not isinstance(sha, str) or not SHA40.fullmatch(sha):
        fail("SHA_INVALID")
    match = re.fullmatch(route_identity.MERGE_SUBJECT_PATTERN,
                         git(root, "show", "-s", "--format=%s", sha))
    if not match:
        fail("MERGE_PROVENANCE")
    number = int(match.group(1))
    pr, commit = api(f"pulls/{number}"), api("commits/"+sha)
    branch = verify_merge(pr, commit, number, sha, first_parent=False)
    parents = git(root, "show", "-s", "--format=%P", sha).split()
    if (parents != [row.get("sha") for row in commit["parents"]]
            or branch_pattern is not None and not re.fullmatch(branch_pattern,branch)):
        fail("MERGE_PROVENANCE")
    return {"sha":sha,"parents":parents,"branch":branch,"pr_number":number,
            "merged_at":pr["merged_at"]}


def _inventory(api, route, key):
    obj=api(route)
    rows=obj[key]
    if (not isinstance(rows,list) or type(obj["total_count"]) is not int
            or obj["total_count"] != len(rows) or len(rows)>100
            or any(not isinstance(r,dict) for r in rows)
            or len({r.get("id") for r in rows}) != len(rows)):
        fail("INVENTORY_INCOMPLETE")
    return rows


def _exact_main(row, sha, config):
    class OneRun:
        def call(self, method, path):
            if method != "GET": fail("READ_ONLY")
            return {"workflow_runs":[row],"total_count":1}
    return (main_ci_run(OneRun(),sha,config) is not None
            and type(row.get("id")) is int and row["id"] > 0
            and row.get("head_repository",{}).get("full_name")==REPO
            and type(row.get("repository",{}).get("id")) is int)


def _attempt(root, sha, tree, workflow, workflow_blob, capture_blob,
             selected, number, cutoff, config, api, archive_reader, artifacts):
    from pilot.orchestrator.native_verified_integration import extract_exact_zip
    from pilot.orchestrator.request_finalize import decode
    run_id=selected["id"]
    run=api(f"actions/runs/{run_id}/attempts/{number}")
    if (not _exact_main(run,sha,config) or run["id"]!=run_id
            or run["run_attempt"]!=number
            or stamp(run["created_at"])!=stamp(selected["created_at"])):
        fail("RUN_UNTRUSTED")
    if number>1 and not run.get("run_started_at"):
        fail("ATTEMPT_TIME_UNAVAILABLE")
    if stamp(run.get("run_started_at") or run["created_at"]) >= cutoff:
        return None
    report={"run_id":run_id,"run_attempt":number,"run_conclusion":run.get("conclusion"),
            "command_status":{},"verified":[]}
    if run.get("status")!="completed":
        report["status"]="ATTEMPT_NOT_COMPLETED"
        return report
    jobs=_inventory(api,f"actions/runs/{run_id}/attempts/{number}/jobs?per_page=100","jobs")
    # GitHub's rerun-failed-jobs may not repeat successful jobs. This does not
    # authorize mixing those previous receipts into the new attempt.
    for ident,(job_key,job_name,step_name,relative,argv) in COMMANDS.items():
        try:
            if ("--capture "+ident+" -- "+" ".join(argv) not in workflow
                    or "name: pg06-baseline-"+ident+"-a" not in workflow):
                fail("COMMAND_INCOMPATIBLE")
            matches=[a for a in artifacts if a.get("name")==f"pg06-baseline-{ident}-a{number}"]
            if not matches:
                fail("ARTIFACT_ABSENT")
            if len(matches)!=1:
                fail("ARTIFACT_DUPLICATE")
            a=matches[0]
            if a.get("expired") is True:
                fail("ARTIFACT_EXPIRED")
            if (a.get("expired") is not False or type(a.get("id")) is not int
                    or a.get("workflow_run",{}).get("id")!=run_id
                    or a.get("workflow_run",{}).get("head_sha")!=sha
                    or a.get("workflow_run",{}).get("head_branch")!="main"
                    or a.get("workflow_run",{}).get("repository_id")!=run["repository"]["id"]
                    or a.get("workflow_run",{}).get("head_repository_id")!=run["repository"]["id"]
                    or not isinstance(a.get("digest"),str)
                    or not re.fullmatch(r"sha256:[a-f0-9]{64}",a["digest"])):
                fail("ARTIFACT_UNTRUSTED")
            if not stamp(run["created_at"]) <= stamp(a["created_at"]) < cutoff:
                fail("ARTIFACT_LATE_OR_STALE")
            candidates=[j for j in jobs if j.get("name")==job_name]
            if len(candidates)!=1:
                fail("JOB_UNTRUSTED")
            job=candidates[0]
            steps=[s for s in job.get("steps",[]) if s.get("name")==step_name]
            upload=[s for s in job.get("steps",[]) if s.get("name")=="Publish PG06 baseline "+ident]
            if (len(steps)!=1 or len(upload)!=1 or job.get("run_id")!=run_id
                    or job.get("run_attempt")!=number or job.get("status")!="completed"
                    or job.get("head_sha")!=sha or upload[0].get("conclusion")!="success"
                    or not stamp(steps[0]["completed_at"]) <= stamp(a["created_at"]) <= stamp(job["completed_at"])):
                fail("STEP_UNTRUSTED")
            if not (stamp(upload[0]["started_at"]) <= stamp(a["created_at"])
                    <= stamp(upload[0]["completed_at"]) < cutoff):
                fail("ARTIFACT_UPLOAD_TIME_UNRESOLVED")
            archive=archive_reader(f"actions/artifacts/{a['id']}/zip")
            if "sha256:"+hashlib.sha256(archive).hexdigest()!=a["digest"]:
                fail("ARTIFACT_DIGEST_MISMATCH")
            raw=extract_exact_zip(archive,ident+".json",32_000)
            row=exact_receipt(decode(raw),command_id=ident,run=run,job=job,step=steps[0],
                sha=sha,tree=tree,cutoff=cutoff,workflow_blob=workflow_blob,capture_blob=capture_blob)
            report["verified"].append({"receipt":row,"artifact_id":a["id"],"artifact_digest":a["digest"],
                "job_id":job["id"],"receipt_ref":f"https://github.com/{REPO}/actions/runs/{run_id}/artifacts/{a['id']}"})
            report["command_status"][ident]="PASS" if row["exit_code"]==0 else "FAIL"
        except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
            code=str(exc)
            report["command_status"][ident]=(code if re.fullmatch(r"F1C_BASELINE_[A-Z_]+",code)
                                               else "F1C_BASELINE_READBACK_UNRESOLVED")
    report["status"]="RECEIPTS_READ_BACK" if report["verified"] else "NO_VERIFIED_RECEIPTS"
    return report


def readback_exact(root,sha,cutoff,*,api,archive_reader,initial_only=False):
    """Historical, bounded inventory of exact-main CI attempts before a cutoff.

    Selection is the first run/attempt, never an advantageous later result.
    Other attempts remain distinct observations. No write/dispatch API calls.
    Hashes are captured stream digests, not independent stream signatures.
    """
    if not isinstance(sha,str) or not SHA40.fullmatch(sha):
        fail("SHA_INVALID")
    limit=stamp(cutoff)
    tree=git(root,"rev-parse",sha+"^{tree}")
    result={"head_sha":sha,"tree_sha":tree,"cutoff":cutoff,"attempts":[],
            "selected":None,"handoff_acceptance":"NOT_ATTESTED"}
    try:
        workflow=git(root,"show",sha+":.github/workflows/ci.yml")
        workflow_blob=git(root,"rev-parse",sha+":.github/workflows/ci.yml")
        capture_blob=git(root,"rev-parse",sha+":pilot/orchestrator/pg06_baseline.py")
    except subprocess.CalledProcessError:
        return dict(result,status="INSTRUMENTATION_ABSENT")
    if "pg06-baseline-" not in workflow:
        return dict(result,status="INSTRUMENTATION_ABSENT")
    config=main_ci_gate_config()
    rows=_inventory(api,"actions/workflows/ci.yml/runs?head_sha="+sha+"&per_page=100","workflow_runs")
    eligible=sorted((r for r in rows if _exact_main(r,sha,config)
                   and stamp(r["created_at"])<limit),key=lambda r:(stamp(r["created_at"]),r["id"]))
    if not eligible:
        return dict(result,status="EXACT_CI_ABSENT")
    if initial_only:
        eligible=eligible[:1]
    for chosen in eligible:
        if not 1<=chosen["run_attempt"]<=100:
            fail("ATTEMPT_HISTORY_INCOMPLETE")
        run_id=chosen["id"]
        try:
            artifacts=_inventory(api,f"actions/runs/{run_id}/artifacts?per_page=100","artifacts")
        except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
            result["attempts"].append({"run_id":run_id,"run_attempt":1,"status":"ARTIFACT_INVENTORY_UNRESOLVED","verified":[]})
            continue
        for n in range(1,2 if initial_only else chosen["run_attempt"]+1):
            try:
                row=_attempt(root,sha,tree,workflow,workflow_blob,capture_blob,chosen,n,limit,
                             config,api,archive_reader,artifacts)
                if row is not None:
                    result["attempts"].append(row)
            except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                result["attempts"].append({"run_id":run_id,"run_attempt":n,
                    "status":"ATTEMPT_UNRESOLVED","verified":[]})
    if result["attempts"]:
        first=result["attempts"][0]
        result["selected"]={"run_id":first["run_id"],"run_attempt":first["run_attempt"]}
    return dict(result,status=("RECEIPTS_READ_BACK" if any(a["verified"] for a in result["attempts"])
                               else "NO_VERIFIED_RECEIPTS"))


def selected_receipts(inventory):
    if not inventory or inventory.get("selected") is None:
        return []
    selected=inventory["selected"]
    return next((a["verified"] for a in inventory["attempts"]
                 if a["run_id"]==selected["run_id"] and a["run_attempt"]==selected["run_attempt"]),[])


def s0_inventory(root,sha,intake,*,api,archive_reader,initial_only=False):
    if not SHA40.fullmatch(sha) or not SHA40.fullmatch(intake):
        fail("SHA_INVALID")
    if git(root,"rev-parse",intake+"^1")!=sha:
        fail("INTAKE_PREDECESSOR_MISMATCH")
    # For exercises predating the instrumented workflow, never demand an API
    # receipt merely to conclude that no command receipt can exist.
    try:
        git(root,"cat-file","-e",sha+":pilot/orchestrator/pg06_baseline.py")
    except subprocess.CalledProcessError:
        return {"head_sha":sha,"tree_sha":git(root,"rev-parse",sha+"^{tree}"),
                "status":"INSTRUMENTATION_ABSENT","attempts":[],"selected":None,
                "handoff_acceptance":"NOT_ATTESTED"}
    merge=merge_readback(root,intake,api,branch_pattern=r"lf/request/req-[1-9][0-9]*")
    if merge["parents"][0]!=sha:
        fail("INTAKE_PROVENANCE")
    return readback_exact(root,sha,merge["merged_at"],api=api,archive_reader=archive_reader,
                          initial_only=initial_only)


def readback(root,sha,intake,*,api,archive_reader):
    """Compatibility projection of the original first attempt, strict on corruption."""
    inv=s0_inventory(root,sha,intake,api=api,archive_reader=archive_reader,initial_only=True)
    for attempt in inv["attempts"]:
        for code in attempt.get("command_status",{}).values():
            if code not in ("PASS","FAIL","F1C_BASELINE_ARTIFACT_ABSENT"):
                raise ValueError(code)
        if attempt["status"].endswith("UNRESOLVED"):
            fail("ATTEMPT_UNRESOLVED")
    return selected_receipts(inv)


def actions_archive(path):
    if not re.fullmatch(r"actions/artifacts/[1-9][0-9]*/zip",path):
        fail("ARCHIVE_PATH_INVALID")
    from pilot.orchestrator.native_verified_integration import gh_api
    return gh_api("repos/"+REPO+"/"+path)


# Evidence-only composition: the existing lots.json field is the sole
# transport. All packet payloads remain CP37_EVIDENCE_INPUTS_V1 objects.
def read_json(root, rev, path, *, optional=False):
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    raw=tree_blob(root,rev,path,optional=optional)
    return None if raw is None else decode(raw)


def first_parent(root, rev):
    if git(root,"rev-parse","--is-shallow-repository")!="false":
        fail("HISTORY_SHALLOW")
    return git(root,"rev-list","--first-parent",rev).splitlines()


def t7_run_cutoff(root,run_id,attempt,sha,intake,api):
    if type(run_id) is not int or run_id<1 or type(attempt) is not int or attempt<1:
        fail("T7_RUN_ID")
    run=api(f"actions/runs/{run_id}/attempts/{attempt}")
    history=first_parent(root,sha)
    if (run.get("id")!=run_id or run.get("run_attempt")!=attempt
            or run.get("repository",{}).get("full_name")!=REPO
            or run.get("head_repository",{}).get("full_name")!=REPO
            or run.get("head_branch")!="main"
            or (run.get("path") or "").split("@")[0]!=".github/workflows/t7-request.yml"
            or run.get("event") not in ("push","workflow_dispatch","schedule")
            or intake not in history or run.get("head_sha") not in history[:history.index(intake)+1]):
        fail("T7_RUN_UNTRUSTED")
    cutoff=run.get("run_started_at")
    if stamp(cutoff)<stamp(run["created_at"]):
        fail("T7_RUN_TIME")
    return cutoff


def plan_capture(root,request,sha,*,api,archive_reader,run_id,run_attempt):
    """Capture available observations before T7 seals the plan; no CI dispatch.
    The original T7 run start is a conservative, platform-timed cutoff.
    A later artifact can never be inserted by a replay of the same plan.
    """
    from pilot.orchestrator.intervention_report import _intake
    history=first_parent(root,sha)
    intake,s0,_=_intake(request,sha,history,root=root)
    if sha!=git(root,"rev-parse","HEAD"):
        fail("T7_CHECKOUT_MISMATCH")
    h=merge_readback(root,intake,api,branch_pattern=r"lf/request/"+re.escape(request))
    if h["parents"][0]!=s0:
        fail("INTAKE_PROVENANCE")
    cutoff=t7_run_cutoff(root,run_id,run_attempt,sha,intake,api)
    if stamp(h["merged_at"])>stamp(cutoff):
        fail("T7_RUN_BEFORE_INTAKE")
    def inventory(fn, head, limit):
        try:
            return fn()
        except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
            return {"head_sha":head,"tree_sha":git(root,"rev-parse",head+"^{tree}"),
                    "cutoff":limit,"status":"READBACK_UNRESOLVED","attempts":[],"selected":None,
                    "handoff_acceptance":"NOT_ATTESTED"}
    return {"s0":s0,"h":intake,"s1":sha,
            "s0_tree":git(root,"rev-parse",s0+"^{tree}"),
            "s1_tree":git(root,"rev-parse",sha+"^{tree}"),
            "handoff_acceptance":"NOT_ATTESTED",
            "t7_run_id":run_id,"t7_run_attempt":run_attempt,"s1_cutoff":cutoff,
            "s0_inventory":inventory(lambda:s0_inventory(root,s0,intake,api=api,archive_reader=archive_reader),s0,h["merged_at"]),
            "s1_inventory":inventory(lambda:readback_exact(root,sha,cutoff,api=api,archive_reader=archive_reader),sha,cutoff)}


def packet_shape(packet,lot,pg05=None):
    from pilot.orchestrator.pg37_evidence import STAGES
    if (not isinstance(packet,dict) or set(packet)!={"schema_version","lot_id","requirement_links","producer_inputs"}
            or packet["schema_version"]!="CP37_EVIDENCE_INPUTS_V1"
            or packet["lot_id"]!=lot["id"] or not isinstance(packet["requirement_links"],list)
            or not isinstance(packet["producer_inputs"],dict)
            or not set(packet["producer_inputs"])<=set(STAGES)):
        fail("PACKET_SHAPE_OR_OWNER")
    seen=set()
    for link in packet["requirement_links"]:
        if (not isinstance(link,dict) or set(link)!={"path","requirement_ids","evidence_ref"}
                or link["path"] not in lot["write_paths"] or link["path"] in seen
                or not isinstance(link["requirement_ids"],list) or not link["requirement_ids"]
                or len(set(link["requirement_ids"]))!=len(link["requirement_ids"])
                or not set(link["requirement_ids"])<=set(lot.get("requirement_ids",[]))
                or not isinstance(link["evidence_ref"],str) or not link["evidence_ref"]):
            fail("PACKET_REQUIREMENT_OWNER")
        seen.add(link["path"])
    data=packet["producer_inputs"].get("PG-06",{})
    allowed={"pg05_exit","pg01_currentness_binding","toolchain_catalog","environment_observations",
             "a7_material_front_coverage","solution_reversibility_plans","baseline_observations"}
    if (not isinstance(data,dict) or not set(data)<=allowed
            or (pg05 is not None and data.get("pg05_exit")!=pg05)):
        fail("PACKET_PG05_BINDING")
    return packet


def _solution_lots(lots,pg05):
    solutions=pg05["solutions"]
    by_id={s["solution_id"]:s for s in solutions}
    if len(by_id)!=len(solutions):
        fail("SOLUTION_DUPLICATE")
    owners={}
    for lot in lots:
        sid=lot["id"]
        if sid in owners:
            fail("LOT_DUPLICATE")
        if sid not in by_id:
            continue
        sol=by_id[sid]
        resources=sol["write_resources"]
        if (not resources or any(r.get("kind")!="REPO_PATH" for r in resources)
                or set(lot["write_paths"])!={r["identity"] for r in resources}|set(lot.get("affected_tests",[]))
                or lot.get("pg04_exit_sha256")!=pg05["source_hashes"]["pg04_exit"]
                or lot.get("pg05_c2_sha256")!=pg05["source_hashes"]["pg05_c2"]):
            fail("SOLUTION_LOT_SCOPE_DRIFT")
        owners[sid]=lot
    if set(owners)!=set(by_id):
        fail("SOLUTION_LOT_SET_DRIFT")
    return owners


def _a7_original(package):
    # A9 already carries the complete unprojected A7 output and its digest.
    # This is source-only simulated evidence, not a currentness receipt.
    snap=package["programming_context_snapshot"]
    a7=snap["material_front_coverage"]
    trace=[x["output_sha256"] for x in package["stage_trace"] if x["stage"]=="A7"]
    if (not isinstance(a7,dict) or trace!=[digest(a7)]
            or snap["source_snapshot_inputs"]["A7"]!=digest(a7)
            or a7.get("coverage_fingerprint_sha256")!=digest({
                k:v for k,v in a7.items() if k!="coverage_fingerprint_sha256"})):
        fail("A7_SOURCE_DRIFT")
    return a7


def project_original_packet(original, lot, pg05, context, lots):
    """Project immutable pre-target arguments into the existing packet.
    A source cannot contain its own Git SHA. Only derive missing target
    identity and observed tool versions from exact selected S1 receipts;
    never replace a supplied incompatible value or infer expected versions.
    """
    from copy import deepcopy
    packet_shape(original, lot)
    packet=deepcopy(original)
    data=packet["producer_inputs"].setdefault("PG-06", {})
    if "pg05_exit" in data:
        return packet_shape(packet,lot,pg05), "LEGACY_ORIGINAL"
    data["pg05_exit"]=pg05
    target=pg05["target_binding"]
    cat=data.get("toolchain_catalog")
    if isinstance(cat,dict):
        if cat.get("target_repo")!=target["repo_full_name"]:
            fail("CATALOG_TARGET_DRIFT")
        if "target_base_head_sha" in cat and cat["target_base_head_sha"]!=target["base_head_sha"]:
            fail("CATALOG_TARGET_DRIFT")
        cat.setdefault("target_base_head_sha",target["base_head_sha"])
        # Expected catalog versions remain original independent declarations.
        # Observe only exact command receipts for each covered solution/tool.
        if "environment_observations" not in data and context is not None:
            receipts=selected_receipts(context.get("s1_inventory"))
            observed=[]
            for tool in cat.get("requirements",[]):
                code=tool["tool_id"]
                scoped=[x for x in lots if x["id"] in tool["applies_to_solution_ids"]]
                command_ids={row["command_id"] for x in scoped for row in lot_receipts(x,receipts)}
                rows=[r for r in receipts if r["receipt"]["head_sha"]==target["base_head_sha"]
                      and r["receipt"]["command_id"] in command_ids
                      and code in r["receipt"]["environment"]["tool_versions"]]
                if (not scoped or set(x["id"] for x in scoped)!=set(tool["applies_to_solution_ids"])
                        or any(not any(row["command_id"] in {r["receipt"]["command_id"] for r in rows}
                                       for row in lot_receipts(x,receipts)) for x in scoped)):
                    continue
                versions={r["receipt"]["environment"]["tool_versions"][code].get("reported_version")
                          for r in rows if r["receipt"]["environment"]["tool_versions"][code].get("exit_code")==0}
                if len(versions)==1 and None not in versions and len(rows)>0 and all(
                        r["receipt"]["environment"]["tool_versions"][code].get("exit_code")==0
                        and r["receipt"]["environment"]["tool_versions"][code].get("reported_version") in versions
                        for r in rows):
                    observed.append({"tool_id":code,"reported_version":next(iter(versions)),
                                     "availability":"AVAILABLE","evidence_ref":rows[0]["receipt_ref"]})
            if observed:
                data["environment_observations"]={
                    "schema_version":"PG06_TOOLCHAIN_ENVIRONMENT_OBSERVATION_CANDIDATE_V1",
                    "environment_ref":receipts[0]["receipt_ref"],
                    "observed_target_repo":target["repo_full_name"],
                    "observed_base_head_sha":target["base_head_sha"],"observations":observed}
    return packet_shape(packet,lot,pg05), "ORIGINAL_ARGUMENTS_PROJECTION"


def compose_plan_inputs(root,request,document,package,fixture,pg01,pg05,*,a7_original=None,context=None,packet_source_sha=None):
    """Deterministic projection of actual source outputs; no invented refs.
    Existing legacy packets may be carried only from the original S1 tree.
    Unresolved upstream authorities remain explicitly unresolved.
    """
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    from pilot.orchestrator.plan_lots import digest as planning_digest
    sha=fixture["target_binding"]["base_head_sha"]
    # PG05-C1 adds source_attested=False to the input target. Compare
    # the original binding to that exact pinned projection, not a rewritten
    # PG05 exit or an equality that rejects every actual T7 projection.
    target=fixture["target_binding"]
    expected_target={**target,"source_attested":False}
    if (pg05.get("target_binding")!=expected_target
            or target.get("source_attested",False) is not False
            or target["repo_full_name"]!=REPO):
        fail("PLAN_TARGET_DRIFT")
    if document["producer_outputs_sha256"]["PG05_EXIT"]!=planning_digest(pg05):
        fail("PG05_SOURCE_DRIFT")
    a7=_a7_original(package)
    if a7_original is not None and a7_original!=a7:
        fail("A7_SOURCE_DRIFT")
    owners=_solution_lots(document["lots"],pg05)
    source_sha=packet_source_sha or sha
    packets,origins,missing={},{},{}
    for sid,lot in sorted(owners.items()):
        legacy=f"pilot/orchestrator/evidence_inputs/{request}/{sid}.json"
        raw=tree_blob(root,source_sha,legacy,optional=True)
        packet={"schema_version":"CP37_EVIDENCE_INPUTS_V1","lot_id":sid,
                "requirement_links":[],"producer_inputs":{"PG-06":{"pg05_exit":pg05}}}
        origins[sid]={"kind":"PG05_SOURCE_PROJECTION","source_sha":sha}
        if raw is not None:
            original=decode(raw)
            if raw != canonical(original)+b"\n":
                fail("PACKET_NONCANONICAL")
            packet,kind=project_original_packet(original,lot,pg05,context,document["lots"])
            origins[sid]={"kind":kind,"source_sha":source_sha,"path":legacy,
                          "blob_sha":git(root,"rev-parse",source_sha+":"+legacy),
                          "sha256":hashlib.sha256(raw).hexdigest()}
        packets[sid]=packet
        data=packet["producer_inputs"].get("PG-06",{})
        required=("pg01_currentness_binding","toolchain_catalog","environment_observations",
                  "a7_material_front_coverage","solution_reversibility_plans")
        missing[sid]=[name for name in required if name not in data]
        # The existing intake explicitly has no authority, even if a
        # source packet contains syntactically valid C1/C3 arguments.
        missing[sid].append("PG01_CURRENTNESS_AUTHORITY_UNAVAILABLE")
        if not a7.get("currentness_refs"):
            missing[sid].append("A7_CURRENTNESS_UNAVAILABLE")
        if context is None or not selected_receipts(context.get("s1_inventory")):
            missing[sid].append("S1_COMMAND_RECEIPTS_UNAVAILABLE")
    return {"pg05_exit":pg05,"pg01_intake":pg01,"production_authority":False,
            "currentness_binding_status":"PG01_CURRENTNESS_AUTHORITY_UNAVAILABLE",
            "a7_original":a7,"a7_sha256":digest(a7),
            "analysis_sha256":document["analysis_sha256"],"atomized_inputs_sha256":document["atomized_inputs_sha256"],
            "request_id":request,"s1":sha,"snapshot_context":context,"packet_source_sha":source_sha,
            "packets":packets,"packet_origins":origins,"missing_by_lot":missing,
            "unmapped_lots":sorted(lot["id"] for lot in document["lots"] if lot["id"] not in owners)}


def _plan_docs(root,request,rev):
    from pilot.orchestrator.chain_contract import validate_plan
    from pilot.orchestrator.intake import validate,canonical as intake_canonical
    from pilot.audit.historical_evidence import tree_blob
    prefix=f"{project_config.repo_storage()['requests_root']}/{request}/"
    names=(prefix+"chain_plan.json",f"{project_config.repo_storage()['chain_plans_root']}/{request}.json")
    plans=[(path,read_json(root,rev,path,optional=True)) for path in names]
    plans=[(path,value) for path,value in plans if value is not None]
    if len(plans)!=1:
        fail("PLAN_LAYOUT_AMBIGUOUS")
    path,plan=plans[0]
    lots=read_json(root,rev,prefix+"lots.json")
    package=read_json(root,rev,prefix+"analysis.json")
    raw=tree_blob(root,rev,prefix+"request.md")
    _,request_sha=validate(package,raw)
    bindings=validate_plan(plan,lots,request)
    if (lots["request_id"]!=request or lots["request_sha256"]!=request_sha
            or lots["analysis_sha256"]!=hashlib.sha256(intake_canonical(package)).hexdigest()):
        fail("PLAN_ANALYSIS_DRIFT")
    return path,plan,lots,package,bindings


def _changes(root,start,end,*paths):
    return git(root,"log","--first-parent","--diff-merges=first-parent",
               "--format=%H",start+".."+end,"--",*paths).splitlines()


def _seal(root,request,boundary,api):
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.plan_retirement import verify_removed,verify_no_execution,tasks_for
    from pilot.orchestrator.request_lifecycle import verify_owner_label
    path,plan,lots,package,bindings=_plan_docs(root,request,boundary)
    prefix=f"{project_config.repo_storage()['requests_root']}/{request}/"
    history=first_parent(root,boundary)
    adds=[line for line in git(root,"log","--first-parent","--diff-merges=first-parent","--diff-filter=A",
             "--format=%H","--name-only",boundary,"--",path).splitlines() if SHA40.fullmatch(line)]
    if not adds or any(x not in history for x in adds):
        fail("PLAN_ORIGIN_UNRESOLVED")
    seal=adds[0]
    # A plan modification (including reverted bytes) is not a new seal.
    watched=(path,prefix+"lots.json",prefix+"analysis.json",prefix+"atomized_inputs.json",
             prefix+"reuse_assessment.json",prefix+"request.md")
    if _changes(root,seal,boundary,*watched):
        fail("PLAN_CHANGED_AFTER_SEAL")
    if api is None:
        fail("PLAN_PLATFORM_PROVENANCE_UNAVAILABLE")
    plan_merge=merge_readback(root,seal,api,
        branch_pattern=r"lf/generated-t7/[0-9a-f]{12}(?:-"+re.escape(request)+r")?")
    for name in (*watched,prefix+"state.json"):
        data=tree_blob(root,seal,name,optional=True)
        if data is not None and tree_blob(root,plan_merge["parents"][1],name,optional=True)!=data:
            fail("PLAN_MERGE_BYTES_DRIFT")
    state=read_json(root,seal,prefix+"state.json")
    from pilot.orchestrator.intake import canonical as intake_canonical
    if (state.get("stage")!="LOTS_PLANNED"
            or state.get("lots_sha256")!=hashlib.sha256(intake_canonical(lots)).hexdigest()):
        fail("PLAN_STATE_SEAL_DRIFT")
    # Reuse retirement's actual read-only proof for prior lifetimes.
    # Missing/ambiguous history fails closed; never choose another plan.
    for newer,older in zip(adds,adds[1:]):
        interval=[line for line in git(root,"log","--first-parent","--diff-merges=first-parent",
                     "--diff-filter=D","--format=%H","--name-only",older+".."+newer,"--",path).splitlines() if SHA40.fullmatch(line)]
        if len(interval)!=1:
            fail("PLAN_RETIREMENT_UNRESOLVED")
        deleted=interval[0]
        old_merge=merge_readback(root,older,api)
        retired=merge_readback(root,deleted,api)
        verify_owner_label(api,retired["pr_number"],REPO.split("/")[0],cutoff=stamp(retired["merged_at"]))
        old_plan=read_json(root,older,path)
        tasks=tasks_for(old_plan)
        before=set(git(root,"ls-tree","-r","--name-only",retired["parents"][0]).splitlines())
        after=set(git(root,"ls-tree","-r","--name-only",deleted).splitlines())
        if path not in before or path in after:
            fail("PLAN_RETIREMENT_UNRESOLVED")
        from pilot.orchestrator.plan_retirement import registration_paths
        registered=False
        for task in tasks:
            watched_task=registration_paths(request,task)
            touched=set(git(root,"log","--first-parent","--format=","--name-only",
                            older+"^.."+deleted+"^","--",*watched_task).splitlines())-{""}
            registered |= verify_removed(before,after,request,task,historical=touched)
            if _changes(root,older,deleted,f"pilot/native_proposals/{task}.json"):
                fail("PLAN_RETIREMENT_EXECUTED")
        # Read historical platform evidence rather than trusting commit time.
        verify_no_execution(api,tasks,old_merge["merged_at"],retired["merged_at"])
    return seal,plan_merge,plan,lots,package,bindings


def _historical_source_view(root,sha,dest):
    """Materialize only public source data required by the existing pure
    producer. No historical executable is imported, no checkout or network
    operation, no access to private exam/holdout paths. Temporary Git metadata
    points to the exact existing objects, not a new commit or registry.
    """
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    from pilot.config import project_config
    roots=tuple(r for kind,area in (("maven","BACKEND"),("npm","FRONTEND"))
                for r in project_config.area_component(area,kind)["source_roots"])
    registry="pilot/registry/implemented.json"
    config_paths=("pilot/config/active_project.json","pilot/config/projects/sandbox.json")
    # CHG-0795: the schema index of a sealed receipt reads the DATA migrations
    # and their rollbacks at the source commit (public SQL, like the source
    # roots). The code index never reads .sql, so a legacy replay is unchanged.
    migrations=project_config.area_component("DATA","maven").get("migrations_root") or ""
    data_roots=(migrations,migrations.rsplit("/",1)[0]+"/rollback") if migrations else ()
    paths=set(git(root,"ls-tree","-r","--name-only",sha,"--","analysis/fixtures",*roots,*data_roots,
                  registry,*config_paths).splitlines())
    # Index reads only public implementation roots. Registry references to
    # analysis packages are explicit; never read their templates or exams.
    ledger=decode(tree_blob(root,sha,registry))
    for row in ledger.get("entries",[]):
        slug=row.get("request")
        if isinstance(slug,str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}",slug):
            name=f"{project_config.repo_storage()['requests_root']}/{slug}/analysis.json"
            if git(root,"ls-tree","--name-only",sha,"--",name)==name:
                paths.add(name)
        for item in row.get("files",[]) or []:
            name=item.get("path")
            if (isinstance(name,str) and public_path(name)
                    and git(root,"ls-tree","--name-only",sha,"--",name)==name):
                paths.add(name)
    if len(paths)>10000:
        fail("SOURCE_VIEW_TOO_LARGE")
    total=0
    for name in sorted(paths):
        data=tree_blob(root,sha,name)
        total+=len(data)
        if total>100_000_000:
            fail("SOURCE_VIEW_TOO_LARGE")
        target=dest/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
    # No checkout and no new history. Git metadata is needed by the original
    # source identity/registry checks; point to the existing objects read-only.
    subprocess.run(["git","init","-q",str(dest)],check=True,capture_output=True)
    objects=git(root,"rev-parse","--path-format=absolute","--git-path","objects")
    alternate=dest/".git/objects/info/alternates"
    alternate.parent.mkdir(parents=True,exist_ok=True)
    alternate.write_text(objects+"\n",encoding="utf-8")
    for args in (("symbolic-ref","HEAD","refs/heads/main"),("update-ref","refs/heads/main",sha),
                 ("update-ref","refs/remotes/origin/main",sha),("remote","add","origin","https://github.com/"+REPO+".git")):
        subprocess.run(["git","-C",str(dest),*args],check=True,capture_output=True)
    return ledger


def _view_contracts(root,sha,dest):
    """CHG-1111: the versioned OpenAPI contracts of ``sha`` (public, like the
    source roots) in the historical view, for a receipt that recorded the
    other-screen service policy: T7 compared them. Older receipts never call it."""
    from pilot.audit.historical_evidence import tree_blob
    names=[n for n in git(root,"ls-tree","-r","--name-only",sha,"--","contracts").splitlines()
           if re.fullmatch(r"contracts/[A-Za-z0-9_.-]+\.openapi\.yaml",n)]
    for name in names:
        target=Path(dest)/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(tree_blob(root,sha,name))
    return names


def _view_migration_version(atomize):
    """CHG-0848: atomize._next_version counts the migrations of `root` and also
    of the code checkout running it (atomize.HERE.parents[1]). When T7 sealed
    a plan that checkout was main at source_sha; in a later replay it is the
    current main, which may already hold the migration the plan itself
    created (req-1095: V2 sealed, V3 replayed). During a replay only the
    historical view counts: it already holds every migration of source_sha's
    tree (replay_atomize), so the count is the one T7 saw. The producer
    (atomize.py) is not changed: it must stay byte-identical to source_sha."""
    def next_version(root):
        numbers = []
        for file in (Path(root) / atomize._migrations_root()).glob("V*__*.sql"):
            match = re.fullmatch(r"V([0-9]+)__[a-z0-9_]+\.sql", file.name)
            if match:
                numbers.append(int(match.group(1)))
        return max(numbers, default=0) + 1
    return next_version


def replay_atomize(root,source_sha,historical,package,request,ledger):
    """Atomize the sealed A9 package again inside the historical view of
    source_sha: the view gets source_sha's migrations and the existing write
    paths of the reuse ledger, and only the view counts for migration
    versions (CHG-0848)."""
    from pilot.orchestrator import atomize
    migrations=atomize._migrations_root()
    candidates=set(git(root,"ls-tree","-r","--name-only",source_sha,"--",migrations).splitlines())
    for row in (ledger or {}).get("obligations",[]):
        for name in row.get("write_paths",[]):
            if (not public_path(name)):
                fail("ATOM_SOURCE_PATH_UNRESOLVED")
            if git(root,"ls-tree","-r","--name-only",source_sha,"--",name)==name:
                candidates.add(name)
    for name in candidates:
        if Path(name).is_absolute() or ".." in Path(name).parts:
            fail("ATOM_SOURCE_PATH_UNRESOLVED")
        path=Path(historical)/name
        if not path.exists():
            path.parent.mkdir(parents=True,exist_ok=True)
            path.touch()
    original=atomize._next_version
    atomize._next_version=_view_migration_version(atomize)
    try:
        return atomize.atomize(package,Path(historical),source_sha,run=request,reuse_assessment=ledger)
    finally:
        atomize._next_version=original


def reproduce_sources(root,request,seal,source_sha,lots,package,*,source_root=None):
    """Replay pure pinned source projections only, never execute historical
    code or run a request/Worker. A9 sandbox data remains source-only.
    """
    from pilot.orchestrator import plan_lots,atomize
    from pilot.orchestrator.request_finalize import decode
    from pilot.orchestrator.intake import canonical as intake_canonical
    from pilot.orchestrator.reuse_assessment import assess,index
    from pilot.audit.historical_evidence import tree_blob
    from analysis.a9.package import build as build_a9
    from analysis.host.run_a1_a8_fixture import run_f3
    from analysis.host.run_a1_a9_fixture import make_rule_sources
    from analysis.host.request_catalog import resolve
    from analysis.host.fixture_readback_host import FixtureHost
    trusted=Path(__file__).resolve().parents[2] if source_root is None else Path(source_root)
    for name in ("analysis","pilot/lf_producers_pinned","pilot/orchestrator/plan_lots.py",
                 "pilot/orchestrator/atomize.py","pilot/orchestrator/atomize_rules_v1.json",
                 "pilot/orchestrator/frontend_routes.py","pilot/orchestrator/intake.py",
                 "pilot/orchestrator/reuse_assessment.py","pilot/orchestrator/schema_index.py",
                 "pilot/orchestrator/rule_fingerprint.py",
                 # CHG-1020: after reuse_assessment.py, so an older source (no
                 # such file) already stopped on that one with its typed code.
                 "pilot/orchestrator/content_equivalence.py","pilot/config",
                 # CHG-1111: the other-screen service policy compares with it.
                 "pilot/orchestrator/contract_ficha.py",
                 "sandbox/lf_contract_gate_test/programming_agent_four_stage/wave1_boundary_contracts"):
        if (git(root,"rev-parse",source_sha+":"+name)!=git(trusted,"rev-parse","HEAD:"+name)
                or git(trusted,"status","--porcelain","--untracked-files=all","--",name)):
            fail("HISTORICAL_PRODUCER_VERSION_UNAVAILABLE")
    prefix=f"{project_config.repo_storage()['requests_root']}/{request}/"
    raw=tree_blob(root,seal,prefix+"request.md")
    fixture=read_json(root,seal,prefix+"atomized_inputs.json")
    state=read_json(root,seal,prefix+"state.json")
    if (state.get("lots_sha256")!=hashlib.sha256(intake_canonical(lots)).hexdigest()
            or state.get("stage")!="LOTS_PLANNED"):
        fail("PLAN_STATE_SEAL_DRIFT")
    if (fixture["target_binding"]["base_head_sha"]!=source_sha
            or lots["atomized_inputs_sha256"]!=plan_lots.digest(fixture)):
        fail("ATOM_SOURCE_DRIFT")
    with tempfile.TemporaryDirectory(prefix="lf-pg06-readback-") as temp:
        historical=Path(temp)
        registry=_historical_source_view(root,source_sha,historical)
        _,fixture_dir=resolve(historical,raw)
        request_text=raw.decode("utf-8").strip()
        source=run_f3(fixtures=fixture_dir,request=request_text)
        source["rule_sources"]=make_rule_sources(fixture_dir,request=request_text)
        reuse=tree_blob(root,seal,prefix+"reuse_assessment.json",optional=True)
        ledger=decode(reuse) if reuse is not None else None
        # CHG-0788: a sealed open-finding policy is recomputed from git at its
        # own cutoff commit; without one (legacy) the replay is unchanged.
        policy=ledger.get("finding_policy") if isinstance(ledger,dict) else None
        if policy is not None:
            from pilot.orchestrator.reuse_assessment import (collect_findings,
                finding_areas,finding_policy)
            collected=collect_findings(root,policy["cutoff_commit"],request)
            if finding_policy(collected,{r["rule_code"] for r in package.get("applicable_rules",[])})[0]!=policy:
                fail("REUSE_SOURCE_REPLAY_DRIFT")
            source["finding_areas"]=finding_areas(collected)
        if build_a9(source,raw)!=package:
            fail("A9_SOURCE_REPLAY_DRIFT")
        if source["a7"]!=_a7_original(package):
            fail("A7_SOURCE_DRIFT")
        folder=project_config.storage_path("requests_root",request,root=historical)
        folder.mkdir(parents=True,exist_ok=True)
        if ledger is not None:
            original=FixtureHost(fixture_dir).read_all(request_text)
            # CHG-0795: the sealed schema index (version and base commit), as
            # with finding_policy; a legacy receipt has none and replays as before.
            schema=ledger.get("schema_index") if isinstance(ledger,dict) else None
            # CHG-0978: the receipt's rule-content policy; the registered
            # fingerprints are read from the registry or derived with git.
            content=ledger.get("rule_content") if isinstance(ledger,dict) else None
            if content is not None:
                from pilot.orchestrator import rule_fingerprint
                content={"policy":content,"current":rule_fingerprint.current(package),"git_root":root}
            # CHG-1111: a receipt that recorded the other-screen service policy
            # replays it on the same base tree; older receipts have none.
            foreign=ledger.get("foreign_service") if isinstance(ledger,dict) else None
            if foreign is not None:
                from pilot.orchestrator.reuse_assessment import ReuseBlocked,foreign_service_input
                _view_contracts(root,source_sha,historical)
                try:
                    foreign=foreign_service_input(historical,package,foreign)
                except ReuseBlocked:
                    fail("REUSE_SOURCE_REPLAY_DRIFT")
            # CHG-1328: the files a proposed correction opened are read again
            # from the audit reports the sealed finding policy pins (git blobs).
            scope=ledger.get("correction_scope") if isinstance(ledger,dict) else None
            if scope is not None:
                from pilot.orchestrator.reuse_assessment import correction_scope_input,correction_scope_valid
                if policy is None or not correction_scope_valid(scope):
                    fail("REUSE_SOURCE_REPLAY_DRIFT")
                scope=correction_scope_input(root,policy,scope)
            replay=assess(index(historical),package["requirements"],registry=registry,root=historical,
                          declared_dependencies=original["inventory.json"]["dependencies"],
                          **({"finding_policy":policy} if policy is not None else {}),
                          **({"schema_index":schema} if schema is not None else {}),
                          **({"rule_content":content} if content is not None else {}),
                          **({"foreign_service":foreign} if foreign is not None else {}),
                          **({"correction_scope":scope} if scope is not None else {}))
            # CHG-0954 (D15): a new request's receipt pins the technical
            # profile its analysis checked: it must be that very file at the
            # source commit. A legacy receipt has none and replays as before.
            pinned=ledger.get("technical_profile") if isinstance(ledger,dict) else None
            if pinned is not None:
                from pilot.orchestrator.reuse_assessment import _technical_profile_valid
                profile=(tree_blob(root,source_sha,pinned["path"],optional=True)
                         if _technical_profile_valid(pinned) else None)
                if profile is None or hashlib.sha256(profile).hexdigest()!=pinned["sha256"]:
                    fail("REUSE_SOURCE_REPLAY_DRIFT")
                replay={**replay,"technical_profile":pinned}
            # CHG-1112: a new request's receipt records the re-examination
            # policy (a constant); older receipts have none and replay as before.
            reexamine=ledger.get("reexamine_rewritten") if isinstance(ledger,dict) else None
            if reexamine is not None:
                from pilot.orchestrator.reuse_assessment import reexamine_valid
                if not reexamine_valid(reexamine):
                    fail("REUSE_SOURCE_REPLAY_DRIFT")
                replay={**replay,"reexamine_rewritten":dict(reexamine)}
            # CHG-1238: a new request with inherited audit defects records how
            # they are treated; older receipts have none and replay as before.
            inherited=ledger.get("inherited_defects") if isinstance(ledger,dict) else None
            if inherited is not None:
                from pilot.orchestrator import inherited_defects
                if (not inherited_defects.policy_valid(inherited)
                        or not inherited_defects.audit_defects(policy)):
                    fail("REUSE_SOURCE_REPLAY_DRIFT")
                replay={**replay,"inherited_defects":dict(inherited)}
            # CHG-1020: a receipt written in the ENFORCED mode replays its own
            # equivalence verdict (git only: delta, fingerprints and the
            # migrations' sha256 at its base commit); a drift stops here.
            equivalence=ledger.get("rule_equivalence") if isinstance(ledger,dict) else None
            if equivalence is not None:
                from pilot.orchestrator import content_equivalence
                from pilot.orchestrator.reuse_assessment import ReuseBlocked
                if not content_equivalence.policy_valid(equivalence):
                    fail("REUSE_SOURCE_REPLAY_DRIFT")
                try:
                    replay,_=content_equivalence.enforce(replay,package,registry,historical,
                                                         equivalence,ledger,git_root=root)
                except ReuseBlocked:
                    fail("REUSE_SOURCE_REPLAY_DRIFT")
            if replay!=ledger:
                fail("REUSE_SOURCE_REPLAY_DRIFT")
            (folder/"reuse_assessment.json").write_bytes(reuse)
        if replay_atomize(root,source_sha,historical,package,request,ledger)!=fixture:
            fail("ATOM_SOURCE_REPLAY_DRIFT")
        active=plan_lots._active_after_reuse(package,fixture,folder)
        virtual={a["atom_id"] for a in fixture["atoms"] if a.get("area") in ("CONTRATO","INFRA")}
        projected=({**fixture,"atoms":[{**a,"depends_on":[d for d in a["depends_on"] if d not in virtual]}
                      for a in fixture["atoms"] if a["atom_id"] not in virtual]} if virtual else fixture)
        rows=plan_lots._inputs(active,projected)
        outputs=plan_lots._source_chain(active,projected,rows,lots["request_sha256"],state)
    if any(lots["producer_outputs_sha256"].get(k)!=plan_lots.digest(v) for k,v in outputs.items()):
        fail("PG05_SOURCE_REPLAY_DRIFT")
    return fixture,state["pg01"],outputs["PG05_EXIT"],source["a7"]

def _verify_frozen(root,saved,sha,cutoff,api,archive_reader):
    """Read back only the original selected set, not a better later attempt.
    Original declarations survive expiration but no longer count as verified.
    """
    if not isinstance(saved,dict) or saved.get("head_sha")!=sha:
        fail("FROZEN_RECEIPTS_BINDING")
    actual=readback_exact(root,sha,cutoff,api=api,archive_reader=archive_reader)
    if saved.get("cutoff")!=cutoff and saved.get("status")!="INSTRUMENTATION_ABSENT":
        fail("FROZEN_RECEIPTS_CUTOFF")
    if saved.get("tree_sha")!=actual["tree_sha"]:
        fail("FROZEN_RECEIPTS_TREE")
    if saved.get("status")=="INSTRUMENTATION_ABSENT" and (
            saved.get("attempts") or saved.get("selected") is not None):
        fail("FROZEN_RECEIPTS_INCONSISTENT")
    original=selected_receipts(saved)
    live=selected_receipts(actual)
    # A changed or missing original observation never admits another result.
    matched=[r for r in original if r in live and saved.get("selected")==actual.get("selected")]
    all_live=[r for attempt in actual["attempts"] for r in attempt["verified"]]
    all_saved=[r for attempt in saved["attempts"] for r in attempt["verified"]]
    verified_attempt_rows=[r for r in all_saved if r in all_live]
    state=("VERIFIED_ORIGINAL" if original and original==live and len(matched)==len(original)
           else "ORIGINAL_RECEIPTS_UNRESOLVED" if original else "ORIGINAL_RECEIPTS_ABSENT")
    return {"status":state,"original":saved,"readback":actual,"selected_verified":matched,
            "verified_attempt_rows":verified_attempt_rows}


def historical_inputs(root,request,rev,*,lot_id=None,merge_sha=None,api=None,archive_reader=None,
                      source_replay=None):
    """One historical plan/packet version for CP3.7 and T0.
    No reliance on a current mutable packet, PR-controlled self-hash, or
    a later successful run. The function has no write or dispatch effects.
    """
    from pilot.orchestrator.intervention_report import _intake
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    history=first_parent(root,rev)
    if merge_sha is not None and merge_sha not in history:
        fail("LOT_MERGE_NOT_MAIN")
    boundary=git(root,"rev-parse",merge_sha+"^1") if merge_sha is not None else rev
    intake,s0,_=_intake(request,rev,history,root=root)
    seal,platform,plan,lots,package,bindings=_seal(root,request,boundary,api)
    if history.index(seal)>=history.index(intake):
        fail("PLAN_BEFORE_INTAKE")
    if lot_id is not None and lot_id not in bindings:
        fail("LOT_PLAN_OWNER")
    source=lots.get("pg06_source_inputs")
    embedded=isinstance(source,dict) and "packets" in source
    fixture_doc=read_json(root,seal,f"{project_config.repo_storage()['requests_root']}/{request}/atomized_inputs.json",optional=True)
    if not isinstance(fixture_doc,dict):
        fail("PLAN_TARGET_UNAVAILABLE")
    s1=fixture_doc["target_binding"]["base_head_sha"]
    if isinstance(source,dict) and (embedded or "s1" in source) and source.get("s1")!=s1:
        fail("S1_PLAN_PROVENANCE")
    if (s1 not in history or history.index(s1)<=history.index(seal)
            or history.index(s1)>history.index(intake)
            or platform["branch"].split("/")[-1][:12]!=s1[:12]
            or git(root,"merge-base",*platform["parents"])!=s1):
        fail("S1_PLAN_PROVENANCE")
    cutoff=platform["merged_at"]
    if merge_sha is not None:
        if _changes(root,seal,rev,f"{project_config.repo_storage()['requests_root']}/{request}/lots.json",
                    f"{project_config.repo_storage()['requests_root']}/{request}/chain_plan.json",
                    f"{project_config.repo_storage()['chain_plans_root']}/{request}.json"):
            fail("PLAN_CHANGED_AFTER_SEAL")
        integrated=merge_readback(root,merge_sha,api,branch_pattern=r"lf/native-integration/[a-z0-9_-]+")
        if stamp(integrated["merged_at"])<=stamp(cutoff):
            fail("PLAN_SEAL_TEMPORALITY")
        task=bindings[lot_id]["task_name"]
        from pilot.orchestrator.lot_recovery import parse
        policy=tree_blob(root,boundary,"pilot/orchestrator/lot_recovery.json",optional=True)
        allowed={task}
        if policy is not None:
            recovery=parse(policy).get((request,lot_id))
            if recovery is not None:
                if recovery["original_task"]!=task:
                    fail("SUCCESSOR_BINDING_DRIFT")
                allowed.add(recovery["successor_task"])
        if not any(re.fullmatch(r"lf/native-integration/"+re.escape(t)+r"-run-[1-9][0-9]*",integrated["branch"]) for t in allowed):
            fail("LOT_MERGE_OWNER")
        from pilot.orchestrator.chain_contract import attest_merge
        pr=api(f"pulls/{integrated['pr_number']}")
        changed=set(git(root,"diff","--name-only",integrated["parents"][0],merge_sha).splitlines())
        actual,_=attest_merge(merge_sha,pr,lots,bindings,changed)
        if actual!=lot_id:
            fail("LOT_MERGE_OWNER")
    context=source.get("snapshot_context") if isinstance(source,dict) else None
    result={"plan_sha":seal,"request_id":request,"s0":s0,"h":intake,"s1":s1,
            "s0_tree":git(root,"rev-parse",s0+"^{tree}"),"s1_tree":git(root,"rev-parse",s1+"^{tree}"),
            "seal_cutoff":cutoff,"lots":lots,"bindings":bindings,"analysis":package,
            "packets":{},"source":{},"s1_receipts":[],"capture_lot_ids":[],"missing_by_lot":{},
            "composition_status":"ORIGINAL_INPUTS_UNRESOLVED",
            "handoff_acceptance":"NOT_ATTESTED"}
    if context is not None:
        if (context.get("s0")!=s0 or context.get("h")!=intake or context.get("s1")!=s1
                or context.get("s0_tree")!=result["s0_tree"] or context.get("s1_tree")!=result["s1_tree"]):
            fail("SNAPSHOT_CONTEXT_DRIFT")
        h=merge_readback(root,intake,api,branch_pattern=r"lf/request/"+re.escape(request))
        t7_cutoff=t7_run_cutoff(root,context["t7_run_id"],context["t7_run_attempt"],s1,intake,api)
        if (t7_cutoff!=context["s1_cutoff"] or stamp(t7_cutoff)>=stamp(cutoff)
                or stamp(h["merged_at"])>stamp(t7_cutoff)):
            fail("S1_CUTOFF_UNRESOLVED")
        if archive_reader is not None:
            for name,sha,limit in (("s0",s0,h["merged_at"]),("s1",s1,t7_cutoff)):
                try:
                    result[name+"_readback"]=_verify_frozen(root,context[name+"_inventory"],sha,limit,api,archive_reader)
                except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                    result[name+"_readback"]={"status":"ORIGINAL_RECEIPTS_UNRESOLVED"}
            result["s1_receipts"]=result["s1_readback"].get("selected_verified",[])
    # Preserve command evidence even if reproducing original producer output
    # is not possible with the currently pinned implementation.
    try:
        fixture,pg01,pg05,a7=(source_replay or reproduce_sources)(root,request,seal,s1,lots,package)
        # Capture scope is verified independently of any packet. The original
        # source replay and solution-to-lot binding must both succeed.
        if (fixture["target_binding"]["base_head_sha"]!=s1
                or pg05.get("target_binding")!={**fixture["target_binding"],"source_attested":False}):
            fail("PLAN_TARGET_DRIFT")
        # CHG-1047: the solutions are the plan's before a context split.
        from pilot.orchestrator.lot_split import unsplit
        result["capture_lot_ids"]=sorted(_solution_lots(unsplit(lots)["lots"],pg05))
        # Detect additions, deletions and reversions even when no packet was
        # present in the sealed legacy plan. No retroactive backfill.
        for sid in bindings:
            path=f"pilot/orchestrator/evidence_inputs/{request}/{sid}.json"
            if _changes(root,seal,rev,path):
                fail("PACKET_LEGACY_DRIFT_OR_LATE")
        if isinstance(source,dict) and source.get("composition_status")=="ORIGINAL_INPUTS_UNRESOLVED":
            fail("PACKET_ORIGINAL_COMPOSITION_UNRESOLVED")
        source_revision=source.get("packet_source_sha",s1) if embedded else platform["parents"][0]
        if (source_revision not in history or history.index(source_revision)<=history.index(seal)
                or history.index(source_revision)>history.index(s1)):
            fail("PACKET_SOURCE_TIME_UNRESOLVED")
        if source_revision!=s1:
            origin=merge_readback(root,source_revision,api)
            if stamp(origin["merged_at"])>=stamp(cutoff):
                fail("PACKET_SOURCE_TIME_UNRESOLVED")
            from pilot.orchestrator.request_lifecycle import verify_owner_label
            verify_owner_label(api,origin["pr_number"],REPO.split("/")[0],cutoff=stamp(origin["merged_at"]))
        expected=compose_plan_inputs(root,request,lots,package,fixture,pg01,pg05,
                                     a7_original=a7,context=context,packet_source_sha=source_revision)
        if embedded and source!=expected:
            fail("PACKET_SOURCE_REPLAY_DRIFT")
        # Legacy is read only from the original S1 tree, never upgraded in
        # storage or filled with an archive discovered at evaluation time.
        if not embedded:
            expected["packets"]={sid:packet for sid,packet in expected["packets"].items()
                                 if expected["packet_origins"][sid]["kind"]=="LEGACY_ORIGINAL"}
        legacy_prefix=f"pilot/orchestrator/evidence_inputs/{request}/"
        for sid,packet in expected["packets"].items():
            path=legacy_prefix+sid+".json"
            old=tree_blob(root,source_revision,path,optional=True)
            frozen=tree_blob(root,seal,path,optional=True)
            latest=tree_blob(root,rev,path,optional=True)
            if old!=frozen or old!=latest or _changes(root,source_revision,rev,path):
                fail("PACKET_LEGACY_DRIFT_OR_LATE")
            if old is not None:
                from pilot.orchestrator.lot_split import unsplit as _unsplit
                solution_lots=_unsplit(lots)["lots"]
                projected,_=project_original_packet(decode(old),next(l for l in solution_lots if l["id"]==sid),
                                                    pg05,context,solution_lots)
                if projected!=packet:
                    fail("PACKET_LAYOUT_CONFLICT")
            if old is not None and source_revision!=s1 and tree_blob(root,origin["parents"][1],path,optional=True)!=old:
                fail("PACKET_SOURCE_MERGE_DRIFT")
        if lot_id is not None and lot_id not in expected["packets"]:
            fail("SEALED_PACKET_ABSENT")
        result.update(packets=expected["packets"],source=expected,
                      missing_by_lot=expected["missing_by_lot"],
                      composition_status="ORIGINAL_INPUTS_SOURCE_ONLY")
    except (ValueError,KeyError,TypeError,OSError,ImportError,subprocess.SubprocessError) as exc:
        result["composition_reason"]=(str(exc) if str(exc).startswith("F1C_BASELINE_")
                                      else "F1C_BASELINE_SOURCE_REPLAY_UNRESOLVED")
    return result


def historical_projection(binding,lot):
    """Only source-compatible candidate composition; never authority.
    Shared by report production and independent T0 readback.
    """
    packet=binding["packets"].get(lot["id"])
    receipts=binding.get("s1_receipts",[])
    summary={key:binding[key] for key in ("plan_sha","s0","h","s1","s0_tree","s1_tree","seal_cutoff","handoff_acceptance")}
    summary.update(composition_status=binding["composition_status"],
                   original_packet_sha256=digest(packet) if packet is not None else None,
                   derived_packet_sha256=None,
                   source_readback_status=binding.get("s1_readback",{}).get("status","NOT_ATTESTED"),
                   command_receipts=lot_receipts(lot,receipts) if (
                       lot["id"] in binding.get("capture_lot_ids",[]) and
                       any(l==lot for l in binding["lots"]["lots"])) else [],
                   missing=list(binding.get("missing_by_lot",{}).get(lot["id"],[])),
                   production_authority=False)
    if packet is None:
        if {r["kind"] for r in summary["command_receipts"]}!={"BUILD","LINT"}:
            summary["missing"].append("S1_COMMAND_COVERAGE_INCOMPLETE")
        summary["missing"].append(binding.get("composition_reason","SEALED_PACKET_ABSENT"))
        return None,summary
    data=packet.get("producer_inputs",{}).get("PG-06",{})
    original=binding["source"]["a7_original"]
    a7=data.get("a7_material_front_coverage",{})
    pg01=data.get("pg01_currentness_binding",{})
    # Genuine source-only input is not the same as authenticated authority.
    # A7/PG01 with empty original currentness or incompatible binding are
    # never made complete by a caller-supplied packet.
    if (not original.get("currentness_refs") or not isinstance(a7,dict)
            or a7.get("artifact_sha256")!=digest(original)
            or a7.get("currentness_refs")!=original.get("currentness_refs")
            or a7.get("source_refs")!=original.get("source_refs")
            or a7.get("material_fronts")!=original.get("material_fronts")):
        summary["missing"].append("A7_ORIGINAL_COMPATIBILITY_UNRESOLVED")
    if not isinstance(pg01,dict) or pg01.get("decision") not in ("CURRENT","CURRENT_REBOUND"):
        summary["missing"].append("PG01_BINDING_UNRESOLVED")
    else:
        snap=binding["analysis"].get("programming_context_snapshot",{})
        for key in ("context_sha256","snapshot_schema_digest_sha256","authority_fingerprint_sha256","source_snapshot_sha256"):
            expected=snap.get(key) if key!="context_sha256" else snap.get(key,digest(snap))
            if not expected or pg01.get(key)!=expected:
                summary["missing"].append("PG01_SNAPSHOT_BINDING_UNRESOLVED")
                break
        if pg01.get("pg01_decision_ref") not in original.get("currentness_refs",[]):
            summary["missing"].append("PG01_ORIGINAL_REFERENCE_UNRESOLVED")
    if binding["source"].get("packet_origins",{}).get(lot["id"],{}).get("kind") not in (
            "LEGACY_ORIGINAL","ORIGINAL_ARGUMENTS_PROJECTION"):
        summary["missing"].append("ORIGINAL_C1_C3_INPUTS_UNAVAILABLE")
    if not receipts:
        summary["missing"].append("S1_RECEIPTS_UNAVAILABLE")
    try:
        observed=observations_from_receipts(data["pg05_exit"],binding["lots"]["lots"],receipts)
        if "baseline_observations" in data and data["baseline_observations"]!=observed:
            fail("SUPPLIED_OBSERVATION_CONFLICT")
        # Environment versions must originate from the selected receipts,
        # not from the catalog expected version.
        for tool in data.get("environment_observations",{}).get("observations",[]):
            requirement=next(r for r in data["toolchain_catalog"]["requirements"] if r["tool_id"]==tool["tool_id"])
            scoped=[x for x in binding["lots"]["lots"] if x["id"] in requirement["applies_to_solution_ids"]]
            for solution in scoped:
                commands={row["command_id"] for row in lot_receipts(solution,receipts)}
                versions={r["receipt"]["environment"]["tool_versions"][tool["tool_id"]].get("reported_version")
                          for r in receipts if r["receipt"]["command_id"] in commands
                          and tool["tool_id"] in r["receipt"]["environment"]["tool_versions"]
                          and r["receipt"]["environment"]["tool_versions"][tool["tool_id"]].get("exit_code")==0}
                if versions!={tool["reported_version"]}:
                    fail("TOOLCHAIN_OBSERVATION_DRIFT")
            if not scoped:
                fail("TOOLCHAIN_OBSERVATION_DRIFT")
    except (ValueError,KeyError,TypeError,AttributeError,StopIteration) as exc:
        summary["missing"].append(str(exc) if str(exc).startswith("F1C_BASELINE_") else "BASELINE_INPUTS_UNRESOLVED")
    # PG01 authority remains unattested, including in compatible offline
    # composition. This diagnostic is never removed from the report.
    blockers=[x for x in summary["missing"] if x!="PG01_CURRENTNESS_AUTHORITY_UNAVAILABLE"]
    if blockers:
        return None,summary
    effective=packet_with_observations(packet,binding["lots"]["lots"],binding["source"],receipts)
    if "baseline_observations" not in effective["producer_inputs"]["PG-06"]:
        summary["missing"].append("C4_OBSERVATIONS_UNRESOLVED")
        return None,summary
    summary["derived_packet_sha256"]=digest(effective)
    summary["composition_status"]="COMPATIBLE_SOURCE_ONLY_CANDIDATE"
    return effective,summary


def lot_receipts(lot, verified):
    """Map only exact component-owned lots; no invented BUILD/LINT for DATA,
    contract-only, mixed infra or legacy backend scope.
    """
    paths=lot["write_paths"]
    if (lot["area"]=="BACKEND" and paths
            and all(p.startswith(BACKEND_ROOT+"/") for p in paths)):
        mapping={"time-service-build":"BUILD","time-service-lint":"LINT"}
    elif (lot["area"]=="FRONTEND" and paths
            and all(p.startswith(FRONTEND_ROOT+"/") for p in paths)):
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
             "coverage":item["receipt"]["argv"],
             "violation_refs_status":"NOT_EXTRACTED_NOT_ZERO" if item["receipt"]["exit_code"] else "NOT_EXTRACTED",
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
            runs.add((row["run_id"],row["run_attempt"]))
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
    run_id,attempt=next(iter(runs))
    run_ref=f"https://github.com/{REPO}/actions/runs/{run_id}/attempts/{attempt}"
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
    parser.add_argument("--cwd",choices=(".",FRONTEND_ROOT),required=True)
    parser.add_argument("--capture",choices=tuple(COMMANDS),required=True)
    parser.add_argument("command",nargs=argparse.REMAINDER)
    args=parser.parse_args()
    argv=args.command[1:] if args.command[:1]==["--"] else args.command
    _, _, _, relative, expected = COMMANDS[args.capture]
    root = Path(os.environ.get("GITHUB_WORKSPACE", Path(__file__).resolve().parents[2])).resolve()
    target = root / relative
    if (args.cwd != relative or argv != expected or Path.cwd().resolve() != root
            or root != Path(__file__).resolve().parents[2]
            or target.resolve() != target or not target.is_dir()):
        parser.error("fixed command and checkout cwd required")
    os.chdir(target)
    if "PWD" in os.environ:
        os.environ["PWD"] = str(target)
    rc=capture(args.capture,argv)
    if rc < 0:
        signum = -rc
        if signum not in (signal.SIGKILL, signal.SIGSTOP):
            signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
    return rc


if __name__=="__main__":
    raise SystemExit(main())
