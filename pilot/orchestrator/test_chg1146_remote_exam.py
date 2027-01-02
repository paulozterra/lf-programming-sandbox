"""CHG-1146 (E3): the exam of a remote lot is written, checked and rehearsed on
its product's code; the exam of a sandbox lot is handled exactly as before.

The product is a local repository and the exam is a stand-in: no network, no
token, no key, and nothing of pilot/holdouts is read."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import exam_rehearsal as rh  # noqa: E402
import publish_exam as pe  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from pilot.orchestrator import composite_lot as cl, exam_rounds, examiner_brief as eb, generate_chain  # noqa: E402
from pilot.orchestrator.test_chg1128_composite_source import git  # noqa: E402
from pilot.orchestrator.test_chg1145_remote_registration import REQUEST, lot, on, prepare  # noqa: E402,F401
from programming_agent_runner.hashutil import source_snapshot_sha256  # noqa: E402

SHA = "c" * 64


@pytest.fixture
def exam(lot, monkeypatch):  # noqa: F811
    """The examiner's workspace of the lot, as composite_lot.py exam leaves it."""
    def fetch(repo, *rest):
        assert repo == "paulozterra/saly-main"
        return lot.product
    monkeypatch.setattr(cl, "fetch_main", fetch)
    monkeypatch.setattr(cl, "fetch_on_main", fetch)
    plan = lot.route / "pilot/runs" / REQUEST / "chain_plan.json"
    lots = json.loads(plan.with_name("lots.json").read_text("utf-8"))
    generate_chain.generate(lot.route, REQUEST, lots)
    plan.write_bytes(pc.storage_path("chain_plans_root", REQUEST + ".json", root=lot.route).read_bytes())
    git(lot.route, "add", "-f", str(plan))
    git(lot.route, "commit", "-q", "-m", "chain")
    git(lot.route, "update-ref", "refs/remotes/origin/main", "HEAD")
    lot.template["task_spec"]["base_head_sha"] = git(lot.route, "rev-parse", "HEAD")
    made = cl.exam_begin(lot.route, REQUEST, lot.task, lot.tmp / "work")
    lot.args = SimpleNamespace(request=REQUEST, task=lot.task, worktree=lot.tmp / "work", project_ref="lf_java")
    lot.made = made
    return lot


def test_the_examiner_works_on_the_product_and_the_lot_layer(exam):
    work = exam.args.worktree
    assert (work / "core/src/main/resources/application.properties").is_file()
    assert not (work / "apps").exists() and not (work / "pilot/holdouts").exists()
    assert exam.made["composite"]["product_sha"] == exam.product_sha
    with pe.lot_workspace(exam.route, exam.args) as remote:
        assert exam.args.worktree == remote["source"] != work        # composed again, not trusted
        assert exam.args.project_ref == "saly" and os.environ[pc.ACTIVE_PROJECT_ENV] == "saly"
    assert pc.ACTIVE_PROJECT_ENV not in os.environ


@pytest.mark.parametrize("lot", ["BACKEND", "DATA"], indirect=True)
def test_the_reference_faces_the_registration_the_lot_will_get(exam):
    with pe.lot_workspace(exam.route, exam.args):
        with pe.gate_source(exam.route, exam.args) as (spec, source, _):
            assert (source / f".lf/worker-context/{exam.task}/receipt.json").is_file()
    prepare(exam)
    real = json.loads((exam.route / f"pilot/worker_v08/native_tasks/{exam.task}.json").read_text("utf-8"))["task_spec"]
    # The simulation never reads the EKB (CHG-0961): its manifest is the only file that is not there.
    own = {"base_head_sha", "source_snapshot_sha256"}
    manifest = f".lf/worker-context/{exam.task}/ekb_manifest.json"
    clean = {k: [p for p in v if p != manifest] if isinstance(v, list) else v for k, v in real.items() if k not in own}
    assert {k: v for k, v in spec.items() if k not in own} == clean


@pytest.mark.parametrize("change", ["edited", "committed", "no-record", "other-product", "route"])
def test_a_workspace_that_is_not_the_composition_stops(exam, change):
    work, record = exam.args.worktree, exam.args.worktree / ".git" / cl.EXAM_RECORD
    if change in ("edited", "committed"):
        (work / "core/src/main/resources/application.properties").write_text("x=2\n")
        if change == "committed":
            git(work, "commit", "-qam", "x")
    elif change == "no-record":
        record.unlink()
    else:
        value = json.loads(record.read_text("utf-8"))
        value.update({"product_repo": "other/repo"} if change == "other-product" else {"route_sha": "a" * 40})
        record.write_text(json.dumps(value))
    with pytest.raises(pe.ExamBlocked, match="EXAM_COMPOSITE_") as found:
        with pe.lot_workspace(exam.route, exam.args):
            pass
    assert exam_rounds.kind(str(found.value), "PREFLIGHT") == exam_rounds.ENVIRONMENT


