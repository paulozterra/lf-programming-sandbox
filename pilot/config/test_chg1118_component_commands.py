"""CHG-1118 (E3 A1): one optional commands block per component.

Rule 8: the sandbox profile does not change (owner D1) and the commands it
gets without a block are today's, byte for byte, pinned against the frozen
acceptance output of T54 3b, the Spotless gate and the browser gate. Another
project must declare a complete block on every component and never inherits
Spring Boot's. No network, no token.
"""
from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "pilot/orchestrator", ROOT / "pilot/worker_v08",
              ROOT / "vendor/programming-agent/src"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from pilot.config import project_config as pc  # noqa: E402

SANDBOX = json.loads((ROOT / "pilot/config/projects/sandbox.json").read_text("utf-8"))
QUARKUS = json.loads((ROOT / "pilot/orchestrator/fixtures/quarkus_canary/project.json")
                     .read_text("utf-8"))
LEGACY_ACCEPTANCE = json.loads((ROOT / "pilot/test_t54_phase3b_legacy_acceptance.json")
                               .read_text("utf-8"))
PB = "apps/time-service/pom.xml"


def invalid(cfg) -> bool:
    try:
        pc.validate(cfg, root=ROOT)
    except pc.ProjectConfigError as exc:
        return str(exc) == "PROJECT_CONFIG_INVALID"
    return False


def other_with_blocks() -> dict:
    """The sandbox profile under another id, each component with the block it
    gets today written out explicitly."""
    cfg = copy.deepcopy(SANDBOX)
    cfg["project_id"] = "other"
    for item in cfg["components"].values():
        item["commands"] = pc.legacy_commands(item)
    return cfg


def frozen_argv(name: str) -> list:
    found = {json.dumps(cmd["argv"]) for case in LEGACY_ACCEPTANCE
             for cmd in case["output"] if cmd["name"] == name}
    assert len(found) == 1, (name, found)
    return json.loads(found.pop())


class SandboxUnchanged(unittest.TestCase):
    def test_sandbox_profile_declares_no_block_and_loads_as_written(self):
        self.assertFalse([n for n, item in SANDBOX["components"].items() if "commands" in item])
        self.assertEqual(pc.load("sandbox"), SANDBOX)

    def test_legacy_maven_commands_equal_the_frozen_acceptance_argv(self):
        block = pc.component_commands(pc.area_component("BACKEND", "maven", "sandbox"), "sandbox")
        self.assertEqual(block["maven_settings"], None)
        self.assertEqual(block["build"], frozen_argv("backend-package"))
        self.assertEqual(block["service"]["start"], frozen_argv("backend-start-openapi"))
        self.assertEqual(block["service"]["stop"], frozen_argv("backend-stop-openapi"))
        self.assertEqual(block["service"]["contract_url"], frozen_argv("backend-contract-operations")[-1])
        self.assertEqual(block["infra_build"], frozen_argv("infra-build"))
        self.assertEqual(block["prepare_cache"], [])

    def test_legacy_format_command_equals_the_spotless_gate(self):
        import register_task_context as rtc
        block = pc.component_commands(pc.area_component("BACKEND", "maven", "sandbox"), "sandbox")
        self.assertEqual(block["format_check"], ["mvn", "-B", "-q", "-f", PB, "spotless:check"])
        self.assertEqual(block["format_check"], rtc.format_command()["argv"])

    def test_legacy_npm_install_equals_the_frozen_acceptance_argv(self):
        block = pc.component_commands(pc.area_component("FRONTEND", "npm", "sandbox"), "sandbox")
        self.assertEqual(block["install"], frozen_argv("frontend-install"))
        self.assertEqual(block["install"], frozen_argv("infra-npm-ci"))

    def test_legacy_services_equal_the_browser_gate(self):
        import playwright_gate
        spawned = []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "apps/time-service").mkdir(parents=True)
            (root / PB).write_text("<project/>")
            (root / "frontend").mkdir()
            (root / "frontend/package.json").write_text("{}")

            def fake_spawn(argv, where):
                spawned.append(argv)
                return object()

            def fake_wait(port, proc, seconds=90, name="APP"):
                if name == "FRONTEND":
                    raise playwright_gate.BrowserBlocked("STOP_AFTER_SPAWN")
            with patch.object(playwright_gate, "available"), \
                 patch.object(playwright_gate, "_spawn", side_effect=fake_spawn), \
                 patch.object(playwright_gate, "wait_local", side_effect=fake_wait), \
                 patch.object(playwright_gate, "_stop", create=True):
                with self.assertRaises(playwright_gate.BrowserBlocked):
                    playwright_gate.verify(root, path="/", selector="body", text=None, title=None)
        backend = pc.component_commands(pc.area_component("BACKEND", "maven", "sandbox"), "sandbox")
        frontend = pc.component_commands(pc.area_component("FRONTEND", "npm", "sandbox"), "sandbox")
        self.assertEqual(spawned[:2], [backend["service"]["run"], frontend["service"]["run"]])
        self.assertEqual((backend["service"]["port"], frontend["service"]["port"]),
                         (playwright_gate.BACKEND_PORT, playwright_gate.FRONTEND_PORT))
        default = inspect.signature(playwright_gate.wait_local).parameters["seconds"].default
        for block in (backend, frontend):
            self.assertEqual(block["service"]["readiness"],
                             {"kind": "tcp", "path": None, "timeout_seconds": default})

    def test_legacy_rollback_root_equals_the_flyway_restart_folder(self):
        import data_flyway_restart
        block = pc.component_commands(pc.area_component("DATA", "maven", "sandbox"), "sandbox")
        self.assertEqual(ROOT / block["rollback_root"], data_flyway_restart.rollback_dir())
        self.assertIn(block["rollback_root"] + "/",
                      SANDBOX["areas"]["DATA"]["project_roots"])

    def test_legacy_blocks_are_valid_blocks(self):
        # Written out, today's commands pass the same validation as any block.
        cfg = copy.deepcopy(SANDBOX)
        for item in cfg["components"].values():
            item["commands"] = pc.legacy_commands(item)
        self.assertEqual(pc.validate(cfg, root=ROOT), cfg)
        for name, item in cfg["components"].items():
            self.assertEqual(pc.component_commands(item, "sandbox"),
                             pc.legacy_commands(SANDBOX["components"][name]))

    def test_the_returned_block_is_a_copy(self):
        item = pc.area_component("BACKEND", "maven", "sandbox")
        block = pc.component_commands(item, "sandbox")
        block["build"].append("x")
        self.assertNotIn("x", pc.component_commands(item, "sandbox")["build"])
        quarkus = QUARKUS["components"]["core"]
        own = pc.component_commands(quarkus, "quarkus-canary")
        own["service"]["port"] = 1
        self.assertEqual(quarkus["commands"]["service"]["port"], 8080)


