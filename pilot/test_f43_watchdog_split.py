"""F4.3 (CHG-0791): PEDIDO_WORKER_FALLIDO split by the S1 defect_type; offline."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE / "worker_v08"))
spec = importlib.util.spec_from_file_location("request_failure_notify", HERE / "request_failure_notify.py")
notify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notify)
import native_s2_signal as s2  # noqa: E402

TASK = "req1005backend1"      # a real committed chain-plan task (req-1005)
SHA = "f" * 40
RUN_ID = 46771259040
MARKER = f"<!-- LF_ROUTE_FAILURE_RUN:{RUN_ID}:failure -->"
URL = f"https://github.com/{notify.REPO}/actions/runs/{RUN_ID}"


def verdict(defect, *, run_id=RUN_ID, author="github-actions[bot]", task=TASK, cid=1):
    proposal = defect == "DEFECTO_PROPUESTA"
    value = {"schema_version": s2.SCHEMA, "task": task, "run_id": run_id, "proposal_sha": SHA,
             "attempt": 1, "charged": None if defect == "INDETERMINADO" else proposal or defect == "NINGUNO",
             "defect_type": defect,
             "route_phase": {"DEFECTO_PROPUESTA": "VISIBLE", "NINGUNO": "NINGUNA",
                             "DEFECTO_EXAMEN": "OCULTO", "DEFECTO_INFRAESTRUCTURA": "INFRAESTRUCTURA",
                             "INDETERMINADO": "VISIBLE"}[defect],
             "control_scope": "WORKER" if proposal else "NONE",
             "control_status": {"DEFECTO_PROPUESTA": "PASS", "INDETERMINADO": "INDETERMINADO"}.get(
                 defect, "NOT_RUN"),
             "obligation": None, "receipt_sha256": hashlib.sha256(defect.encode()).hexdigest()}
    assert not s2.validate_projection(value), s2.validate_projection(value)
    return {"id": cid, "user": {"login": author}, "body": s2.render_verdict(value)}


class Fake:
    def __init__(self, comments):
        self.comments = list(comments)
        self.writes = []

    def api(self, method, path, body=None):
        if method == "POST":
            self.writes.append((path, body))
            if path.endswith("/comments"):
                self.comments.append({"id": 99, "user": {"login": "github-actions[bot]"},
                                      "body": body["body"]})
            return {}
        if path.startswith("/pulls?state=all&head="):
            return [{"user": {"login": "github-actions[bot]"},
                     "head": {"ref": "lf/request/req-1005"}}]
        if path == "/issues/1005":
            return {"number": 1005, "state": "open", "labels": [{"name": "lf-request"}]}
        from pilot.orchestrator.lifecycle_test_support import fake_api
        return fake_api({})(path[1:])

    def pages(self, path):
        return self.comments


def worker_run():
    return {"id": RUN_ID, "name": "LF Worker native (trusted workflow_run or manual, no API)",
            "path": ".github/workflows/worker-native.yml", "event": "workflow_run",
            "repository": {"full_name": notify.REPO}, "conclusion": "failure",
            "display_title": f"lf-native-{TASK}-a1-{SHA}", "html_url": URL}


class Notice(unittest.TestCase):
    def test_proposal_defect_is_neutral_and_not_recorded(self):
        body, code, info = notify.notice("PEDIDO_WORKER_FALLIDO", "DEFECTO_PROPUESTA", "S2_VERDICT",
                                         MARKER, URL, "", RUN_ID)
        self.assertNotIn("Ruta bloqueada", body)
        self.assertIn("La propuesta no pasó la verificación", body)
        self.assertTrue(body.startswith(MARKER + "\n"))
        self.assertIsNone(code)
        self.assertIsNone(info)

    def test_examiner_and_infrastructure_go_to_their_own_rows(self):
        for defect, expected in (("DEFECTO_EXAMEN", "PEDIDO_WORKER_FALLIDO_EXAMEN"),
                                 ("DEFECTO_INFRAESTRUCTURA", "PEDIDO_WORKER_FALLIDO_INFRAESTRUCTURA")):
            body, code, info = notify.notice("PEDIDO_WORKER_FALLIDO", defect, "S2_VERDICT",
                                             MARKER, URL, "", RUN_ID)
            self.assertIn("Ruta bloqueada: `PEDIDO_WORKER_FALLIDO`.", body)
            self.assertEqual(code, expected)
            self.assertIsNone(info)

    def test_undetermined_keeps_current_behaviour_and_reports_it(self):
        body, code, info = notify.notice("PEDIDO_WORKER_FALLIDO", None, "S2_VERDICT_MISSING",
                                         MARKER, URL, "", RUN_ID)
        self.assertEqual(body, f"{MARKER}\nRuta bloqueada: `PEDIDO_WORKER_FALLIDO`.\nCorrida: {URL}\n"
                               "El pedido permanece abierto para revisión.")
        self.assertEqual(code, "PEDIDO_WORKER_FALLIDO")
        self.assertEqual(info, f"DEFECT_TYPE_INDETERMINADO:S2_VERDICT_MISSING:{RUN_ID}")

    def test_other_routes_are_unchanged(self):
        body, code, info = notify.notice("PEDIDO_CADENA_FALLIDA", "DEFECTO_PROPUESTA", "S2_VERDICT",
                                         MARKER, URL, "x\n", RUN_ID)
        self.assertEqual(body, f"{MARKER}\nRuta bloqueada: `PEDIDO_CADENA_FALLIDA`.\nCorrida: {URL}\n"
                               "x\nEl pedido permanece abierto para revisión.")
        self.assertEqual((code, info), ("PEDIDO_CADENA_FALLIDA", None))


class DefectType(unittest.TestCase):
    def test_reads_only_canonical_bot_verdicts_of_this_run(self):
        self.assertEqual(notify.s1_defect_type([verdict("DEFECTO_PROPUESTA")], TASK, RUN_ID),
                         ("DEFECTO_PROPUESTA", "S2_VERDICT"))
        self.assertEqual(notify.s1_defect_type([verdict("DEFECTO_PROPUESTA", author="mallory")],
                                               TASK, RUN_ID), (None, "S2_VERDICT_MISSING"))
        self.assertEqual(notify.s1_defect_type([verdict("DEFECTO_PROPUESTA", run_id=RUN_ID + 1)],
                                               TASK, RUN_ID), (None, "S2_VERDICT_MISSING"))
        self.assertEqual(notify.s1_defect_type([verdict("DEFECTO_PROPUESTA"),
                                                verdict("DEFECTO_EXAMEN", cid=2)], TASK, RUN_ID),
                         (None, "S2_VERDICT_CONFLICT"))
        self.assertEqual(notify.s1_defect_type([verdict("INDETERMINADO")], TASK, RUN_ID),
                         (None, "S2_DEFECT_INDETERMINADO"))
        self.assertEqual(notify.s1_defect_type([verdict("NINGUNO")], TASK, RUN_ID),
                         (None, "S2_DEFECT_NINGUNO"))
        self.assertEqual(notify.s1_defect_type([], None, RUN_ID), (None, "TASK_OR_RUN_UNKNOWN"))


class Emit(unittest.TestCase):
    def emit(self, comments):
        api = Fake(comments)
        with tempfile.TemporaryDirectory() as tmp:
            candidates = Path(tmp) / "c.jsonl"
            err = io.StringIO()
            with mock.patch.dict(os.environ, {"LF_ROUTE_EKB_CANDIDATES": str(candidates)}), \
                    redirect_stderr(err):
                self.assertEqual(notify.emit(api, worker_run(), []), "RUTA_NOTIFIED")
            rows = ([json.loads(l) for l in candidates.read_text().splitlines()]
                    if candidates.exists() else [])
        comment = [b["body"] for p, b in api.writes if p.endswith("/comments")]
        labels = [p for p, _ in api.writes if p.endswith("/labels")]
        return comment, rows, err.getvalue(), labels

    def test_proposal_defect_is_not_a_route_error(self):
        comment, rows, err, labels = self.emit([verdict("DEFECTO_PROPUESTA")])
        self.assertNotIn("Ruta bloqueada", comment[0])
        self.assertEqual(rows, [])
        self.assertEqual(labels, ["/issues/1005/labels"])   # the label is kept (owner, 03/12)

    def test_examiner_defect_is_recorded_under_its_own_code(self):
        comment, rows, err, _ = self.emit([verdict("DEFECTO_EXAMEN")])
        self.assertIn("Ruta bloqueada", comment[0])
        self.assertEqual([r["code"] for r in rows], ["PEDIDO_WORKER_FALLIDO_EXAMEN"])

    def test_undetermined_records_the_historical_code_and_says_so(self):
        comment, rows, err, _ = self.emit([])
        self.assertIn("Ruta bloqueada: `PEDIDO_WORKER_FALLIDO`", comment[0])
        self.assertEqual([r["code"] for r in rows], ["PEDIDO_WORKER_FALLIDO"])
        self.assertIn(f"DEFECT_TYPE_INDETERMINADO:S2_VERDICT_MISSING:{RUN_ID}", err)

    def test_idempotence_marker_is_unchanged(self):
        comment, _, _, _ = self.emit([verdict("DEFECTO_PROPUESTA")])
        self.assertTrue(comment[0].startswith(MARKER + "\n"))


class Simulation(unittest.TestCase):
    def test_simulation_never_writes(self):
        api = notify.ReadOnlyGithub.__new__(notify.ReadOnlyGithub)
        with self.assertRaises(ValueError):
            api.api("POST", "/issues/1/comments", {"body": "x"})


class Catalogue(unittest.TestCase):
    def test_new_codes_are_tagged_and_never_reach_a_builder_lot(self):
        sys.path.insert(0, str(HERE / "ekb"))
        import route_ekb as r
        catalog = json.loads((HERE / "ekb/route_error_catalog.json").read_text("utf-8"))["entries"]
        for code in notify.WORKER_EKB_BY_DEFECT.values():
            self.assertTrue(r._valid_tags(catalog[code]["aplicabilidad"]), code)
            for area in ("BACKEND", "FRONTEND", "DATA", "CONTRATO"):
                self.assertNotIn(r.route_code(code), r.select_codes(catalog, r.lot_profile(area, [])))
        # The historical row's catalogue entry is untouched and still selected for builders.
        self.assertEqual(catalog["PEDIDO_WORKER_FALLIDO"]["aplicabilidad"]["role"], ["Builder"])


if __name__ == "__main__":
    unittest.main()
