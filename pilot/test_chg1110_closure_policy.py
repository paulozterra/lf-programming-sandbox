"""CHG-1110 (owner decision 21/12/2026): Policy C integrates a request's
closure (evidence, chain-complete, deploy package) on its own when
closure_policy verifies it on trusted main.

Offline: the REAL closures of req-1520 (#1551, #1554, #1556) and req-1426
(#1507, #1511, #1515), read pinned to the commits they were integrated on
(CHG-0972): main is the Train merge's first parent and the PR's blobs are its
second parent. The integration PRs first_parent_merges reads from GitHub are
rebuilt from their Train merge commits, and the CI run the package cites is a
fake with that run's identity. No network, no token."""
from __future__ import annotations

import base64
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "pilot"), str(ROOT / "pilot" / "orchestrator")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import auto_integrate as ai  # noqa: E402
import chain_lots  # noqa: E402
from pilot import closure_policy as cp  # noqa: E402
from pilot import pinned_repo  # noqa: E402
from pilot.policy_c_handoff import should_notify  # noqa: E402

REPO = "paulozterra/lf-programming-sandbox"

# Train merges of the real closures: (main = first parent, PR head = second).
E1551 = "5aed415620b2cb13b333dbcaef6969e2ac00d7eb"
C1554 = "db2f25ad3124bf4dffa669e101a47bf1dd70f0be"
D1556 = "541c948cb13263072684950e464402bc28892547"
E1507 = "0482027ad194b18b2737a509100deac8490bdc4e"
C1511 = "2506538279d9c751b238e1399dfd1ec51bf7f298"
D1515 = "d8f1fcaf0675a638b0fe746762240e576b3c1ef2"
# Earlier mains of req-1520: before SOL-001 was integrated (522f33f), right
# after it and before the registry recorded it (7a6e83f).
BEFORE_SOL001 = "522f33fdab8eaf46237891c76b3c98465f3bdc00"
BEFORE_REGISTRY = "7a6e83ffba1d6c23a15a9d48ae28dcdb1716d3ab"

BRANCHES = {E1551: ("lf/evidence/req-1520-7a6e83ffba1d", 1551),
            C1554: ("lf/chain-complete/req-1520-5aed415620b2", 1554),
            D1556: ("lf/deploy-package/req-1520-db2f25ad3124", 1556),
            E1507: ("lf/evidence/req-1426-0268211d9b69", 1507),
            C1511: ("lf/chain-complete/req-1426-af99bce54623", 1511),
            D1515: ("lf/deploy-package/req-1426-8a74ddd7ad8d", 1515)}


def git(*args, cwd=ROOT) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          check=True, timeout=120).stdout


def parents(merge):
    first, second = git("rev-list", "--parents", "-n", "1", merge).split()[1:]
    return first, second


def changed(merge):
    first, second = parents(merge)
    return sorted(git("diff", "--name-only", "--no-renames", first, merge).split())


def blob(sha, path) -> bytes:
    return subprocess.run(["git", "show", f"{sha}:{path}"], cwd=ROOT, capture_output=True,
                          check=True, timeout=120).stdout


_CHECKOUTS: dict[str, Path] = {}


@pytest.fixture(scope="module")
def checkouts(tmp_path_factory):
    yield _CHECKOUTS
    _CHECKOUTS.clear()


def main_at(checkouts, tmp_path_factory, sha) -> Path:
    if sha not in checkouts:
        checkouts[sha] = pinned_repo.checkout(tmp_path_factory.mktemp("main") / sha[:12], sha, paths=None)
    return checkouts[sha]


def offline_pulls(root: Path):
    """pulls/N of the Train merges, rebuilt from the merge commits (the shape
    attest_merge reads: number, merged, merge_commit_sha, base, head)."""
    log = git("log", "--first-parent", "--format=%H%x1f%s%x1f%b%x1e", cwd=root)
    merges = {}
    for record in log.split("\x1e"):
        parts = record.strip("\n").split("\x1f")
        if len(parts) == 3 and (m := re.fullmatch(r"Merge PR #([1-9][0-9]*) via sandbox-train", parts[1])):
            native = re.search(r"Verified native ([a-z][a-z0-9_-]*) run ([1-9][0-9]*)", parts[2])
            ref = f"lf/native-integration/{native.group(1)}-run-{native.group(2)}" if native else "other"
            merges[int(m.group(1))] = (parts[0], ref)
    calls = []

    def api(path):
        number = int(re.fullmatch(r"pulls/([1-9][0-9]*)", path).group(1))
        calls.append(number)
        sha, ref = merges[number]
        return {"number": number, "merged": True, "merge_commit_sha": sha,
                "base": {"ref": "main", "repo": {"full_name": REPO}},
                "head": {"ref": ref, "repo": {"full_name": REPO}}}
    api.calls = calls
    return api


