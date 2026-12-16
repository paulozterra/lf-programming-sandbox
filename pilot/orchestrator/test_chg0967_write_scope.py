"""CHG-0967 (owner decision 14/12/2026, point 5): the ficha and the profile
against what the lots may write; reserved key names.

Real cases: req-1338 (Saly login: the profile's P2.1 and the ficha's
parameter rule require ``application.properties``, which no lot may write),
req-1201 (colab list: no parameters, nothing applies). Historical requests are
never re-checked: only a NEW request (decision gate) is stopped.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from analysis.host import technical_profile as tp
from pilot import pinned_repo
from pilot.orchestrator import decision_packet as dp
from pilot.orchestrator import t7_entry
from pilot.orchestrator import t7_pending_reconcile as r1
from pilot.orchestrator import write_scope as ws

ROOT = Path(__file__).resolve().parents[2]
SALY = ROOT / "analysis/fixtures/sbx_saly_login"
# The case of this change is the profile v1 (P2.1 required application.properties).
# CHG-0968 moved new requests to v1.1, which no longer does.
V1 = "analysis/profile/sandbox_technical_profile_v1.json"
PROFILE = json.loads((ROOT / V1).read_text("utf-8"))
CURRENT = json.loads((ROOT / tp.PATH).read_text("utf-8"))
PROPS = "apps/time-service/src/main/resources/application.properties"
SHA = "a" * 40


def _real(request: str):
    """CHG-0972: the real request as it was on main at 7e5c611, never the live
    tree (a replan or a closure changes its files legitimately)."""
    folder = f"pilot/runs/{request}"
    return (pinned_repo.read_json(f"{folder}/analysis.json", pinned_repo.MAIN_7E5C611),
            pinned_repo.read_json(f"{folder}/lots.json", pinned_repo.MAIN_7E5C611))


def test_every_file_the_profile_names_is_in_the_vocabulary():
    """A new file name in the profile cannot be silently ignored."""
    vocab = ws.vocabulary()
    for path in tp.VERSIONS:
        doc = json.loads((ROOT / path).read_text("utf-8"))
        named = {t for p in doc["points"] for t in ws.file_tokens(p["text"])}
        assert named, "the profile names no file: the token rule is broken"
        assert named <= set(vocab["files"]), sorted(named - set(vocab["files"]))
        for point in vocab["profile_points"]:
            assert point in {p["id"] for p in doc["points"]}


def test_reserved_keys_cover_what_the_ficha_controls_read():
    checklist = json.loads((ROOT / "analysis/host/ficha_checklist_v1.json").read_text("utf-8"))
    reserved = ws.vocabulary()["reserved_keys"]
    for key in checklist["operation_lists"]:
        assert reserved[key]["shape"] == "OPERATION_LIST"
    for key in checklist["session_flags"]:
        assert reserved[key]["shape"] == "BOOLEAN"
    assert {"operations", "protected_operations"} <= set(reserved)


def test_req1338_profile_and_ficha_require_a_file_no_lot_may_write():
    package, lots = _real("req-1338")
    found = ws.obligations(PROFILE, V1, package, lots)
    out = {(r["reference"], r["path"]): r["lots"] for r in found}
    assert out[(f"perfil:{V1}#P2.1", PROPS)] == []
    assert out[("ficha:rules/SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES/config/where", PROPS)] == []
    # The contract the profile names (P1.1) is the CONTRATO lot's own file.
    assert out[(f"perfil:{V1}#P1.1", "contracts/<slug>.openapi.yaml")]
    codes = [d["code"] for d in ws.decisions("SBX-SALY-LOGIN", found)]
    assert codes == [
        "REQUIRES_DECISION:SBX-SALY-LOGIN:PERFIL-P2.1#application.properties",
        "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES#where#application.properties",
    ]
    for d in ws.decisions("SBX-SALY-LOGIN", found):
        assert d["classification"] == ws.CLASSIFICATION
        assert d["origin"]["ficha_path"].startswith(("perfil:", "ficha:"))
        assert PROPS in d["question"]


def test_req1201_without_parameters_has_no_obligation():
    package, lots = _real("req-1201")
    assert ws.has_parameters(package) is False
    assert ws.obligations(PROFILE, V1, package, lots) == []


def test_a_lot_that_may_write_the_file_satisfies_it():
    package, lots = _real("req-1338")
    for extra in (PROPS, "apps/time-service/src/main/resources/**"):
        widened = copy.deepcopy(lots)
        backend = next(l for l in widened["lots"] if l["area"] == "BACKEND")
        backend["write_paths"] = backend["write_paths"] + [extra]
        found = ws.obligations(PROFILE, V1, package, widened)
        assert ws.decisions("S", found) == []
        assert all(r["lots"] == [backend["id"]] for r in found if r["path"] == PROPS)


def test_no_lot_of_the_area_no_obligation():
    package, lots = _real("req-1338")
    only_front = {"lots": [l for l in lots["lots"] if l["area"] == "FRONTEND"]}
    assert ws.obligations(PROFILE, V1, package, only_front) == []


def test_profile_point_with_parameters_condition():
    package, lots = _real("req-1338")
    bare = json.loads(json.dumps(package).replace('"approved_policy_objects"', '"x_policy_objects"'))
    assert ws.has_parameters(bare) is False
    refs = {r["reference"] for r in ws.obligations(PROFILE, V1, bare, lots)}
    assert f"perfil:{V1}#P2.1" not in refs          # P2.1 is about parameters
    assert "ficha:rules/SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES/config/where" in refs


def test_a_profile_without_the_file_drops_the_obligation():
    """Point 6 (v1.1) removes `application.properties` from P2.1: the profile
    obligation goes with it, read from the text, not from a list."""
    package, lots = _real("req-1338")
    edited = copy.deepcopy(PROFILE)
    for p in edited["points"]:
        if p["id"] == "P2.1":
            p["text"] = p["text"].replace("`application.properties`", "@Value")
    refs = {r["reference"] for r in ws.obligations(edited, V1, package, lots)}
    assert f"perfil:{V1}#P2.1" not in refs


def test_file_tokens():
    assert ws.file_tokens("en `application.properties` y `contracts/<slug>.openapi.yaml`") == [
        "application.properties", "contracts/<slug>.openapi.yaml"]
    assert ws.file_tokens("`app.<producto>.<área>.*` `@SpringBootTest(properties=…)` `application/json`") == []


def _rules(*configs):
    return {"applicable_rules": [{"rule_code": f"SBX-T-R-{i}", "valor_config": c}
                                 for i, c in enumerate(configs)]}


def test_reserved_key_with_another_shape_is_a_warning():
    package = _rules(
        {"transport": {"protected_operations": ["GET /api/saly/auth/session"]}},   # as read: fine
        {"operations": {"login": "entrar"}},                                        # other sense
        {"requires_session": "si"},
        {"seed": "FICTITIOUS_ONLY"},                                                # not read there
        {"seed": "FICTITIOUS_ONLY", "columns": {"password": "text"}},               # read there
        {"consumers": []})
    assert ws.reserved_key_warnings(package) == [
        "NOMBRE_RESERVADO_OTRO_SENTIDO:SBX-T-R-1:ficha:rules/SBX-T-R-1/config/operations:OPERATION_LIST",
        "NOMBRE_RESERVADO_OTRO_SENTIDO:SBX-T-R-2:ficha:rules/SBX-T-R-2/config/requires_session:BOOLEAN",
        "NOMBRE_RESERVADO_OTRO_SENTIDO:SBX-T-R-4:ficha:rules/SBX-T-R-4/config/seed:ROW_LIST",
        "NOMBRE_RESERVADO_OTRO_SENTIDO:SBX-T-R-5:ficha:rules/SBX-T-R-5/config/consumers:NON_EMPTY_LIST",
    ]


@pytest.mark.parametrize("request_id", ["req-1338", "req-1323", "req-1201", "req-1226"])
def test_real_fichas_use_reserved_keys_as_the_controls_read_them(request_id):
    package, _ = _real(request_id)
    assert ws.reserved_key_warnings(package) == []


@pytest.mark.parametrize("profile,decisions", [
    (V1, ["PERFIL-P2.1#application.properties",
          "SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES#where#application.properties"]),
    # CHG-0968: with v1.1 only the ficha's rule still requires it (ficha v6.1 fixes it).
    ("analysis/profile/sandbox_technical_profile_v1_1.json",
     ["SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES#where#application.properties"]),
])
def test_write_scope_stop_leaves_the_folder_and_hands_the_packet(tmp_path, monkeypatch, capsys,
                                                                  profile, decisions):
    monkeypatch.setattr(tp, "PATH", profile)
    package, lots = _real("req-1338")
    # CHG-0977: the FRONTEND lot with the pages the planner derives today from
    # the ficha's routes (req-1338's stored plan named its page after the
    # screen code); this test is about the CHG-0967 obligations only.
    from pilot.orchestrator import frontend_routes
    lots = {**lots, "lots": [dict(lot, write_paths=frontend_routes.lot_pages(
        package, lot["requirement_ids"], "frontend/src/app/sbx-saly-login/page.tsx", lot["write_paths"],
        root=ROOT)) if lot["area"] == "FRONTEND" else lot for lot in lots["lots"]]}
    folder = tmp_path / "pilot/runs/req-990090"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("crea SBX-SALY-LOGIN\n", "utf-8")
    before = {p.name for p in folder.iterdir()}
    for name in ("analysis.json", "state.json", "reuse_assessment.json", "atomized_inputs.json",
                 "lots.json"):
        (folder / name).write_text("{}", "utf-8")
    (folder / "templates").mkdir()
    packets = tmp_path / "packets"
    monkeypatch.setenv("LF_DECISION_PACKET_DIR", str(packets))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    # CHG-0971: req-1338's stored plan also has screen rules only in the
    # BACKEND (test_chg0971_screen_rules); this test is about CHG-0967 only.
    monkeypatch.setattr(ws, "screen_rules", lambda package, lots: [])
    # CHG-0944: the synthetic receipt above is empty; the rule ledger has its
    # own tests (test_chg0944_rule_ledger); this test is about CHG-0967 only.
    monkeypatch.setattr(t7_entry, "_ledger_decisions", lambda *args: [])
    with pytest.raises(t7_entry.EntryBlocked) as exc:
        t7_entry._write_scope(folder, "req-990090", "SBX-SALY-LOGIN", package, lots, source=SALY,
                              root=ROOT, base_sha=SHA, entries_before=before)
    assert str(exc.value) == t7_entry.DECISION_BLOCKED
    assert {p.name for p in folder.iterdir()} == before
    doc = json.loads((packets / "req-990090.json").read_text("utf-8"))
    assert doc["status"] == "REQUIRES_DECISION" and doc["lots_planned"] == 0
    assert [d["code"] for d in doc["decisions"]] == [
        "REQUIRES_DECISION:SBX-SALY-LOGIN:" + d for d in decisions]
    assert [d["classification"] for d in doc["decisions"]] == [ws.CLASSIFICATION] * len(decisions)
    assert doc["resume_pin"] == dp.resume_pin(SALY, scope=True) != dp.pin_sha256(SALY)
    text = dp.body(doc)
    assert "CHG-0967" in text and "write_scope_v1.json" in text
    err = capsys.readouterr().err
    assert ("T7_WRITE_SCOPE:FUERA_DE_ALCANCE:perfil:" in err) == (profile == V1)
    assert "T7_DECISION_BLOCKING:" + ws.CLASSIFICATION in err


def test_profile_v1_1_requires_no_file_out_of_scope():
    """CHG-0968: P2.1 reads parameters with @Value and its fallback; it names no
    file, so req-1338's plan has no profile obligation out of scope."""
    package, lots = _real("req-1338")
    found = ws.obligations(CURRENT, tp.PATH, package, lots)
    assert not [r for r in found if r["origin"] == "PERFIL" and not r["lots"]]
    assert [d["code"] for d in ws.decisions("SBX-SALY-LOGIN", found)] == [
        "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES#where#application.properties"]


