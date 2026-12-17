"""CHG-1023: a test that changes the checkout's git configuration fails."""
from __future__ import annotations

import importlib.util
import subprocess
import textwrap
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("lf_git_config_guard_t", HERE / "git_config_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

pytest_plugins = ["pytester"]


def _git(root, *argv, env=None):
    return subprocess.run(["git", "-C", str(root), *argv], capture_output=True,
                          text=True, check=True, env=env).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("x\n")
    _git(repo, "add", "f.txt")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "commit", "-q", "-m", "base")
    return repo


def test_config_in_a_worktree_is_caught_and_put_back(checkout, tmp_path):
    files = guard.config_files(checkout)
    assert files[0] == (checkout / ".git" / "config").resolve()
    before = guard.snapshot(files)
    work = tmp_path / "work"
    _git(checkout, "worktree", "add", "--detach", str(work), "HEAD")
    # The defect of #1436: config in a worktree lands in the shared config.
    _git(work, "config", "user.name", "T16 offline test")
    _git(work, "config", "user.email", "t16@example.invalid")
    problems = guard.check_and_restore(before)
    assert problems == ["config: user.email", "config: user.name"]
    assert guard.snapshot(files) == before
    assert subprocess.run(["git", "-C", str(checkout), "config", "--local", "--get", "user.name"],
                          capture_output=True).returncode == 1


def test_identity_in_the_environment_leaves_the_config_alone(checkout, tmp_path, monkeypatch):
    files = guard.config_files(checkout)
    before = guard.snapshot(files)
    work = tmp_path / "work"
    _git(checkout, "worktree", "add", "-b", "temp", str(work), "HEAD")
    for var in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(var, "T16 offline test")
    for var in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(var, "t16@example.invalid")
    (work / "g.txt").write_text("y\n")
    _git(work, "add", "g.txt")
    _git(work, "commit", "-q", "-m", "x")
    assert _git(work, "log", "-1", "--format=%an") == "T16 offline test"
    _git(checkout, "worktree", "remove", "--force", str(work))
    _git(checkout, "branch", "-D", "temp")
    assert guard.check_and_restore(before) == []


def test_a_new_worktree_config_file_is_removed(checkout):
    files = guard.config_files(checkout)
    before = guard.snapshot(files)
    files[1].write_text("[user]\n\tname = x\n")
    assert guard.check_and_restore(before) == ["config.worktree: user.name"]
    assert not files[1].exists()


def test_not_a_checkout_has_nothing_to_guard(tmp_path):
    assert guard.config_files(tmp_path / "missing") == []


def test_conftest_fails_the_test_that_changes_the_checkout_config(pytester, checkout):
    """End to end: a test run with the pilot conftest fixture fails by name
    when it changes the configuration, and the next test sees it restored."""
    pytester.makeconftest(textwrap.dedent(f'''
        import importlib.util
        from pathlib import Path
        import pytest
        spec = importlib.util.spec_from_file_location("g", {str(HERE / "git_config_guard.py")!r})
        guard = importlib.util.module_from_spec(spec); spec.loader.exec_module(guard)
        CHECKOUT = Path({str(checkout)!r})

        @pytest.fixture(autouse=True)
        def checkout_git_config_unchanged():
            before = guard.snapshot(guard.config_files(CHECKOUT))
            yield
            problems = guard.check_and_restore(before)
            if problems:
                pytest.fail("the test changed the git configuration of the checkout: "
                            + "; ".join(problems), pytrace=False)
    '''))
    pytester.makepyfile(textwrap.dedent(f'''
        import subprocess
        def test_a_bad_test():
            subprocess.run(["git", "-C", {str(checkout)!r}, "config", "user.name", "X"], check=True)
        def test_next_test_sees_it_restored():
            r = subprocess.run(["git", "-C", {str(checkout)!r}, "config", "--local", "--get",
                                "user.name"], capture_output=True)
            assert r.returncode == 1
    '''))
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*ERROR at teardown of test_a_bad_test*",
                                 "*changed the git configuration of the checkout: config: user.name*"])


def test_the_pilot_conftest_guards_every_test():
    text = (HERE / "conftest.py").read_text("utf-8")
    assert "def checkout_git_config_unchanged" in text
    head = text[:text.index("def checkout_git_config_unchanged")].rstrip().splitlines()[-1]
    assert head == "@pytest.fixture(autouse=True)"


def test_no_test_writes_git_config_into_a_worktree_of_the_checkout():
    """The two tests of the defect set the identity in the environment now."""
    for path in ("orchestrator/test_t16_worker_e2e.py", "orchestrator/test_t17_generated_standards.py"):
        text = (HERE / path).read_text("utf-8")
        assert '"config", "user.' not in text, path
        assert "GIT_AUTHOR_NAME" in text, path
