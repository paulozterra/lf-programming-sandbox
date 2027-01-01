#!/usr/bin/env python3
"""CHG-1326 rehearsal: the Worker step of worker-native.yml replayed on real
runs that already passed, to see whether the patch they left is delivered.

    verified_delivery_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse. The exact text of its step
``id: worker`` runs in bash as on GitHub, in a folder with control/ (the side),
source/ (the registered base) and proposal/ (the real proposal commit), fetched
with the arguments actions/checkout uses. Only one call is replaced: ``python3
control/pilot/worker_v08/native_run.py execute``, which leaves the public files
the real run uploaded (patch, attempt proof, summary) and exits like it did.
Everything else the step runs is the side's own code.

Read-only: runs and artifacts are read with the job's token (GH_TOKEN, through
``gh api``), which the step never receives. No exam, no key, no attempt spent.

Runs: one of each kind and the infra retry of req1426backend3. Two more cases
must stop: the same run with its patch changed, and a Worker that fails (the
step must end there, without reaching the delivery control).

Facts: control (the side has CHG-1323's check), <case> (DELIVERED,
REFUSED:<code>, WORKER_FAILED, or what went wrong), not_ok (the cases whose
result is not the expected one for a side with the control), expired (runs
whose artifacts GitHub no longer keeps: 90 days; the first ends 18/03/2027),
replayed, api_calls, writes_sent (always 0).
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

import yaml

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file runs with python3 -I), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REPO = route_identity.ROUTE_REPO
STATUS = "REHEARSAL_VERIFIED_DELIVERY"
WORKER = "control/pilot/worker_v08/native_run.py"
CONTROL = "control/pilot/worker_v08/verified_delivery.py"
PATCH_REFUSED = "REFUSED:DELIVERY_PATCH_IS_NOT_THE_PROPOSAL"
# Task, run, attempt, proposal commit and the SHA-256 of the patch CP3.5
# integrated (from the CHG named in the comment).
RUNS = (
    ("req1673backend2", 52657827302, 1, "14e60395bc5035eeaa6235c2f3e443a75730d98a",
     "de1699ee063add46eb69161bed58e3fd4fb7ec620454483b097450314c569027"),      # CHG-2043
    ("req1673frontend3", 52632307223, 1, "082781319c7cda04e161ea91a18a52374a68dfa8",
     "456e97dc9ea7cde04e0611717defbcf813856129ac733ad9d8c3578e79086aa0"),      # CHG-2038
    ("req1571data1", 50992743985, 1, "0800a57f655504bcd5dae834bcc1b951a7e8ade0",
     "d16580be9fd70c4594963b02b79489ab7cd7cf6467ffc9e0f3e727beffae47b5"),      # CHG-2018
    ("req1571contrato2", 50993292633, 2, "9786fbffca3a48c6ba005f1e47c7fed9d606447c",
     "b0fc0423d91c6c45a4ba08ba68e619a9c71ff316969c84f175493791d4e2fc75"),      # CHG-2021
    ("req1426backend3", 50381322462, 1, "c4ead05ca3893b0b9c4f53a07cd1d8be0a413b19",
     "d0f2de8764110e110c5989f13ef023753b268423dc90160b0f715e17e87b623f"),      # CHG-1074
)
ARTIFACTS = {"native-verified-patch": ("worker.patch",), "native-attempt-proof": ("attempt-proof.json",),
             "native-visible-feedback-and-cost": ("status.json", "feedback.json", "cost.json")}
MAX_FILE = 2_000_000
STEP_SECONDS = 180

# In place of the original Worker: what the real run left, and its exit code.
STAND_IN = """
import json, pathlib, shutil, sys
here = pathlib.Path(__file__).parent
(here / "worker-arguments.json").write_text(json.dumps(sys.argv[2:]))
public = pathlib.Path(sys.argv[sys.argv.index("--private") + 1]) / "public"
shutil.copytree(here / "files", public)
sys.exit(int((here / "exit").read_text()))
"""


class Unusable(RuntimeError):
    """The rehearsal could not be prepared; the message is the code."""


class GitHub:
    """Read-only GETs with the job's token (gh api), counted."""

    def __init__(self):
        self.calls = 0

    def raw(self, path: str) -> bytes:
        self.calls += 1
        out = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], capture_output=True, timeout=120,
                             stdin=subprocess.DEVNULL)
        if out.returncode:
            raise Unusable("READ_FAILED:" + path.split("?")[0])
        return out.stdout


def unzip(raw: bytes, names: tuple[str, ...]) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        rows = archive.infolist()
        if sorted(r.filename for r in rows) != sorted(names) or any(r.file_size > MAX_FILE for r in rows):
            raise Unusable("ARTIFACT_CONTENT_UNEXPECTED")
        return {r.filename: archive.read(r) for r in rows}