def test_write_scope_passes_when_satisfied(tmp_path, monkeypatch):
    package, _ = _real("req-1201")
    _, lots = _real("req-1201")
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "x.json").write_text("{}", "utf-8")
    # CHG-0944: no reuse receipt here; the rule ledger has its own tests
    # (test_chg0944_rule_ledger); this test is about CHG-0967 only.
    monkeypatch.setattr(t7_entry, "_ledger_decisions", lambda *args: [])
    monkeypatch.setenv("LF_DECISION_PACKET_DIR", str(tmp_path / "packets"))
    t7_entry._write_scope(folder, "req-990091", "SBX-COLAB-LIST", package, lots,
                          source=ROOT / "analysis/fixtures/sbx_colab_list", root=ROOT,
                          base_sha=SHA, entries_before=set())
    assert (folder / "x.json").exists() and not (tmp_path / "packets").exists()


def test_t7_checks_only_new_plans_before_any_lot_opens():
    source = (ROOT / "pilot/orchestrator/t7_entry.py").read_text("utf-8")
    body = source[source.index("def process("):source.index("def _visible_contract(")]
    plan = body.index("lots = plan_lots.plan(")
    scope = body.index("_write_scope(folder")
    assert plan < scope < body.index("_visible_contract(root") < body.index("generate_chain.generate(")
    assert "if not planned_before and decision_gate:" in body[plan:scope]
    assert body.index("entries_before = {p.name for p in folder.iterdir()}") < body.index("run_f4(")
    assert "_reserved_keys(package)" in body


