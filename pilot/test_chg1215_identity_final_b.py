"""CHG-1215 (E0, final B): the Train compares the route's repository with a
fixed value from pilot/config/route_identity.py in its five repository guards,
writes the merge subject with merge_subject(number) and sets its git identity
from the module, with the same bytes. GITHUB_REPOSITORY only names the API and
the clone, as before: it never decides alone which repository is the route.

standards/tools/changes.py is not touched: its owner literal stays, listed in
the inventory, and is compared here with OWNER_LOGIN (changes.py also runs
over old trees that have no route_identity.py, see CHG-1214).

unittest style: sandbox-train.yml runs the Train tests with unittest.

No test reaches the network and none has a token: setUpModule removes every
token from the environment and makes every socket connection, DNS lookup and
urlopen fail (NetworkBlocked) for the whole module; a test checks the block.
"""
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "LF_GH_READ_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")


class NetworkBlocked(AssertionError):
    pass


def _blocked(*args, **kwargs):
    raise NetworkBlocked("network access in a CHG-1215 test: " + repr(args)[:120])


_PATCHERS = []


def setUpModule():
    clean = {k: v for k, v in os.environ.items() if k not in TOKENS}
    _PATCHERS.extend([
        patch.dict(os.environ, clean, clear=True),
        patch.object(socket.socket, "connect", _blocked),
        patch.object(socket.socket, "connect_ex", _blocked),
        patch.object(socket, "create_connection", _blocked),
        patch.object(socket, "getaddrinfo", _blocked),
        patch.object(urllib.request, "urlopen", _blocked),
    ])
    for patcher in _PATCHERS:
        patcher.start()


def tearDownModule():
    while _PATCHERS:
        _PATCHERS.pop().stop()

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "pilot"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


train = load("chg1215_sandbox_train", "pilot/sandbox_train.py")
merge = load("chg1215_sandbox_train_merge", "pilot/sandbox_train_merge.py")
ri = load("chg1215_route_identity", "pilot/config/route_identity.py")

ROUTE = "paulozterra/lf-programming-sandbox"
OTHER_REPOS = ("someone/lf-programming-sandbox",      # a fork
               "paulozterra/saly-main",                # another repository of the owner
               "Paulozterra/lf-programming-sandbox",
               "paulozterra/lf-programming-sandbox ",
               "paulozterra/lf-programming-sandbox-fork",
               "")                                     # empty
MISSING = object()
ENVS = (ROUTE, "someone/lf-programming-sandbox", "", MISSING)
SHA = "a" * 40


def repo_field(value):
    return {} if value is MISSING else {"full_name": value}


def env(value):
    """GITHUB_REPOSITORY set to a value, or absent."""
    base = {k: v for k, v in os.environ.items() if k != "GITHUB_REPOSITORY"}
    if value is not MISSING:
        base["GITHUB_REPOSITORY"] = value
    return patch.dict(os.environ, base, clear=True)


def pr(head=ROUTE, draft=False):
    return {"state": "open", "draft": draft, "number": 9, "node_id": "PR_x",
            "base": {"ref": "main"},
            "head": {"ref": "feat/x", "sha": SHA, "repo": repo_field(head)},
            "labels": [{"name": "ready-to-merge"}]}


class NoNetworkNoToken(unittest.TestCase):
    def test_no_token_in_the_environment(self):
        for name in TOKENS:
            self.assertNotIn(name, os.environ)

    def test_every_way_out_is_blocked(self):
        with self.assertRaises(NetworkBlocked):
            socket.create_connection(("api.github.com", 443), timeout=1)
        with self.assertRaises(NetworkBlocked):
            socket.getaddrinfo("api.github.com", 443)
        with socket.socket() as sock, self.assertRaises(NetworkBlocked):
            sock.connect(("140.82.112.6", 443))
        with self.assertRaises(NetworkBlocked):
            urllib.request.urlopen("https://api.github.com/graphql", timeout=1)

    def test_the_trains_own_clients_cannot_leave(self):
        # Without a token, GraphQL stops before building any request.
        with self.assertRaises(KeyError):
            train.graphql("query { viewer { login } }", {})
        # Even with a dummy token, REST and GraphQL hit the block, not GitHub.
        with patch.dict(os.environ, {"GH_TOKEN": "dummy", "GITHUB_REPOSITORY": ROUTE}):
            with self.assertRaises(NetworkBlocked):
                train.graphql("query { viewer { login } }", {})
            with self.assertRaises(NetworkBlocked):
                train._api_once("GET", "/pulls/1", None, (200,))


