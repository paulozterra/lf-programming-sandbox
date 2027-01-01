"""CHG-1322: with the exam already open, the code of a product still runs
apart from the account that can reach the key: the Worker and the T40 whole.

The product, its exam and its proposal are made here: no key and nothing of
pilot/holdouts. With LF_PRODUCT_ISOLATION_REAL=YES (CI) the original Worker
runs in the real unit, and its evidence is compared with the runner's."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import exam_rehearsal as rh  # noqa: E402
import native_run  # noqa: E402
import publish_exam as pe  # noqa: E402
from export_task_pack import export  # noqa: E402
from native_exam_control import SCHEMA  # noqa: E402
from pilot.worker_v08 import product_isolation as iso  # noqa: E402
from programming_agent_runner.hashutil import canonical_json_bytes, source_snapshot_sha256  # noqa: E402

real = pytest.mark.skipif(os.environ.get("LF_PRODUCT_ISOLATION_REAL") != "YES",
                          reason="needs a runner with sudo and systemd")
TASK = "req999002backend1"

# The product's own code, as a proposal can leave it.
CODE = r'''
import json, os, pathlib, subprocess, sys, time
def can(what):
    try:
        what(); return True
    except Exception:
        return False
agent, control, private = AGENT, CONTROL, PRIVATE
print("SEEN " + json.dumps({
    "uid": os.getuid(),
    "agent_environment": can(lambda: open(f"/proc/{agent}/environ").read()),
    "agent_memory": can(lambda: open(f"/proc/{agent}/mem", "rb").close()),
    "sudo": subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0,
    "control": can(lambda: open(control + "/pilot/planted", "x").close()),
    "private": can(lambda: os.listdir(private)),
}))
sys.exit(EXIT)
'''
EXAM = '''
import pathlib
assert "SEEN" in pathlib.Path("core/code.py").read_text()
'''


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def patch_of(text: str) -> str:
    lines = text.splitlines()
    return ("diff --git a/core/code.py b/core/code.py\n"
            f"--- a/core/code.py\n+++ b/core/code.py\n@@ -1 +1,{len(lines)} @@\n-pass\n"
            + "".join("+" + line + "\n" for line in lines))


class Lot:
    """control/, source/, proposal/ and an open private/ of a made-up lot."""

    def __init__(self, tmp: Path, *, code: int | str, reference: int = 0):
        self.tmp, self.private = tmp, tmp / "private"
        self.control, self.source, self.proposal = tmp / "control", tmp / "source", tmp / "proposal"
        shutil.copytree(ROOT, self.control, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "node_modules", "holdouts", "target", "__pycache__"))
        (self.source / "core").mkdir(parents=True)
        (self.source / "core/code.py").write_text("pass\n")
        git(self.source, "init", "-q", "-b", "main")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "x")
        oracle = pe.build_oracle(EXAM, name="holdout", family="backend", version="v1", timeout=60, max_output=8000)
        value = json.loads(oracle)
        value["commands"][0]["argv"][0] = sys.executable        # lf-python is the Worker image's
        oracle = (json.dumps(value, indent=2) + "\n").encode()
        sha = hashlib.sha256(oracle).hexdigest()
        spec = {
            "schema_version": 1, "task_id": "LF-WORKER-NATIVE-" + TASK.upper(), "objective": "x",
            "base_head_sha": git(self.source, "rev-parse", "HEAD"),
            "source_snapshot_sha256": source_snapshot_sha256(self.source),
            "context_path_patterns": ["core/code.py"], "write_path_patterns": ["core/code.py"], "protected_path_patterns": [".github/**"],
            "acceptance_commands": [{"argv": ["python3", "core/code.py"], "name": "visible", "timeout_seconds": 60,
                                     "max_output_bytes": 8000}],
            "max_attempts": 1, "max_patch_bytes": 20000, "max_changed_files": 1, "max_context_bytes": 20000,
            "allow_deletions": False}
        target = self.control / f"pilot/worker_v08/native_tasks/{TASK}.json"
        target.write_text(json.dumps({"task_spec": spec, "holdout_sha256": sha}))
        plan = self.control / "pilot/runs/req-999002/chain_plan.json"
        plan.parent.mkdir()
        plan.write_text(json.dumps({"request_id": "req-999002", "bindings": [{
            "task_name": TASK, "lot_id": "SOL-000",
            "template_path": f"pilot/runs/req-999002/templates/{TASK}.task.json"}]}))
        git(self.control, "init", "-q", "-b", "main")
        git(self.control, "add", "-A")
        git(self.control, "commit", "-q", "-m", "x")
        (tmp / "spec.json").write_bytes(canonical_json_bytes(spec))
        pack = export(self.source, tmp / "spec.json", tmp / "pack.json")
        self.private.mkdir(mode=0o700)
        (self.private / "holdout.oracle.json").write_bytes(oracle)
        (self.private / "reference.json").write_text(json.dumps({
            "schema_version": SCHEMA, "task": TASK, "holdout_sha256": sha, "patch": patch_of(self.code(reference))}))
        proposal = {"schema_version": 1, "summary": "x", "patch": patch_of(self.code(code)),
                    "changed_paths": ["core/code.py"]}
        path = self.proposal / native_run.proposal_path(TASK)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "task_pack_sha256": pack, "author": "GPT_NATIVE", "proposal": proposal,
            "proposal_sha256": hashlib.sha256(canonical_json_bytes(proposal)).hexdigest()}))

    def code(self, status: int | str) -> str:
        return (CODE.strip().replace("AGENT, CONTROL, PRIVATE", f"{os.getpid()}, {str(self.control)!r}, "
                                     f"{str(self.private)!r}").replace("EXIT", str(status)))

    def arguments(self, private: Path) -> list[str]:
        return ["--control", str(self.control), "--source", str(self.source), "--proposal", str(self.proposal),
                "--private", str(private), "--task", TASK, "--attempt", "1", "--run-id", "7"]

    def seen(self) -> dict:
        text = json.dumps(json.loads((self.private / "public/feedback.json").read_text()))
        return json.loads(json.loads('"' + text.split("SEEN ", 1)[1].split("}", 1)[0] + '}"'))


def evidence(private: Path) -> dict:
    """The public files, without what differs between two runs."""
    out = {}
    for path in sorted((private / "public").iterdir()):
        out[path.name] = path.read_bytes() if path.suffix != ".json" else json.loads(path.read_text())
    out["feedback.json"] = sorted(out["feedback.json"])
    out["status.json"].pop("feedback_sha256")
    return out


@real
@pytest.mark.parametrize("code", [0, 3])
def test_the_original_worker_gives_the_same_evidence_there(tmp_path, code):
    lot = Lot(tmp_path, code=code)
    own = tmp_path / "own"
    shutil.copytree(lot.private, own)
    as_runner = subprocess.run([sys.executable, str(lot.control / "pilot/worker_v08/native_run.py"), "execute",
                                *lot.arguments(own)], cwd=tmp_path).returncode
    (lot.control / "pilot/planted").unlink(missing_ok=True)
    assert iso.main(["worker", "--", *lot.arguments(lot.private)]) == as_runner == (1 if code else 0)
    assert evidence(lot.private) == evidence(own)
    assert (lot.private / "public/worker.patch").exists() == (code == 0)
    # A failed attempt also leaves the private S2 decision, which the next step reads.
    kept = [(p / "s2-hidden.json").read_bytes() if (p / "s2-hidden.json").exists() else None for p in (lot.private, own)]
    assert kept[0] == kept[1] and (kept[0] is None) == (code == 0)
    assert {p.name for p in lot.private.iterdir()} <= {"holdout.oracle.json", "public", "reference.json", "s2-hidden.json"}


@real
def test_the_product_reaches_nothing_of_the_runner_while_its_exam_is_open(tmp_path):
    lot = Lot(tmp_path, code=3)
    assert iso.main(["worker", "--", *lot.arguments(lot.private)]) == 1
    seen = lot.seen()
    assert seen.pop("uid") not in (0, os.getuid())
    assert seen == dict.fromkeys(seen, False) and not (lot.control / "pilot/planted").exists()


@real
def test_a_worker_cut_short_still_leaves_its_attempt(tmp_path, monkeypatch):
    lot = Lot(tmp_path, code="time.sleep(50)")
    monkeypatch.setattr(iso, "WORKER_SECONDS", 8)
    assert iso.main(["worker", "--", *lot.arguments(lot.private)]) != 0
    public = lot.private / "public"
    assert (public / "attempt-proof.json").is_file() and not (public / "no-attempt.json").exists()
    assert json.loads((public / "control-receipt.json").read_text())["control_reason"] == "IN_PROGRESS"


@real
def test_the_t40_starts_there_with_its_authorization(tmp_path, capfd):
    lot = Lot(tmp_path, code=0)
    receipt = tmp_path / "receipt"
    receipt.write_text(json.dumps({**rh.gate_binding(lot.control, lot.control, TASK),
                                   "authorized_at_ns": time.monotonic_ns()}))
    argv = ["rehearse", "--", "--control", str(lot.control), "--data", str(lot.control), "--private", str(lot.private),
            "--gate-receipt", str(receipt), "--task", TASK]
    assert iso.main(argv) == 0 and not receipt.exists()
    assert f"{TASK}: REHEARSAL_SKIPPED_LEGACY" in capfd.readouterr().out     # a made-up lot has no sealed exam
    receipt.write_text("{}")
    assert iso.main(argv) == 1 and "REHEARSAL_FAIL:ERROR_" in capfd.readouterr().out


def test_what_the_worker_leaves_comes_back_by_name_and_only_that(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(iso, "begin", lambda: None)
    monkeypatch.setattr(iso, "stage", lambda label, trees: calls.append((label, sorted(trees))) or tmp_path / "copy")
    monkeypatch.setattr(iso, "run", lambda label, argv, env, seconds: calls.append((argv, env, seconds)) or 1)
    monkeypatch.setattr(iso, "bring", lambda folder, dest, names, **k: calls.append((folder, dest, names)))
    monkeypatch.setenv("LF_ACTIVE_PROJECT", "saly")
    monkeypatch.setenv("GH_TOKEN", "x")
    monkeypatch.setenv("DB_URL", "jdbc:x")
    assert iso.main(["worker", "--", "--control", "c", "--source", "s", "--proposal", "p", "--private", "q",
                     "--task", TASK, "--attempt", "1", "--run-id", "7", "--route-retry"]) == 1
    (label, trees), (argv, env, seconds), public, hidden = calls
    assert (label, trees) == ("worker", ["control", "private", "proposal", "source"])
    assert argv[1:] == [str(tmp_path / "copy/control/pilot/worker_v08/native_run.py"), "execute", "--task", TASK,
                        "--attempt", "1", "--run-id", "7", "--route-retry",
                        *(x for n in ("control", "source", "proposal", "private") for x in ("--" + n, str(tmp_path / "copy" / n)))]
    assert env == {"LF_ACTIVE_PROJECT": "saly", "DB_URL": "jdbc:x"} and seconds < 35 * 60
    assert public == (tmp_path / "copy/private/public", Path("q/public"), iso.PUBLIC)
    assert hidden == (tmp_path / "copy/private", Path("q"), ("s2-hidden.json",))


def test_the_authorization_of_the_t40_is_used_once(monkeypatch, tmp_path):
    receipt = tmp_path / "receipt"
    monkeypatch.setattr(iso, "begin", lambda: None)
    monkeypatch.setattr(iso, "stage", lambda label, trees: tmp_path / "copy")
    monkeypatch.setattr(iso, "run", lambda *a: 0)
    argv = ["rehearse", "--", "--control", "c", "--data", "d", "--private", "p", "--gate-receipt", str(receipt),
            "--task", TASK]
    assert iso.main(argv) == 2
    receipt.write_text("{}")
    assert iso.main(argv) == 0 and not receipt.exists()


def test_a_products_lot_does_not_run_as_the_runner(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(native_run, "execute_recorded", lambda *a, **k: pytest.fail("ran as the runner"))
    monkeypatch.setattr(rh, "rehearse_lot", lambda *a, **k: pytest.fail("ran as the runner"))
    monkeypatch.setenv("LF_ACTIVE_PROJECT", "saly")
    monkeypatch.setattr(sys, "argv", ["x", "execute", "--control", "c", "--task", TASK, "--run-id", "7"])
    with pytest.raises(SystemExit) as found:
        native_run.main()
    assert found.value.code == 1
    for name in rh.CREDENTIALS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(rh, "consume_authorization", lambda *a: None)
    monkeypatch.setattr(rh, "remote_lot", lambda *a: {"item": {}})
    monkeypatch.setattr(sys, "argv", ["x", "--control", "c", "--data", "d", "--private", "p", "--gate-receipt", "r",
                                      "--task", TASK])
    assert rh.main() == 1 and "REHEARSAL_FAIL:PRODUCT_NOT_ISOLATED" in capsys.readouterr().out


def test_the_workflows_run_a_products_lot_there_and_a_sandbox_lot_as_always():
    def step(name, job, text):
        rows = yaml.safe_load((ROOT / ".github/workflows" / name).read_text("utf-8"))["jobs"][job]["steps"]
        found, = [s for s in rows if text in s["name"]]
        return found
    worker = step("worker-native.yml", "native", "Execute original run_verified_worker")
    assert worker["env"]["REMOTE"] == "${{ steps.workspace.outputs.remote }}"
    remote, own = worker["run"].split("else\n", 1)
    assert "product_isolation.py worker --" in remote and remote.index('"$REMOTE" = "true"') < remote.index("product_iso")
    assert "native_run.py execute" not in remote and "native_run.py execute" in own
    t40 = step("exam-rehearsal.yml", "rehearse_task", "Rehearse this authorized task")
    assert t40["env"]["REMOTE"] == "${{ steps.product.outputs.remote }}"
    remote, own = t40["run"].split("exit 0", 1)
    assert "product_isolation.py rehearse --" in remote and "unset PILOT_HOLDOUT_AGE_KEY" in remote
    assert "exam_rehearsal.py" not in remote and "exam_rehearsal.py" in own
