"""T44: visible JSX text is UI copy, not an identifier (STD-GEN-01)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import glossary  # noqa: E402

PAGE = "frontend/src/app/sbx-b2b-login/page.tsx"


class JsxText(unittest.TestCase):
    def setUp(self):
        self.scanner = glossary.Scanner(glossary.load())

    def test_mandated_spanish_copy_in_jsx_is_allowed(self):
        self.assertEqual(self.scanner.scan(PAGE, "export const A = () => <strong>Backoffice Empresa</strong>;\n"), [])

    def test_spanish_identifiers_are_still_rejected(self):
        found = self.scanner.scan(PAGE, "const empresaId = 1;\nexport const A = () => <b>{empresaId}</b>;\n")
        self.assertTrue(found and all("empresaId" in f for f in found))

    def test_generic_type_arguments_are_still_code(self):
        self.assertTrue(self.scanner.scan(PAGE, "const m: Map<string, Empresa> = new Map();\n"))

    # CHG-0837: Prettier writes long JSX text on its own lines.
    def test_multiline_jsx_text_is_allowed(self):
        page = ("export const A = () => (\n"
                "  <table>\n"
                "    <th scope=\"col\" style={cellStyle}>\n"
                "      Documento\n"
                "    </th>\n"
                "    <button\n"
                "      type=\"button\"\n"
                "      style={{ color: tokens.navy_core }}\n"
                "    >\n"
                "      Carga masiva\n"
                "    </button>\n"
                "    <p>\n"
                "      Estado del colaborador\n"
                "      y su empresa\n"
                "    </p>\n"
                "  </table>\n"
                ");\n")
        self.assertEqual(self.scanner.scan(PAGE, page), [])

    def test_same_line_jsx_text_is_still_allowed(self):
        self.assertEqual(self.scanner.scan(PAGE, "export const A = () => <th>Estado</th>;\n"), [])

    def test_spanish_identifiers_around_multiline_jsx_are_still_rejected(self):
        page = ("const estado = 1;\n"
                "export const A = () => (\n"
                "  <th>\n"
                "    {estado}\n"
                "  </th>\n"
                ");\n")
        found = self.scanner.scan(PAGE, page)
        self.assertEqual(sorted({f.split(":")[1] for f in found}), ["1", "4"])

    def test_code_after_a_tag_or_arrow_line_is_still_scanned(self):
        for page in ("type T = Array<string>\nconst estado = 1\n<b />\n",
                     "const f = (x: number) =>\n  estado\n<b />\n",
                     "if (\n  count >\n  empresa\n) {\n  <b />\n}\n"):
            with self.subTest(page=page):
                self.assertTrue(self.scanner.scan(PAGE, page))

    def test_line_numbers_are_kept_after_multiline_text(self):
        page = "<p>\n  Carga masiva\n</p>\nconst empresaId = 1;\n"
        found = self.scanner.scan(PAGE, page)
        self.assertTrue(found and all(f.split(":")[1] == "4" for f in found))


if __name__ == "__main__":
    unittest.main()