class Constants(unittest.TestCase):
    def test_route_and_subject_and_identity_have_the_same_bytes(self):
        self.assertEqual(train.route_identity.ROUTE_REPO, ROUTE)
        for n in (1, 9, 1632, 99999999):
            self.assertEqual(train.route_identity.merge_subject(n), f"Merge PR #{n} via sandbox-train")
        self.assertEqual(merge.BOT_NAME, "sandbox-train[bot]")
        self.assertEqual(merge.BOT_EMAIL, "41898282+github-actions[bot]@users.noreply.github.com")

    def test_train_writes_the_module_subject(self):
        source = (ROOT / "pilot/sandbox_train.py").read_text("utf-8")
        self.assertIn('"commit_title": route_identity.merge_subject(number)}', source)
        self.assertNotIn("via sandbox-train\"", source)
        # The run number is validated before it reaches merge_subject.
        self.assertIn('re.fullmatch(r"[1-9][0-9]{0,7}", raw)', source)

    def test_no_guard_reads_the_environment(self):
        source = (ROOT / "pilot/sandbox_train.py").read_text("utf-8")
        reads = [line.strip() for line in source.splitlines() if 'os.environ["GITHUB_REPOSITORY"]' in line]
        # Only the API base and the clone URL, never a comparison.
        self.assertEqual(len(reads), 2, reads)
        self.assertTrue(all("==" not in r and "!=" not in r for r in reads), reads)
        self.assertEqual(source.count("route_identity.ROUTE_REPO"), 5)

    def test_modules_load_from_their_own_path(self):
        for module in (train, merge):
            self.assertEqual(Path(module.route_identity.__file__).resolve(),
                             (ROOT / "pilot/config/route_identity.py").resolve())

    def test_changes_py_owner_literal_matches_the_module(self):
        source = (ROOT / "standards/tools/changes.py").read_text("utf-8")
        found = re.findall(r'c\.get\("approved_by"\)!="([^"]+)"', source)
        self.assertEqual(found, [ri.OWNER_LOGIN])
        inventory = json.loads((ROOT / "pilot/config/route_identity_inventory.json").read_text("utf-8"))
        self.assertEqual(inventory["kinds"]["owner"], {"standards/tools/changes.py": 1})


