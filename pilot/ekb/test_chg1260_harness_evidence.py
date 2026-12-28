"""CHG-1260 (P4): the route's EKB as shadow evidence for the Harness rule EKB_PREVENTION_CLOSURE.

Offline: the manifests come from route_ekb.lot_context with the fake lookup
function of test_f46; the writer is a fake psql. No network, no database.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
import route_ekb as r  # noqa: E402
import harness_evidence as h  # noqa: E402
from test_f46_ekb_codes import ENV, BACKEND_PATHS, fake_function_psql  # noqa: E402
from test_t56_route_ekb import URL, fake_psql  # noqa: E402

SKILLS = ["SPRINGBOOT_EXP"]
WRITER_OK = json.dumps({"classification": "RECURRENCE", "error_code": "LF-ROUTE-BASE-NO-VERDE",
                        "frequency_after": 4, "event_id": 9}) + "\n"


def dest(code_sha=None):
    return h.destination_block("sandbox", code_sha=code_sha)


def lot_files(env=ENV, rows=None):
    tmp = Path(tempfile.mkdtemp())
    kw = {} if rows is None else {"rows": rows}
    return r.lot_context("BACKEND", SKILLS, BACKEND_PATHS, env=env, psql=fake_function_psql(tmp, **kw))


def pf(manifest, md, **kw):
    kw.setdefault("area", "BACKEND")
    kw.setdefault("skill_codes", SKILLS)
    return h.preflight(manifest, md, request="req-1260", lot="lot-1", destination=dest(), **kw)


def codes(doc):
    return [f["code"].split(":")[0] for f in doc["validation_report"]["failures"]]


class Destination(unittest.TestCase):
    def test_sandbox_destination_from_destinations_json(self):
        block = dest("a" * 40)
        self.assertEqual(block["destination"], "sandbox")
        self.assertEqual(block["repo"], "paulozterra/lf-programming-sandbox")
        self.assertEqual(block["code_sha"], "a" * 40)
        self.assertEqual(block["content"], "CODES_AND_HASHES_ONLY")

    def test_unknown_destination_or_bad_sha_is_refused(self):
        with self.assertRaisesRegex(h.EvidenceError, "DESTINATION_UNKNOWN"):
            h.destination_block("saly")
        with self.assertRaisesRegex(h.EvidenceError, "CODE_SHA_INVALID"):
            h.destination_block("sandbox", code_sha="main")


class Preflight(unittest.TestCase):
    def test_consulted_lot_gives_true_fact_with_codes_and_hashes_only(self):
        md, manifest, status = lot_files()
        self.assertTrue(status.startswith("EKB_CONTEXT_ADDED"))
        doc = pf(manifest, md)
        self.assertIs(doc["facts"][h.FACT_PREFLIGHT], True, doc["validation_report"])
        self.assertEqual(doc["validation_report"]["verdict"], "PASS")
        ev = doc["evidence_payload"]
        self.assertEqual(ev["manifest_sha256"], h.sha256(manifest))
        self.assertEqual(ev["ekb_md_sha256"], h.sha256(md))
        self.assertEqual(ev["catalog_version"], r.catalog_version())
        self.assertEqual(ev["queries"], ["C", "R", "T"])
        self.assertIn("LF-ROUTE-PEDIDO-CI-FALLIDO", ev["codes_returned"])
        self.assertEqual(doc["rule"]["rule_code"], "EKB_PREVENTION_CLOSURE")
        self.assertEqual((doc["mode"], doc["effect_authority"], doc["writes"]), ("SHADOW", False, 0))
        text = json.dumps(doc, ensure_ascii=False)
        for leak in ("CI del pedido fallido", "secret-evidence-text", "db.example.invalid"):
            self.assertNotIn(leak, text)

    def test_empty_lookup_is_still_a_consultation(self):
        md, manifest, _ = lot_files(rows=[])
        self.assertIsNone(md)
        self.assertEqual(json.loads(manifest)["status"], "EMPTY")
        self.assertIs(pf(manifest, None)["facts"][h.FACT_PREFLIGHT], True)

    def test_skipped_lookup_is_false(self):
        md, manifest, _ = lot_files(env={})
        doc = pf(manifest, md)
        self.assertIs(doc["facts"][h.FACT_PREFLIGHT], False)
        self.assertIn("HARNESS_EKB_NOT_CONSULTED", codes(doc))
        self.assertIn("SECRET_MISSING", doc["validation_report"]["failures"][0]["code"])

    def test_every_failure_is_listed_not_only_the_first(self):
        md, manifest, _ = lot_files()
        bad = json.loads(manifest)
        bad["codes_requested"] = bad["codes_requested"][1:]
        bad["queries"] = bad["queries"][:2]
        doc = pf(json.dumps(bad).encode(), md + b"x")
        got = set(codes(doc))
        self.assertTrue({"HARNESS_EKB_MD_HASH_MISMATCH", "HARNESS_EKB_CODES_NOT_RELEVANT",
                         "HARNESS_EKB_QUERIES_INCOMPLETE"} <= got, got)
        self.assertIs(doc["facts"][h.FACT_PREFLIGHT], False)

    def test_manifest_of_another_lot_is_refused(self):
        md, manifest, _ = lot_files()
        doc = pf(manifest, md, area="FRONTEND", skill_codes=["NEXTJS"])
        self.assertIn("HARNESS_EKB_LOT_PROFILE_MISMATCH", codes(doc))

    def test_other_catalogue_version_is_stale(self):
        md, manifest, _ = lot_files()
        with tempfile.TemporaryDirectory() as d:
            other = Path(d) / "c.json"
            other.write_bytes(r.CATALOG.read_bytes() + b"\n")
            doc = pf(manifest, md, catalog_path=other)
        self.assertIn("HARNESS_EKB_CATALOG_VERSION_STALE", codes(doc))

    def test_not_a_manifest(self):
        doc = pf(b"{}", None)
        self.assertEqual(codes(doc), ["HARNESS_EKB_MANIFEST_INVALID"])
        self.assertIs(doc["facts"][h.FACT_PREFLIGHT], False)
        self.assertTrue(doc["validation_report"]["domains_not_run"])

    def test_never_runs_psql_nor_reads_secrets(self):
        md, manifest, _ = lot_files()
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("no subprocess")), \
                mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(pf(manifest, md)["facts"][h.FACT_PREFLIGHT])


class Learning(unittest.TestCase):
    CANDS = [{"code": "BASE_NO_VERDE", "run_id": 44776069010, "request": "req-1260"}]

    def receipt(self, results, cands=None):
        return h.receipt_document(cands or self.CANDS, results, execution_id="gha-123456789-1")

    def test_writer_receipt_makes_the_fact_true(self):
        tmp = Path(tempfile.mkdtemp())
        results = r.record(self.CANDS, execution_id="gha-123456789-1",
                           env={"LF_EKB_ROUTE_WRITE_URL": URL}, psql=fake_psql(tmp, WRITER_OK))
        doc = h.learning([self.receipt(results)], request="req-1260", destination=dest())
        self.assertIs(doc["facts"][h.FACT_LEARNING], True, doc["validation_report"])
        self.assertEqual(doc["evidence_payload"]["learned"][0]["event_id"], 9)
        self.assertTrue(doc["evidence_payload"]["due"])

    def test_uncatalogued_or_skipped_is_false(self):
        cands = [{"code": "ALGO_NUEVO", "run_id": 1234567, "request": "req-1260"}]
        doc = h.learning([self.receipt([{"status": "UNCATALOGUED", "code": "ALGO_NUEVO"}], cands)],
                         request="req-1260", destination=dest())
        self.assertIs(doc["facts"][h.FACT_LEARNING], False)
        self.assertEqual(codes(doc), ["HARNESS_EKB_NOT_LEARNED"])

    def test_no_error_means_not_due(self):
        doc = h.learning([], request="req-1260", destination=dest())
        self.assertIsNone(doc["facts"][h.FACT_LEARNING])
        self.assertFalse(doc["evidence_payload"]["due"])

    def test_tampered_receipt_is_refused(self):
        rec = self.receipt([{"status": "RECURRENCE", "codigo": "LF-ROUTE-BASE-NO-VERDE",
                             "frequency_after": 4, "event_id": 9}])
        rec["items"][0]["event_id"] = 10
        doc = h.learning([rec], request="req-1260", destination=dest())
        self.assertIs(doc["facts"][h.FACT_LEARNING], False)
        self.assertIn("HARNESS_EKB_RECEIPT_INVALID", codes(doc))

    def test_other_request_items_do_not_count(self):
        cands = [{"code": "BASE_NO_VERDE", "run_id": 44776069010, "request": "req-9"}]
        rec = self.receipt([{"status": "UNCATALOGUED", "code": "BASE_NO_VERDE"}], cands)
        self.assertIsNone(h.learning([rec], request="req-1260", destination=dest())
                          ["facts"][h.FACT_LEARNING])

    def test_record_cli_keeps_receipts_only_when_asked(self):
        tmp = Path(tempfile.mkdtemp())
        cands = tmp / "c.jsonl"
        cands.write_text(json.dumps(self.CANDS[0]) + "\n")
        out = tmp / "receipts.json"
        env = {"LF_EKB_ROUTE_WRITE_URL": URL, "GITHUB_RUN_ID": "123456789"}
        real = r.record

        def fake(rows, **kw):
            return real(rows, **kw, psql=fake_psql(tmp, WRITER_OK))
        for extra, kept in (([], False), (["--receipts-out", str(out)], True)):
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env), mock.patch.object(r, "record", side_effect=fake), \
                    contextlib.redirect_stdout(buf):
                self.assertEqual(r.main(["record", "--candidates", str(cands), *extra]), 0)
            lines = [json.loads(x) for x in buf.getvalue().splitlines()]
            self.assertEqual(lines[0]["status"], "RECURRENCE")
            self.assertEqual(out.exists(), kept)
            self.assertEqual(len(lines), 2 if kept else 1)
        doc = json.loads(out.read_text())
        self.assertEqual(doc["schema_version"], h.RECEIPT_SCHEMA)
        self.assertIs(h.learning([doc], request="req-1260", destination=dest())
                      ["facts"][h.FACT_LEARNING], True)

    def test_record_cli_refuses_receipts_inside_the_checkout_without_failing(self):
        tmp = Path(tempfile.mkdtemp())
        cands = tmp / "c.jsonl"
        cands.write_text(json.dumps(self.CANDS[0]) + "\n")
        buf = io.StringIO()
        with mock.patch.object(r, "record", return_value=[{"status": "SKIPPED", "reason": "X"}]), \
                mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "123456789"}), \
                contextlib.redirect_stdout(buf):
            rc = r.main(["record", "--candidates", str(cands),
                         "--receipts-out", str(ROOT / "receipts.json")])
        self.assertEqual(rc, 0)
        self.assertFalse((ROOT / "receipts.json").exists())
        self.assertIn("ROUTE_EKB_OUT_INSIDE_REPO", buf.getvalue())


class SilentFailures(unittest.TestCase):
    def memory(self):
        def attempt(task, n, result, run):
            return {"task": task, "attempt": n, "proposal_sha": "b" * 40, "run_id": run,
                    "defect_type": None if result == "PASS" else "DEFECTO_PROPUESTA",
                    "result": result, "rule_scope": "RN-01", "rule_sha256": "c" * 64,
                    "obligation": "texto de la obligación", "visible_failed": ["mvn test"]}
        return {"schema_version": "LF_REQUEST_MEMORY_V1", "request": "req-1260", "issue": 1260,
                "attempts": [attempt("req1260backend1", 1, "FAIL", 52369000501),
                             attempt("req1260backend1", 2, "PASS", 52369000502),
                             attempt("req1260backend2", 1, "FAIL", 52369000601),
                             attempt("req1260frontend1", 1, "FAIL", 52369000701),
                             attempt("req1260frontend1", 2, "PASS", 52369000702)],
                "lot_verdicts": [
                    {"task": "req1260backend1", "outcome": "INTEGRADO", "evidence": "d" * 40},
                    {"task": "req1260backend2", "outcome": "AGOTADO", "evidence": "AGOTADO"},
                    {"task": "req1260frontend1", "outcome": "INTEGRADO", "evidence": "e" * 40}]}

    def test_integrated_lot_with_unnotified_failed_attempt_is_listed(self):
        doc = h.silent_failures(self.memory(), request="req-1260", destination=dest(),
                                notified_run_ids={52369000701})
        self.assertEqual([x["task"] for x in doc["lots"]], ["req1260backend1"])
        attempt = doc["lots"][0]["failed_attempts"][0]
        self.assertEqual((attempt["attempt"], attempt["run_id"], attempt["result"]), (1, 52369000501, "FAIL"))
        self.assertEqual(doc["lots"][0]["registration"], "PENDING_E4")
        text = json.dumps(doc, ensure_ascii=False)
        self.assertNotIn("texto de la obligación", text)
        self.assertNotIn("mvn test", text)

    def test_silent_failures_make_learning_due_and_false(self):
        silent = h.silent_failures(self.memory(), request="req-1260", destination=dest())
        doc = h.learning([], request="req-1260", destination=dest(), silent=silent)
        self.assertIs(doc["facts"][h.FACT_LEARNING], False)
        self.assertEqual(doc["evidence_payload"]["silent_failure_lots"],
                         ["req1260backend1", "req1260frontend1"])
        self.assertEqual(doc["evidence_payload"]["silent_evidence_sha256"], silent["evidence_sha256"])

    def test_silent_lots_become_catalogued_candidates_and_then_learned(self):
        silent = h.silent_failures(self.memory(), request="req-1260", destination=dest())
        rows = h.silent_candidates(silent)
        self.assertEqual(rows, [{"code": h.SILENT_CODE, "run_id": 52369000501, "request": "req-1260"},
                                {"code": h.SILENT_CODE, "run_id": 52369000701, "request": "req-1260"}])
        entry = r.catalog_entry(h.SILENT_CODE, run_id=52369000501, request="req-1260", cfg=r.load_config())
        self.assertEqual(entry["codigo"], "LF-ROUTE-LOTE-CERRADO-CON-INTENTOS-FALLIDOS")
        self.assertEqual(entry["detectability"], "SILENT")
        tmp = Path(tempfile.mkdtemp())
        answer = json.dumps({"classification": "NEW_ERROR", "error_code": entry["codigo"],
                             "frequency_after": 1, "event_id": 11}) + "\n"
        results = r.record(rows, execution_id="gha-123456789-1",
                           env={"LF_EKB_ROUTE_WRITE_URL": URL}, psql=fake_psql(tmp, answer))
        receipt = h.receipt_document(rows, results, execution_id="gha-123456789-1")
        doc = h.learning([receipt], request="req-1260", destination=dest(), silent=silent)
        self.assertIs(doc["facts"][h.FACT_LEARNING], True, doc["validation_report"])
        # Only one lot learned → the other stays listed and the fact is false.
        one = h.receipt_document(rows[:1], results[:1], execution_id="gha-123456789-1")
        doc = h.learning([one], request="req-1260", destination=dest(), silent=silent)
        self.assertEqual(codes(doc), ["HARNESS_EKB_SILENT_FAILURE_UNLEARNED"])

    def test_silent_code_is_not_offered_to_builders(self):
        # A Route code: adding it does not change any lot's ekb.md.
        for area in ("BACKEND", "FRONTEND", "DATA", "CONTRATO", "INFRA"):
            self.assertNotIn("LF-ROUTE-LOTE-CERRADO-CON-INTENTOS-FALLIDOS",
                             r.select_codes(r.load_catalog(), r.lot_profile(area, SKILLS)))

    def test_tampered_silent_document_gives_no_candidates(self):
        silent = h.silent_failures(self.memory(), request="req-1260", destination=dest())
        silent["request"] = "req-9"
        with self.assertRaisesRegex(h.EvidenceError, "SILENT_INVALID"):
            h.silent_candidates(silent)

    def test_successor_attempts_belong_to_their_lot(self):
        mem = self.memory()
        mem["lot_verdicts"] = [mem["lot_verdicts"][0]]
        mem["attempts"] = [a for a in mem["attempts"] if a["run_id"] == 52369000502]
        mem["attempts"].append({**self.memory()["attempts"][0], "task": "req1260backend12", "run_id": 52369000900})
        doc = h.silent_failures(mem, request="req-1260", destination=dest())
        # The successor req1260backend12 belongs to req1260backend1's family ...
        self.assertEqual([a["run_id"] for a in doc["lots"][0]["failed_attempts"]], [52369000900])
        # ... unless it is a lot of its own (the longest lot task wins).
        mem["lot_verdicts"].append({"task": "req1260backend12", "outcome": "AGOTADO",
                                    "evidence": "AGOTADO"})
        self.assertEqual(h.silent_failures(mem, request="req-1260", destination=dest())["lots"], [])

    def test_other_request_memory_is_refused(self):
        with self.assertRaisesRegex(h.EvidenceError, "MEMORY_INVALID"):
            h.silent_failures({**self.memory(), "request": "req-1"}, request="req-1260",
                              destination=dest())


class Cli(unittest.TestCase):
    def test_preflight_cli_writes_outside_the_checkout_only(self):
        md, manifest, _ = lot_files()
        tmp = Path(tempfile.mkdtemp())
        (tmp / "m.json").write_bytes(manifest)
        (tmp / "e.md").write_bytes(md)
        args = ["preflight", "--request", "req-1260", "--lot", "lot-1", "--manifest",
                str(tmp / "m.json"), "--ekb-md", str(tmp / "e.md"), "--area", "BACKEND",
                "--skill", "SPRINGBOOT_EXP"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(h.main(args + ["--out", str(tmp / "o.json")]), 0)
            self.assertEqual(h.main(args + ["--out", str(ROOT / "o.json")]), 1)
        self.assertTrue(json.loads((tmp / "o.json").read_text())["facts"][h.FACT_PREFLIGHT])
        self.assertFalse((ROOT / "o.json").exists())
        self.assertIn("HARNESS_EKB_OUT_INSIDE_REPO", buf.getvalue())

    def test_workflows_are_untouched(self):
        # Wiring into chain-lots and the watchdog waits for bridge stage E4.
        for wf in ("chain-lots.yml", "request-failure-watchdog.yml"):
            self.assertNotIn("harness_evidence", (ROOT / ".github/workflows" / wf).read_text())
            self.assertNotIn("--receipts-out", (ROOT / ".github/workflows" / wf).read_text())


if __name__ == "__main__":
    unittest.main()
