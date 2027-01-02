"""CHG-1147 (E3): the integration of a remote lot and the chain that follows it.

The product is a local repository: no network, no token, and nothing is ever
written in the real one."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chain_lots  # noqa: E402
import native_verified_integration as nvi  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from pilot.orchestrator import composite_lot as cl, remote_branch as rb, remote_chain as rc, remote_record as rr  # noqa: E402
from pilot.orchestrator.test_chg1128_composite_source import git  # noqa: E402
from pilot.orchestrator.test_chg1145_remote_registration import DB, REPO, REQUEST, lot, on, prepare  # noqa: E402,F401

MIGRATION, UNDO = DB + "migration/V2__orders.sql", DB + "rollback/U2__orders.sql"


@pytest.fixture
def done(lot, monkeypatch):  # noqa: F811
    """A lot registered from its product and its verified patch."""
    prepare(lot)
    for rel, body in {MIGRATION: "create table orders (id int);\n", UNDO: "drop table orders;\n"}.items():
        (lot.product / rel).parent.mkdir(parents=True, exist_ok=True)
        (lot.product / rel).write_text(body)
    git(lot.product, "add", "-A")
    lot.patch = subprocess.run(["git", "-C", str(lot.product), "diff", "--cached", "--binary"], check=True,
                               capture_output=True).stdout
    git(lot.product, "reset", "-q", "--hard")
    monkeypatch.setattr(nvi, "_require_live_task", lambda *_: None)
    lot.lots = json.loads((lot.route / "pilot/runs" / REQUEST / "lots.json").read_text("utf-8"))
    lot.bindings = {"SOL-001": {"lot_id": "SOL-001", "task_name": lot.task}}
    return lot


def integrate(done, **over):
    return nvi.publish_remote(done.route, nvi.remote_lot(done.route, done.task), done.patch, set(done.writes), 7,
                              fetch=lambda *_: done.product, **{"record": lambda *_: None, **over})


def branch(done) -> str:
    """The lot's branch, as whoever has the permission would leave it."""
    built = rb.build(done.product, done.product_sha, done.patch, request=REQUEST, task=done.task,
                     allowed=set(done.writes))
    git(done.product, "branch", built["branch"], built["commit"])
    record(done, built)
    return built["branch"]


def record(done, built, **over) -> None:
    """The record of CP3.5, as the Train leaves it in the route (CHG-1332)."""
    made = nvi.remote_lot(done.route, done.task)
    path = done.route / rr.relative("pilot/runs", REQUEST, done.task)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({**rr.value_for(made, built, 7), **over}))


def merge(done, *extra) -> str:
    name = branch(done)
    git(done.product, "merge", "-q", "--no-ff", *extra, "-m", f"Merge pull request #12 from paulozterra/{name}", name)
    return git(done.product, "rev-parse", "HEAD")


def opened(done):
    return rc.open_chain(done.route, REQUEST, fetch=lambda *_: done.product)


def test_cp35_builds_the_branch_and_stops_without_permission(done, capsys):
    before = git(done.product, "for-each-ref")
    with pytest.raises(nvi.IntegrationBlocked, match="^CP35_REMOTE_BRANCH_NO_PERMISSION$"):
        integrate(done)
    built = json.loads(capsys.readouterr().err.split("CP35_REMOTE_BRANCH_BUILT:", 1)[1].splitlines()[0])
    assert built["branch"] == f"lf/{REQUEST}/{done.task}" and built["changed_paths"] == done.writes
    assert git(done.product, "for-each-ref") == before
    refs = {}
    result = integrate(done, existing=lambda repo, name: refs.get(name),
                       push=lambda repo, clone, commit, name: refs.update({name: commit}))
    assert result["outcome"] == "CREATED" and refs == {built["branch"]: built["commit"]}


def test_cp35_stops_when_the_product_changed_the_lot_s_files(done):
    (done.product / MIGRATION).parent.mkdir(parents=True, exist_ok=True)
    (done.product / MIGRATION).write_text("select 2;\n")
    git(done.product, "add", "-A")
    git(done.product, "commit", "-q", "-m", "other")
    with pytest.raises(nvi.IntegrationBlocked, match="^CP35_TASK_BASE_STALE$"):
        integrate(done)


def test_a_lot_is_completed_only_by_the_merge_of_its_own_branch(done):
    with opened(done) as chain:
        assert chain.completed(done.lots, done.bindings) == {}
    sha = merge(done)
    with opened(done) as chain:
        assert chain.completed(done.lots, done.bindings) == {"SOL-001": {
            "lot_id": "SOL-001", "merge_sha": sha, "expected_files": done.writes, "task_name": done.task,
            "integration_pr": 12}}
        assert rc.integrated_in(done.route, done.product, chain.tip)(done.task)
        assert not rc.integrated_in(done.route, done.product, done.product_sha)(done.task)


def test_the_same_files_from_another_commit_do_not_complete_it(done):
    git(done.product, "checkout", "-q", "-b", f"lf/{REQUEST}/{done.task}")
    subprocess.run(["git", "-C", str(done.product), "apply", "--index"], input=done.patch, check=True)
    git(done.product, "commit", "-q", "-m", f"{done.task}: lote verificado\n\nLF-Patch-SHA256: {'a' * 64}")
    git(done.product, "checkout", "-q", "main")
    git(done.product, "merge", "-q", "--no-ff", "-m", "Merge", f"lf/{REQUEST}/{done.task}")
    with opened(done) as chain:
        assert chain.completed(done.lots, done.bindings) == {}


