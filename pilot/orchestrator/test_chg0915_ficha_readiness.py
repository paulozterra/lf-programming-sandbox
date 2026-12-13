"""CHG-0915: "ficha lista para programar" (warning mode).

Hermetic: real fichas read only, synthetic contracts and a fake gh.
- The closed vocabulary finds every gap of the four sbx fichas; a declared,
  backed extension clears its gaps; out-of-vocabulary values, missing backing
  and bad targets are gaps; the error block position comes from composition.
- ``ficha:`` paths resolve by code, never by index.
- T7 writes ficha_gaps.json as a pure projection and never blocks: a failed
  check is reported as FICHA_REVISION_NO_DISPONIBLE.
- The issue notice lists the exact codes and adds ``ficha-incompleta``; the
  workflow publishes FICHA_REVISION_NO_DISPONIBLE when the notice step fails.
- Gaps travel as "no definido" to the task-pack (only when T7 wrote the file)
  and to the examiner brief ("no lo examines").
- The owner-review metric counts gaps, confirmed and discarded.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from analysis.host import ficha_readiness as fr
from pilot.metrics import ficha_gaps_report as metric
from pilot.orchestrator import examiner_brief, ficha_gaps_notice as notice, t7_entry
from pilot.worker_v08 import business_context

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "analysis/fixtures"
LOGIN = FIXTURES / "sbx_b2b_login"
SHA = "a" * 40


def _login():
    contract, rules, general = fr.from_fixture(LOGIN)
    return contract, rules, general


def _codes(rows):
    return [r["code"] for r in rows]


# ------------------------------------------------------------------ vocabulary and gaps

def test_vocabulary_is_closed_and_versioned():
    vocab = fr.vocabulary()
    assert vocab["schema_version"] == "SBX_FICHA_READINESS_VOCAB_V1"
    assert vocab["mode"] == "AVISO"
    assert vocab["kinds"] == ["BUTTON", "LINK"]
    assert set(vocab["behaviors"]) >= {"SUBMIT_FORM", "RESUBMIT_ONCE", "RETURN_TO_FORM_NO_RESUBMIT",
                                       "FOCUS_FIELD", "NAVIGATE", "NO_FUNCTIONAL_DESTINATION",
                                       "COPY_REFERENCE"}
    assert vocab["visible_state_kinds"] == ["EMPTY", "FIELD_ERROR", "GENERAL_ERROR", "LOCKED",
                                            "PROCESSING", "SUCCESS"]
    assert not set(vocab["roles"]["interactive"]) & set(vocab["roles"]["non_interactive"])


def test_login_gaps_today():
    contract, rules, general = _login()
    codes = _codes(fr.gaps(contract, rules, error_rule_codes=general))
    assert len(codes) == 22
    for element in ("SBX-B2B-EL-SUBMIT", "SBX-B2B-EL-SUPPORT", "SBX-B2B-EL-RECOVERY-LINK",
                    "SBX-B2B-EL-TERMS", "SBX-B2B-EL-PRIVACY", "SBX-B2B-EL-PASSWORD-VISIBILITY"):
        assert f"FICHA_INCOMPLETA:SBX-B2B-LOGIN:{element}:interaccion" in codes
    for error in ("CREDENTIALS", "RATE", "NETWORK", "UNEXPECTED"):
        assert f"FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-E-{error}:accion" in codes
    for missing in ("referencia", "error_desconocido", "agrupacion", "anuncio", "foco", "persistencia"):
        assert f"FICHA_INCOMPLETA:SBX-B2B-LOGIN:presentacion_error:{missing}" in codes
    # The error block's position is defined by visual.composition (MAIN, order 5).
    assert "FICHA_INCOMPLETA:SBX-B2B-LOGIN:presentacion_error:posicion" not in codes
    assert sum(c.startswith("FICHA_INCOMPLETA:SBX-B2B-LOGIN:estados_visibles:") for c in codes) == 6


def test_error_gaps_link_the_error_rules():
    contract, rules, general = _login()
    rows = {r["code"]: r for r in fr.gaps(contract, rules, error_rule_codes=general)}
    action = rows["FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-E-NETWORK:accion"]
    assert action["path"] == "ficha:errors/SBX-B2B-E-NETWORK/action"
    # Its own rules plus every ERROR-category rule (SAFE-MESSAGE governs the CTA).
    assert {"SBX-B2B-R-AUTH-OUTCOMES", "SBX-B2B-R-ERROR-SAFE-MESSAGE", "SBX-B2B-R-ERROR-CODE",
            "SBX-B2B-R-ERROR-TRACE"} <= set(action["rule_refs"])
    state = rows["FICHA_INCOMPLETA:SBX-B2B-LOGIN:estados_visibles:PROCESSING"]
    assert state["rule_refs"] == []
    assert action["areas"] == ["FRONTEND"]


@pytest.mark.parametrize("name,count", [("sbx_auth_login", 14), ("sbx_colab_list", 14),
                                        ("sbx_rem_list", 14)])
def test_fichas_without_inventory(name, count):
    contract, rules, general = fr.from_fixture(FIXTURES / name)
    codes = _codes(fr.gaps(contract, rules, error_rule_codes=general))
    assert len(codes) == count
    assert any(c.endswith(":pantalla:inventario_elementos") for c in codes)
    assert any(c.endswith(":presentacion_error:posicion") for c in codes)


def _declared():
    contract, rules, general = _login()
    contract = copy.deepcopy(contract)
    ctx = contract["context"]
    backing = {"rule_refs": ["SBX-B2B-R-UX-ACTIONS"]}
    for element in ctx["elements"]:
        if element["role"] in ("INLINE_LINK", "LEGAL_LINK", "SUPPORT_LINK"):
            element["interaction"] = {"kind": "LINK", "behavior": "NO_FUNCTIONAL_DESTINATION", **backing}
        elif element["role"] == "PRIMARY_CTA":
            element["interaction"] = {"kind": "BUTTON", "behavior": "SUBMIT_FORM", **backing}
        elif element["role"] == "PASSWORD_VISIBILITY_ACTION":
            element["interaction"] = {"kind": "BUTTON", "behavior": "TOGGLE_PASSWORD_MASK",
                                      "target": "SBX-B2B-F-PASSWORD", **backing}
    decision = {"decision_ref": "owner 10/12"}
    actions = {"SBX-B2B-E-CREDENTIALS": {"kind": "BUTTON", "behavior": "FOCUS_FIELD",
                                         "target": "SBX-B2B-F-EMAIL"},
               "SBX-B2B-E-RATE": {"kind": "BUTTON", "behavior": "RETURN_TO_FORM_NO_RESUBMIT"},
               "SBX-B2B-E-NETWORK": {"kind": "BUTTON", "behavior": "RESUBMIT_ONCE"},
               "SBX-B2B-E-UNEXPECTED": {"kind": "LINK", "behavior": "NO_FUNCTIONAL_DESTINATION",
                                        "target": "SBX-B2B-EL-SUPPORT"}}
    for error in contract["errors"]:
        error["action"] = {**actions[error["error_code"]], **decision}
    ctx["error_presentation"] = {"reference_source": "CORRELATION_ID",
                                 "unknown_code_error": "SBX-B2B-E-UNEXPECTED",
                                 "grouping": "SINGLE_BLOCK", "announce": "ALERT_ONCE",
                                 "focus": "KEEP", "persistence": "UNTIL_USER_ACTION", **decision}
    ctx["visible_states"] = [{"kind": k, "applies": False, **decision}
                             for k in fr.vocabulary()["visible_state_kinds"]]
    return contract, rules, general


def test_fully_declared_extension_has_no_gaps():
    contract, rules, general = _declared()
    assert fr.gaps(contract, rules, error_rule_codes=general) == []


def test_one_missing_button_behavior_is_one_gap():
    contract, rules, general = _declared()
    submit = next(e for e in contract["context"]["elements"] if e["code"] == "SBX-B2B-EL-SUBMIT")
    del submit["interaction"]["behavior"]
    assert _codes(fr.gaps(contract, rules, error_rule_codes=general)) == [
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-EL-SUBMIT:interaccion.comportamiento"]


def test_values_outside_vocabulary_targets_and_backing_are_gaps():
    contract, rules, general = _declared()
    errors = {e["error_code"]: e for e in contract["errors"]}
    errors["SBX-B2B-E-NETWORK"]["action"]["behavior"] = "OPEN_MODAL"
    errors["SBX-B2B-E-CREDENTIALS"]["action"]["target"] = "SBX-B2B-F-NOPE"
    errors["SBX-B2B-E-RATE"]["action"]["kind"] = "ICON"
    del errors["SBX-B2B-E-UNEXPECTED"]["action"]["decision_ref"]
    contract["context"]["error_presentation"]["announce"] = "TOAST"
    contract["context"]["error_presentation"]["unknown_code_error"] = "SBX-B2B-E-NOPE"
    support = next(e for e in contract["context"]["elements"] if e["code"] == "SBX-B2B-EL-SUPPORT")
    support["interaction"]["rule_refs"] = ["SBX-NOT-A-RULE"]
    codes = _codes(fr.gaps(contract, rules, error_rule_codes=general))
    assert codes == sorted([
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-E-CREDENTIALS:accion.objetivo.valor_no_valido",
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-E-NETWORK:accion.comportamiento.valor_no_valido",
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-E-RATE:accion.tipo.valor_no_valido",
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-E-UNEXPECTED:accion.respaldo",
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-EL-SUPPORT:interaccion.respaldo_invalido",
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:presentacion_error:anuncio.valor_no_valido",
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:presentacion_error:error_desconocido.valor_no_valido",
    ])


def test_position_without_composition_is_a_gap():
    contract, rules, general = _declared()
    contract["visual"] = {}
    assert _codes(fr.gaps(contract, rules, error_rule_codes=general)) == [
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:presentacion_error:posicion"]


def test_unknown_role_is_a_gap():
    contract, rules, general = _declared()
    contract["context"]["elements"].append({"code": "SBX-B2B-EL-NEW", "role": "CAROUSEL"})
    assert _codes(fr.gaps(contract, rules, error_rule_codes=general)) == [
        "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-EL-NEW:rol_no_clasificado"]


# ------------------------------------------------------------------ paths

def test_resolve_by_code_never_by_index():
    contract, _, _ = _declared()
    assert fr.resolve(contract, "ficha:errors/SBX-B2B-E-NETWORK/action_label") == "Reintentar"
    assert fr.resolve(contract, "ficha:errors/SBX-B2B-E-NETWORK/action/behavior") == "RESUBMIT_ONCE"
    assert fr.resolve(contract, "ficha:elements/SBX-B2B-EL-SUPPORT/label_visible") == "Contáctanos"
    assert fr.resolve(contract, "ficha:error_presentation/announce") == "ALERT_ONCE"
    assert fr.resolve(contract, "ficha:visible_states/PROCESSING/applies") is False
    assert fr.resolve(contract, "ficha:fields/SBX-B2B-F-EMAIL/validations/SBX-B2B-V-EMAIL-FORMAT/type") == "EMAIL"
    for bad in ("ficha:errors/0/title", "ficha:errors/SBX-B2B-E-NOPE", "errors/SBX-B2B-E-RATE",
                "ficha:", "ficha:errors//title"):
        with pytest.raises(fr.FichaPathError):
            fr.resolve(contract, bad)


# ------------------------------------------------------------------ T7

def _package():
    return json.loads((ROOT / "pilot/runs/req-1226/analysis.json").read_text("utf-8"))


def test_document_is_a_pure_projection_of_the_package():
    package = _package()
    one, two = fr.document("req-1226", package), fr.document("req-1226", copy.deepcopy(package))
    assert fr.serialize(one) == fr.serialize(two)
    assert one["schema_version"] == "LF_FICHA_GAPS_V1" and one["mode"] == "AVISO"
    assert one["screen"] == "SBX-B2B-LOGIN"
    visual = fr.document("req-1226", package, include_service_requests=False)
    assert len(visual["gaps"]) == 22
    assert [g for g in one["gaps"] if "#" not in g["element"]] == visual["gaps"]
    assert len(one["gaps"]) == 25


def test_t7_writes_gaps_and_report(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    monkeypatch.setenv(t7_entry.FICHA_REPORT_DIR_ENV, str(reports))
    folder = tmp_path / "req-77"
    folder.mkdir()
    t7_entry._ficha_readiness(folder, "req-77", _package(), SHA)
    doc = json.loads((folder / "ficha_gaps.json").read_text("utf-8"))
    assert (folder / "ficha_gaps.json").read_bytes() == fr.serialize(fr.document("req-77", _package()))
    report = json.loads((reports / "req-77.json").read_text("utf-8"))
    assert report["status"] == "OK" and report["gaps"] == [g["code"] for g in doc["gaps"]]


def test_t7_never_blocks_and_never_hides_a_failed_check(tmp_path, monkeypatch, capsys):
    reports = tmp_path / "reports"
    monkeypatch.setenv(t7_entry.FICHA_REPORT_DIR_ENV, str(reports))
    monkeypatch.setattr(fr, "document", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    folder = tmp_path / "req-78"
    folder.mkdir()
    t7_entry._ficha_readiness(folder, "req-78", {}, SHA)   # does not raise
    assert not (folder / "ficha_gaps.json").exists()
    report = json.loads((reports / "req-78.json").read_text("utf-8"))
    assert report["status"] == "FICHA_REVISION_NO_DISPONIBLE"
    assert "T7_FICHA:FICHA_REVISION_NO_DISPONIBLE:RuntimeError" in capsys.readouterr().err


def test_t7_only_checks_new_admissions():
    source = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    assert "if not present:\n        _ficha_readiness(folder, slug, package, base_sha)" in source
    assert source.index("_ficha_readiness(folder, slug") < source.index("plan_lots.plan(")


def test_generated_t7_allowlist_and_drift_check():
    source = (ROOT / "pilot/auto_integrate.py").read_text("utf-8")
    assert "ficha_gaps[.]json" in source
    assert "ficha_readiness.serialize(" in source


# ------------------------------------------------------------------ issue notice

class FakeGH:
    def __init__(self, comments=(), label_fails=0):
        self.calls, self.comments, self.label_fails = [], list(comments), label_fails

    def __call__(self, args, payload=None):
        self.calls.append((args, payload))
        if args[-1].startswith("repos/o/r/issues/") and args[-1].count("/") == 4 and payload is None:
            return {"state": "open", "labels": [{"name": "lf-request"}]}
        if args[0] == "--paginate":
            return [self.comments]
        if args[-1].endswith("/labels") and "issues" in args[-1] and self.label_fails:
            self.label_fails -= 1
            raise RuntimeError("FICHA_GAPS_NOTICE_GITHUB_FAILED")
        return {}


def _report(tmp_path, report):
    runs = tmp_path / "pilot/runs/req-9"
    runs.mkdir(parents=True)
    (runs / "request_meta.json").write_text(json.dumps({"issue": 9}), "utf-8")
    file = tmp_path / "reports" / "req-9.json"
    file.parent.mkdir()
    file.write_text(json.dumps({"request": "req-9", "base_sha": SHA, **report}), "utf-8")
    return file


GAP = "FICHA_INCOMPLETA:SBX-B2B-LOGIN:SBX-B2B-E-NETWORK:accion"


def test_notice_lists_exact_codes_and_labels(tmp_path):
    gh = FakeGH(label_fails=1)
    file = _report(tmp_path, {"status": "OK", "screen": "SBX-B2B-LOGIN", "gaps": [GAP]})
    assert notice.notify(tmp_path, file, "o/r", gh) == "FICHA_GAPS_NOTICE_POSTED"
    posted = [p for a, p in gh.calls if a[-1].endswith("/comments") and p]
    assert len(posted) == 1 and f"`{GAP}`" in posted[0]["body"] and "No bloquea" in posted[0]["body"]
    service_gap = "FICHA_INCOMPLETA:SBX-TEST:SBX-TEST-R-API#root:peticion_ambigua"
    assert f"`{service_gap}`" in notice.body({"request": "req-9", "base_sha": SHA,
                                               "status": "OK", "gaps": [service_gap]})
    assert any(a[-1] == "repos/o/r/labels" and p["name"] == "ficha-incompleta" for a, p in gh.calls if p)
    assert [p for a, p in gh.calls if a[-1] == "repos/o/r/issues/9/labels"][-1] == {
        "labels": ["ficha-incompleta"]}


def test_notice_publishes_unavailable_and_is_idempotent(tmp_path):
    gh = FakeGH()
    file = _report(tmp_path, {"status": "FICHA_REVISION_NO_DISPONIBLE", "reason": "RuntimeError"})
    assert notice.notify(tmp_path, file, "o/r", gh) == "FICHA_GAPS_NOTICE_POSTED"
    body = [p for a, p in gh.calls if a[-1].endswith("/comments") and p][0]["body"]
    assert "`FICHA_REVISION_NO_DISPONIBLE` (RuntimeError)" in body
    assert not any(a[-1].endswith("/labels") for a, p in gh.calls)
    again = FakeGH(comments=[{"body": body, "user": {"login": "github-actions[bot]"}}])
    assert notice.notify(tmp_path, file, "o/r", again) == "FICHA_GAPS_NOTICE_ALREADY_POSTED"


def test_workflow_never_fails_silently():
    text = (ROOT / ".github/workflows/t7-request.yml").read_text("utf-8")
    assert "LF_FICHA_GAPS_REPORT_DIR: ${{ runner.temp }}/ficha-gaps" in text
    step = text[text.index("id: ficha_notice"):]
    assert "continue-on-error: true" in step[:400]
    fallback = text[text.index("if: always() && steps.ficha_notice.outcome == 'failure'"):]
    assert "FICHA_REVISION_NO_DISPONIBLE" in fallback[:1500] and ".posted" in fallback[:1500]


# ------------------------------------------------------------------ task-pack and brief

def _run(tmp_path, with_file=True):
    folder = tmp_path / "pilot/runs/req-1226"
    folder.mkdir(parents=True)
    (folder / "analysis.json").write_bytes((ROOT / "pilot/runs/req-1226/analysis.json").read_bytes())
    if with_file:
        (folder / "ficha_gaps.json").write_bytes(fr.serialize(fr.document("req-1226", _package())))
    return folder


def test_task_pack_gets_undefined_only_when_t7_wrote_the_file(tmp_path):
    ids = ["REQ-SBX-B2B-R-ERROR-SAFE-MESSAGE"]
    folder = _run(tmp_path, with_file=False)
    assert "no_definido.json" not in business_context.material(tmp_path, "req-1226", ids, "FRONTEND")
    (folder / "ficha_gaps.json").write_bytes(fr.serialize(fr.document("req-1226", _package())))
    out = business_context.material(tmp_path, "req-1226", ids, "FRONTEND")
    doc = json.loads(out["no_definido.json"])
    assert doc["schema_version"] == "LF_LOT_UNDEFINED_V1"
    assert doc["note"].startswith("Esto no lo define la ficha: lo decides tú; no se examina.")
    assert {"code": GAP, "element": "SBX-B2B-E-NETWORK", "missing": "accion",
            "path": "ficha:errors/SBX-B2B-E-NETWORK/action"} in doc["undefined"]
    for area in ("BACKEND", "CONTRATO"):
        made = business_context.undefined_material(folder, "req-1226", area)
        assert made is not None and len(made["undefined"]) == 3
        assert all("#" in row["element"] for row in made["undefined"])


def test_brief_lists_undefined_for_stored_and_older_requests(tmp_path):
    for with_file in (True, False):
        base = tmp_path / str(with_file)
        folder = _run(base, with_file=with_file)
        undefined = examiner_brief.undefined_for(folder, "FRONTEND")
        assert undefined["status"] == "OK" and len(undefined["gaps"]) == (25 if with_file else 22)
        assert examiner_brief.undefined_for(folder, "DATA")["gaps"] == []
    brief = {"task": "t", "area": "FRONTEND", "request": "req-1226", "lot": "SOL-1",
             "base_head_sha": SHA, "issue": 1, "depends_on": [], "write_paths": ["x"],
             "objective": "o", "rules": {}, "visible_acceptance_commands": [],
             "context_files": {}, "existing_write_path_content": {}, "undefined": undefined,
             "publish": {"command": ["p"], "branch": "b", "paths": ["q"]}}
    brief["undefined"] = examiner_brief.undefined_for(_run(tmp_path / "md"), "FRONTEND")
    text = examiner_brief.render_md(brief)
    assert "## No definido en la ficha: no lo examines" in text
    assert "`ficha:errors/SBX-B2B-E-NETWORK/action`" in text
    brief["undefined"] = {"status": "FICHA_REVISION_NO_DISPONIBLE", "gaps": []}
    assert "`FICHA_REVISION_NO_DISPONIBLE`" in examiner_brief.render_md(brief)


# ------------------------------------------------------------------ metric

def test_metric_counts_owner_reviews(tmp_path):
    folder = tmp_path / "pilot/runs/req-5"
    folder.mkdir(parents=True)
    (folder / "ficha_gaps.json").write_text(json.dumps({
        "schema_version": "LF_FICHA_GAPS_V1", "screen": "S", "mode": "AVISO",
        "gaps": [{"code": GAP}, {"code": GAP + "2"}, {"code": GAP + "3"}]}), "utf-8")
    registry = tmp_path / "pilot/registry/ficha_gap_reviews.json"
    registry.parent.mkdir(parents=True)
    rows = [{"request": "req-5", "gap": GAP, "verdict": "CONFIRMADA", "date": "2026-12-10", "note": ""},
            {"request": "req-5", "gap": GAP + "2", "verdict": "DESCARTADA", "date": "2026-12-10",
             "note": "la regla lo define"}]
    registry.write_text(json.dumps({"schema_version": "LF_FICHA_GAP_REVIEWS_V1", "reviews": rows}), "utf-8")
    data = metric.report(tmp_path)
    assert data["requests"] == [{"request": "req-5", "screen": "S", "mode": "AVISO", "gaps": 3,
                                 "confirmed": 1, "discarded": 1, "pending_review": 1}]
    assert "| req-5 | S | AVISO | 3 | 1 | 1 | 1 |" in metric.markdown(data)
    rows.append(dict(rows[0]))
    registry.write_text(json.dumps({"schema_version": "LF_FICHA_GAP_REVIEWS_V1", "reviews": rows}), "utf-8")
    with pytest.raises(metric.ReportBlocked, match="DUPLICATE"):
        metric.report(tmp_path)


def test_repo_review_registry_is_valid():
    assert metric.reviews(ROOT) == {}
