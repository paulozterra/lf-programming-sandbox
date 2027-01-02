"""CHG-1332: a lot of another repository counts only with the commit CP3.5
recorded in the route.

The product is a local repository: no network, no token, no model, no exam."""
from __future__ import annotations

import json
import subprocess

import pytest

from pilot.orchestrator import remote_branch as rb, remote_chain as rc, remote_record as rr
from pilot.orchestrator import test_chg1147_remote_chain as remote
from pilot.orchestrator.test_chg1128_composite_source import git
from pilot.orchestrator.test_chg1145_remote_registration import REQUEST, lot, on  # noqa: F401
from pilot.orchestrator.test_chg1147_remote_chain import done, integrate, merge, nvi, opened  # noqa: F401

import chain_lots  # noqa: E402  (pilot/orchestrator is on the path by the import above)


def built_for(done, patch=None):  # noqa: F811
    return rb.build(done.product, done.product_sha, patch or done.patch, request=REQUEST, task=done.task,
                    allowed=set(done.writes))


def note(done):  # noqa: F811
    return done.route / rr.relative("pilot/runs", REQUEST, done.task)


def completed(done):  # noqa: F811
    with opened(done) as chain:
        return chain.completed(done.lots, done.bindings)


def forged(done) -> dict:  # noqa: F811
    """Other code with the shape of the lot's commit and an invented hash."""
    tree = built_for(done, done.patch.replace(b"id int", b"id text"))["commit"] + "^{tree}"
    tree = git(done.product, "rev-parse", tree)
    return {"commit": rb._lot_commit(done.product, tree, done.product_sha, done.task, "a" * 64)}


def test_a_commit_that_only_looks_like_the_lot_s_stops_the_chain(done):  # noqa: F811
    fake = forged(done)["commit"]
    assert rb.is_lot_commit(done.product, fake, done.product_sha, done.task)
    remote.record(done, built_for(done))
    git(done.product, "merge", "-q", "--no-ff", "-m", "Merge pull request #12 from x", fake)
    with pytest.raises(rc.RemoteChainBlocked, match="^REMOTE_CHAIN_LOT_NOT_VERIFIED$"):
        completed(done)


def test_without_the_record_the_right_merge_waits_for_it(done):  # noqa: F811
    sha = merge(done)
    kept = note(done).read_bytes()
    note(done).unlink()
    with pytest.raises(rc.RemoteChainBlocked, match="^REMOTE_CHAIN_LOT_NOT_RECORDED$"):
        completed(done)
    note(done).write_bytes(kept)
    assert completed(done)["SOL-001"]["merge_sha"] == sha


@pytest.mark.parametrize("over", [{"task": "req990021datos2"}, {"request": "req-990022"}, {"base": "b" * 40},
                                  {"product_repo": "paulozterra/otro"}, {"commit": "main"}, {"run_id": True},
                                  {"patch_sha256": "x"}, {"schema_version": "V0"}, {"extra": 1}])
def test_a_record_of_something_else_is_refused(done, over):  # noqa: F811
    merge(done)
    note(done).write_text(json.dumps({**json.loads(note(done).read_text()), **over}))
    with pytest.raises(rc.RemoteChainBlocked, match="^REMOTE_RECORD_INVALID$"):
        completed(done)


def test_the_composition_reads_the_record_of_the_route_commit(done):  # noqa: F811
    storage = {"requests_root": "pilot/runs", "registrations_root": "pilot/worker_v08/native_tasks"}
    folder = done.route / "pilot/runs" / REQUEST
    (folder / "chain_plan.json").write_text(json.dumps({"bindings": [done.bindings["SOL-001"]]}))
    tip = merge(done)
    kept = note(done).read_bytes()
    note(done).unlink()
    commits = {}
    for name, body in (("without", None), ("with", kept)):
        if body:
            note(done).write_bytes(body)
        git(done.route, "add", "-A", "-f")
        git(done.route, "commit", "-q", "-m", name)
        commits[name] = git(done.route, "rev-parse", "HEAD")
    note(done).unlink()                     # the files of the checkout do not count
    found = rc.integrated_files(done.route, commits["with"], done.product, tip, REQUEST, storage)
    assert [row["merge_sha"] for row in found["lots"]] == [tip]
    with pytest.raises(rc.RemoteChainBlocked, match="NOT_RECORDED"):
        rc.integrated_files(done.route, commits["without"], done.product, tip, REQUEST, storage)


# ------------------------------------------------------------------ CP3.5