class Api:
    """Fake auto_integrate.GitHub: the PR's blobs and a few reads."""
    def __init__(self, files: dict[str, bytes], *, issue_state="closed", run=None, comments=None):
        self.files, self.issue_state, self.run = files, issue_state, run
        self.comments = list(comments or [])
        self.writes, self.pr = [], None

    def pages(self, path, field, **_):
        if re.fullmatch(r"/issues/[0-9]+/comments", path):
            return copy.deepcopy(self.comments)
        if path.endswith("/files"):
            return [{"filename": p} for p in self.files]
        if path.endswith("/check-runs"):
            return [{"id": i + 100, "name": name, "head_sha": self.pr["head"]["sha"],
                     "status": "completed", "conclusion": "success", "app": {"slug": "github-actions"}}
                    for i, name in enumerate(ai.REQUIRED)]
        raise AssertionError("unexpected pages " + path)

    def request(self, method, path, data=None):
        if method == "POST":
            self.writes.append((path, data))
            if path.endswith("/comments"):
                self.comments.append({"body": data["body"], "user": {"login": ai.BOT}})
            return {}
        if path.startswith("/contents/"):
            name, _ref = path[len("/contents/"):].split("?ref=")
            raw = self.files[name]
            return {"type": "file", "encoding": "base64", "size": len(raw),
                    "content": base64.b64encode(raw).decode("ascii")}
        if re.fullmatch(r"/issues/[0-9]+", path):
            return {"state": self.issue_state}
        if path.startswith("/actions/runs/"):
            return copy.deepcopy(self.run)
        if path.startswith("/actions/jobs/"):
            job = int(path.rsplit("/", 1)[1])
            return {"id": job, "head_sha": self.pr["head"]["sha"],
                    "steps": [{"name": ai.C9_BASELINE_STEP, "status": "completed", "conclusion": "success"}]}
        if path.startswith("/pulls/"):
            return copy.deepcopy(self.pr)
        raise AssertionError("unexpected request " + method + " " + path)


def case(merge, *, main=None, alter=None):
    """(pr, paths, Api) of the real closure PR integrated by ``merge``."""
    _first, head = parents(merge)
    branch, number = BRANCHES[merge]
    paths = changed(merge)
    files = {p: blob(head, p) for p in paths}
    if alter:
        files = {p: alter(p, raw) for p, raw in files.items()}
    pr = {"number": number, "state": "open", "draft": True, "changed_files": len(paths),
          "body": "CP3.6", "labels": [], "user": {"login": ai.BOT},
          "base": {"ref": "main", "repo": {"full_name": REPO}},
          "head": {"ref": branch, "sha": head, "repo": {"full_name": REPO}}}
    run = None
    if branch.startswith("lf/deploy-package/"):
        package = json.loads(files[paths[0]])
        commit = package["identity"]["commit_sha"]
        run = {"id": int(package["quality"]["ci_run"].rsplit("/", 1)[1]), "status": "completed",
               "conclusion": "success", "path": ".github/workflows/ci.yml", "event": "push",
               "head_branch": "main", "head_sha": commit}
    api = Api(files, run=run)
    api.pr = pr
    return pr, paths, api


def verify(checkouts, factory, monkeypatch, merge, *, main=None, alter=None, mutate=None):
    pr, paths, api = case(merge, alter=alter)
    if mutate:
        mutate(pr, paths, api)
    root = main_at(checkouts, factory, main or parents(merge)[0])
    monkeypatch.setattr(chain_lots, "ROOT", root)
    pulls = offline_pulls(root)
    monkeypatch.setattr(chain_lots, "api", pulls)
    calls = [0]
    kind = cp.identity(pr["head"]["ref"])[0]
    result = cp.verify(api, pr, paths, kind, root=root, calls=calls)
    return result, calls[0], api


