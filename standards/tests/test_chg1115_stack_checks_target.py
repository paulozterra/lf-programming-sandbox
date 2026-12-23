"""CHG-1115: checks que corren contra otro repo (target_repo + --root) y su clasificación.

- validate_ci exime de COMMAND_DRIFT solo al check que declara expresamente otro repo;
  un check del sandbox que falte en ci.yml sigue fallando.
- run exige --root (un clon de ese repo) para esos checks y lo rechaza para los del sandbox.
- changes.py clasifica un check o conjunto nuevo y versiona una skill nueva.
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import changes  # noqa: E402
import stack_checks  # noqa: E402

CI = (ROOT.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8")
CHECKS_PATH = "standards/skills/checks/stack-checks.json"
TARGET = "paulozterra/saly-main"


def with_target_set(cfg, **check):
    cfg = copy.deepcopy(cfg)
    row = {"cwd": "core", "argv": ["mvn", "-B", "-ntp", "spotless:check"], "status": "shadow",
           "target_repo": TARGET}
    row.update(check)
    row = {k: v for k, v in row.items() if v is not None}
    cfg["checks"]["fixture-target"] = row
    cfg["sets"]["fixture-target"] = ["fixture-target"]
    return cfg


class ValidateCiTests(unittest.TestCase):
    def setUp(self):
        self.cfg = stack_checks.load()

    def test_current_sources_unchanged(self):
        self.assertEqual(stack_checks.validate_ci(self.cfg, CI), [])
        self.assertEqual(stack_checks.validate_checks(self.cfg), [])

    def test_check_that_declares_another_repo_is_exempt(self):
        self.assertEqual(stack_checks.validate_ci(with_target_set(self.cfg), CI), [])

    def test_same_check_without_declared_repo_still_drifts(self):
        cfg = with_target_set(self.cfg, target_repo=None)
        self.assertEqual(stack_checks.validate_ci(cfg, CI), ["COMMAND_DRIFT"])

    def test_sandbox_check_missing_from_ci_still_fails(self):
        # Prueba negativa pedida por el owner: con un check de otro repo al lado,
        # un check del sandbox que ci.yml deja de correr sigue dando COMMAND_DRIFT.
        cfg = with_target_set(self.cfg)
        masked = CI.replace("--check-id spring-verify", "--check-id spring-verify-gone")
        self.assertNotEqual(masked, CI)
        self.assertIn("COMMAND_DRIFT", stack_checks.validate_ci(cfg, masked))
        self.assertIn("COMMAND_DRIFT", stack_checks.validate_ci(self.cfg, masked))

    def test_target_repo_must_be_another_valid_repo(self):
        own = stack_checks.route_repo()
        self.assertTrue(own)
        for value in (own, own.upper(),
                      "saly-main", "", "a/b/c", 7, "https://github.com/paulozterra/saly-main"):
            with self.subTest(value=value):
                cfg = with_target_set(self.cfg, target_repo=value)
                found = stack_checks.validate_ci(cfg, CI)
                self.assertIn("TARGET_REPO_INVALID", found)
                self.assertIn("COMMAND_DRIFT", found)

    def test_unknown_route_repo_fails_closed(self):
        saved = stack_checks.route_repo
        stack_checks.route_repo = lambda: None
        try:
            found = stack_checks.validate_ci(with_target_set(self.cfg), CI)
        finally:
            stack_checks.route_repo = saved
        self.assertEqual(found, ["COMMAND_DRIFT", "TARGET_REPO_INVALID"])

    def test_literal_argv_in_ci_still_drifts_for_target_checks(self):
        cfg = with_target_set(self.cfg)
        ci = CI + "\n      - run: mvn -B -ntp spotless:check\n"
        self.assertIn("COMMAND_DRIFT", stack_checks.validate_ci(cfg, ci))


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        cfg = stack_checks.load()
        probe = ["python3", "-c",
                 "import pathlib,sys;sys.exit(0 if pathlib.Path('marker').exists() else 3)"]
        cfg = with_target_set(cfg, argv=probe, status="blocking")
        cfg["checks"]["fixture-shadow"] = dict(cfg["checks"]["fixture-target"], status="shadow")
        cfg["sets"]["fixture-shadow"] = ["fixture-shadow"]
        self.checks = base / "stack-checks.json"
        self.checks.write_text(json.dumps(cfg), encoding="utf-8")
        self.clone = base / "clone"
        (self.clone / "core").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.clone)], check=True)
        self.set_origin("https://github.com/paulozterra/Saly-main.git")
        self.saved = stack_checks.CHECKS
        stack_checks.CHECKS = self.checks

    def tearDown(self):
        stack_checks.CHECKS = self.saved
        self.tmp.cleanup()

    def set_origin(self, url):
        subprocess.run(["git", "-C", str(self.clone), "remote", "remove", "origin"],
                       capture_output=True, check=False)
        subprocess.run(["git", "-C", str(self.clone), "remote", "add", "origin", url], check=True)

    def test_runs_in_the_component_of_the_clone(self):
        (self.clone / "core/marker").write_text("x")
        self.assertEqual(stack_checks.run("fixture-target", root=str(self.clone)), 0)
        (self.clone / "core/marker").unlink()
        self.assertEqual(stack_checks.run("fixture-target", root=str(self.clone)), 1)
        self.assertEqual(stack_checks.run("fixture-shadow", root=str(self.clone)), 0)

    def test_origin_forms_match_case_insensitively(self):
        (self.clone / "core/marker").write_text("x")
        for url in ("git@github.com:paulozterra/saly-main.git",
                    "http://proxy@127.0.0.1:1234/git/paulozterra/saly-main",
                    "https://github.com/PAULOZTERRA/SALY-MAIN/"):
            with self.subTest(url=url):
                self.set_origin(url)
                self.assertEqual(stack_checks.run("fixture-target", root=str(self.clone)), 0)

    def test_target_check_requires_its_own_clone(self):
        self.assertEqual(stack_checks.run("fixture-target"), 2)
        self.assertEqual(stack_checks.run("fixture-target", root=str(self.clone / "missing")), 2)
        self.set_origin("https://github.com/" + stack_checks.route_repo() + ".git")
        self.assertEqual(stack_checks.run("fixture-target", root=str(self.clone)), 2)
        self.assertEqual(stack_checks.run("fixture-target", dry_run=True, root=str(self.clone)), 2)

    def test_sandbox_checks_refuse_root(self):
        self.assertEqual(stack_checks.run("nextjs", dry_run=True, root=str(self.clone)), 2)
        self.assertEqual(stack_checks.run("nextjs", dry_run=True), 0)


class CliTests(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "tools/stack_checks.py"), *args],
                              capture_output=True, text=True, check=False)

    def test_set_choices_come_from_the_source(self):
        cfg = stack_checks.load()
        for name in cfg["sets"]:
            with self.subTest(set=name):
                out = self.cli("run", "--set", name, "--dry-run")
                if any(stack_checks.target_repo(cfg["checks"][c]) for c in cfg["sets"][name]):
                    # Un conjunto de otro repo no corre sin --root (ni en seco).
                    self.assertEqual((out.returncode, json.loads(out.stdout)["error"]),
                                     (2, "TARGET_ROOT_REQUIRED"))
                    continue
                self.assertEqual(out.returncode, 0, out.stderr)
                rows = json.loads(out.stdout)["results"]
                self.assertEqual([r["check_id"] for r in rows], cfg["sets"][name])
                for row in rows:
                    check = cfg["checks"][row["check_id"]]
                    self.assertEqual(row, {"check_id": row["check_id"], "argv": check["argv"],
                                           "cwd": check["cwd"], "status": check["status"]})
        self.assertNotEqual(self.cli("run", "--set", "unknown", "--dry-run").returncode, 0)

    def test_validate_output_unchanged(self):
        out = self.cli("validate", "--ci", str(ROOT.parent / ".github/workflows/ci.yml"))
        self.assertEqual((out.returncode, out.stdout.strip()), (0, '{"findings": []}'))


class ChangesTests(unittest.TestCase):
    def test_new_check_and_set_classification(self):
        cases = [
            ("/checks/quarkus-x", None, {"cwd": "core", "argv": ["mvn"], "status": "shadow"}, "ADDITIVE"),
            ("/checks/quarkus-x", None, {"cwd": "core", "argv": ["mvn"], "status": "blocking"}, "TIGHTENING"),
            ("/sets/quarkus", None, ["quarkus-x"], "ADDITIVE"),
        ]
        for pointer, old, new, want in cases:
            with self.subTest(pointer=pointer, want=want):
                effective, _, errors = changes.classify_skill_fields([(pointer, old, new)], CHECKS_PATH)
                self.assertEqual((effective, errors), (want, []))
        for pointer, old, new in (("/checks/quarkus-x", None, {"argv": ["mvn"]}),
                                  ("/checks/spring-verify", {"status": "shadow"}, None),
                                  ("/sets/spring-boot", ["spring-verify"], None),
                                  ("/checks/spring-verify/target_repo", None, TARGET)):
            with self.subTest(pointer=pointer, old=old, new=new):
                self.assertIn("UNCLASSIFIED_FIELD_CHANGE",
                              changes.classify_skill_fields([(pointer, old, new)], CHECKS_PATH)[2])

    def chg(self, artifacts):
        return {"schema_version": "LF_STANDARD_CHANGE_V1", "change_id": "CHG-9998",
                "change_class": "ADDITIVE", "title": "t", "reason": "r",
                "trigger": {"kind": "TEST", "reference": "fixture"}, "artifacts": artifacts,
                "affected": {}, "existing_code_impact": {},
                "security_pin_invalidation": {"invalidates": False}, "requested_by": "test",
                "approved_by": "paulozterra", "evidence": {}}

    def test_transition_adding_a_shadow_set(self):
        old = stack_checks.load()
        new = with_target_set(old)
        major, minor, _ = map(int, old["checks_version"].split("."))
        new["checks_version"] = f"{major}.{minor + 1}.0"
        art = [{"path": CHECKS_PATH, "from_version": old["checks_version"], "to_version": new["checks_version"]}]
        result = changes.check_transition({CHECKS_PATH: old}, {CHECKS_PATH: new}, [CHECKS_PATH], self.chg(art))
        self.assertEqual((result["findings"], result["detected_class"]), ([], ["ADDITIVE"]))
        same = copy.deepcopy(new)
        same["checks_version"] = old["checks_version"]
        self.assertIn("VERSION_NOT_BUMPED", changes.check_transition(
            {CHECKS_PATH: old}, {CHECKS_PATH: same}, [CHECKS_PATH], self.chg(art))["findings"])

    def test_a_new_skill_is_versioned_like_the_existing_ones(self):
        path = "standards/skills/quarkus-hexagonal/skill.json"
        md = "standards/skills/quarkus-hexagonal/SKILL.md"
        self.assertEqual(changes.version_field(path), "skill_version")
        self.assertEqual(changes.version_field("standards/skills/checks/stack-checks.json"), "checks_version")
        self.assertIsNone(changes.version_field("standards/skills/selection/matrix.json"))
        self.assertIsNone(changes.version_field("standards/skills/tests/fixtures/x.json"))
        new = {"skill_version": "0.1.0"}
        self.assertIn("MISSING_CHG", changes.check_transition({}, {path: new}, [path, md], None)["findings"])
        art = [{"path": path, "from_version": None, "to_version": "0.1.0"}]
        result = changes.check_transition({}, {path: new}, [path, md], self.chg(art))
        self.assertEqual((result["findings"], sorted(set(result["detected_class"]))), ([], ["ADDITIVE"]))


if __name__ == "__main__":
    unittest.main()
