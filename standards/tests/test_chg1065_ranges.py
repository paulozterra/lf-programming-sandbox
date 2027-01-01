"""CHG-1065: rango propio de CHG para la ruta y series declaradas de las sesiones."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

STD = Path(__file__).resolve().parents[1]
REPO = STD.parent
sys.path.insert(0, str(STD / "tools"))
sys.path.insert(0, str(REPO / "pilot" / "orchestrator"))
sys.path.insert(0, str(REPO))

import chg_ranges


def change(number, title="Cambio de una sesión"):
    return {"change_id": f"CHG-{number:04d}", "title": title}


class RangesFileTests(unittest.TestCase):
    def setUp(self):
        self.doc = chg_ranges.load(REPO)

    def test_file_declares_the_owner_ranges(self):
        self.assertEqual(chg_ranges.route_span(self.doc), (2000, 2999))
        expected = {"examen-api": [(1010, 1027), (1038, 1049), (1200, 1249),
                                   # CHG-1320: 1200-1249 is used up.
                                   (1320, 1349)],
                    "programador-claude": [(1028, 1037), (1150, 1199)],
                    "ux": [(1000, 1009), (1050, 1099)],
                    "despliegue": [(1100, 1149)],
                    "harness": [(1250, 1299)],
                    # CHG-1300: the analista-alcance series (Paulo 28/12/2026).
                    "analista-alcance": [(1300, 1319)]}
        found = {}
        for item in self.doc["series"]:
            found.setdefault(item["id"], []).append((item["from"], item["to"]))
        self.assertEqual({k: sorted(v) for k, v in found.items()}, expected)

    def test_overlap_or_bad_schema_is_invalid(self):
        bad = copy.deepcopy(self.doc)
        bad["series"].append({"id": "x", "from": 2500, "to": 2600})
        with self.assertRaises(ValueError):
            chg_ranges.validate(bad)
        bad = copy.deepcopy(self.doc)
        bad["series"][0]["to"] = bad["series"][1]["from"]
        with self.assertRaises(ValueError):
            chg_ranges.validate(bad)
        for key in ("schema_version", "route", "series"):
            bad = copy.deepcopy(self.doc)
            del bad[key]
            with self.assertRaises(ValueError):
                chg_ranges.validate(bad)

    def test_route_change_only_inside_route_range(self):
        cp35 = "CP3.5: integración verificada nativa req1fake (run 1)"
        cp36 = "CP3.6: encadenamiento gobernado req-1"
        self.assertEqual(chg_ranges.check(self.doc, change(2000, cp35)), [])
        self.assertEqual(chg_ranges.check(self.doc, change(2999, cp36)), [])
        for number in (1074, 1109, 1500, 3000):
            self.assertEqual(chg_ranges.check(self.doc, change(number, cp36)),
                             [chg_ranges.OUTSIDE_ROUTE])

    def test_sessions_never_take_the_route_range(self):
        self.assertEqual(chg_ranges.check(self.doc, change(2001)), [chg_ranges.RESERVED])

    def test_session_series_and_undeclared_numbers(self):
        for number in (1010, 1043, 1065, 1110, 1150, 1199, 1200, 1249, 1250, 1299, 1300, 1319,
                       1320, 1349):
            self.assertEqual(chg_ranges.check(self.doc, change(number)), [])
        # CHG-1200: the examen-api series 1200-1249 (owner 21/12/2026).
        # CHG-1250: the harness series 1250-1299 (owner 28/12/2026).
        # CHG-1300: the analista-alcance series 1300-1319 (Paulo 28/12/2026).
        # CHG-1320: the examen-api series 1320-1349.
        for number in (999, 1350, 1999, 3000):
            self.assertEqual(chg_ranges.check(self.doc, change(number)),
                             [chg_ranges.UNDECLARED])

    def test_open_prs_at_cutover_keep_their_number(self):
        self.assertEqual(chg_ranges.check(self.doc, change(921)), [])
        self.assertEqual(chg_ranges.check(
            self.doc, change(947, "CP3.6: encadenamiento gobernado req-1306")), [])

    def test_regla_8_integrated_chgs_are_never_rechecked(self):
        # Every CHG already in main stays as it is: checking them would flag
        # route numbers inside the session series (1052, 1107, ...).
        flagged = []
        for path in sorted((STD / "changes").glob("CHG-*.json")):
            data = json.loads(path.read_text("utf-8"))
            if chg_ranges.check(self.doc, data):
                flagged.append(data["change_id"])
        self.assertIn("CHG-1052", flagged)
        self.assertIn("CHG-1107", flagged)


class NextChgTests(unittest.TestCase):
    def _next(self, tmp, files, titles):
        import native_verified_integration as integration
        changes = tmp / "standards/changes"
        changes.mkdir(parents=True, exist_ok=True)
        for n in files:
            (changes / f"CHG-{n:04d}.json").write_text("{}\n")
        pulls = json.dumps([{"title": t} for t in titles]).encode()
        with mock.patch.object(integration, "command", return_value=pulls):
            return integration.next_chg(tmp)

    def test_route_numbers_only_in_its_range(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            # main as it is today: sessions up to 1109, nothing in the route range.
            self.assertEqual(self._next(tmp, [1052, 1065, 1099, 1109], []), 2000)
            # an open bot PR already announced 2000: take the next one.
            self.assertEqual(self._next(tmp, [], ["[DRAFT][CP3.6][CHG-2000] x"]), 2001)
            # a session PR announcing 1110 never moves the route.
            self.assertEqual(self._next(tmp, [2005], ["CHG-1110: despliegue"]), 2006)

    def test_route_range_exhausted_blocks(self):
        import tempfile
        import native_verified_integration as integration
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(integration.IntegrationBlocked,
                                        "CHG_ROUTE_RANGE_EXHAUSTED"):
                self._next(Path(d), [2999], [])


if __name__ == "__main__":
    unittest.main()