# -- branch families -----------------------------------------------------------

def test_closure_families_are_policy_c_families():
    kinds = [k for k, _, _ in ai.BRANCH_RULES]
    assert kinds[-3:] == ["evidence", "chain-complete", "deploy-package"]
    for branch, kind in (("lf/evidence/req-1520-7a6e83ffba1d", "evidence"),
                         ("lf/chain-complete/req-1520-5aed415620b2", "chain-complete"),
                         ("lf/deploy-package/req-1520-db2f25ad3124", "deploy-package")):
        assert ai.accepted_branch_kind(branch) == kind and should_notify(branch)
    for branch in ("lf/evidence/req-1520", "lf/chain-complete/req-0-5aed415620b2",
                   "lf/deploy-package/req-1520-DB2F25AD3124", "lf/chain-blocked/req-1520-5aed415620b2",
                   "lf/chain-terminal/req-1520-5aed415620b2"):
        assert ai.accepted_branch_kind(branch) is None


def test_path_gate_is_closed_per_family():
    folder = "pilot/runs/req-1520"
    ok = [f"{folder}/H_REPORT.md", f"{folder}/evidence/SOL-001-7a6e83ffba1d.json",
          "standards/CAMBIOS.md", "standards/changes/CHG-2012.json"]
    roles, chg = cp.split_paths("lf/evidence/req-1520-7a6e83ffba1d", ok)
    assert chg == "standards/changes/CHG-2012.json" and set(roles.values()) == {"report", "evidence"}
    for extra in (f"{folder}/state.json", f"{folder}/lots.json", "pilot/registry/implemented.json",
                  "pilot/runs/req-1426/H_REPORT.md", "standards/changes/CHG-2013.json"):
        with pytest.raises(cp.ClosureBlocked, match="CLOSURE_PATH_NOT_ALLOWED"):
            cp.split_paths("lf/evidence/req-1520-7a6e83ffba1d", ok + [extra])
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_PATH_NOT_ALLOWED"):
        cp.split_paths("lf/chain-complete/req-1520-5aed415620b2",
                       [f"{folder}/H_REPORT.md", "standards/changes/CHG-2013.json"])
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_PATH_NOT_ALLOWED"):
        cp.split_paths("lf/deploy-package/req-1520-db2f25ad3124",
                       ["deploy/packages/req-1520-db2f25ad3124.json", "standards/CAMBIOS.md"])
    pr = {"state": "open", "changed_files": 2, "user": {"login": ai.BOT},
          "base": {"ref": "main", "repo": {"full_name": REPO}},
          "head": {"ref": "lf/deploy-package/req-1520-db2f25ad3124", "sha": "a" * 40,
                   "repo": {"full_name": REPO}}}
    with pytest.raises(ai.PolicyBlocked, match="PR_PATH_NOT_ALLOWED"):
        ai.eligible_pr(pr, ["deploy/packages/req-1520-db2f25ad3124.json", "README.md"])
    assert ai.eligible_pr({**pr, "changed_files": 1},
                          ["deploy/packages/req-1520-db2f25ad3124.json"]) == "deploy-package"


# -- the real closures pass ----------------------------------------------------

@pytest.mark.parametrize("merge", [E1551, C1554, D1556, E1507, C1511, D1515])
def test_real_closure_passes_on_its_main(checkouts, tmp_path_factory, monkeypatch, merge):
    result, calls, api = verify(checkouts, tmp_path_factory, monkeypatch, merge)
    assert result["kind"] == cp.identity(BRANCHES[merge][0])[0]
    assert api.writes == []
    # One pulls/N per Train merge of a native integration since the plan.
    assert calls == (0 if result["kind"] == "deploy-package" else len(chain_lots.api.calls)) and (
        result["kind"] == "deploy-package" or calls >= result["lots"])


# -- negatives -----------------------------------------------------------------

def test_lot_not_integrated_is_not_integrated(checkouts, tmp_path_factory, monkeypatch):
    # Not in the registry yet: a waiting code, without any GitHub read.
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_LOTS_PENDING:.*SOL-001"):
        verify(checkouts, tmp_path_factory, monkeypatch, E1551, main=BEFORE_SOL001)
    assert chain_lots.api.calls == []