def real_files(gh, run: int, sha: str) -> dict[str, bytes] | None:
    """The files the run uploaded, or None when GitHub no longer keeps them."""
    meta = json.loads(gh.raw(f"actions/runs/{run}"))
    if (meta.get("conclusion") != "success" or not str(meta.get("display_title")).endswith("-" + sha)
            or str(meta.get("path")).split("@")[0] != ".github/workflows/worker-native.yml"):
        raise Unusable(f"RUN_IDENTITY_MISMATCH:{run}")
    listed = json.loads(gh.raw(f"actions/runs/{run}/artifacts?per_page=100"))["artifacts"]
    files = {}
    for name, inside in ARTIFACTS.items():
        found = [a for a in listed if a["name"] == name]
        if not found or any(a["expired"] for a in found):
            return None
        if len(found) != 1:
            raise Unusable(f"ARTIFACT_AMBIGUOUS:{run}:{name}")
        files.update(unzip(gh.raw(f"actions/artifacts/{found[0]['id']}/zip"), inside))
    return files


def checkout(origin: str, sha: str, dest: Path, only: str = "") -> None:
    """What actions/checkout does for source/ and, with `only`, for proposal/."""
    def git(*args: str) -> str:
        out = subprocess.run(["git", "-C", str(dest), *args], capture_output=True, text=True, timeout=300,
                             stdin=subprocess.DEVNULL)
        if out.returncode:
            raise Unusable(f"CHECKOUT_FAILED:{args[0]}:{sha[:12]}")
        return out.stdout.strip()
    dest.mkdir()
    git("init", "-q")
    git("remote", "add", "origin", origin)
    fetch = ["-c", "protocol.version=2", "fetch", "--no-tags", "--prune", "--no-recurse-submodules"]
    if only:
        fetch.append("--filter=blob:none")
    git(*fetch, "--depth=1", "origin", sha)
    if only:
        git("config", "core.sparseCheckout", "true")
        (dest / ".git/info").mkdir(exist_ok=True)
        (dest / ".git/info/sparse-checkout").write_text(only + "\n")
    git("checkout", "--progress", "--force", sha)
    if git("rev-parse", "HEAD") != sha:
        raise Unusable(f"CHECKOUT_FAILED:HEAD:{sha[:12]}")


def worker_step(tree: Path) -> dict:
    flow = yaml.safe_load((tree / ".github/workflows/worker-native.yml").read_text("utf-8"))
    found = [s for s in flow["jobs"]["native"]["steps"] if s.get("id") == "worker"]
    if len(found) != 1 or found[0].get("shell") != "bash" or "${{" in found[0]["run"] or WORKER not in found[0]["run"]:
        raise Unusable("WORKER_STEP_UNEXPECTED")
    return found[0]


def step_environment(step: dict, identity: dict[str, str]) -> dict[str, str]:
    """The step's own variables, for a lot of the sandbox. A variable this
    rehearsal does not know stops it: it would not be the same step."""
    values = {**identity, "MANUAL_ROUTE_RETRY": "", "REMOTE": "false"}
    unknown = sorted(set(step.get("env") or {}) - set(values))
    if unknown:
        raise Unusable("WORKER_STEP_VARIABLE_UNKNOWN:" + ",".join(unknown))
    return {k: values[k] for k in step.get("env") or {}}