def test_a_predecessor_counts_only_when_its_product_has_it(exam, monkeypatch):
    folder = exam.route / "pilot/runs" / REQUEST
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    lots["lots"][0]["depends_on"] = ["SOL-000"]
    (folder / "lots.json").write_text(json.dumps(lots))
    plan = json.loads((folder / "chain_plan.json").read_text("utf-8"))
    plan["bindings"].append({"lot_id": "SOL-000", "task_name": "req990021contrato1"})
    (folder / "chain_plan.json").write_text(json.dumps(plan))
    remote = {"product": exam.product, "record": exam.made["composite"]}
    asked = []

    def integration(control, product, tip, task, *_):
        asked.append((product, tip, task))
        return {"merge_sha": "a" * 40} if len(asked) > 1 else None
    monkeypatch.setattr("pilot.orchestrator.remote_chain.integration", integration)
    pending = rh.exam_branch_dependency_failure(exam.route, REQUEST, exam.task, remote)
    assert pending == "EXAM_DEPENDENCY_NOT_INTEGRATED:SOL-000"
    assert rh.exam_branch_dependency_failure(exam.route, REQUEST, exam.task, remote) is None
    assert asked[0] == (exam.product, exam.product_sha, "req990021contrato1")


def never_with_the_exam(*_):
    raise AssertionError("the product's build ran in the step that decrypts the exam")


def rehearse(exam, monkeypatch, *, key="", opened=True):
    """T40 with a stand-in exam: what it would run the reference on."""
    import holdout_age
    import native_exam_control as control
    seen = {}
    private = exam.tmp / "private"

    def leave(name):
        return lambda *a: (private / name).write_text("{}") and private / name
    monkeypatch.setattr(holdout_age, "decrypt_private", leave("holdout.oracle.json"))
    monkeypatch.setattr(holdout_age, "decrypt_reference", leave("reference.json"))
    monkeypatch.setattr(control, "load_reference", lambda *a: "patch")
    monkeypatch.setattr(control, "load_reference_signal", lambda *a: None)
    monkeypatch.setattr("programming_agent_runner.worker_oracle.load_hidden_oracle", lambda *a: "oracle")
    monkeypatch.setattr(rh, "reference_gate_failure", lambda *a: None)
    monkeypatch.setattr(rh, "derivation_failure", lambda *a, **k: (None, True))
    monkeypatch.setattr(rh, "legacy_rule_coverage_failure", lambda *a: None)
    monkeypatch.setattr(cl, "isolated_cache", never_with_the_exam)

    def run(source, spec, *_):
        seen.update(head=git(source, "rev-parse", "HEAD"), spec=spec, snapshot=source_snapshot_sha256(source),
                    product=(source / "core").is_dir() and not (source / "apps").exists(),
                    project=os.environ.get(pc.ACTIVE_PROJECT_ENV))
        return {"status": "PASS", "reason": "x"}
    monkeypatch.setattr(control, "run_reference", run)
    # CHG-1248: opened in a step of its own, with the key; the reference runs without it.
    if opened:
        rh.open_exam(exam.route, exam.route, exam.task, private, "age", "k")
        assert not seen
    return rh.rehearse_lot(exam.route, exam.route, exam.task, private, "age", key), seen


def published(exam, **over) -> None:
    folder = exam.route / "pilot/runs" / REQUEST / "claude_meta"
    folder.mkdir()
    (folder / f"{exam.task}.json").write_text(json.dumps({
        "holdout_ref": exam.holdout["holdout_ref"], "holdout_sha256": SHA, "project_ref": "saly",
        "composite": exam.made["composite"], **over}))
    (exam.route / f"pilot/holdouts/{exam.task}.reference.json.age").write_bytes(b"opaque-offline-fixture")


def test_t40_of_an_exam_branch_runs_on_the_commits_the_exam_names(exam, monkeypatch):
    published(exam)
    (exam.product / "later.txt").write_text("x\n")                    # the product moves on meanwhile
    git(exam.product, "add", "-A")
    git(exam.product, "commit", "-q", "-m", "later")
    verdict, seen = rehearse(exam, monkeypatch)
    assert verdict == "REHEARSAL_PASS derivation=LEGADO_SIN_DERIVACION registration=simulada"
    assert seen["product"] and seen["project"] == "saly"
    assert seen["spec"].base_head_sha == seen["head"] and seen["spec"].source_snapshot_sha256 == seen["snapshot"]
    assert not (exam.tmp / "private/source/later.txt").exists()
    assert pc.ACTIVE_PROJECT_ENV not in os.environ


def test_t40_of_a_registered_lot_runs_on_what_the_worker_composes(exam, monkeypatch):
    result, _ = prepare(exam)
    verdict, seen = rehearse(exam, monkeypatch)
    assert verdict == "REHEARSAL_PASS derivation=LEGADO_SIN_DERIVACION"
    assert seen["head"] == result["base_head_sha"] == seen["spec"].base_head_sha
    assert seen["snapshot"] == seen["spec"].source_snapshot_sha256 and seen["product"]


