"""CHG-1121: las reglas hexagonales (STD-BEQ) y su skill se exigen solo en el proyecto saly.

La skill quarkus-hexagonal declara sus proyectos (`projects`) y los dominios que son solo suyos
(`project_domains`). Fuera de saly el ensamblado se detiene; los lotes del sandbox no cambian.
"""
import copy
import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(ROOT / "tools"))
import changes  # noqa: E402
import skills  # noqa: E402

SKILL = "standards/skills/quarkus-hexagonal/skill.json"
SANDBOX_SKILLS = ("spring-boot", "nextjs", "postgres-flyway")


def manifests():
    return {slug: skills.load_json(skills.DIR / slug / "skill.json") for slug in skills.SLUGS}


def pin():
    raw = (ROOT / "catalog.json").read_bytes()
    return {"catalog_version": json.loads(raw)["catalog_version"],
            "catalog_sha256": hashlib.sha256(raw).hexdigest()}


class SalyScopeTests(unittest.TestCase):
    def test_the_mapping_is_saly_only(self):
        quarkus = manifests()["quarkus-hexagonal"]
        self.assertEqual(quarkus["projects"], ["saly"])
        self.assertEqual(quarkus["project_domains"], ["STD-BEQ"])
        self.assertTrue((REPO / "pilot/config/projects/saly.json").is_file())
        for slug in SANDBOX_SKILLS:
            obj = manifests()[slug]
            self.assertNotIn("projects", obj, slug)
            self.assertNotIn("STD-BEQ", obj["domains"], slug)
        self.assertEqual(skills.project_scope_errors(manifests()), [])

    def test_outside_saly_the_skill_fails_closed(self):
        quarkus = manifests()["quarkus-hexagonal"]
        for project in (None, "sandbox", "lf"):
            with self.assertRaisesRegex(ValueError, "SKILL_FUERA_DE_PROYECTO:quarkus-hexagonal"):
                skills.assemble(pin(), ["quarkus-hexagonal"], quarkus["domains"], project)

    def test_in_saly_it_carries_the_beq_rules_as_pending(self):
        quarkus = manifests()["quarkus-hexagonal"]
        _, receipt = skills.assemble(pin(), ["quarkus-hexagonal"], quarkus["domains"], "saly")
        beq = [x for x in receipt["rule_ids"] if x.startswith("STD-BEQ-")]
        # CHG-1122 suma STD-BEQ-09 a 13 (clean code), también pendientes.
        self.assertEqual(beq, [f"STD-BEQ-{n:02d}" for n in range(1, 14)])
        self.assertTrue(set(beq) <= set(receipt["pending_rule_ids"]))

    def test_sandbox_skills_give_the_same_bytes_with_or_without_project(self):
        for slug in SANDBOX_SKILLS:
            domains = manifests()[slug]["domains"]
            plain = skills.assemble(pin(), [slug], domains)
            for project in ("saly", "sandbox"):
                self.assertEqual(skills.assemble(pin(), [slug], domains, project), plain, slug)

    def test_worker_material_for_sandbox_lots_is_unchanged(self):
        spec = importlib.util.spec_from_file_location(
            "lf_rule_context_chg1121", REPO / "pilot/worker_v08/lf_rule_context.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for code, slug in (("SPRINGBOOT_EXP", "spring-boot"), ("FLYWAY_EXP", "postgres-flyway")):
            body, receipt = module.material("BACKEND", skill_codes=[code])
            self.assertNotIn("STD-BEQ", " ".join(receipt["rule_ids"]), slug)
        # Antes de CHG-1121 un lote del sandbox podía recibir la skill de Quarkus; ahora se detiene.
        with self.assertRaises(module.RuleContextBlocked) as caught:
            module.material("BACKEND", skill_codes=["QUARKUS_HEXAGONAL_EXP"])
        self.assertEqual(str(caught.exception), "DOMINIOS_NO_RESUELTOS")
        self.assertEqual(str(caught.exception.__cause__), "SKILL_FUERA_DE_PROYECTO:quarkus-hexagonal")


class ScopeValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "saly.json").write_text("{}", encoding="utf-8")

    def errors(self, data):
        return skills.project_scope_errors(data, self.tmp)

    def test_a_sandbox_skill_that_lists_beq_is_a_leak(self):
        data = copy.deepcopy(manifests())
        data["spring-boot"]["domains"].append("STD-BEQ")
        self.assertEqual(self.errors(data), ["PROJECT_DOMAIN_LEAK:STD-BEQ:spring-boot"])

    def test_unknown_project_or_foreign_domain_is_invalid(self):
        data = copy.deepcopy(manifests())
        data["quarkus-hexagonal"]["projects"] = ["otro"]
        self.assertEqual(self.errors(data), ["INVALID_SKILL_PROJECTS:quarkus-hexagonal"])
        data = copy.deepcopy(manifests())
        data["quarkus-hexagonal"]["project_domains"] = ["STD-FE"]
        self.assertEqual(self.errors(data), ["INVALID_PROJECT_DOMAINS:quarkus-hexagonal"])
        data = copy.deepcopy(manifests())
        del data["quarkus-hexagonal"]["project_domains"]
        self.assertEqual(self.errors(data), ["INVALID_PROJECT_DOMAINS:quarkus-hexagonal"])

    def test_changing_the_mapping_is_classified_as_tightening(self):
        old = json.loads((REPO / SKILL).read_text(encoding="utf-8"))
        new = copy.deepcopy(old)
        new["projects"] = ["saly", "otro"]
        major, minor, _ = map(int, old["skill_version"].split("."))
        new["skill_version"] = f"{major}.{minor + 1}.0"
        art = [{"path": SKILL, "from_version": old["skill_version"], "to_version": new["skill_version"]}]
        chg = {"schema_version": "LF_STANDARD_CHANGE_V1", "change_id": "CHG-9998",
               "change_class": "TIGHTENING", "title": "t", "reason": "r",
               "trigger": {"kind": "TEST", "reference": "fixture"}, "artifacts": art,
               "affected": {}, "existing_code_impact": {},
               "security_pin_invalidation": {"invalidates": False}, "requested_by": "test",
               "approved_by": "paulozterra", "evidence": {}}
        result = changes.check_transition({SKILL: old}, {SKILL: new}, [SKILL], chg)
        self.assertEqual((result["findings"], sorted(set(result["detected_class"]))), ([], ["TIGHTENING"]))


if __name__ == "__main__":
    unittest.main()