def test_registry_without_a_train_merge_is_not_integrated(checkouts, tmp_path_factory, monkeypatch):
    """The registry says all merged, but the history has no Train merge of a
    native integration for SOL-001 (the last lot): definitive, commented on
    the request."""
    root = main_at(checkouts, tmp_path_factory, parents(E1551)[0])
    real = offline_pulls(root)

    def pulls(path):
        row = real(path)
        if row["merge_commit_sha"].startswith("7a6e83ffba1d"):   # SOL-001's Train merge
            row["head"]["ref"] = "lf/native-registration/req1520frontend3-7a6e83ffba1d"
        return row
    pulls.calls = real.calls
    pr, paths, api = case(E1551)
    monkeypatch.setattr(chain_lots, "ROOT", root)
    monkeypatch.setattr(chain_lots, "api", pulls)
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_LOTS_NOT_INTEGRATED:SOL-001"):
        cp.verify(api, pr, paths, "evidence", root=root)


def test_altered_report_is_not_integrated(checkouts, tmp_path_factory, monkeypatch):
    def alter(path, raw):
        return raw + b"\nfuera de closure_report\n" if path.endswith("/H_REPORT.md") else raw
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_REPORT_DRIFT"):
        verify(checkouts, tmp_path_factory, monkeypatch, E1551, alter=alter)


def test_altered_evidence_is_not_integrated(checkouts, tmp_path_factory, monkeypatch):
    def alter(path, raw):
        if "/evidence/SOL-002-" not in path:
            return raw
        row = json.loads(raw)
        row["changed_paths"] = row["changed_paths"][:-1]
        from pilot.orchestrator.pg37_evidence import canonical, digest
        row["evidence_sha256"] = digest({k: v for k, v in row.items() if k != "evidence_sha256"})
        return canonical(row) + b"\n"
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_EVIDENCE_INVALID:SOL-002"):
        verify(checkouts, tmp_path_factory, monkeypatch, E1551, alter=alter)


def test_altered_state_is_not_integrated(checkouts, tmp_path_factory, monkeypatch):
    def alter(path, raw):
        if not path.endswith("/state.json"):
            return raw
        value = json.loads(raw)
        value["downstream_authorized"] = True
        return chain_lots.canonical(value)
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_STATE_DRIFT"):
        verify(checkouts, tmp_path_factory, monkeypatch, C1554, alter=alter)


def test_candidate_waits_for_registry_then_evidence(checkouts, tmp_path_factory, monkeypatch):
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_LOTS_PENDING:SOL-001"):
        verify(checkouts, tmp_path_factory, monkeypatch, C1554, main=BEFORE_REGISTRY)
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_EVIDENCE_PENDING"):
        verify(checkouts, tmp_path_factory, monkeypatch, C1554, main=parents(E1551)[0])


def test_chg_must_declare_exactly_the_pr_paths(checkouts, tmp_path_factory, monkeypatch):
    def alter(path, raw):
        if not path.startswith("standards/changes/"):
            return raw
        value = json.loads(raw)
        value["affected"]["paths"] = value["affected"]["paths"][1:]
        return json.dumps(value).encode()
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_CHG_INVALID"):
        verify(checkouts, tmp_path_factory, monkeypatch, E1551, alter=alter)


def test_deploy_package_needs_the_same_regeneration(checkouts, tmp_path_factory, monkeypatch):
    from pilot.deploy import generate_package as gp, package_v2

    def resealed(path, raw):
        value = json.loads(raw)
        value["risk"]["level"] = "medium" if value["risk"]["level"] == "low" else "low"
        return gp.render(package_v2.seal(value))
    with pytest.raises(cp.ClosureBlocked, match="DEPLOY_PACKAGE_DRIFT"):
        verify(checkouts, tmp_path_factory, monkeypatch, D1556, alter=resealed)

    def unsealed(path, raw):
        value = json.loads(raw)
        value["identity"]["package_sha256"] = "0" * 64
        return gp.render(value)
    with pytest.raises(cp.ClosureBlocked, match="DEPLOY_PACKAGE_DRIFT"):
        verify(checkouts, tmp_path_factory, monkeypatch, D1556, alter=unsealed)


