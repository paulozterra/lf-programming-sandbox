"""CHG-1323: after a PASS, only the patch of the reviewed proposal leaves.

The original Worker runs a made-up lot (test_chg1322_isolated_worker.Lot)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import verified_delivery as vd  # noqa: E402
from pilot.worker_v08.test_chg1322_isolated_worker import TASK, Lot, git  # noqa: E402


@pytest.fixture(scope="module")
def passed(tmp_path_factory):
    lot = Lot(tmp_path_factory.mktemp("lot"), code=0)
    git(lot.proposal, "init", "-q", "-b", "main")
    git(lot.proposal, "add", "-A")
    git(lot.proposal, "commit", "-q", "-m", "x")
    done = subprocess.run([sys.executable, str(lot.control / "pilot/worker_v08/native_run.py"), "execute",
                           *lot.arguments(lot.private)], cwd=lot.tmp)
    assert done.returncode == 0
    return lot


@pytest.fixture
def run(passed, tmp_path, capsys):
    private = tmp_path / "private"
    shutil.copytree(passed.private, private)

    def call(**over):
        value = {"control": passed.control, "source": passed.source, "proposal": passed.proposal, "private": private,
                 "task": TASK, "attempt": 1, "run-id": 7, "proposal-sha": git(passed.proposal, "rev-parse", "HEAD"),
                 **{k.replace("_", "-"): v for k, v in over.items()}}
        code = vd.main([x for k, v in value.items() for x in ("--" + k, str(v))])
        out = capsys.readouterr()
        return code, (out.out + out.err).strip()
    call.public, call.lot = private / "public", passed
    return call


def test_the_patch_of_a_lot_that_passed_leaves(run):
    assert run() == (0, "DELIVERY_IS_THE_PROPOSAL")


@pytest.mark.parametrize("change", ["line", "file", "empty", "missing", "link", "newline"])
def test_any_other_patch_stays(run, tmp_path, change):
    path = run.public / "worker.patch"
    good = path.read_text()
    path.unlink()
    if change == "link":
        (tmp_path / "same").write_text(good)
        path.symlink_to(tmp_path / "same")
    elif change != "missing":
        path.write_text({"line": good.replace("import json", "import yaml", 1), "empty": "", "newline": good + "\n",
                         "file": good + "diff --git a/core/b.py b/core/b.py\nnew file mode 100644\n--- /dev/null\n"
                                        "+++ b/core/b.py\n@@ -0,0 +1 @@\n+x = 1\n"}[change])
    code, out = run()
    assert code == 1 and out in ("BLOCKED:DELIVERY_PATCH_IS_NOT_THE_PROPOSAL", "BLOCKED:DELIVERY_EVIDENCE_MISSING")


@pytest.mark.parametrize("file,field,value,code", [
    ("status.json", "status", "FAIL", "SUMMARY"), ("status.json", "task_id", "req1backend1", "SUMMARY"),
    ("status.json", "attempt", 2, "SUMMARY"), ("status.json", "attempt", True, "SUMMARY"),
    ("status.json", "proposal_sha256", "a" * 64, "SUMMARY"), ("status.json", "task_pack_sha256", "a" * 64, "SUMMARY"),
    ("attempt-proof.json", "run_id", 8, "PROOF"), ("attempt-proof.json", "attempt", 2, "PROOF"),
    ("attempt-proof.json", "task_id", "req1backend1", "PROOF"),
    ("attempt-proof.json", "task_pack_sha256", "a" * 64, "PROOF"), ("attempt-proof.json", "other", 1, "PROOF")])
def test_the_evidence_names_this_task_attempt_run_and_proposal(run, file, field, value, code):
    path = run.public / file
    path.write_text(json.dumps({**json.loads(path.read_text()), field: value}))
    assert run() == (1, f"BLOCKED:DELIVERY_{code}_MISMATCH")


def test_another_attempt_run_or_commit_does_not_leave(run):
    assert run(attempt=2)[0] == run(run_id=8)[0] == run(task="req1backend1")[0] == 1
    assert run(proposal_sha="a" * 40) == (1, "BLOCKED:DELIVERY_PROPOSAL_UNREADABLE")
    assert run(proposal_sha="HEAD") == (1, "BLOCKED:DELIVERY_IDENTITY_INVALID")


def test_the_proposal_is_the_commit_and_the_source_is_the_registered_one(run, tmp_path):
    # A working copy changed by the program that ran does not count.
    proposal = tmp_path / "proposal"
    shutil.copytree(run.lot.proposal, proposal)
    next((proposal / "pilot/native_proposals").iterdir()).write_text("{}")
    assert run(proposal=proposal)[0] == 0
    source = tmp_path / "source"
    shutil.copytree(run.lot.source, source)
    (source / "core/code.py").write_text("pass  # x\n")
    assert run(source=source) == (1, "BLOCKED:DELIVERY_ERROR_WorkspaceError")


def test_the_workflow_checks_both_kinds_of_lot_before_it_uploads_the_patch():
    steps = yaml.safe_load((ROOT / ".github/workflows/worker-native.yml").read_text("utf-8"))["jobs"]["native"]["steps"]
    at = {s["name"]: i for i, s in enumerate(steps)}
    execute = next(s for s in steps if s.get("id") == "worker")
    upload = steps[at["Deliver patch only after verified PASS"]]
    text = execute["run"]
    assert text.startswith("set -euo pipefail") and "exit 0" not in text and "||" not in text
    assert text.index("product_isolation.py worker") < text.index("native_run.py execute") < text.index("\nfi\n# CHG-1323") \
        < text.index("verified_delivery.py")
    assert upload["if"] == "${{ steps.worker.outcome == 'success' }}" and at[execute["name"]] < at[upload["name"]]
    assert "continue-on-error" not in execute and execute["env"]["NATIVE_PROPOSAL_SHA"]