class Guards(unittest.TestCase):
    """Each guard: a fork, another repository of the owner, other spellings,
    an empty and a missing value are rejected under every GITHUB_REPOSITORY
    (the route's, a fork's, empty, absent); the route's head passes."""

    def test_check_pr(self):
        for e in ENVS:
            with env(e):
                for value in OTHER_REPOS + (MISSING,):
                    with self.subTest(env=e, head=value):
                        with self.assertRaises((train.TrainError, KeyError)) as ctx:
                            train.check_pr(pr(value))
                        if isinstance(ctx.exception, train.TrainError):
                            self.assertEqual(str(ctx.exception), "FORK_REJECTED")
                self.assertIsNone(train.check_pr(pr()))

    def test_ready_if_labeled_draft(self):
        for e in ENVS:
            with env(e):
                for value in OTHER_REPOS + (MISSING,):
                    with self.subTest(env=e, head=value):
                        with patch.object(train, "graphql", side_effect=AssertionError("GraphQL")):
                            with self.assertRaises((train.TrainError, KeyError)) as ctx:
                                train.ready_if_labeled_draft(9, pr(value, draft=True))
                        if isinstance(ctx.exception, train.TrainError):
                            self.assertEqual(str(ctx.exception), "FORK_REJECTED")
                # The route passes the fork gate and reaches the GraphQL step,
                # stubbed here: no request ever leaves the test.
                reached = []
                stop = train.TrainError("STOP_AFTER_GUARD")
                with patch.object(train, "graphql", side_effect=lambda *a: reached.append(a) or (_ for _ in ()).throw(stop)), \
                        patch.object(train, "api", side_effect=stop):
                    with self.assertRaises(train.TrainError) as ctx:
                        train.ready_if_labeled_draft(9, pr(draft=True))
                self.assertNotEqual(str(ctx.exception), "FORK_REJECTED")
                self.assertEqual(len(reached), 1)

    def _runs(self, head, status="action_required"):
        return {"workflow_runs": [{"id": 5, "head_sha": SHA, "event": "pull_request",
                                   "path": ".github/workflows/ci.yml@refs/pull/9/merge",
                                   "status": status, "conclusion": "success", "run_attempt": 1,
                                   "head_repository": repo_field(head)}]}

    def test_approve_pending_runs(self):
        for e in ENVS:
            with env(e):
                for value in OTHER_REPOS + (MISSING,):
                    calls = []
                    with patch.object(train, "api", side_effect=lambda m, p, *a, **k: calls.append(m) or self._runs(value)):
                        train.approve_pending_runs(SHA)
                    self.assertEqual(calls, ["GET"], (e, value))       # never approved
                calls = []
                with patch.object(train, "api", side_effect=lambda m, p, *a, **k: calls.append(m) or self._runs(ROUTE)):
                    train.approve_pending_runs(SHA)
                self.assertEqual(calls, ["GET", "POST"], e)

    def test_pending_approval_runs(self):
        for e in ENVS:
            with env(e):
                for value in OTHER_REPOS + (MISSING,):
                    with patch.object(train, "api", return_value=self._runs(value)):
                        self.assertEqual(train.ci_workflow_runs_for_head(SHA, pending_approval=True), [], (e, value))
                with patch.object(train, "api", return_value=self._runs(ROUTE)):
                    self.assertEqual(len(train.ci_workflow_runs_for_head(SHA, pending_approval=True)), 1, e)

    def test_recovery_foreign_ci(self):
        name = train.REQUIRED[-1]
        found = {n: {"id": i, "status": "completed", "conclusion": "success"}
                 for i, n in enumerate(train.REQUIRED) if n != name}
        for e in ENVS:
            with env(e):
                for value in OTHER_REPOS + (MISSING,):
                    def runs(sha, pending_approval=False, value=value):
                        return [] if pending_approval else self._runs(value, status="completed")["workflow_runs"]
                    with patch.object(train, "ci_workflow_runs_for_head", side_effect=runs):
                        self.assertEqual(train.recover_inconsistent_ci_job(SHA, [name], found, set()),
                                         "RECOVERY_SKIPPED:CI_FOREIGN_REPO", (e, value))

                def route_runs(sha, pending_approval=False):
                    return [] if pending_approval else self._runs(ROUTE, status="completed")["workflow_runs"]
                with patch.object(train, "ci_workflow_runs_for_head", side_effect=route_runs), \
                        patch.object(train, "api", return_value={"jobs": [], "total_count": 1}):
                    self.assertNotEqual(train.recover_inconsistent_ci_job(SHA, [name], found, set()),
                                        "RECOVERY_SKIPPED:CI_FOREIGN_REPO", e)


class GitIdentity(unittest.TestCase):
    def test_configure_bot_identity_writes_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            merge.configure_bot_identity(Path(tmp))
            read = lambda key: subprocess.run(["git", "-C", tmp, "config", "--local", key],
                                              capture_output=True, text=True, check=True).stdout
            self.assertEqual(read("user.name"), "sandbox-train[bot]\n")
            self.assertEqual(read("user.email"), "41898282+github-actions[bot]@users.noreply.github.com\n")

    def test_render_commit_uses_the_same_identity(self):
        source = (ROOT / "pilot/sandbox_train_merge.py").read_text("utf-8")
        self.assertIn('"-c", "user.name=" + BOT_NAME,', source)
        self.assertIn('"-c", "user.email=" + BOT_EMAIL,', source)
        self.assertNotIn("github-actions[bot]@", source.replace('"41898282+" + route_identity.ACTIONS_BOT', ""))


if __name__ == "__main__":
    unittest.main()