def test_a_merge_that_changes_the_verified_files_stops(done):
    git(done.product, "merge", "-q", "--no-ff", "--no-commit", branch(done))
    (done.product / MIGRATION).write_text("create table other (id int);\n")
    git(done.product, "commit", "-qam", "Merge")
    with opened(done) as chain, pytest.raises(rc.RemoteChainBlocked, match="REMOTE_CHAIN_MERGE_ALTERED"):
        chain.completed(done.lots, done.bindings)


def test_a_lot_before_its_predecessor_stops(done):
    merge(done)
    done.lots["lots"][0]["depends_on"] = ["SOL-000"]
    done.lots["lots"].insert(0, {"id": "SOL-000", "write_paths": ["core/pom.xml"], "depends_on": []})
    done.bindings["SOL-000"] = {"lot_id": "SOL-000", "task_name": "req990021contrato1"}
    with opened(done) as chain, pytest.raises(rc.RemoteChainBlocked, match="OUT_OF_ORDER_MERGE"):
        chain.completed(done.lots, done.bindings)


def test_what_changed_since_the_registration_is_read_in_the_product(done):
    record = json.loads((done.route / f"pilot/worker_v08/native_tasks/{done.task}.json").read_text("utf-8"))
    sha = record["task_spec"]["base_head_sha"]
    with opened(done) as chain:
        assert chain.changed_since(sha) == (record["composite"]["route_sha"], set())
    merge(done)
    with opened(done) as chain:
        assert chain.changed_since(sha)[1] == set(done.writes)
        names = [f"lf/{REQUEST}/{done.task}", f"lf/{REQUEST}/{done.task}2", f"lf/{REQUEST}/other1"]
        assert chain.pending(done.task, heads=lambda repo, prefix: names if repo == REPO else []) == names[:2]
        with pytest.raises(rc.RemoteChainBlocked, match="REGISTRATION_INVALID"):
            chain.changed_since("a" * 40)


def test_the_planner_sees_the_product_and_writes_only_in_the_route(done, monkeypatch):
    binding = {"lot_id": "SOL-001", "template_path": f"pilot/runs/{REQUEST}/templates/{done.task}.task.json"}
    stored = json.loads((done.route / binding["template_path"]).read_text("utf-8"))
    changed = {**stored, "old_generator": True}
    (done.route / binding["template_path"]).write_text(json.dumps(changed))
    monkeypatch.delitem(sys.modules, "generate_chain", raising=False)
    with opened(done) as chain:
        with rc.plan_tree(done.route, chain) as tree:
            assert (tree / DB / "migration/V1__base.sql").is_file() and not (tree / "apps").exists()
            fresh = chain_lots.regenerate_template(tree, REQUEST, binding, {}, changed)
        assert json.loads((done.route / binding["template_path"]).read_text("utf-8")) == fresh != changed
        assert git(done.route, "status", "--porcelain", "--", "apps", "core", "frontend") == ""
        assert not (done.route / "core").exists()
        with pytest.raises(rc.RemoteChainBlocked, match="WROTE_PRODUCT"):
            with rc.plan_tree(done.route, chain) as tree:
                (tree / "core/new.txt").write_text("x")


@pytest.mark.parametrize("merged", [False, True])
def test_cp36_reads_the_product_and_stops_before_the_closure(done, monkeypatch, merged):
    if merged:
        merge(done)
    monkeypatch.setattr(chain_lots, "ROOT", done.route)
    monkeypatch.setattr(cl, "fetch_main", lambda *_: done.product)
    monkeypatch.setattr(chain_lots, "request_state", lambda *_, **__: chain_lots.OPEN)
    monkeypatch.setattr("pilot.orchestrator.request_destination.chain_code", lambda *_, **__: None)
    monkeypatch.setattr(chain_lots, "lot_recoveries", lambda *_: {})
    monkeypatch.setattr(chain_lots, "programmer_wake_step", lambda *_: [])
    monkeypatch.setattr(chain_lots, "failed_lots", lambda *_, **__: {})
    monkeypatch.setattr(chain_lots, "completed_lots", lambda *_: pytest.fail("the route's merges were read"))
    out = chain_lots.process_one_plan(REQUEST, done.lots, {"stage": "LOTS_PLANNED"}, done.bindings, "a" * 40,
                                      "PLAN", False, None, None, [])
    assert out == ([{"request": REQUEST, "status": rc.COMPLETE}] if merged else [])


def test_a_sandbox_lot_never_opens_a_product(monkeypatch, tmp_path):
    def never(*_, **__):
        raise AssertionError("a lot of the sandbox fetched a product")
    monkeypatch.setattr(cl, "fetch_main", never)
    with rc.open_chain(ROOT, "req-990022") as chain:
        assert chain is None
        with rc.plan_tree(tmp_path, chain) as tree:
            assert tree == tmp_path
    folder = pc.storage_path("registrations_root", root=tmp_path)
    folder.mkdir(parents=True)
    (folder / "req990022backend1.json").write_text('{"task_spec": {}}')
    monkeypatch.setattr("pilot.config.destinations.request_destination", lambda *_, **__: "sandbox")
    assert nvi.remote_lot(tmp_path, "req990022backend1") is None
