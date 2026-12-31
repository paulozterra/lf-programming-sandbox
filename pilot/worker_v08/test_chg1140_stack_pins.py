"""CHG-1140 (E3 B1): a product's lots are registered with the route skill its
profile pins; the sandbox keeps the pinned LF stack, byte for byte. Offline."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import derive_context  # noqa: E402
import lf_rule_context  # noqa: E402
import lf_rule_gate  # noqa: E402
import register_task_context as rtc  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from pilot.worker_v08 import stack_pin  # noqa: E402

WRITE = "core/src/main/java/pe/saly/core/orders/application/PlaceOrderService.java"
PORT = "core/src/main/java/pe/saly/core/orders/application/port/out/OrderStore.java"


@pytest.fixture
def saly(monkeypatch):
    """The active project of a saly job. Its destination is off, so the real
    switch (LF_ACTIVE_PROJECT) still refuses it; see the last test."""
    monkeypatch.setattr(pc, "active_project", lambda *, root=None: "saly")


def product(folder: Path) -> str:
    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=t", "-c", "user.email=t@invalid.local",
                                        "-C", str(folder), *args], text=True).strip()
    for name, body in {
            "core/pom.xml": "<project/>\n", "README.md": "producto\n",
            PORT: "package pe.saly.core.orders.application.port.out;\npublic interface OrderStore {}\n",
            WRITE: "package pe.saly.core.orders.application;\n"
                   "import pe.saly.core.orders.application.port.out.OrderStore;\n"
                   "import java.util.List;\nclass PlaceOrderService {}\n"}.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(body)
    git("init", "-q", "--initial-branch=main")
    git("add", "README.md", "core")
    git("commit", "-q", "-m", "x")
    return git("rev-parse", "HEAD")


def task(base: str, write: str = WRITE) -> dict:
    return {"schema_version": 1, "task_id": "LF-WORKER-NATIVE-REQ990021BACKEND1", "base_head_sha": base,
            "objective": "x", "context_path_patterns": ["README.md"], "write_path_patterns": [write],
            "protected_path_patterns": ["core/src/test/**"], "acceptance_commands": [],
            "max_context_bytes": 200000, "allow_deletions": False}


def registered(root: Path, base: str, area: str = "BACKEND", write: str = WRITE):
    return rtc.register(task(base, write), project="lf_java", area=area, lot_paths=[write],
                        task_name="req990021backend1", budget=200000, root=root, persist=False)


def test_a_saly_backend_lot_gets_quarkus_and_never_spring(tmp_path, saly):
    out, artifacts = registered(tmp_path, product(tmp_path))
    folder = ".lf/worker-context/req990021backend1/"
    receipt = json.loads(artifacts[folder + "receipt.json"])
    assert [s["code"] for s in receipt["skills"]] == ["QUARKUS_HEXAGONAL"]
    text = artifacts[folder + "skills.md"].decode()
    assert "STD-BEQ-03" in text and "SPRINGBOOT" not in text and "KAFKA" not in text
    rules = json.loads(artifacts[folder + "lf_rules.receipt.json"])
    assert rules["selected_stack"] == "quarkus-hexagonal"
    assert "STD-BEQ-03" in rules["rule_ids"] and not any(r.startswith("STD-BE-") for r in rules["rule_ids"])
    # The product's own formatter, and the port the file imports.
    assert out["acceptance_commands"][-1]["argv"] == pc.component("core", "saly")["commands"]["format_check"]
    assert PORT in out["context_path_patterns"]


@pytest.mark.parametrize("area,code", [("BACKEND", "QUARKUS_HEXAGONAL"), ("DATA", "POSTGRES_FLYWAY")])
def test_the_material_of_each_area(saly, area, code):
    _, files = rtc.read_pins()
    _, skills, identities, _ = rtc.build_material(files, "lf_java", area)
    assert [i["code"] for i in identities] == [code]
    for lot_area in {"BACKEND": ("BACKEND", "CONTRATO", "INFRA"), "DATA": ("DATA",)}[area]:
        assert lf_rule_context.assigned_codes(lot_area) == [code]
        _, receipt = lf_rule_context.material(lot_area, skill_codes=[code])
        assert receipt["rule_ids"]


def test_an_area_without_a_pin_stops_and_never_borrows_the_sandbox_s(saly):
    _, files = rtc.read_pins()
    with pytest.raises(rtc.ContextBlocked, match="STACK_PIN_AREA_MISSING:FRONTEND"):
        rtc.build_material(files, "lf_java", "FRONTEND")
    with pytest.raises(lf_rule_context.RuleContextBlocked, match="DOMINIOS_NO_RESUELTOS"):
        lf_rule_context.material("FRONTEND", skill_codes=["NEXTJS"])


def test_the_sandbox_declares_nothing_and_never_opens_a_pin(monkeypatch):
    assert pc.stack_pins() is None and stack_pin.load("BACKEND") is None
    _, files = rtc.read_pins()
    assert [i["code"] for i in rtc.build_material(files, "lf_java", "BACKEND")[2]] == ["SPRINGBOOT_EXP", "KAFKA_EXP"]
    assert [i["code"] for i in rtc.build_material(files, "lf_java", "FRONTEND")[2]] == ["NEXTJS"]


def copied(tmp_path: Path) -> Path:
    for name in ("pilot/config/stack_pins", "standards/skills/quarkus-hexagonal"):
        shutil.copytree(ROOT / name, tmp_path / name)
    return tmp_path


@pytest.mark.parametrize("change,code", [
    (lambda pin: pin.update(area="DATA"), "STACK_PIN_INVALID"),
    (lambda pin: pin.update(project="other"), "STACK_PIN_INVALID"),
    (lambda pin: pin.update(extra=1), "STACK_PIN_INVALID"),
    (lambda pin: pin.update(skill_id="../x"), "STACK_PIN_INVALID"),
    (lambda pin: pin.update(skill_sha256="0" * 64), "STACK_PIN_SHA_DRIFT"),
    (lambda pin: pin.update(manifest_sha256="0" * 64), "STACK_PIN_SHA_DRIFT"),
    (lambda pin: pin.update(skill_version="9.9.9"), "STACK_PIN_METADATA_INVALID"),
    (lambda pin: pin.update(standard_family="STD-FE"), "STACK_PIN_METADATA_INVALID")])
def test_a_wrong_pin_stops(tmp_path, saly, change, code):
    root = copied(tmp_path)
    file = root / "pilot/config/stack_pins/saly_backend.json"
    pin = json.loads(file.read_text())
    assert stack_pin.load("BACKEND", root=root)["skill_id"] == "quarkus-hexagonal"
    change(pin)
    file.write_text(json.dumps(pin))
    with pytest.raises(stack_pin.StackPinInvalid, match=code):
        stack_pin.load("BACKEND", root=root)


@pytest.mark.parametrize("name", ["SKILL.md", "skill.json"])
def test_a_changed_skill_needs_a_new_pin(tmp_path, saly, name):
    root = copied(tmp_path)
    with (root / "standards/skills/quarkus-hexagonal" / name).open("a") as handle:
        handle.write("\n")
    with pytest.raises(stack_pin.StackPinInvalid, match="STACK_PIN_SHA_DRIFT"):
        stack_pin.load("BACKEND", root=root)


@pytest.mark.parametrize("value", [{}, [], {"INFRA": "pilot/config/stack_pins/a.json"},
                                   {"BACKEND": "standards/skills/quarkus-hexagonal/skill.json"},
                                   {"BACKEND": "pilot/config/stack_pins/../x.json"}])
def test_the_profile_refuses_a_bad_block(value):
    data = json.loads((ROOT / "pilot/config/projects/saly.json").read_text())
    data["stack_pins"] = value
    with pytest.raises(pc.ProjectConfigError):
        pc.validate(data, project="saly")


def test_the_format_command_attests_the_product_s_rule(saly):
    command = rtc.format_command()
    rows = [{"rule_id": r, "coverage": "NO_VERIFICADO", "reason": "x"} for r in ("STD-BEQ-05", "STD-BEQ-03")]
    visible = {"attempts": [{"acceptance": [{**command, "status": "PASS"}]}]}
    table = lf_rule_gate.verified_visible_commands(rows, visible, [command])
    assert [r["coverage"] for r in table] == ["MACHINE", "NO_VERIFICADO"]


def test_imports_follow_the_file_s_own_product():
    source = "import lf.sandbox.time.A;\nimport pe.saly.core.B;\nimport java.util.List;\n"
    assert derive_context._imports(source, "apps/x/src/main/java/lf/sandbox/time/C.java") == ["lf.sandbox.time.A"]
    assert derive_context._imports(source, WRITE) == ["pe.saly.core.B"]
    assert derive_context._imports(source, "core/src/main/java/C.java") == []


def test_every_java_source_of_the_sandbox_keeps_its_imports():
    import re
    old = re.compile(r"(?m)^\s*import\s+(?:static\s+)?(lf\.sandbox\.[\w.]+)\s*;")
    names = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "apps/*/src/main/java/*.java"],
                                    text=True).split()
    assert len(names) > 20
    for name in names:
        text = (ROOT / name).read_text("utf-8")
        assert derive_context._imports(text, name) == sorted(set(old.findall(text))), name


def test_saly_is_still_off(monkeypatch):
    monkeypatch.setenv(pc.ACTIVE_PROJECT_ENV, "saly")
    with pytest.raises(pc.ProjectConfigError):
        pc.active_project()
