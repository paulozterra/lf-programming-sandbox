"""CHG-1143 (E3 B4): the verified lot's branch in the product's repository.
A local bare repository stands for the remote: no network, no token."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from pilot.config import destinations  # noqa: E402
from pilot.orchestrator import remote_branch as rb  # noqa: E402
from pilot.orchestrator.test_chg1128_composite_source import PRODUCT, git, make  # noqa: E402

LOT = {"request": "req-990021", "task": "req990021backend1"}
BRANCH = "lf/req-990021/req990021backend1"
NEW = "core/src/main/java/N.java"
ALLOWED = {NEW, "core/pom.xml"}


@pytest.fixture
def repo(tmp_path):
    product, sha = make(tmp_path / "product", PRODUCT)
    git(product, "branch", "-M", "main")
    remote = tmp_path / "remote.git"
    git(tmp_path, "clone", "-q", "--bare", str(product), str(remote))
    return SimpleNamespace(product=product, sha=sha, remote=remote)


def patch(repo, changes: dict) -> bytes:
    for name, body in changes.items():
        path = repo.product / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink() if body is None else path.write_text(body)
    git(repo.product, "add", "-A", "-f")
    out = subprocess.run(["git", "-C", str(repo.product), "diff", "--cached", "--binary", "--no-renames"],
                         check=True, capture_output=True).stdout
    git(repo.product, "reset", "-q", "--hard")
    return out


def build(repo, changes=None, **over):
    data = patch(repo, changes or {NEW: "class N {}\n", "core/pom.xml": "<project>1</project>\n"})
    return rb.build(repo.product, repo.sha, data, **{**LOT, "allowed": ALLOWED, **over})


def existing(repo):
    def ask(name, branch):
        assert name == "paulozterra/saly-main"
        out = git(repo.remote, "for-each-ref", "--format=%(objectname)", "refs/heads/" + branch)
        return out or None
    return ask


def push(repo):
    return lambda name, clone, commit, branch: rb.git_push(str(repo.remote), clone, commit, branch)


@pytest.fixture
def on(monkeypatch):
    value = {name: dict(item) for name, item in destinations.load().items()}
    value["saly"]["enabled"] = True
    monkeypatch.setattr(destinations, "load", lambda **_: value)


def test_one_commit_on_the_product_with_the_same_sha(repo):
    before = git(repo.product, "for-each-ref"), git(repo.product, "status", "--porcelain")
    one, two = build(repo), build(repo)
    assert one == two and one["branch"] == BRANCH and one["changed_paths"] == sorted(ALLOWED)
    assert git(repo.product, "rev-parse", one["commit"] + "^") == repo.sha
    assert git(repo.product, "show", one["commit"] + ":" + NEW) == "class N {}"
    assert before == (git(repo.product, "for-each-ref"), git(repo.product, "status", "--porcelain"))


@pytest.mark.parametrize("changes", [
    {"README.md": "fuera\n"}, {"core/pom.xml": None}, {"pilot/x.py": "x\n"},
    {"Standards/x": "x\n"}, {".lf/x": "x\n"}, {"analysis/x": "x\n"}])
def test_out_of_scope_deleted_and_route_paths_stop(repo, changes):
    allowed = ALLOWED | ({name for name in changes} - {"README.md"})
    with pytest.raises(rb.RemoteBranchBlocked, match="REMOTE_BRANCH_SCOPE_INVALID"):
        build(repo, changes, allowed=allowed)


def test_a_link_stops(repo):
    data = (f"diff --git a/{NEW} b/{NEW}\nnew file mode 120000\n--- /dev/null\n+++ b/{NEW}\n"
            "@@ -0,0 +1 @@\n+/etc/passwd\n\\ No newline at end of file\n").encode()
    with pytest.raises(rb.RemoteBranchBlocked, match="REMOTE_BRANCH_SCOPE_INVALID"):
        rb.build(repo.product, repo.sha, data, allowed=ALLOWED, **LOT)


@pytest.mark.parametrize("data,code", [
    (b"", "PATCH_INVALID"), (b"\0", "PATCH_INVALID"), (b"x" * 1_000_001, "PATCH_INVALID"),
    (b"diff --git a/core/pom.xml b/core/pom.xml\n--- a/core/pom.xml\n+++ b/core/pom.xml\n"
     b"@@ -1 +1 @@\n-otro\n+x\n", "PATCH_DOES_NOT_APPLY")], ids=["empty", "nul", "big", "stale"])
def test_a_bad_patch_stops(repo, data, code):
    with pytest.raises(rb.RemoteBranchBlocked, match=code):
        rb.build(repo.product, repo.sha, data, allowed=ALLOWED, **LOT)


def test_a_task_of_another_request_stops(repo):
    with pytest.raises(rb.RemoteBranchBlocked, match="REMOTE_BRANCH_TASK_INVALID"):
        build(repo, request="req-990022")


def test_today_it_stops_because_the_destination_is_off(repo):
    def never(*_):
        raise AssertionError("touched the remote")
    for name in ("saly", "sandbox", "otro"):
        with pytest.raises(rb.RemoteBranchBlocked, match="REMOTE_BRANCH_NOT_ENABLED"):
            rb.publish(repo.product, build(repo), destination=name, existing=never, push=never)


def test_without_permission_it_stops(repo, on):
    with pytest.raises(rb.RemoteBranchBlocked, match="REMOTE_BRANCH_NO_PERMISSION"):
        rb.publish(repo.product, build(repo), destination="saly")


def test_creates_once_and_repeating_changes_nothing(repo, on):
    main, built = git(repo.remote, "rev-parse", "main"), build(repo)
    go = {"destination": "saly", "existing": existing(repo), "push": push(repo)}
    assert rb.publish(repo.product, built, **go) == "CREATED"
    assert rb.publish(repo.product, built, **go) == "ALREADY_THERE"
    assert git(repo.remote, "rev-parse", BRANCH) == built["commit"]
    assert git(repo.remote, "rev-parse", "main") == main
    other = build(repo, {NEW: "class Otro {}\n"})
    with pytest.raises(rb.RemoteBranchBlocked, match="REMOTE_BRANCH_CONFLICT"):
        rb.publish(repo.product, other, **go)
    # Somebody created it between the question and the push.
    with pytest.raises(rb.RemoteBranchBlocked, match="REMOTE_BRANCH_PUSH_REFUSED"):
        rb.publish(repo.product, other, **{**go, "existing": lambda *_: None})
    assert git(repo.remote, "rev-parse", BRANCH) == built["commit"]


def test_nobody_uses_it_yet():
    found = subprocess.run(["git", "grep", "-lE", "import remote_branch|remote_branch[.]py", "--", "*.py", "*.yml"], cwd=ROOT,
                           capture_output=True, text=True).stdout.split()
    assert set(found) <= {"pilot/orchestrator/remote_branch.py", ".github/workflows/ci.yml",
                          "pilot/orchestrator/test_chg1143_remote_branch.py",
                          "pilot/orchestrator/test_chg1332_verified_record.py",
                          "pilot/orchestrator/test_chg1128_composite_source.py"}      # its list of users
