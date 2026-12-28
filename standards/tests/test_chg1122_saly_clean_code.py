"""CHG-1122: cinco reglas de clean code para Saly (STD-BEQ-09 a 13), pendientes y planeadas.

Solo llegan por la skill quarkus-hexagonal (proyecto saly, CHG-1121); los lotes del sandbox no las reciben.
"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import skills  # noqa: E402

NEW = [f"STD-BEQ-{n:02d}" for n in range(9, 14)]


def catalog():
    return json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))


def pin():
    raw = (ROOT / "catalog.json").read_bytes()
    return {"catalog_version": json.loads(raw)["catalog_version"],
            "catalog_sha256": hashlib.sha256(raw).hexdigest()}


class CleanCodeRulesTests(unittest.TestCase):
    def test_the_five_rules_are_pending_planned_and_in_beq(self):
        rules = {r["id"]: r for r in catalog()["rules"]}
        for rule_id in NEW:
            rule = rules[rule_id]
            self.assertEqual(rule["domain"], "STD-BEQ", rule_id)
            self.assertEqual(rule["status"], "PENDIENTE_REVISION", rule_id)
            self.assertEqual(rule["enforcement"]["state"], "planned", rule_id)
            self.assertTrue(rule["enforcement"]["planned_control"], rule_id)

    def test_the_owner_thresholds_are_in_the_text(self):
        rules = {r["id"]: r["rule"] for r in catalog()["rules"]}
        for fragment in ("30 líneas", "hasta 10", "300 líneas", "4 parámetros"):
            self.assertIn(fragment, rules["STD-BEQ-09"])
        self.assertIn("100 tokens", rules["STD-BEQ-10"])

    def test_only_saly_receives_them(self):
        for slug in ("spring-boot", "nextjs", "postgres-flyway"):
            domains = skills.load_json(skills.DIR / slug / "skill.json")["domains"]
            _, receipt = skills.assemble(pin(), [slug], domains)
            self.assertFalse(set(NEW) & set(receipt["rule_ids"]), slug)
        quarkus = skills.load_json(skills.DIR / "quarkus-hexagonal/skill.json")
        _, receipt = skills.assemble(pin(), ["quarkus-hexagonal"], quarkus["domains"], "saly")
        self.assertTrue(set(NEW) <= set(receipt["pending_rule_ids"]))


if __name__ == "__main__":
    unittest.main()
