"""F4.6 (CHG-0789): the lot's EKB context by catalogue codes, next to the T56 text search.

Offline: a fake psql that behaves like the existing lookup function (exact
p_codes, case-insensitive p_search, limit), no network, no real database.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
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
import test_register_task_context as base  # noqa: E402
from test_t56_route_ekb import URL  # noqa: E402

ENV = {"LF_EKB_READONLY_URL": URL}
NO_PROMOTION = {"promoted_prevention_rules": [], "active_standards": []}
BACKEND_PATHS = ["apps/time-service/src/main/java/lf/sandbox/time/auth/AuthController.java"]
FRONTEND_PATHS = ["frontend/src/app/sbx-b2b-login/page.tsx"]


def row(code, ctx, titulo="t", **kw):
    base_row = {"codigo": code, "categoria": "CAT", "titulo": titulo, "patron": "p",
                "causa_raiz": "c", "prevencion": "v", "validacion": "x", "severidad": "High",
                "frecuencia": 1, "source_context": ctx, "estado": "active",
                "evidencia": "run 1 secret-evidence-text"}
    base_row.update(kw)
    return base_row


ROWS = [
    # Selected for BACKEND by tags and present in the EKB.
    row("LF-ROUTE-PEDIDO-CI-FALLIDO", "LF_ROUTE_SANDBOX", "CI del pedido fallido"),
    row("LF-ROUTE-CONTRACT-LIVE-OPERATION-MISSING", "LF_ROUTE_SANDBOX", "Operación ausente"),
    # Route rows not selected by tags, found by the lot's text (auth).
    row("LF-ROUTE-PEDIDO-T7-FALLIDO", "LF_ROUTE_SANDBOX", "Admisión T7 auth"),
    row("LF-ROUTE-GITHUB-READ-NO-RETRY", "LF_ROUTE_SANDBOX", "Lectura auth sin reintento"),
    # Other projects: only in the unfiltered text section.
    row("DB-001", "LF_OPS", "SQL auth lento", frecuencia=247),
    row("GOV-023", None, "Gobierno auth", severidad="ALTA"),
    row("OLD-001", "LF_ROUTE_SANDBOX", "auth viejo", estado="superseded"),
    row("LEAK-001", "LF_OPS", "auth https://x.example/a ops@lf.example password=1 token=2"),
]


def fake_function_psql(tmp: Path, rows: list[dict] = ROWS, rc: int = 0, stderr: str = "") -> str:
    """psql stand-in that runs the lookup function's semantics on `rows`."""
    data = tmp / "rows.json"
    data.write_text(json.dumps(rows), "utf-8")
    log = tmp / "calls.jsonl"
    script = tmp / "psql"
    script.write_text(
        "#!/usr/bin/env python3\nimport json,sys\n"
        f"rows=json.load(open({str(data)!r}))\n"
        "args=sys.argv[1:]; stdin=sys.stdin.read()\n"
        f"open({str(log)!r},'a').write(json.dumps({{'argv':args,'stdin':stdin}})+'\\n')\n"
        f"sys.stderr.write({stderr!r})\n"
        f"if {rc}: sys.exit({rc})\n"
        "v=dict(a.split('=',1) for a in args if '=' in a and not a.startswith('postgres'))\n"
        "codes=json.loads(v.get('codes','null')); terms=json.loads(v['terms'])\n"
        "fields=('codigo','categoria','titulo','descripcion','causa_raiz','patron','prevencion',"
        "'validacion','lote_origen','estado','source_context','source_ref')\n"
        "def fn(search, pc, lim):\n"
        "    out=[]\n"
        "    for x in rows:\n"
        "        if pc is not None and x['codigo'] not in pc: continue\n"
        "        hay=' '.join(str(x.get(f) or '') for f in fields).lower()\n"
        "        if search is not None and search.lower() not in hay: continue\n"
        "        out.append({k:w for k,w in x.items() if k!='evidencia'})\n"
        "    return {'rows':out[:lim]}\n"
        "if 'wide' not in v:\n"   # the T56 lookup() script: one document per term
        "    [print(json.dumps(fn(t,None,int(v['lim'])))) for t in terms]; sys.exit(0)\n"
        "if codes: print('C'+json.dumps(fn(None,codes,int(v['wide']))))\n"
        "for t in terms: print('R'+json.dumps(fn(t,None,int(v['wide']))))\n"
        "for t in terms: print('T'+json.dumps(fn(t,None,int(v['lim']))))\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def calls(tmp: Path) -> list[dict]:
    return [json.loads(x) for x in (tmp / "calls.jsonl").read_text().splitlines()]


class Catalogue(unittest.TestCase):
    def test_all_60_codes_carry_valid_tags(self):
        catalog = r.load_catalog()
        # 43 (CHG-0789) + PEDIDO_WORKER_FALLIDO_EXAMEN / _INFRAESTRUCTURA (CHG-0791)
        # + T3_DATA_OBJECT_RECREATED / REUTILIZACION_HALLAZGO_DATA_SIN_LOTE (CHG-0795)
        # + REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE (CHG-0873)
        # + the seven lessons of 07/12 to 21/12 (CHG-1113)
        # + COMPUERTA_VISUAL_SIN_SESION (CHG-1079) + PRUEBA_ATADA_AL_REGISTRO_VIVO (CHG-1153)
        # + MEDIDA_DE_TIEMPO_SOBRE_PAGINA_SIMPLE / COMPUERTA_RED_FUERA_DE_LA_APP_INCOMPLETA (CHG-1080)
        # + EXAMEN_SIN_SERVICIO_DE_OTRA_PANTALLA (CHG-1081)
        # + ORDEN_DE_RUTAS_DISTINTO_EN_EL_WORKER (CHG-1202)
        # + AVISO_ATADO_A_MINUTOS_DESDE_EL_COMMIT (CHG-1154)
        # + DESTINO_DEL_PEDIDO_NO_VALIDO (CHG-1219).
        self.assertEqual(len(catalog), 66)
        for code, entry in catalog.items():
            self.assertTrue(r._valid_tags(entry.get("aplicabilidad")), code)

    def test_bad_tags_are_refused_and_never_sent_to_the_writer(self):
        catalog = r.load_catalog()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            for bad in ({"area": ["NOPE"]}, {"role": []}, {"tool": "git"}):
                entries = json.loads(json.dumps(catalog))
                entries["BASE_NO_VERDE"]["aplicabilidad"].update(bad)
                p.write_text(json.dumps({"schema_version": "LF_ROUTE_ERROR_CATALOG_V1",
                                         "entries": entries}), "utf-8")
                with self.assertRaises(r.EkbError):
                    r.load_catalog(p)
        entry = r.catalog_entry("BASE_NO_VERDE", run_id=123456789, request=None,
                                cfg=r.load_config(), catalog=catalog)
        self.assertNotIn("aplicabilidad", entry)


class Selection(unittest.TestCase):
    def codes(self, area, skills):
        return r.select_codes(r.load_catalog(), r.lot_profile(area, skills))

    def test_backend_lot(self):
        self.assertEqual(self.codes("BACKEND", ["SPRINGBOOT_EXP", "KAFKA_EXP"]), sorted([
            "LF-ROUTE-CONTRACT-LIVE-OPERATION-MISSING", "LF-ROUTE-CP34-FAKE-OR-UNSAFE-PATH",
            "LF-ROUTE-GENERATED-FILE-HYGIENE", "LF-ROUTE-PEDIDO-CI-FALLIDO",
            "LF-ROUTE-PEDIDO-WORKER-FALLIDO", "LF-ROUTE-PEDIDO-WORKFLOW-TIMEOUT"]))

    def test_frontend_lot(self):
        codes = self.codes("FRONTEND", ["NEXTJS"])
        self.assertIn("LF-ROUTE-CONTRACT-MANUAL-FETCH-FORBIDDEN", codes)
        self.assertNotIn("LF-ROUTE-CONTRACT-LIVE-OPERATION-MISSING", codes)
        # Planning/exam concern on frontend files: not the builder's to prevent.
        self.assertNotIn("LF-ROUTE-MODIFY-RETAINED-BEHAVIOR-UNPROTECTED", codes)

    def test_data_lot_has_no_contract_codes(self):
        codes = self.codes("DATA", ["FLYWAY_EXP"])
        self.assertFalse([c for c in codes if "CONTRACT" in c])
        self.assertIn("LF-ROUTE-PEDIDO-WORKER-FALLIDO", codes)

    def test_route_only_and_examiner_codes_never_reach_a_builder(self):
        catalog = r.load_catalog()
        selected = set()
        for area, skills in (("BACKEND", ["SPRINGBOOT_EXP"]), ("FRONTEND", ["NEXTJS"]),
                             ("DATA", ["FLYWAY_EXP"]), ("CONTRATO", ["SPRINGBOOT_EXP"])):
            selected |= set(r.select_codes(catalog, r.lot_profile(area, skills)))
        for code, entry in catalog.items():
            if "Builder" not in entry["aplicabilidad"]["role"]:
                self.assertNotIn(r.route_code(code), selected, code)

    def test_each_tag_filters(self):
        profile = r.lot_profile("BACKEND", ["SPRINGBOOT_EXP"])
        ok = {"area": ["BACKEND"], "stack": ["SPRINGBOOT"], "tool": ["maven"],
              "role": ["Builder"], "phase": ["CONSTRUCCION"]}
        self.assertTrue(r.applies(ok, profile))
        for key, value in (("area", ["FRONTEND"]), ("stack", ["NEXTJS"]), ("tool", ["npm"]),
                           ("role", ["Route", "Examiner"]), ("phase", ["EXAMEN"])):
            self.assertFalse(r.applies({**ok, key: value}, profile), key)
        self.assertTrue(r.applies({**ok, "area": ["ANY"], "stack": ["ANY"], "tool": ["ANY"]}, profile))


class LookupLot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def run_lot(self, area="BACKEND", skills=("SPRINGBOOT_EXP", "KAFKA_EXP"), paths=BACKEND_PATHS,
                policy=NO_PROMOTION):
        return r.lookup_lot(area, list(skills), paths, env=ENV, policy=policy,
                            psql=fake_function_psql(self.tmp))

    def test_one_read_only_transaction_by_codes_and_by_text_without_evidencia(self):
        res = self.run_lot()
        [call] = calls(self.tmp)
        script = call["stdin"]
        self.assertTrue(script.startswith("begin transaction read only;"))
        self.assertTrue(script.rstrip().endswith("rollback;"))
        self.assertEqual(script.count("programacion.fn_engineering_ekb_lookup_v1("), 3)
        self.assertEqual(script.count("- 'evidencia'"), 3)
        argv = dict(a.split("=", 1) for a in call["argv"] if "=" in a and not a.startswith("postgres"))
        self.assertEqual(json.loads(argv["codes"]), res["codes"])
        self.assertEqual(json.loads(argv["terms"]), res["terms"])
        self.assertNotIn("secret-evidence-text", json.dumps(res))

    def test_sections_codes_route_text_and_unfiltered(self):
        res = self.run_lot()
        s = res["sections"]
        self.assertEqual([e["codigo"] for e in s["codes"]["entries"]],
                         ["LF-ROUTE-CONTRACT-LIVE-OPERATION-MISSING", "LF-ROUTE-PEDIDO-CI-FALLIDO"])
        self.assertEqual(set(s["codes"]["not_found"]), set(res["codes"]) - {
            "LF-ROUTE-CONTRACT-LIVE-OPERATION-MISSING", "LF-ROUTE-PEDIDO-CI-FALLIDO"})
        route = [e["codigo"] for e in s["route_text"]["entries"]]
        self.assertEqual(set(route), {"LF-ROUTE-PEDIDO-T7-FALLIDO", "LF-ROUTE-GITHUB-READ-NO-RETRY"})
        self.assertTrue(all(e["source_context"].startswith("LF_ROUTE") for e in s["route_text"]["entries"]))
        self.assertEqual(s["route_text"]["omitted_other_context"], 3)
        self.assertIn({"codigo": "OLD-001", "source_context": "LF_ROUTE_SANDBOX",
                       "reason": "ESTADO_SUPERSEDED"}, s["route_text"]["omitted"])
        unfiltered = {e["codigo"] for e in s["text_unfiltered"]["entries"]}
        self.assertLessEqual({"DB-001", "GOV-023"}, unfiltered)

    def test_unfiltered_section_is_the_t56_text_search(self):
        res = self.run_lot()
        old = r.lookup(r.lot_terms("BACKEND", ["SPRINGBOOT_EXP", "KAFKA_EXP"], BACKEND_PATHS),
                       area="BACKEND", env=ENV, psql=fake_function_psql(Path(tempfile.mkdtemp())))
        new = [{k: v for k, v in e.items() if k != "autoridad"}
               for e in res["sections"]["text_unfiltered"]["entries"]]
        self.assertEqual(old["terms"], res["terms"])
        self.assertTrue(new)
        self.assertEqual(new, old["entries"])

    def test_rows_cut_by_the_limit_are_reported(self):
        many = [row(f"LF-ROUTE-X-{i:03d}", "LF_ROUTE_SANDBOX", "auth") for i in range(20)]
        res = r.lookup_lot("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env=ENV, policy=NO_PROMOTION,
                           psql=fake_function_psql(self.tmp, rows=many))
        sec = res["sections"]["route_text"]          # wide query: all 20 rows reach the client
        cut = {o["codigo"] for o in sec["omitted"] if o["reason"] == "CORTE_LIMITE"}
        kept = {e["codigo"] for e in sec["entries"]}
        self.assertEqual(len(kept), 12)
        self.assertEqual(cut | kept, {x["codigo"] for x in many})
        self.assertFalse(cut & kept)
        # The T56 query keeps its own server limit (12 per term): rows past it never
        # reach the client, so nothing is cut there and nothing is invented.
        sec = res["sections"]["text_unfiltered"]
        self.assertEqual(len(sec["entries"]), 12)
        self.assertFalse([o for o in sec["omitted"] if o["reason"] == "CORTE_LIMITE"])

    def test_sensitive_rows_are_sanitised_or_dropped(self):
        res = self.run_lot()
        blob = json.dumps(res, ensure_ascii=False)
        for leak in ("https://x.example", "ops@lf.example", "password=1", "secret-evidence-text"):
            self.assertNotIn(leak, blob)


class Authority(unittest.TestCase):
    def test_rule(self):
        promoted = {"promoted_prevention_rules": ["LF-ROUTE-PEDIDO-CI-FALLIDO"],
                    "active_standards": ["STD-API-001"]}
        self.assertEqual(r.authority("FICHA", "x", NO_PROMOTION), "OBLIGATORIA")
        self.assertEqual(r.authority("CONTRATO", "x", NO_PROMOTION), "OBLIGATORIA")
        self.assertEqual(r.authority("STD", "STD-API-001", promoted), "OBLIGATORIA")
        self.assertEqual(r.authority("STD", "STD-API-002", promoted), "RECOMENDACION")
        self.assertEqual(r.authority("EKB", "LF-ROUTE-PEDIDO-CI-FALLIDO", promoted), "OBLIGATORIA")
        self.assertEqual(r.authority("EKB", "LF-ROUTE-PEDIDO-CI-FALLIDO", NO_PROMOTION), "RECOMENDACION")
        self.assertEqual(r.authority("EKB", "DB-001", promoted), "RECOMENDACION")

    def test_repo_policy_promotes_nothing_today(self):
        self.assertEqual(r.load_authority(), NO_PROMOTION)

    def test_markdown_never_presents_advice_as_required(self):
        tmp = Path(tempfile.mkdtemp())
        res = r.lookup_lot("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env=ENV,
                           policy=NO_PROMOTION, psql=fake_function_psql(tmp))
        text = r.to_lot_markdown(res)
        self.assertNotIn("Autoridad: OBLIGATORIA", text)
        self.assertGreater(text.count("Autoridad: RECOMENDACION"), 3)
        promoted = {"promoted_prevention_rules": ["LF-ROUTE-PEDIDO-CI-FALLIDO"], "active_standards": []}
        res = r.lookup_lot("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env=ENV,
                           policy=promoted, psql=fake_function_psql(Path(tempfile.mkdtemp())))
        text = r.to_lot_markdown(res)
        blocks = text.split("\n### ")[1:]
        required = [b.split(" ", 1)[0] for b in blocks if "Autoridad: OBLIGATORIA" in b]
        self.assertTrue(required)
        self.assertEqual(set(required), {"LF-ROUTE-PEDIDO-CI-FALLIDO"})


class LotContext(unittest.TestCase):
    def test_markdown_keeps_the_text_section_apart_and_marked(self):
        tmp = Path(tempfile.mkdtemp())
        md, manifest, status = r.lot_context("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env=ENV,
                                             psql=fake_function_psql(tmp))
        text = md.decode("utf-8")
        heads = [line for line in text.splitlines() if line.startswith("## ")]
        self.assertEqual(heads, ["## " + r.SECTION_TITLES[k]
                                 for k in ("codes", "route_text", "text_unfiltered")])
        self.assertIn("Coincidencias por texto, sin filtrar", heads[2])
        self.assertTrue(status.startswith("EKB_CONTEXT_ADDED:"))
        doc = json.loads(manifest)
        self.assertEqual(doc["status"], "ADDED")
        self.assertIsNone(doc["omission_reason"])
        self.assertEqual(doc["ekb_md_sha256"], base.mod.digest(md))
        self.assertEqual(doc["catalog"]["version"], r.catalog_version())
        self.assertEqual([q["id"] for q in doc["queries"]], ["C", "R", "T"])
        self.assertEqual(doc["queries"][0]["p_codes"], doc["codes_requested"])
        for key in ("codes", "route_text", "text_unfiltered"):
            self.assertTrue(all(set(x) == {"codigo", "source_context", "autoridad"}
                                for x in doc["sections"][key]["returned"]))
        # Manifest carries codes and counts only: never EKB text.
        for text_value in ("CI del pedido fallido", "Admisión T7 auth", "secret-evidence-text"):
            self.assertNotIn(text_value, manifest.decode("utf-8"))
        base.mod.assert_generated_context_clean({"m": manifest, "e": md})

    def test_without_secret_only_the_manifest_with_the_reason(self):
        md, manifest, status = r.lot_context("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env={})
        self.assertIsNone(md)
        self.assertEqual(status, "EKB_CONTEXT_SKIPPED:SECRET_MISSING")
        doc = json.loads(manifest)
        self.assertEqual((doc["status"], doc["omission_reason"], doc["ekb_md_sha256"]),
                         ("SKIPPED", "SECRET_MISSING", None))
        self.assertIn("LF-ROUTE-PEDIDO-CI-FALLIDO", doc["codes_requested"])
        self.assertTrue(doc["terms"])
        self.assertEqual(doc["sections"], {})

    def test_ekb_down_gives_the_reason_class(self):
        tmp = Path(tempfile.mkdtemp())
        md, manifest, status = r.lot_context(
            "BACKEND", [], BACKEND_PATHS, env=ENV,
            psql=fake_function_psql(tmp, rc=2, stderr="psql: error: could not connect"))
        self.assertIsNone(md)
        self.assertEqual(json.loads(manifest)["omission_reason"], "ROUTE_EKB_UNAVAILABLE:NETWORK")
        self.assertEqual(status, "EKB_CONTEXT_SKIPPED:ROUTE_EKB_UNAVAILABLE:NETWORK")

    def test_no_rows_is_empty_with_manifest(self):
        md, manifest, status = r.lot_context("BACKEND", [], BACKEND_PATHS, env=ENV,
                                             psql=fake_function_psql(Path(tempfile.mkdtemp()), rows=[]))
        self.assertIsNone(md)
        self.assertEqual(status, "EKB_CONTEXT_EMPTY")
        self.assertEqual(json.loads(manifest)["status"], "EMPTY")

    def test_manifest_is_deterministic(self):
        a = r.lot_context("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env=ENV,
                          psql=fake_function_psql(Path(tempfile.mkdtemp())))
        b = r.lot_context("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env=ENV,
                          psql=fake_function_psql(Path(tempfile.mkdtemp())))
        self.assertEqual(a, b)


class Receipt(unittest.TestCase):
    def pair(self):
        return r.lot_context("BACKEND", ["SPRINGBOOT_EXP"], BACKEND_PATHS, env=ENV,
                             psql=fake_function_psql(Path(tempfile.mkdtemp())))[:2]

    def test_manifest_hash_in_receipt_next_to_ekb_md(self):
        md, manifest = self.pair()
        out, files = base.run(base.task_spec(), ekb_markdown=md, ekb_manifest=manifest)
        prefix = ".lf/worker-context/ex8/"
        self.assertEqual(files[prefix + "ekb_manifest.json"], manifest)
        receipt = json.loads(files[prefix + "receipt.json"])
        self.assertEqual(receipt["context_sha256"]["ekb_manifest.json"], base.mod.digest(manifest))
        self.assertEqual(receipt["context_sha256"]["ekb.md"], base.mod.digest(md))
        paths = receipt["context_paths"]
        self.assertEqual(paths.index(prefix + "ekb_manifest.json"), paths.index(prefix + "ekb.md") + 1)
        spec_ = out["task_spec"] if "task_spec" in out else out
        self.assertIn(prefix + "ekb_manifest.json", spec_["protected_path_patterns"])
        self.assertIn(prefix + "ekb_manifest.json", spec_["context_path_patterns"])

    def test_manifest_alone_when_ekb_is_skipped(self):
        _, manifest, _ = r.lot_context("BACKEND", [], BACKEND_PATHS, env={})
        _, files = base.run(base.task_spec(), ekb_manifest=manifest)
        self.assertNotIn(".lf/worker-context/ex8/ekb.md", files)
        self.assertIn(".lf/worker-context/ex8/ekb_manifest.json", files)

    def test_manifest_must_match_its_ekb_md(self):
        md, manifest = self.pair()
        _, skipped, _ = r.lot_context("BACKEND", [], BACKEND_PATHS, env={})
        for bad_md, bad_manifest in ((md + b"x\n", manifest), (None, manifest), (md, skipped),
                                     (md, b"{}\n"), (md, b"not json\n"), (md, b"")):
            with self.assertRaises(base.mod.ContextBlocked):
                base.run(base.task_spec(), ekb_markdown=bad_md, ekb_manifest=bad_manifest)

    def test_without_manifest_registration_is_unchanged(self):
        self.assertEqual(base.run(base.task_spec()), base.run(base.task_spec(), ekb_manifest=None))


class Reuse(unittest.TestCase):
    def test_registration_and_t4_pass_both_files_through_unchanged(self):
        reg = (ROOT / "pilot/orchestrator/native_lot_registration.py").read_text("utf-8")
        self.assertIn("ekb_markdown=ekb,", reg)
        self.assertIn("ekb_manifest=ekb_manifest)", reg)
        self.assertIn("from route_ekb import lot_context", reg)
        replay = (ROOT / "pilot/orchestrator/t4_admission.py").read_text("utf-8")
        self.assertIn('prefix + "ekb.md" in context_paths', replay)
        self.assertIn('prefix + "ekb_manifest.json" in context_paths', replay)
        self.assertIn('ekb_manifest = manifest_path.read_bytes()', replay)
        self.assertIn('{"ekb_manifest": ekb_manifest}', replay)

    def test_replay_with_the_committed_bytes_rebuilds_the_same_task(self):
        # T4 re-runs register() with the bytes it read from the commit.
        md, manifest = Receipt.pair(self)
        first, files = base.run(base.task_spec(), ekb_markdown=md, ekb_manifest=manifest)
        prefix = ".lf/worker-context/ex8/"
        again, files2 = base.run(base.task_spec(), ekb_markdown=files[prefix + "ekb.md"],
                                 ekb_manifest=files[prefix + "ekb_manifest.json"])
        self.assertEqual(first, again)
        self.assertEqual(files, files2)

    def test_lot_registration_step_emits_manifest_without_secret(self):
        import native_lot_registration as nlr
        receipt = json.dumps({"skills": [{"code": "SPRINGBOOT_EXP"}]}).encode()
        env = {k: v for k, v in os.environ.items() if k != "LF_EKB_READONLY_URL"}
        with mock.patch.dict(os.environ, env, clear=True):
            md, manifest, status = nlr._lot_ekb_context(
                "BACKEND", {".lf/worker-context/t1/receipt.json": receipt}, "t1", BACKEND_PATHS)
        self.assertIsNone(md)
        self.assertEqual(status, "EKB_CONTEXT_SKIPPED:SECRET_MISSING")
        self.assertEqual(json.loads(manifest)["lot"]["skills"], ["SPRINGBOOT_EXP"])


class T56Kept(unittest.TestCase):
    def test_t56_functions_are_still_there(self):
        for name in ("lookup", "lot_terms", "to_markdown", "context_for_lot"):
            self.assertTrue(callable(getattr(r, name)), name)


if __name__ == "__main__":
    unittest.main()
