"""T44: visible JSX text is UI copy, not an identifier (STD-GEN-01)."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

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

    # CHG-0936: the pinned TypeScript parser finds visible JSX text whatever
    # its layout; identifiers in {...} stay scanned; line numbers are real.
    def test_text_before_a_space_expression_and_a_tag_is_allowed(self):
        page = ("export const A = () => (\n"
                "  <p>\n"
                "    Texto de referencia:{\" \"}\n"
                "    <span ref={r} tabIndex={-1}>{x}</span>\n"
                "  </p>\n"
                ");\n")
        self.assertEqual(self.scanner.scan(PAGE, page), [])

    def test_text_and_expression_on_the_same_line_is_allowed(self):
        self.assertEqual(self.scanner.scan(PAGE, "export const A = () => <p>Estado: {x} de la empresa</p>;\n"), [])

    def test_spanish_identifier_inside_braces_within_text_is_still_rejected(self):
        page = ("const empresaId = 1;\n"
                "export const A = () => (\n"
                "  <p>\n"
                "    Referencia de la empresa {empresaId} vigente\n"
                "  </p>\n"
                ");\n")
        found = self.scanner.scan(PAGE, page)
        self.assertEqual(sorted({f.split(":")[1] for f in found}), ["1", "4"])

    def test_an_apostrophe_in_text_does_not_hide_the_code_after_it(self):
        page = "export const A = () => <p>It's {empresaId}</p>;\nconst estado = 1;\n"
        found = self.scanner.scan(PAGE, page)
        self.assertEqual(sorted({f.split(":")[1] for f in found}), ["1", "2"])

    def test_offsets_after_characters_outside_the_bmp(self):
        page = "export const A = () => <p>\U0001F600 Estado {empresaId}</p>;\n"
        found = self.scanner.scan(PAGE, page)
        self.assertTrue(found and all("empresaId" in f for f in found))

    def test_line_is_real_after_a_multiline_literal_or_comment(self):
        for path, page in ((PAGE, "const css = `\n  a\n  b\n`;\nconst empresaId = 1;\n"),
                           ("frontend/src/lib/x.ts", "/* uno\n dos\n tres */\nconst empresaId = 1;\n"),
                           ("frontend/src/lib/x.ts", "const s = `\n${a}\n`;\nconst empresaId = 1;\n")):
            with self.subTest(path=path, page=page):
                found = self.scanner.scan(path, page)
                self.assertEqual({f.split(":")[1] for f in found}, {str(page.count("\n"))})

    def test_a_file_that_does_not_parse_keeps_its_text(self):
        page = "export const A = () => <p>Carga de la empresa\n"
        self.assertTrue(self.scanner.scan(PAGE, page))

    def test_without_the_pinned_parser_the_scan_fails_closed(self):
        def missing(*_a, **_k):
            raise FileNotFoundError("node")
        glossary._JSX_CACHE.clear()
        with mock.patch.object(glossary.subprocess, "run", missing):
            with self.assertRaises(glossary.ParserUnavailable) as caught:
                self.scanner.scan(PAGE, "export const A = () => <p>Estado nuevo</p>;\n")
        self.assertEqual(caught.exception.code, "GLOSSARY_JSX_PARSER_UNAVAILABLE")

    def test_another_typescript_version_fails_closed(self):
        glossary._JSX_CACHE.clear()
        with mock.patch.object(glossary, "pinned_typescript", return_value="0.0.0"):
            with self.assertRaisesRegex(glossary.ParserUnavailable, "VERSION_"):
                self.scanner.scan(PAGE, "export const A = () => <p>Estado otro</p>;\n")

    def test_the_parser_is_pinned_apart_from_the_code_it_checks(self):
        root = Path(__file__).resolve().parents[2]
        lock = json.loads((root / "standards/tools/jsx/package-lock.json").read_text("utf-8"))
        self.assertEqual(set(lock["packages"]), {"", "node_modules/typescript"})
        self.assertEqual(glossary.pinned_typescript(), "5.9.3")
        self.assertEqual(glossary.JSX_DIR, root / "standards/tools/jsx")


if __name__ == "__main__":
    unittest.main()