@pytest.mark.parametrize("registered", [False, True])
def test_t40_prepares_the_cache_in_a_step_without_the_exam(exam, monkeypatch, capsys, registered):
    import holdout_age
    prepare(exam) if registered else published(exam)
    seen, private = [], exam.tmp / "private"
    for name in ("decrypt_private", "decrypt_reference"):
        monkeypatch.setattr(holdout_age, name, never_with_the_exam)

    def fill(control, project, task, source):
        seen.append((project, task, source))
        assert (source / "core").is_dir() and os.environ[pc.ACTIVE_PROJECT_ENV] == "saly" and not private.exists()
    monkeypatch.setattr(cl, "isolated_cache", fill)
    for name in rh.CREDENTIALS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_OUTPUT", str(exam.tmp / "output"))
    monkeypatch.setattr(sys, "argv", ["x", "--control", str(exam.route), "--data", str(exam.route), "--private",
                                      str(private), "--cache-only", "--task", exam.task])
    assert rh.main() == 0 and capsys.readouterr().out == f"{exam.task}: REHEARSAL_CACHE_READY\n"
    assert (exam.tmp / "output").read_text() == "remote=true\n"
    (project, task, source), = seen
    assert (project, task) == ("saly", exam.task) and not source.exists()      # thrown away
    for name in rh.CREDENTIALS:                                                # a secret, or an exam already there
        with monkeypatch.context() as one:
            one.setenv(name, "x")
            assert rh.main() == 1
    (private / exam.task).mkdir(parents=True)
    assert rh.main() == 1 and len(seen) == 1
    assert capsys.readouterr().out.count("REHEARSAL_FAIL:CACHE_STEP_NOT_CLEAN") == len(rh.CREDENTIALS) + 1


def test_the_workflow_prepares_the_cache_before_the_key_is_there():
    steps = yaml.safe_load((ROOT / ".github/workflows/exam-rehearsal.yml").read_text("utf-8"))
    steps = steps["jobs"]["rehearse_task"]["steps"]
    cache, = [i for i, s in enumerate(steps) if "--cache-only" in s.get("run", "")]
    keyed = [i for i, s in enumerate(steps) if "secrets." in json.dumps(s)]
    assert keyed and cache < min(keyed) and set(steps[cache]["env"]) == {"TASK_INPUT"}
    assert rh.prepare_cache(ROOT, ROOT, "req990022backend1") == "REHEARSAL_CACHE_NOT_NEEDED"


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize("how,code", [({"opened": False}, "EXAM_NOT_OPENED"),
                                      ({"key": "k"}, "EXAM_KEY_NEXT_TO_PRODUCT_CODE")])
def test_t40_never_runs_the_reference_next_to_the_key(exam, monkeypatch, registered, how, code):
    prepare(exam) if registered else published(exam)
    assert rehearse(exam, monkeypatch, **how) == ("REHEARSAL_FAIL:" + code, {})


@pytest.mark.parametrize("over", [{"composite": None}, {"project_ref": "lf_java"}])
def test_t40_stops_when_the_exam_does_not_name_its_product(exam, monkeypatch, over):
    published(exam, **over)
    verdict, seen = rehearse(exam, monkeypatch)
    assert verdict.startswith("REHEARSAL_FAIL:COMPOSITE_") and "head" not in seen


def test_a_destination_turned_off_stops_everything(exam, on, monkeypatch):  # noqa: F811
    published(exam)
    on["saly"]["enabled"] = False
    verdict, seen = rehearse(exam, monkeypatch)
    assert verdict.startswith("REHEARSAL_FAIL:") and "head" not in seen
    with pytest.raises(pe.ExamBlocked, match="EXAM_[A-Z_]+$"):
        with pe.lot_workspace(exam.route, exam.args):
            pass


def test_the_brief_reads_the_code_from_the_workspace(exam):
    with pytest.raises(eb.BriefBlocked, match="WORKSPACE_REQUIRED"):
        eb.lot_code(exam.route, REQUEST, None)
    assert eb.lot_code(exam.route, REQUEST, exam.args.worktree) == exam.args.worktree


def test_a_sandbox_lot_reads_no_other_repository(monkeypatch, tmp_path):
    def never(*_, **__):
        raise AssertionError("a lot of the sandbox fetched a product")
    monkeypatch.setattr(cl, "fetch_main", never)
    monkeypatch.setattr(cl, "fetch_on_main", never)
    args = SimpleNamespace(request="req-990022", task="req990022backend1", worktree=tmp_path, project_ref="lf_java")
    with pe.lot_workspace(ROOT, args) as remote:
        assert remote is None and args.worktree == tmp_path and args.project_ref == "lf_java"
        assert pc.ACTIVE_PROJECT_ENV not in os.environ
    assert rh.remote_lot(ROOT, "req990022backend1") is None and rh.remote_lot(ROOT, "login1") is None
    assert eb.lot_code(ROOT, "req-990022", None) == ROOT
    assert cl.exam_begin(ROOT, "req-990022", "req990022backend1", tmp_path / "out") is None
    done = subprocess.run([sys.executable, str(ROOT / "pilot/orchestrator/composite_lot.py"), "exam", "--request",
                           "req-990022", "--task", "req990022backend1", "--output", str(tmp_path / "out")],
                          capture_output=True, text=True)
    assert done.returncode == 0 and json.loads(done.stdout) == {"remote": False} and not (tmp_path / "out").exists()