def test_deploy_package_needs_the_closed_request_and_its_main_ci(checkouts, tmp_path_factory, monkeypatch):
    def open_issue(pr, paths, api):
        api.issue_state = "open"
    with pytest.raises(cp.ClosureBlocked, match="CLOSURE_REQUEST_NOT_CLOSED"):
        verify(checkouts, tmp_path_factory, monkeypatch, D1556, mutate=open_issue)

    for field, value in (("head_sha", "f" * 40), ("event", "workflow_dispatch"),
                         ("conclusion", "failure"), ("head_branch", "lf/deploy-package/x")):
        def other_run(pr, paths, api, field=field, value=value):
            api.run[field] = value
        with pytest.raises(cp.ClosureBlocked, match="DEPLOY_CI_RUN_INVALID"):
            verify(checkouts, tmp_path_factory, monkeypatch, D1556, mutate=other_run)
    with pytest.raises(cp.ClosureBlocked, match="DEPLOY_PACKAGE_DUPLICATE"):
        verify(checkouts, tmp_path_factory, monkeypatch, D1556, main=D1556)


# -- Policy C end to end (evaluate_one) ----------------------------------------

def evaluate(checkouts, factory, monkeypatch, merge, **kwargs):
    pr, paths, api = case(merge, alter=kwargs.get("alter"))
    root = main_at(checkouts, factory, kwargs.get("main") or parents(merge)[0])
    monkeypatch.setattr(chain_lots, "ROOT", root)
    monkeypatch.setattr(chain_lots, "api", offline_pulls(root))
    monkeypatch.setattr(ai, "_repository_root_on_path", lambda: root)
    from pilot.orchestrator import request_lifecycle
    monkeypatch.setattr(request_lifecycle, "require_pr_open", lambda branch, paths, reader: None)
    return api, ai.evaluate_one(api, pr["number"])


def test_policy_c_labels_and_dispatches_a_verified_closure(checkouts, tmp_path_factory, monkeypatch, capsys):
    for merge in (E1551, C1554, D1556):
        api, result = evaluate(checkouts, tmp_path_factory, monkeypatch, merge)
        assert result == "LABEL_AND_TRAIN_DISPATCHED"
        assert [w[0] for w in api.writes] == [f"/issues/{BRANCHES[merge][1]}/labels",
                                              "/actions/workflows/sandbox-train.yml/dispatches"]
        assert re.search(r"API_CALLS:POLICY_C_CLOSURE:[0-9]+", capsys.readouterr().err)


def test_policy_c_says_why_once_on_the_request(checkouts, tmp_path_factory, monkeypatch):
    def alter(path, raw):
        return raw + b"\nx\n" if path.endswith("/H_REPORT.md") else raw
    with pytest.raises(ai.PolicyBlocked, match="CLOSURE_REPORT_DRIFT"):
        evaluate(checkouts, tmp_path_factory, monkeypatch, E1551, alter=alter)
    pr, _paths, api = case(E1551, alter=alter)
    # Same PR head and code twice: one comment on the request (req-1520).
    assert cp.notify(api, pr, "evidence", "CLOSURE_REPORT_DRIFT") == "NOTIFIED"
    assert cp.notify(api, pr, "evidence", "CLOSURE_REPORT_DRIFT") == "ALREADY_NOTIFIED"
    assert [w[0] for w in api.writes] == ["/issues/1520/comments"]
    body = api.writes[0][1]["body"]
    assert body.startswith(f"<!-- LF_CLOSURE_AUTO:1551:{pr['head']['sha'][:12]}:CLOSURE_REPORT_DRIFT -->")
    assert "`CLOSURE_REPORT_DRIFT`" in body and "ready-to-merge" in body


def test_waiting_codes_are_not_commented(checkouts, tmp_path_factory, monkeypatch):
    with pytest.raises(ai.PolicyBlocked, match="CLOSURE_LOTS_PENDING"):
        api, _ = evaluate(checkouts, tmp_path_factory, monkeypatch, C1554, main=BEFORE_REGISTRY)
    pr, _paths, api = case(C1554)
    for code in sorted(cp.WAIT):
        assert cp.notify(api, pr, "chain-complete", code + ":x") == "NOT_NOTIFIED"
    assert api.writes == []


