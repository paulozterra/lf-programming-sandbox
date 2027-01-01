"""CHG-1144 (E3, D6): the name, the path prefixes and the programmer profile of
a lot come from the active project; the sandbox does not change."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from pilot import pinned_repo  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from pilot.orchestrator import atomize, native_lot_binding as binding, selector_db  # noqa: E402

PREFIXES = {"BACKEND": "core/src/main/java/", "DATA": "core/src/main/resources/db/", "FRONTEND": "web/"}
JAVA, SPRING = "PERFIL-PROG-BACKEND-EXP", "PERFIL-PROG-BACKEND-SPRING-EXP"
BASE = "a" * 40
SAMPLE = "9a5e3c92d54b5940bcb1a9cbb0675a185b095bff"  # main with the sample request (CHG-0972)


@pytest.fixture
def saly(monkeypatch):
    monkeypatch.setattr(pc, "active_project", lambda *, root=None: "saly")


def seeded(monkeypatch):
    sent = []
    monkeypatch.setenv("ATOMIZE_T1_SELECTOR", "YES")
    monkeypatch.setattr(selector_db, "dsn_checked", lambda: "postgresql://local")
    monkeypatch.setattr(selector_db, "run_psql", lambda dsn, sql: sent.append(sql))
    selector_db.seed_t1_patterns()
    return sent


def test_the_sandbox_keeps_its_name_rules_and_digest():
    assert pc.project_ref() == pc.project_ref("sandbox") == "lf_java"
    assert atomize._rules() == atomize._shared_rules()
    assert atomize._rules_sha256(atomize._rules()) == hashlib.sha256(atomize.RULES.read_bytes()).hexdigest()
    assert binding._selector_bindings() == binding.SELECTOR_BINDINGS
    with pytest.raises(binding.NativeLotBlocked, match="CP34_PROFILE_UNKNOWN"):
        binding.map_profile(JAVA, "BACKEND")


def test_a_product_uses_its_own_name_prefixes_and_profile(saly, monkeypatch):
    rules = atomize._rules()
    assert pc.project_ref() == rules["profile_resolution"]["project_ref"] == "saly"
    assert rules["project_patterns"] == PREFIXES
    assert atomize._rules_sha256(rules) != hashlib.sha256(atomize.RULES.read_bytes()).hexdigest()
    sent = seeded(monkeypatch)
    assert len(sent) == 3 and not any("lf_java" in sql or "apps/" in sql for sql in sent)
    assert all(f"('saly','{area}','{prefix}')" in "".join(sent) for area, prefix in PREFIXES.items())


@pytest.mark.parametrize("area", ["BACKEND", "CONTRATO", "INFRA"])
def test_a_product_backend_uses_the_role_without_a_framework(saly, area):
    assert binding.map_profile(JAVA, area)["pinned_profile_slug"] == "prog_backend_exp"
    with pytest.raises(binding.NativeLotBlocked, match="CP34_PROFILE_UNKNOWN"):
        binding.map_profile(SPRING, area)


def test_a_product_area_with_two_roots_stops(saly, monkeypatch):
    monkeypatch.setattr(pc, "area_project_roots", lambda area, project=None: ("a/", "b/"))
    with pytest.raises(atomize.AtomBlocked, match="ATOM_PROJECT_PATTERN_AMBIGUOUS:DATA"):
        atomize._rules()


def test_no_lot_registers_under_another_project(monkeypatch):
    import native_lot_registration as nlr
    template = {"task_spec": {}}
    # The sandbox keeps its historical names and refuses a product's.
    assert [pc.is_other_project(v) for v in ("lf_java", "lf_python", "saly")] == [False, False, True]
    with pytest.raises(ValueError, match="CP34_PROJECT_REF_MISMATCH"):
        nlr.lot_context_registration(ROOT, ROOT, {}, [], "t1", template, "saly")
    monkeypatch.setattr(pc, "active_project", lambda *, root=None: "saly")
    assert [pc.is_other_project(v) for v in ("saly", "lf_java", None)] == [False, True, True]
    with pytest.raises(ValueError, match="CP34_PROJECT_REF_MISMATCH"):
        nlr.lot_context_registration(ROOT, ROOT, {}, [], "t1", template, "lf_java")


@pytest.mark.skipif(os.environ.get("SELECTOR_EXP_DISPOSABLE_DB") != "YES"
                    or not os.environ.get("SELECTOR_EXP_TEST_DSN"),
                    reason="the real selector needs the disposable database")
def test_the_real_selector_plans_a_product_request(saly, tmp_path, monkeypatch):
    """PG02-PG05 on the pinned SQL: the product's lots carry its name, its
    folders and the role without a framework."""
    from pilot.orchestrator import infra_lot, intake, plan_lots
    monkeypatch.setenv("ATOMIZE_T1_SELECTOR", "YES")
    selector_db.seed_t1_patterns()
    monkeypatch.setattr(infra_lot, "infra_atom", lambda *a, **k: None)
    run = tmp_path / "pilot/runs/sample-three-area-notes"
    run.mkdir(parents=True)
    for name in ("request.md", "analysis.json"):
        (run / name).write_bytes(pinned_repo.show(f"pilot/runs/sample-three-area-notes/{name}", sha=SAMPLE))
    package = json.loads((run / "analysis.json").read_text("utf-8"))
    # A product has no screen routes yet: its request brings no FRONTEND scope.
    package["material_fronts"] = [f for f in package["material_fronts"] if f["scope_ids"] != ["SCOPE-FRONTEND"]]
    for key in ("requirements", "scope_proposals"):
        package[key] = [row for row in package[key] if row["scope_id"] != "SCOPE-FRONTEND"]
    (run / "analysis.json").write_bytes(intake.canonical(package))
    (tmp_path / PREFIXES["DATA"] / "migration").mkdir(parents=True)
    intake.accept(tmp_path, "sample-three-area-notes")
    atoms = atomize.atomize(package, tmp_path, BASE, run="sample-three-area-notes")
    assert atoms["project_ref"] == "saly"
    (run / "atomized_inputs.json").write_bytes(intake.canonical(atoms))
    lots = plan_lots.plan(tmp_path, "sample-three-area-notes")["lots"]
    assert {(lot["area"], lot["profile_code"]) for lot in lots} == {
        ("DATA", "PERFIL-PROG-DATA-EXP"), ("BACKEND", JAVA)}
    for lot in lots:
        assert all(path.startswith(PREFIXES[lot["area"]]) for path in lot["write_paths"])
        assert binding.map_profile(lot["profile_code"], lot["area"])["area"] == lot["area"]