class OtherProjects(unittest.TestCase):
    def test_another_project_without_the_block_is_refused(self):
        cfg = copy.deepcopy(SANDBOX)
        cfg["project_id"] = "other"
        self.assertTrue(invalid(cfg))
        cfg = other_with_blocks()
        del cfg["components"]["frontend"]["commands"]
        self.assertTrue(invalid(cfg))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "pilot/config/projects/other.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(SANDBOX | {"project_id": "other"}), "utf-8")
            with self.assertRaisesRegex(pc.ProjectConfigError, "PROJECT_CONFIG_INVALID"):
                pc.load("other", root=Path(temp))

    def test_another_project_with_complete_blocks_loads(self):
        cfg = other_with_blocks()
        self.assertEqual(pc.validate(cfg, root=ROOT), cfg)

    def test_another_project_never_inherits_spring(self):
        # Even a component dict that skipped validation gets nothing.
        item = copy.deepcopy(SANDBOX["components"]["backend"])
        for project in ("other", "quarkus-canary", "saly"):
            with self.subTest(project=project), \
                 self.assertRaisesRegex(pc.ProjectConfigError, "PROJECT_CONFIG_INVALID"):
                pc.component_commands(item, project)

    def test_the_quarkus_profile_is_valid_and_keeps_its_own_commands(self):
        self.assertEqual(pc.validate(QUARKUS, root=ROOT), QUARKUS)
        core = QUARKUS["components"]["core"]
        block = pc.component_commands(core, "quarkus-canary")
        self.assertEqual(block, core["commands"])
        self.assertNotEqual(block, pc.legacy_commands(core))
        self.assertEqual(block["service"]["readiness"]["path"], "/api/q/health")  # owner D8
        for argv in (block["build"], block["infra_build"], block["format_check"], *block["prepare_cache"]):
            self.assertEqual(argv[argv.index("-s") + 1], ".github/maven/settings.xml")  # owner D2


def broken(mutate, base=None) -> dict:
    cfg = copy.deepcopy(base or QUARKUS)
    mutate(cfg["components"]["core"]["commands"] if base is None
           else cfg["components"]["backend"]["commands"])
    return cfg