def test_owner_label_keeps_the_owner_path(checkouts, tmp_path_factory, monkeypatch):
    """Rule 8: a closure draft the owner labeled is not Policy C's: the sweep
    sends it to evaluate_human_labeled and the event path answers as before
    CHG-1110 (no family: PR_BRANCH_NOT_ALLOWED), never re-verifying it."""
    pr, paths, api = case(E1551)
    api.pr = {**pr, "labels": [{"name": ai.READY_LABEL}]}
    monkeypatch.setattr(ai, "pr_files", lambda api_, number: paths)
    monkeypatch.setattr(cp, "verify", lambda *a, **k: pytest.fail("labeled PR is not re-verified"))
    assert ai.owner_labeled_closure(api.pr) and not ai.owner_labeled_closure(pr)
    with pytest.raises(ai.PolicyBlocked, match="PR_BRANCH_NOT_ALLOWED"):
        ai.evaluate_one(api, 1551)


class LabeledApi(Api):
    """Api plus the label history and the Train runs (R4's reads)."""
    def __init__(self, files, actor, **kwargs):
        super().__init__(files, **kwargs)
        self.events = [{"event": "labeled", "label": {"name": ai.READY_LABEL},
                        "actor": {"login": actor}, "created_at": "2026-12-21T00:00:00Z"}]

    def pages(self, path, field, **kwargs):
        if re.fullmatch(r"/issues/[0-9]+/events", path):
            return copy.deepcopy(self.events)
        return super().pages(path, field, **kwargs)

    def request(self, method, path, data=None):
        if method == "GET" and path.startswith("/actions/workflows/sandbox-train.yml/runs"):
            return {"workflow_runs": []}
        return super().request(method, path, data)


def labeled(checkouts, factory, monkeypatch, merge, actor, alter=None):
    pr, paths, api = case(merge, alter=alter)
    api = LabeledApi(api.files, actor, run=api.run)
    api.pr = {**pr, "labels": [{"name": ai.READY_LABEL}]}
    root = main_at(checkouts, factory, parents(merge)[0])
    monkeypatch.setattr(chain_lots, "ROOT", root)
    monkeypatch.setattr(chain_lots, "api", offline_pulls(root))
    monkeypatch.setattr(ai, "_repository_root_on_path", lambda: root)
    monkeypatch.setattr(ai, "evaluate_human_labeled", lambda api_, number: "OWNER_LABEL_PATH")
    return api


def test_policy_c_own_label_on_a_verified_closure_keeps_r4(checkouts, tmp_path_factory, monkeypatch):
    """Policy C labeled a verified draft and its Train never ran (cancelled or
    lost dispatch): R4 re-dispatches it, as in the other families."""
    api = labeled(checkouts, tmp_path_factory, monkeypatch, E1551, ai.BOT)
    assert ai.evaluate_labeled_closure(api, 1551) == "TRAIN_REDISPATCHED_MISSING"
    assert [w[0] for w in api.writes] == ["/actions/workflows/sandbox-train.yml/dispatches"]


def test_any_other_label_on_a_closure_takes_the_owner_path(checkouts, tmp_path_factory, monkeypatch):
    """The owner's label, or a bot label on a draft that no longer verifies,
    goes to evaluate_human_labeled as before CHG-1110, saying nothing."""
    api = labeled(checkouts, tmp_path_factory, monkeypatch, E1551, "owner-admin")
    monkeypatch.setattr(cp, "verify", lambda *a, **k: pytest.fail("owner label is not re-verified"))
    assert ai.evaluate_labeled_closure(api, 1551) == "OWNER_LABEL_PATH"
    assert api.writes == []
    monkeypatch.undo()
    def alter(path, raw):
        return raw + b"\nx\n" if path.endswith("/H_REPORT.md") else raw
    api = labeled(checkouts, tmp_path_factory, monkeypatch, E1551, ai.BOT, alter=alter)
    assert ai.evaluate_labeled_closure(api, 1551) == "OWNER_LABEL_PATH"
    assert api.writes == []


def test_other_cp36_drafts_keep_their_owner_text():
    source = (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    assert 'branch.startswith(("lf/evidence/", "lf/chain-complete/"))' in source
    assert "Paulo decide ready-to-merge, Train fusiona. " in source
    assert "No merge ni etiqueta automáticos." in source