def _r1(monkeypatch, tmp_path, comment):
    folder = tmp_path / "requests" / "req-990092"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "request.md").write_text("crea SBX-SALY-LOGIN\n", "utf-8")
    monkeypatch.setattr(r1.chain_lots, "api",
                        lambda path: {"labels": [{"name": "lf-request"}, {"name": r1.DECISION_LABEL}]})
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: [comment])
    monkeypatch.setattr("analysis.host.request_catalog.resolve", lambda root, raw: ("SBX-SALY-LOGIN", SALY))
    return folder / "request.md"


def test_r1_waits_and_resumes_when_the_profile_changes(monkeypatch, tmp_path):
    copy_root = tmp_path / "root"
    (copy_root / tp.PATH).parent.mkdir(parents=True)
    (copy_root / tp.PATH).write_bytes((ROOT / tp.PATH).read_bytes())
    monkeypatch.setattr(tp, "ROOT", copy_root)
    stopped = {"user": {"login": dp.BOT}, "created_at": "2026-12-14T10:00:00Z",
               "body": dp.marker("req-990092", dp.resume_pin(SALY, scope=True))}
    request = _r1(monkeypatch, tmp_path, stopped)
    assert r1.decision_resume(ROOT, "req-990092", request, []) == "WAIT"
    (copy_root / tp.PATH).write_text("{}", "utf-8")    # the profile is corrected on main
    assert r1.decision_resume(ROOT, "req-990092", request, []) == "RESUME"


def test_ficha_packets_keep_their_resume(monkeypatch, tmp_path):
    """An ordinary ficha packet still waits on the ficha pin alone."""
    old = {"user": {"login": dp.BOT}, "created_at": "2026-12-14T10:00:00Z",
           "body": dp.marker("req-990092", dp.resume_pin(SALY))}
    request = _r1(monkeypatch, tmp_path, old)
    assert r1.decision_resume(ROOT, "req-990092", request, []) == "WAIT"
