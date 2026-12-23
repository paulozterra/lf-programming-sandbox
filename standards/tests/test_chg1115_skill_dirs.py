"""CHG-1115: skills.py toma las skills de las carpetas de standards/skills/.

Las tres de V1 van primero y en su orden; después, las demás carpetas válidas por nombre.
Una carpeta que no es de apoyo y no tiene un skill.json válido hace fallar validate.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import skills  # noqa: E402


def write_skill(root, name, **overrides):
    folder = root / name
    folder.mkdir(parents=True)
    body = {"schema_version": "LF_STACK_SKILL_V1", "skill_id": name}
    body.update(overrides)
    (folder / "skill.json").write_text(json.dumps(body), encoding="utf-8")


class SkillDirsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for name in skills.SUPPORT_DIRS:
            (self.tmp / name).mkdir()
        for name in reversed(skills.CORE_SLUGS):
            write_skill(self.tmp, name)

    def test_today_gives_exactly_the_three_in_their_order(self):
        # CHG-1116: quarkus-hexagonal entra sola, después de las tres, sin editar skills.py.
        self.assertEqual(skills.SLUGS, ("spring-boot", "nextjs", "postgres-flyway", "quarkus-hexagonal"))
        self.assertEqual(skills.skill_dirs(), (skills.SLUGS, []))

    def test_new_valid_folders_follow_the_three_by_name(self):
        write_skill(self.tmp, "quarkus-hexagonal")
        write_skill(self.tmp, "angular")
        self.assertEqual(skills.skill_dirs(self.tmp),
                         (("spring-boot", "nextjs", "postgres-flyway", "angular", "quarkus-hexagonal"), []))

    def test_support_folders_and_files_are_not_skills(self):
        (self.tmp / "README.md").write_text("x", encoding="utf-8")
        self.assertEqual(skills.skill_dirs(self.tmp), (skills.CORE_SLUGS, []))

    def test_a_folder_without_a_valid_skill_json_fails(self):
        (self.tmp / "sin-manifiesto").mkdir()
        write_skill(self.tmp, "otro-id", skill_id="otra-cosa")
        write_skill(self.tmp, "otro-esquema", schema_version="OTRO")
        (self.tmp / "json-roto").mkdir()
        (self.tmp / "json-roto" / "skill.json").write_text("{", encoding="utf-8")
        (self.tmp / "Mayuscula").mkdir()
        slugs, errors = skills.skill_dirs(self.tmp)
        self.assertEqual(slugs, skills.CORE_SLUGS)
        self.assertEqual(sorted(errors), sorted("INVALID_SKILL_DIR:" + n for n in (
            "sin-manifiesto", "otro-id", "otro-esquema", "json-roto", "Mayuscula")))

    def test_a_missing_core_skill_fails(self):
        shutil.rmtree(self.tmp / "nextjs")
        slugs, errors = skills.skill_dirs(self.tmp)
        self.assertEqual(slugs, ("spring-boot", "postgres-flyway"))
        self.assertEqual(errors, ["INVALID_SKILL_DIR:nextjs"])

    def test_validate_fails_on_an_invalid_folder(self):
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work)
        shutil.copytree(ROOT, work / "standards")
        tool = work / "standards/tools/skills.py"
        ok = subprocess.run([sys.executable, str(tool), "validate"], capture_output=True, text=True)
        self.assertEqual((ok.returncode, json.loads(ok.stdout)), (0, {"findings": []}))
        (work / "standards/skills/carpeta-nueva").mkdir()
        bad = subprocess.run([sys.executable, str(tool), "validate"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(json.loads(bad.stdout), {"findings": ["INVALID_SKILL_DIR:carpeta-nueva"]})


if __name__ == "__main__":
    unittest.main()
