"""CHG-0821: CI runs the Train's whitespace check and names CRLF, offline.

Synthetic cases run in throwaway git repositories; the real case is #1120,
whose CRLF commit passed CI and was rejected by the Train (run 47602933293).
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pilot"))
import diff_check  # noqa: E402

# #1120: base main, the CRLF head the Train rejected, and the LF fix it merged.
BASE_1120 = "c5e790f6880389886e7b893a39e05ce965db7acf"
CRLF_1120 = "cedf67f7"
FIXED_1120 = "baf87a65"


def run(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class Repo:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        run(self.path, "init", "-q", "-b", "main")
        run(self.path, "config", "user.name", "t")
        run(self.path, "config", "user.email", "t@example.invalid")
        run(self.path, "config", "core.autocrlf", "false")

    def commit(self, files: dict, message="c"):
        for name, data in files.items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        run(self.path, "add", "-A")
        run(self.path, "commit", "-q", "-m", message)

    def branch(self, name):
        run(self.path, "checkout", "-q", "-b", name)

    def check(self):
        return diff_check.check(str(self.path), "main", "HEAD")


class DiffCheck(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.tmp.cleanup)
        self.repo.commit({"a.py": b"x = 1\n"})
        self.repo.branch("pr")

    def test_lf_changes_pass(self):
        self.repo.commit({"a.py": b"x = 1\ny = 2\n", "b.md": b"# t\n"})
        self.assertEqual(self.repo.check(), [])

    def test_a_crlf_file_is_named(self):
        self.repo.commit({"b.py": b"a = 1\r\nb = 2\r\n"})
        findings = self.repo.check()
        self.assertIn("CI_FIN_DE_LINEA_CRLF:b.py:2", findings)
        self.assertTrue(any(f.startswith("CI_ESPACIOS_GIT_DIFF_CHECK:b.py:1:") for f in findings))

    def test_a_whole_file_turned_crlf_is_named(self):
        self.repo.commit({"a.py": b"x = 1\r\n"})
        self.assertIn("CI_FIN_DE_LINEA_CRLF:a.py:1", self.repo.check())

    def test_trailing_spaces_fail_like_the_train(self):
        self.repo.commit({"a.py": b"x = 1   \n"})
        findings = self.repo.check()
        self.assertTrue(findings)
        self.assertFalse(any(f.startswith("CI_FIN_DE_LINEA_CRLF") for f in findings))

    def test_whitespace_already_on_main_is_not_the_branch_s_fault(self):
        repo = Repo()
        self.addCleanup(repo.tmp.cleanup)
        repo.commit({"old.txt": b"legacy\r\n", "a.py": b"x = 1\n"})
        repo.branch("pr")
        repo.commit({"a.py": b"x = 2\n"})
        self.assertEqual(repo.check(), [])

    def test_binary_files_are_not_text(self):
        self.repo.commit({"k.age": b"age\x00\r\n\xff\r\n"})
        self.assertEqual(self.repo.check(), [])

    def test_missing_base_fails_closed(self):
        self.assertEqual(diff_check.check(str(self.repo.path), "nope", "HEAD"),
                         ["DIFF_CHECK_BASE_UNAVAILABLE:nope"])

    def test_cli_exit_codes(self):
        self.assertEqual(diff_check.main(["--root", str(self.repo.path), "--base", "main"]), 0)
        self.repo.commit({"c.py": b"z = 3\r\n"})
        self.assertEqual(diff_check.main(["--root", str(self.repo.path), "--base", "main"]), 1)


class RealCase1120(unittest.TestCase):
    """The pinned commits are in main's history (merged by the Train)."""

    def test_the_crlf_head_of_1120_fails_and_its_fix_passes(self):
        for sha in (BASE_1120, CRLF_1120, FIXED_1120):
            found = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", sha + "^{commit}"],
                                   capture_output=True)
            self.assertEqual(found.returncode, 0, "PINNED_COMMIT_UNAVAILABLE:" + sha)
        findings = diff_check.check(str(ROOT), BASE_1120, CRLF_1120)
        self.assertIn("CI_FIN_DE_LINEA_CRLF:pilot/conftest.py", " ".join(findings))
        self.assertIn("CI_FIN_DE_LINEA_CRLF:pilot/orchestrator/test_t7_schema_index.py",
                      " ".join(findings))
        self.assertEqual(diff_check.check(str(ROOT), BASE_1120, FIXED_1120), [])


if __name__ == "__main__":
    unittest.main()
