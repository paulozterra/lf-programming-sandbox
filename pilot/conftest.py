"""Synthetic project fixture for pilot pytest tests.

Every test using tmp_path receives an explicit, validated project configuration
at that checkout root. Production paths never fall back when config is missing.
"""
from pathlib import Path
import shutil

import pytest


@pytest.fixture(autouse=True)
def configured_pilot_checkout(request):
    if "tmp_path" not in request.fixturenames:
        return
    root = request.getfixturevalue("tmp_path")
    source = Path(__file__).resolve().parent / "config"
    target = root / "pilot/config"
    (target / "projects").mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / "active_project.json", target / "active_project.json")
    shutil.copy2(source / "projects/sandbox.json", target / "projects/sandbox.json")


# CHG-0813: hermetic product tree for route tests.
#
# A route test that reads the product of the live checkout (apps/, frontend/,
# contracts/, the Flyway migrations, the implemented registry) breaks as soon
# as a legitimate request changes the product: a DATA lot that adds V2 broke
# test_t7_schema_index in the integration PR of req-1095. Such a test reads
# instead this tree: every file of one fixed main commit, written from its git
# blobs (no checkout, no working-tree conversion). The pin only moves by an
# explicit change of this constant; a test never follows main.
PRODUCT_PIN = "c5e790f6880389886e7b893a39e05ce965db7acf"   # main, 05/12/2026 (PR #1111): only V1__sbx_b2b_login


def materialize_commit(repo: Path, sha: str, dest: Path) -> Path:
    """Write every regular file of commit `sha` of `repo` under `dest`, byte
    for byte. Fails closed: an unknown commit (shallow clone), a symlink or a
    submodule in the tree is an error, never a partial tree."""
    import subprocess
    if not isinstance(sha, str) or len(sha) != 40:
        raise ValueError("PINNED_PRODUCT_SHA_INVALID")
    listing = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", sha],
                             capture_output=True, check=False)
    if listing.returncode != 0:
        raise RuntimeError("PINNED_PRODUCT_COMMIT_UNAVAILABLE:" + sha +
                           " (the CI checkout needs fetch-depth: 0)")
    rows = []
    for record in listing.stdout.split(b"\0"):
        if not record:
            continue
        meta, _, name = record.partition(b"\t")
        mode, kind, blob = meta.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise RuntimeError("PINNED_PRODUCT_ENTRY_UNSUPPORTED:" + name.decode("utf-8", "replace"))
        rows.append((name.decode("utf-8"), blob.decode("ascii")))
    batch = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"],
                           input="".join(blob + "\n" for _, blob in rows).encode("ascii"),
                           capture_output=True, check=True).stdout
    offset = 0
    for name, blob in rows:
        header_end = batch.index(b"\n", offset)
        header = batch[offset:header_end].split()
        if header[0].decode("ascii") != blob or header[1] != b"blob":
            raise RuntimeError("PINNED_PRODUCT_BLOB_MISMATCH:" + name)
        size = int(header[2])
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(batch[header_end + 1:header_end + 1 + size])
        offset = header_end + 1 + size + 1
    return dest


@pytest.fixture(scope="session")
def pinned_product(tmp_path_factory):
    """(root, sha): the repository tree at PRODUCT_PIN, read-only by contract."""
    repo = Path(__file__).resolve().parents[1]
    root = materialize_commit(repo, PRODUCT_PIN, tmp_path_factory.mktemp("pinned-product"))
    return root, PRODUCT_PIN


# CHG-0845: no test reaches GitHub through the gh CLI.
#
# Before, a test that shelled out to gh by mistake passed in CI only because
# its step has no GH_TOKEN (gh fails at once), and made real reads on any
# machine with an authenticated gh (B3, CHG-0842). Every pilot test now runs
# with a fake gh first on PATH that records its arguments and fails (exit 97),
# with no GitHub token in the environment, an empty gh config directory and an
# unroutable GH_HOST (where the POSIX fake cannot run, the real gh still has
# no credentials and no reachable host). A test that calls it fails, unless
# it is marked gh_unavailable: it exercises the route with GitHub unavailable
# and only needs gh to fail, offline. A test with its own fake gh earlier on
# PATH (test_m3_github_reader, test_route_read_token, ...) is unaffected.
GH_TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
                      "GITHUB_ENTERPRISE_TOKEN", "LF_GH_READ_TOKEN")
FAKE_GH_EXIT = 97


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "gh_unavailable: the test runs the route with GitHub unavailable; "
        "its gh calls reach the offline fake gh and fail (pilot/conftest.py)")


@pytest.fixture(scope="session")
def _fake_gh_bin(tmp_path_factory):
    base = tmp_path_factory.mktemp("fake-gh")
    log = base / "calls.log"
    log.write_text("")
    (base / "config").mkdir()
    gh = base / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_bytes((
        "#!/bin/sh\n"
        f"printf '%s\n' \"$*\" >> '{log}'\n"
        "echo 'LF_TEST_GH_DISABLED: gh is disabled in pilot tests (pilot/conftest.py)' >&2\n"
        f"exit {FAKE_GH_EXIT}\n").encode())
    gh.chmod(0o755)
    return gh.parent, base / "config", log


@pytest.fixture(autouse=True)
def no_real_gh_in_tests(request, _fake_gh_bin, monkeypatch):
    import os
    bin_dir, config_dir, log = _fake_gh_bin
    for name in GH_TOKEN_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GH_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("GH_HOST", "lf-tests.invalid")
    monkeypatch.setenv("GH_PROMPT_DISABLED", "1")
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    before = log.stat().st_size
    yield
    with log.open("rb") as handle:
        handle.seek(before)
        calls = handle.read().decode("utf-8", "replace").splitlines()
    if calls and request.node.get_closest_marker("gh_unavailable") is None:
        pytest.fail("a test shelled out to gh (no network in tests; stub the call or "
                    "mark the test gh_unavailable): " + "; ".join(c[:160] for c in calls[:3]),
                    pytrace=False)


# CHG-1023: no test changes the git configuration of the checkout.
#
# A worktree of the real checkout shares its .git/config: `git config
# user.name` there changed the author of every later commit made from the
# checkout (#1436, "T16 offline test"). Each test now runs between a snapshot
# and a comparison of the checkout's configuration files; a test that changed
# them fails and the files are put back. See pilot/git_config_guard.py.
_CHECKOUT = Path(__file__).resolve().parents[1]


def _guard():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "lf_git_config_guard", Path(__file__).resolve().parent / "git_config_guard.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_GIT_CONFIG_GUARD = _guard()


@pytest.fixture(scope="session")
def _checkout_git_config_files():
    return _GIT_CONFIG_GUARD.config_files(_CHECKOUT)


@pytest.fixture(autouse=True)
def checkout_git_config_unchanged(_checkout_git_config_files):
    before = _GIT_CONFIG_GUARD.snapshot(_checkout_git_config_files)
    yield
    problems = _GIT_CONFIG_GUARD.check_and_restore(before)
    if problems:
        pytest.fail("the test changed the git configuration of the checkout (it was put "
                    "back; set the identity with GIT_AUTHOR_*/GIT_COMMITTER_* or use a "
                    "repository under tmp_path): " + "; ".join(problems), pytrace=False)