class IncompleteOrUnsafeBlocks(unittest.TestCase):
    def test_every_missing_key_is_refused(self):
        for key in pc.COMMANDS_KEYS["maven"]:
            with self.subTest(key=key):
                self.assertTrue(invalid(broken(lambda b: b.pop(key))))
        for key in pc.SERVICE_KEYS:
            with self.subTest(service=key):
                self.assertTrue(invalid(broken(lambda b: b["service"].pop(key))))
        for key in pc.READINESS_KEYS:
            with self.subTest(readiness=key):
                self.assertTrue(invalid(broken(lambda b: b["service"]["readiness"].pop(key))))
        cfg = other_with_blocks()
        for key in pc.COMMANDS_KEYS["npm"]:
            with self.subTest(npm=key):
                bad = copy.deepcopy(cfg)
                bad["components"]["frontend"]["commands"].pop(key)
                self.assertTrue(invalid(bad))

    def test_unknown_keys_and_the_other_kind_s_keys_are_refused(self):
        self.assertTrue(invalid(broken(lambda b: b.update(extra=None))))
        self.assertTrue(invalid(broken(lambda b: b["service"].update(extra=None))))
        cfg = other_with_blocks()
        cfg["components"]["frontend"]["commands"]["maven_settings"] = None
        self.assertTrue(invalid(cfg))
        cfg = other_with_blocks()
        cfg["components"]["backend"]["extra"] = None
        self.assertTrue(invalid(cfg))

    def test_bad_values_are_refused(self):
        S = ".github/maven/settings.xml"
        cases = {
            "schema": lambda b: b.update(schema_version="LF_COMPONENT_COMMANDS_V2"),
            "start without stop": lambda b: b["service"].update(start=["mvn", "-B", "-s", S, "-f", "core/pom.xml", "x"]),
            "port low": lambda b: b["service"].update(port=80),
            "port text": lambda b: b["service"].update(port="8080"),
            "http without path": lambda b: b["service"]["readiness"].update(path=None),
            "tcp with path": lambda b: b["service"]["readiness"].update(kind="tcp"),
            "unknown readiness": lambda b: b["service"]["readiness"].update(kind="udp"),
            "timeout zero": lambda b: b["service"]["readiness"].update(timeout_seconds=0),
            "contract on another port": lambda b: b["service"].update(contract_url="http://127.0.0.1:9090/api/q/openapi"),
            "contract not local": lambda b: b["service"].update(contract_url="http://example.com:8080/x"),
            "settings missing in argv": lambda b: b.update(build=["mvn", "-B", "-q", "-f", "core/pom.xml", "package"]),
            "other settings in argv": lambda b: b.update(build=["mvn", "-s", "x.xml", "-f", "core/pom.xml", "package"]),
            "settings twice": lambda b: b.update(build=["mvn", "-s", S, "-s", S, "-f", "core/pom.xml", "package"]),
            "another build file": lambda b: b.update(format_check=["mvn", "-s", S, "-f", "pom.xml", "spotless:check"]),
            "no build file": lambda b: b.update(infra_build=["mvn", "-s", S, "package"]),
            "shell": lambda b: b.update(build=["bash", "-c", "mvn package"]),
            "java outside the service": lambda b: b.update(build=["java", "-jar", "x.jar"]),
            "absolute path": lambda b: b["service"].update(run=["java", "-jar", "/tmp/x.jar"]),
            "parent segment": lambda b: b["service"].update(run=["java", "-jar", "core/../x.jar"]),
            "control character": lambda b: b.update(build=["mvn", "-s", S, "-f", "core/pom.xml", "pack\nage"]),
            "empty argv": lambda b: b.update(build=[]),
            "rollback inside migrations": lambda b: b.update(rollback_root="core/src/main/resources/db/migration/rollback"),
            "rollback outside the component": lambda b: b.update(rollback_root="db/rollback"),
            "prepare not a list": lambda b: b.update(prepare_cache=None),
            "prepare without settings": lambda b: b.update(prepare_cache=[["mvn", "-f", "core/pom.xml", "verify"]]),
            "settings outside the checkout": lambda b: b.update(maven_settings="../settings.xml"),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                self.assertTrue(invalid(broken(mutate)))

    def test_settings_may_be_absent_only_if_no_argv_passes_them(self):
        def none_but_argv(b):
            b["maven_settings"] = None
        self.assertTrue(invalid(broken(none_but_argv)))

        def none_everywhere(b):
            b["maven_settings"] = None
            for key in ("build", "infra_build", "format_check"):
                i = b[key].index("-s")
                del b[key][i:i + 2]
            for argv in b["prepare_cache"]:
                i = argv.index("-s")
                del argv[i:i + 2]
        self.assertFalse(invalid(broken(none_everywhere)))

    def test_a_rollback_root_needs_a_migrations_root(self):
        cfg = other_with_blocks()
        cfg["components"]["backend"]["migrations_root"] = None
        self.assertTrue(invalid(cfg))
        cfg["components"]["backend"]["commands"]["rollback_root"] = None
        self.assertEqual(pc.validate(cfg, root=ROOT), cfg)


if __name__ == "__main__":
    unittest.main()
