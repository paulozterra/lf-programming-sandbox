"""CHG-1331: a lot of another repository's request reuses a file that an earlier
lot of the same request changed.

The product is a local repository: no network, no token, no model, no exam."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess

import pytest

from pilot.config import project_config as pc
from pilot.orchestrator import composite_lot as cl, composite_source as cs, generate_chain, remote_branch as rb, remote_record as rr
from pilot.orchestrator import test_chg1145_remote_registration as registered
from pilot.orchestrator.test_chg1128_composite_source import git
from pilot.orchestrator.test_chg1145_remote_registration import JAVA, REQUEST, canonical, lot, on, prepare  # noqa: F401

import native_run  # noqa: E402  (pilot/worker_v08 is on the path by the import above)
import prepare_native_lot  # noqa: E402
import reuse_evidence as ev  # noqa: E402

CUSTOMER = JAVA + "domain/Customer.java"
SERVICE = JAVA + "application/OrdersService.java"
ORDERS = JAVA + "domain/Orders.java"
FOLDER = f"pilot/runs/{REQUEST}/"
REPORT = FOLDER + "reuse_assessment.json"
PROOF = FOLDER + cs.INTEGRATIONS
AFTER = "package pe.saly.core.orders.domain;\npublic class Customer { public String name() { return \"\"; } }\n"


def sha(raw) -> str:
    return hashlib.sha256(raw if isinstance(raw, bytes) else raw.encode()).hexdigest()


@pytest.fixture(autouse=True)
def first_lot_changes_customer(monkeypatch):
    monkeypatch.setitem(registered.LOTS, "BACKEND", ("PERFIL-PROG-BACKEND-EXP", [CUSTOMER, SERVICE]))


@pytest.fixture
def two(first_lot_changes_customer, lot):  # noqa: F811
    """SOL-001 registered; SOL-002, planned with it, reuses Customer.java as it
    was when the request entered the route."""
    lot.before = (lot.product / CUSTOMER).read_bytes()
    folder = lot.route / FOLDER
    lots = json.loads((folder / "lots.json").read_text())
    lots["lots"].append({"id": "SOL-002", "area": "BACKEND", "profile_code": "PERFIL-PROG-BACKEND-EXP",
                         "write_paths": [ORDERS], "depends_on": ["SOL-001"], "requirement_ids": ["REQ-TWO"]})
    analysis = json.loads((folder / "analysis.json").read_text())
    analysis["requirements"].append({"requirement_id": "REQ-TWO", "scope_id": "SCOPE-TWO", "outcome": "usa"})
    reuse = json.loads((folder / "reuse_assessment.json").read_text())
    reuse["obligations"].append({"requirement_id": "REQ-TWO", "decision": "REUSE_AS_IS", "reuse_context": [
        {"path": CUSTOMER, "sha256": sha(lot.before)}]})
    for name, value in {"lots.json": lots, "analysis.json": analysis, "reuse_assessment.json": reuse,
                        "state.json": {"stage": "LOTS_PLANNED", "lots_sha256": sha(canonical(lots))}}.items():
        (folder / name).write_bytes(canonical(value))
    (lot.route / f"pilot/orchestrator/chain_plans/{REQUEST}.json").unlink(missing_ok=True)
    planned = lot.route / CUSTOMER                  # T7 plans on the product's files (remote_chain.plan_tree)
    planned.parent.mkdir(parents=True)
    planned.write_bytes(lot.before)
    plan = generate_chain.generate(lot.route, REQUEST, lots)
    shutil.rmtree(lot.route / "core")
    (folder / "chain_plan.json").write_bytes(canonical(plan))
    lot.second = next(b for b in plan["bindings"] if b["lot_id"] == "SOL-002")
    git(lot.route, "add", "-A", "-f")
    git(lot.route, "commit", "-q", "-m", "plan de dos lotes")
    git(lot.route, "update-ref", "refs/remotes/origin/main", "HEAD")
    binding = next(b for b in plan["bindings"] if b["lot_id"] == "SOL-001")
    lot.template = json.loads((lot.route / binding["template_path"]).read_text())
    lot.template["task_spec"].update(base_head_sha=git(lot.route, "rev-parse", "HEAD"), source_snapshot_sha256="0" * 64)
    assert binding["task_name"] == lot.task
    prepare(lot)
    lot.registered = git(lot.route, "rev-parse", "HEAD")
    return lot


def record(two, built) -> None:
    """CP3.5's record of that commit, already on the route's main (CHG-1332)."""
    path = two.route / rr.relative("pilot/runs", REQUEST, two.task)
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(canonical(rr.value_for(cl.resolve(two.route, two.task), built, 7)))
    git(two.route, "add", "-A", "-f")
    git(two.route, "commit", "-q", "-m", "registro del lote verificado")
    git(two.route, "update-ref", "refs/remotes/origin/main", "HEAD")
    two.registered = git(two.route, "rev-parse", "HEAD")


def merge(two) -> str:
    for rel, body in {CUSTOMER: AFTER, SERVICE: "package pe.saly.core.orders.application;\nclass OrdersService {}\n"}.items():
        (two.product / rel).parent.mkdir(parents=True, exist_ok=True)
        (two.product / rel).write_text(body)
    git(two.product, "add", "-A")
    patch = subprocess.run(["git", "-C", str(two.product), "diff", "--cached", "--binary"], check=True,
                           capture_output=True).stdout
    git(two.product, "reset", "-q", "--hard")
    built = rb.build(two.product, two.product_sha, patch, request=REQUEST, task=two.task, allowed={CUSTOMER, SERVICE})
    git(two.product, "branch", built["branch"], built["commit"])
    record(two, built)
    git(two.product, "merge", "-q", "--no-ff", "-m", "Merge pull request #12 from x", built["branch"])
    return git(two.product, "rev-parse", "HEAD")


def compose(two, name, product_sha, route_sha=None):
    return cs.compose(two.product, product_sha, two.tmp / name, project="saly", request=REQUEST,
                      task=two.second["task_name"], route=two.route, route_sha=route_sha)["composite_sha"]


only_backend = pytest.mark.parametrize("lot", ["BACKEND"], indirect=True)


@only_backend
def test_the_second_lot_is_registered_and_its_proposal_passes_the_gate(two):
    merged = merge(two)
    ref = f"pilot/holdouts/{two.second['task_name']}.oracle.json.age"
    (two.route / ref).write_bytes(b"opaque-offline-fixture")
    git(two.route, "add", "-A", "-f")
    git(two.route, "commit", "-q", "-m", "examen")
    head = git(two.route, "rev-parse", "HEAD")
    git(two.route, "update-ref", "refs/remotes/origin/main", head)
    template = json.loads((two.route / two.second["template_path"]).read_text())
    template["task_spec"].update(base_head_sha=head, source_snapshot_sha256="0" * 64)
    task = two.second["task_name"]
    prepare_native_lot.run(two.route, REQUEST, "SOL-002", task, template, {**two.holdout, "holdout_ref": ref},
                           [{"lot_id": "SOL-001", "merge_sha": merged, "expected_files": [SERVICE, CUSTOMER]}],
                           fetch=lambda *_: two.product)
    receipt = json.loads((two.route / f".lf/worker-context/{task}/receipt.json").read_text())
    assert receipt["reuse_context_attested_changes"][CUSTOMER] == {
        "path": CUSTOMER, "t7_sha256": sha(two.before), "sha256": sha(AFTER), "request": REQUEST,
        "lot": "SOL-001", "merge_sha": merged}
    # The Worker and T40 compose the same workspace and ask the same gate.
    source = two.tmp / "worker"
    cl.prepare(two.route, task, source, fetch=lambda *_: two.product)
    spec = json.loads((two.route / f"pilot/worker_v08/native_tasks/{task}.json").read_text())["task_spec"]
    assert PROOF not in spec["context_path_patterns"]
    patch = (f"diff --git a/{ORDERS} b/{ORDERS}\nnew file mode 100644\n--- /dev/null\n+++ b/{ORDERS}\n"
             "@@ -0,0 +1,2 @@\n+package pe.saly.core.orders.domain;\n+class Orders {}\n")
    with cl.active("saly"):
        assert native_run._reuse_gate(source, spec, patch) == (True, None)
        (source / CUSTOMER).write_text(AFTER + "// otro\n")
        assert native_run._reuse_gate(source, spec, patch) == (True, "REUTILIZACION_INDETERMINADA")


@only_backend
def test_the_proof_appears_only_with_the_merge_and_is_the_same_every_time(two):
    first = compose(two, "before", two.product_sha)
    assert not (two.tmp / "before" / PROOF).exists()
    merged = merge(two)
    with_proof = compose(two, "after", merged)
    value = json.loads((two.tmp / "after" / PROOF).read_text())
    assert value == {"schema_version": ev.INTEGRATIONS_SCHEMA, "request": REQUEST, "lots": [
        {"lot": "SOL-001", "merge_sha": merged, "files": [
            {"path": SERVICE, "sha256": sha((two.product / SERVICE).read_bytes())},
            {"path": CUSTOMER, "sha256": sha(AFTER)}]}]}
    # Later commits, and files of the route not committed, change nothing.
    (two.route / FOLDER / "lots.json").write_text("{}")
    (two.route / f"pilot/worker_v08/native_tasks/{two.task}.json").unlink()
    git(two.route, "commit", "-qam", "después")
    assert compose(two, "again", merged, two.registered) == with_proof
    assert compose(two, "old", two.product_sha, two.registered) == first


@only_backend
def test_a_change_no_lot_of_the_request_made_stays_closed(two):
    merge(two)
    (two.product / CUSTOMER).write_text(AFTER + "// de otra persona\n")
    git(two.product, "commit", "-qam", "otro cambio")
    compose(two, "other", git(two.product, "rev-parse", "HEAD"))
    root = two.tmp / "other"
    with pytest.raises(ev.ReuseEvidenceMissing, match=ev.NO_ATTESTATION):
        ev.attested_change(root, REPORT, CUSTOMER, sha(two.before), sha((root / CUSTOMER).read_bytes()))


@only_backend
def test_an_altered_merge_stops_the_composition(two):
    merge(two)
    (two.product / CUSTOMER).write_text("class Customer {}\n")
    git(two.product, "commit", "-qa", "--amend", "--no-edit")
    with pytest.raises(cs.CompositeError, match="REMOTE_CHAIN_MERGE_ALTERED"):
        compose(two, "altered", git(two.product, "rev-parse", "HEAD"))
    assert not (two.tmp / "altered").exists()


def test_the_sandbox_never_reads_that_proof(tmp_path):
    for rel, value in {ev.ACTIVE_PROJECT: {"project_id": pc.LEGACY_COMMANDS_PROJECT}, PROOF: {
            "schema_version": ev.INTEGRATIONS_SCHEMA, "request": REQUEST, "lots": [
                {"lot": "SOL-001", "merge_sha": "a" * 40, "files": [{"path": "x", "sha256": "b" * 64}]}]}}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(json.dumps(value))
    with pytest.raises(ev.ReuseEvidenceMissing, match=ev.NO_REGISTRY):
        ev.attested_change(tmp_path, REPORT, "x", "c" * 64, "b" * 64)


@only_backend
def test_an_exam_written_before_its_predecessor_is_refused_when_it_is_published(two):
    """E2 (stale_exam) reads the route's merges and never sees the product's.
    It does not have to: publishing (and T40) asks whether the product commit
    the exam was written on already has the predecessor."""
    from pilot.orchestrator.exam_dependencies import pending_dependencies
    from pilot.orchestrator.remote_chain import integrated_in
    from pilot.orchestrator.stale_exam import is_stale
    from pilot.worker_v08.exam_rehearsal import exam_branch_dependency_failure
    task = two.second["task_name"]
    (two.route / f"pilot/holdouts/{task}.oracle.json.age").write_bytes(b"opaque-offline-fixture")
    git(two.route, "add", "-A", "-f")
    git(two.route, "commit", "-q", "-m", "examen antes de tiempo")
    merged = merge(two)
    assert not is_stale(two.route, task, [two.task])
    for commit, missing in ((two.product_sha, ["SOL-001"]), (merged, [])):
        assert pending_dependencies(two.route, REQUEST, task, two.product,
                                    integrated=integrated_in(two.route, two.product, commit)) == missing
        refused = exam_branch_dependency_failure(two.route, REQUEST, task, {
            "product": two.product, "record": {"product_sha": commit}})
        assert refused == ("EXAM_DEPENDENCY_NOT_INTEGRATED:SOL-001" if missing else None)