def test_cp35_records_before_it_pushes_and_never_without_permission(done):  # noqa: F811
    seen, refs = [], {}
    go = {"existing": lambda repo, name: refs.get(name),
          "push": lambda repo, clone, commit, name: (seen.append("push"), refs.update({name: commit})),
          "record": lambda root, made, built, run: seen.append((made["task"], built["commit"], run))}
    with pytest.raises(nvi.IntegrationBlocked, match="NO_PERMISSION"):
        integrate(done, record=go["record"])
    assert seen == []
    built = built_for(done)
    assert integrate(done, **go)["outcome"] == "CREATED"
    assert seen == [(done.task, built["commit"], 7), "push"]
    assert integrate(done, **go)["outcome"] == "ALREADY_THERE"
    assert seen[2:] == [(done.task, built["commit"], 7)]


def test_cp35_pushes_nothing_when_the_record_fails_or_the_branch_is_another_s(done):  # noqa: F811
    def fail(*_):
        raise rr.RemoteRecordBlocked("REMOTE_RECORD_CONFLICT")
    never = lambda *_: pytest.fail("called")  # noqa: E731
    with pytest.raises(nvi.IntegrationBlocked, match="^CP35_REMOTE_RECORD_CONFLICT$"):
        integrate(done, existing=lambda *_: None, push=never, record=fail)
    with pytest.raises(nvi.IntegrationBlocked, match="^CP35_REMOTE_BRANCH_CONFLICT$"):
        integrate(done, existing=lambda *_: "c" * 40, push=never, record=never)


# ------------------------------------------------------------------ draft

@pytest.fixture
def drafts(done, monkeypatch):  # noqa: F811
    """chain_lots' draft primitives over the local route: nothing leaves it."""
    done.made, done.open, done.heads = [], [], ""

    def run(*args, **_):
        return done.heads if args[1] == "ls-remote" else git(done.route, *args[1:])

    def draft(tree, branch, request, paths, reason, title):
        done.made.append((branch, request, paths, json.loads((tree / paths[0]).read_text())))
        return {}
    from pilot.orchestrator import chain_lots as cl
    monkeypatch.setattr(cl, "run", run)
    monkeypatch.setattr(cl, "pending_draft", lambda prefix: prefix in done.open)
    monkeypatch.setattr(cl, "worktree", lambda base, branch, prepare: prepare(done.route))
    monkeypatch.setattr(cl, "draft", draft)
    done.lot = nvi.remote_lot(done.route, done.task)
    return done


def test_one_draft_with_only_the_record(drafts):
    built = built_for(drafts)
    branch = f"lf/chain-lot/{REQUEST}-{built['commit'][:12]}"
    assert rr.draft(drafts.route, drafts.lot, built, 7) == "DRAFTED"
    value = {"schema_version": rr.SCHEMA, "request": REQUEST, "task": drafts.task, "run_id": 7,
             "product_repo": drafts.lot["product_repo"], "base": drafts.product_sha, "commit": built["commit"],
             "patch_sha256": built["patch_sha256"]}
    assert drafts.made == [(branch, REQUEST, [f"pilot/runs/{REQUEST}/remote_lots/{drafts.task}.json"], value)]
    # Once on main, another run that built the same commit adds nothing; another commit stops.
    assert rr.draft(drafts.route, drafts.lot, built, 8) == "RECORDED"
    with pytest.raises(rr.RemoteRecordBlocked, match="^REMOTE_RECORD_CONFLICT$"):
        rr.draft(drafts.route, drafts.lot, {**built, "commit": "d" * 40}, 8)
    assert len(drafts.made) == 1


def test_no_second_draft_and_a_loose_branch_stops(drafts):
    built = built_for(drafts)
    drafts.open = [f"lf/chain-lot/{REQUEST}-{built['commit'][:12]}"]
    assert rr.draft(drafts.route, drafts.lot, built, 7) == "PENDING"
    drafts.open, drafts.heads = [], "sha\trefs/heads/x"
    with pytest.raises(rr.RemoteRecordBlocked, match="BRANCH_WITHOUT_PR"):
        rr.draft(drafts.route, drafts.lot, built, 7)
    assert drafts.made == []


def test_the_draft_belongs_to_its_request_and_policy_c_never_takes_it():
    from pilot import auto_integrate
    from pilot.orchestrator import closed_request_drafts as crd, request_lifecycle as rl
    branch = f"lf/chain-lot/{REQUEST}-0123456789ab"
    assert rr.DRAFT_PREFIX == "lf/chain-lot/"
    assert rl.request_ids_for_pr(branch, []) == {REQUEST}
    assert crd.BRANCH.fullmatch(branch).group(1) == REQUEST
    assert auto_integrate.accepted_branch_kind(branch) is None
    out = subprocess.run(["git", "grep", "-l", "-F", "lf/chain-lot", "--", "pilot", ".github"],
                         cwd=chain_lots.ROOT, capture_output=True, text=True, check=False).stdout.split()
    assert set(out) <= {"pilot/config/route_identity.py", "pilot/orchestrator/remote_record.py",
                        "pilot/orchestrator/test_chg1332_verified_record.py", "pilot/test_chg1204_route_identity.py",
                        "pilot/worker_v08/test_s2_r1.py"}