def replay(step: dict, work: Path, runner_temp: Path, identity: dict[str, str], files: dict[str, bytes],
           worker_exit: int = 0) -> str:
    """Run the step's text; returns its outcome."""
    shutil.rmtree(runner_temp, ignore_errors=True)
    tools = runner_temp / "tools"
    (tools / "files").mkdir(parents=True)
    for name, body in files.items():
        (tools / "files" / name).write_bytes(body)
    (tools / "exit").write_text(str(worker_exit))
    (tools / "stand_in.py").write_text(STAND_IN)
    (tools / "bin").mkdir()
    shim = tools / "bin/python3"
    shim.write_text(f"""#!/bin/bash
printf '%s\\n' "$1" >> "{tools}/calls"
if [ "$1" = "{WORKER}" ]; then exec "{sys.executable}" -I "{tools}/stand_in.py" "$@"; fi
exec "{sys.executable}" "$@"
""")
    shim.chmod(0o755)
    script = tools / "step.sh"
    script.write_text(step["run"])
    (runner_temp / "native-private").mkdir(mode=0o700)
    env = {"PATH": f"{tools}/bin:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/"), "LANG": "C.UTF-8",
           "RUNNER_TEMP": str(runner_temp), "PYTHONDONTWRITEBYTECODE": "1", **step_environment(step, identity)}
    try:
        done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=work, env=env,
                              capture_output=True, text=True, timeout=STEP_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "STEP_TIMEOUT"
    calls = (tools / "calls").read_text().splitlines() if (tools / "calls").exists() else []
    if calls[:1] != [WORKER] or calls.count(WORKER) != 1 or not (tools / "worker-arguments.json").is_file():
        return "WORKER_NOT_CALLED_ONCE"
    arguments = json.loads((tools / "worker-arguments.json").read_text())
    wanted = ["--control", "control", "--source", "source", "--proposal", "proposal",
              "--private", str(runner_temp / "native-private"), "--task", identity["NATIVE_TASK"],
              "--attempt", identity["NATIVE_ATTEMPT"], "--run-id", identity["NATIVE_RUN_ID"]]
    if arguments != ["execute", *wanted]:
        return "WORKER_ARGUMENTS_UNEXPECTED"
    if CONTROL in step["run"] and (CONTROL in calls) == bool(worker_exit):
        return "CONTROL_REACHED_AFTER_FAILURE" if worker_exit else "CONTROL_NOT_REACHED"
    if done.returncode:
        if worker_exit:
            return "WORKER_FAILED"
        code = re.search(r"^BLOCKED:([A-Za-z0-9_]{1,80})$", done.stderr, re.M)
        return "REFUSED:" + (code.group(1) if code else f"EXIT_{done.returncode}")
    left = runner_temp / "native-private/public/worker.patch"
    if not left.is_file() or left.read_bytes() != files.get("worker.patch"):
        return "PATCH_CHANGED_BY_THE_STEP"
    return "DELIVERED"


def changed(patch: bytes) -> bytes:
    """The same patch with one added line different."""
    lines = patch.decode("utf-8").split("\n")
    at = max(i for i, line in enumerate(lines) if line.startswith("+") and not line.startswith("+++"))
    lines[at] += " "
    return "\n".join(lines).encode("utf-8")


def rehearse(tree: Path, origin: str, read, folder: Path) -> dict:
    """`read(run, proposal_sha)` gives the files of a run, or None."""
    step = worker_step(tree)
    control = CONTROL in step["run"]
    facts: dict = {"control": control}
    expected, expired = {}, []
    for task, run, attempt, sha, integrated in RUNS:
        files = read(run, sha)
        if files is None:
            expired.append(task)
            continue
        work = folder / task
        work.mkdir()
        (work / "control").symlink_to(tree, target_is_directory=True)
        registration = tree / f"pilot/worker_v08/native_tasks/{task}.json"
        if not registration.is_file():
            raise Unusable(f"TASK_NOT_REGISTERED:{task}")
        base = json.loads(registration.read_text("utf-8"))["task_spec"]["base_head_sha"]
        checkout(origin, base, work / "source")
        checkout(origin, sha, work / "proposal", f"pilot/native_proposals/{task}.json")
        identity = {"NATIVE_TASK": task, "NATIVE_ATTEMPT": str(attempt), "NATIVE_RUN_ID": str(run),
                    "NATIVE_PROPOSAL_SHA": sha}
        if hashlib.sha256(files["worker.patch"]).hexdigest() != integrated:
            facts[task] = "PATCH_IS_NOT_THE_ONE_INTEGRATED"
        else:
            facts[task] = replay(step, work, folder / "temp", identity, files)
        expected[task] = "DELIVERED"
        if "changed_patch" not in expected:
            bad = dict(files, **{"worker.patch": changed(files["worker.patch"])})
            facts["changed_patch"] = replay(step, work, folder / "temp", identity, bad)
            expected["changed_patch"] = PATCH_REFUSED
            # A Worker that fails after its attempt leaves no patch.
            less = {k: v for k, v in files.items() if k != "worker.patch"}
            facts["failed_worker"] = replay(step, work, folder / "temp", identity, less, worker_exit=1)
            expected["failed_worker"] = "WORKER_FAILED"
    facts.update(expired=expired, replayed=len(RUNS) - len(expired),
                 not_ok=sorted(k for k, v in expected.items() if facts[k] != v))
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]).resolve(), Path(argv[1])
    gh = GitHub()
    try:
        with tempfile.TemporaryDirectory(prefix="lf-delivery-rehearsal-") as folder:
            facts = rehearse(tree, f"https://github.com/{REPO}.git", lambda run, sha: real_files(gh, run, sha),
                             Path(folder))
        facts["status"] = STATUS + "_DONE"
        value = {"status": facts["status"], "facts": facts}
    except Exception as exc:  # noqa: BLE001  (the report says why)
        facts = {"status": STATUS + "_ERROR", "error": str(exc) if isinstance(exc, Unusable) else type(exc).__name__}
        value = {"status": facts["status"], "facts": facts, "trace": traceback.format_exc()[-2000:]}
    facts.update(api_calls=gh.calls, writes_sent=0)
    out.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
