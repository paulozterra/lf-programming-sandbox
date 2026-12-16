"""CHG-0960 (owner yes, 16/12/2026): BACKEND characterization lots.

When a new request extends existing Java sources whose reused behavior no
visible test protects, T7 plans first a CHARACTERIZATION lot of the BACKEND:
one new JUnit file pinning the CURRENT behavior, no code change. A backend
that already has its tests (B2B) gets nothing; the FRONTEND characterization
is unchanged.

Real inputs are read at the fixed main commit that holds them (CHG-0972).
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import affected_tests  # noqa: E402
import backend_characterization as bc  # noqa: E402
import generate_chain  # noqa: E402
import native_lot_binding as nlb  # noqa: E402
import plan_lots  # noqa: E402
from pilot import pinned_repo  # noqa: E402
from pilot.worker_v08 import characterization_covers as cov  # noqa: E402

# main once #1394, #1395, #1396 and #1397 were integrated (CHG-0971/0975/0978)
MAIN_CF8AF23 = "cf8af23c2fb99fc42ed1914536f6f27ae6acd54e"
REQUESTS = pinned_repo.storage_roots()[0]
JAVA = "apps/time-service/src/main/java/lf/sandbox/time/demo/"
CTRL, SERV = JAVA + "DemoController.java", JAVA + "DemoService.java"
EPS = ["GET /api/demo/session", "POST /api/demo/login"]


# --- synthetic planning ------------------------------------------------------

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _tree(tmp_path, *, tests=None):
    """A tmp repo root: two Java sources and, optionally, existing tests."""
    for path in (CTRL, SERV):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("class X {}\n")
    (tmp_path / "apps/time-service/src/test/java").mkdir(parents=True, exist_ok=True)
    for rel, text in (tests or {}).items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


def _folder(tmp_path, rows, *, modify=True):
    folder = tmp_path / "run"
    folder.mkdir(exist_ok=True)
    pins = {p: _sha("class X {}\n") for p in (CTRL, SERV)}
    package = {"classification": {"implementation_state": "EXISTING"},
               "non_atomized_fronts": ([{"obligation_mode": "MODIFY_SCOPE",
                                         "candidate_ref": "repo://" + p + "@" + s}
                                        for p, s in pins.items()] if modify else []),
               "requirements": [{"requirement_id": r, "scope_id": "S-BE"}
                                for r in ("REQ-KEEP-1", "REQ-KEEP-2", "REQ-NEW")]
               + [{"requirement_id": "REQ-OTHER", "scope_id": "S-OTHER"}]}
    (folder / "analysis.json").write_text(json.dumps(package))
    (folder / "reuse_assessment.json").write_text(json.dumps({"obligations": rows}))
    return folder, package


def _reuse(rid, *paths, endpoints=EPS):
    return {"requirement_id": rid, "decision": "REUSE_AS_IS", "reused_endpoints": list(endpoints),
            "reuse_context": [{"path": p, "sha256": _sha("class X {}\n")} for p in paths]}


ROWS = [_reuse("REQ-KEEP-1", CTRL, SERV), _reuse("REQ-KEEP-2", CTRL),
        {"requirement_id": "REQ-NEW", "decision": "BUILD_NEW"},
        _reuse("REQ-OTHER", CTRL)]          # another scope: not this lot's


def _lots():
    return [{"id": "SOL-001", "area": "DATA", "profile_code": "D", "depends_on": [],
             "requirement_ids": ["REQ-D"], "write_paths": ["db/x.sql"]},
            {"id": "SOL-002", "area": "BACKEND", "profile_code": "B", "depends_on": ["SOL-001"],
             "requirement_ids": ["REQ-NEW"], "write_paths": [CTRL, SERV]}]


def test_backend_lot_without_visible_tests_gets_a_characterization_first(tmp_path):
    root = _tree(tmp_path)
    folder, package = _folder(tmp_path, ROWS)
    out = plan_lots._characterization_lots(package, folder, _lots(), root)
    char = [x for x in out if x.get("lot_kind") == "CHARACTERIZATION"]
    assert len(char) == 1
    char = char[0]
    files, retained = [CTRL, SERV], ["REQ-KEEP-1", "REQ-KEEP-2"]
    expected_id = "SOL-K" + hashlib.sha256("|".join(["SOL-002"] + files + retained)
                                           .encode()).hexdigest()[:12]
    assert char["id"] == expected_id and char["area"] == "BACKEND"
    assert char["requirement_ids"] == [] and char["characterized_requirement_ids"] == retained
    assert char["characterized_files"] == files and char["characterized_endpoints"] == sorted(EPS)
    assert char["write_paths"] == [
        "apps/time-service/src/test/java/lf/sandbox/time/demo/"
        + "SolK" + expected_id[5:] + "CharacterizationTest.java"]
    assert char["production_authority"] is False and char["handoff_allowed"] is False
    assert char["producer_route"] == "T7_CHARACTERIZATION_NOT_PG04_PG05"
    # it pins what the extending lot will find: after the extending lot's own dependencies
    assert char["depends_on"] == ["SOL-001"] and char["characterizes_lot"] == "SOL-002"
    extend = next(x for x in out if x["id"] == "SOL-002")
    assert extend["characterized_by"] == char["id"]
    assert extend["depends_on"] == sorted(["SOL-001", char["id"]])
    order = [x["id"] for x in out]
    assert order.index("SOL-001") < order.index(char["id"]) < order.index("SOL-002")


@pytest.mark.parametrize("test_file,text", [
    ("apps/time-service/src/test/java/lf/sandbox/time/demo/DemoControllerTest.java", "class A {}"),
    ("apps/time-service/src/test/java/lf/sandbox/time/other/AnyTest.java", 'get("/api/demo/login")'),
    ("apps/time-service/visible-tests/x/check.py", "'/api/demo/session'"),
])
def test_a_backend_that_already_has_its_tests_gets_nothing(tmp_path, test_file, text):
    """A paired test or one naming a reused route protects it, as before (B2B)."""
    root = _tree(tmp_path, tests={test_file: text})
    folder, package = _folder(tmp_path, [_reuse("REQ-KEEP-1", CTRL)])
    lots = _lots()
    lots[1]["write_paths"] = [CTRL]
    assert plan_lots._characterization_lots(package, folder, lots, root) == lots


@pytest.mark.parametrize("rows,modify", [
    ([_reuse("REQ-KEEP-1", CTRL, endpoints=[])], True),           # no reused route to pin
    ([dict(_reuse("REQ-KEEP-1", CTRL), decision="EXTEND")], True),  # not REUSE_AS_IS
    ([_reuse("REQ-KEEP-1", CTRL)], False),                          # no MODIFY_SCOPE pin, no EXTEND
    ([_reuse("REQ-OTHER", CTRL)], True),                            # another scope
    ([{"requirement_id": "REQ-NEW", "decision": "BUILD_NEW"}], True),
])
def test_pairs_the_generator_rejects_for_another_reason_keep_stopping_as_before(tmp_path, rows, modify):
    root = _tree(tmp_path)
    folder, package = _folder(tmp_path, rows, modify=modify)
    assert plan_lots._characterization_lots(package, folder, _lots(), root) == _lots()


def test_a_matching_extend_row_also_makes_the_source_characterizable(tmp_path):
    root = _tree(tmp_path)
    extend = {"requirement_id": "REQ-NEW", "decision": "EXTEND", "path": CTRL,
              "sha256": _sha("class X {}\n"), "write_paths": [CTRL], "reused_endpoints": EPS}
    folder, package = _folder(tmp_path, [_reuse("REQ-KEEP-1", CTRL), extend], modify=False)
    out = plan_lots._characterization_lots(package, folder, _lots(), root)
    assert [x["characterized_files"] for x in out if x.get("lot_kind")] == [[CTRL]]


def test_the_frontend_characterization_is_unchanged_beside_a_backend_one(tmp_path):
    root = _tree(tmp_path)
    folder, package = _folder(tmp_path, ROWS)
    page = "frontend/src/app/demo/page.tsx"
    package["non_atomized_fronts"].append({"obligation_mode": "MODIFY_SCOPE",
                                           "candidate_ref": "repo://" + page + "@" + "a" * 64})
    rows = ROWS + [_reuse("REQ-UI", page)]
    (folder / "reuse_assessment.json").write_text(json.dumps({"obligations": rows}))
    lots = _lots() + [{"id": "SOL-003", "area": "FRONTEND", "profile_code": "F", "depends_on": [],
                       "requirement_ids": ["REQ-NEW-UI"], "write_paths": [page]}]
    out = plan_lots._characterization_lots(package, folder, lots, root)
    fe = [x for x in out if x.get("lot_kind") and x["area"] == "FRONTEND"]
    assert len(fe) == 1 and fe[0]["depends_on"] == []
    assert fe[0]["write_paths"] == ["frontend/visible-tests/" + fe[0]["id"].lower() + ".json"]
    assert "characterized_endpoints" not in fe[0]
    assert len([x for x in out if x.get("lot_kind") and x["area"] == "BACKEND"]) == 1


def test_without_analysis_or_reuse_report_nothing_is_planned(tmp_path):
    root = _tree(tmp_path)
    folder, package = _folder(tmp_path, ROWS)
    (folder / "analysis.json").unlink()
    assert plan_lots._characterization_lots(package, folder, _lots(), root) == _lots()
    (folder / "reuse_assessment.json").unlink()
    assert plan_lots._characterization_lots(package, folder, _lots(), root) == _lots()


def test_an_integrated_deterministic_path_that_names_no_route_blocks_typed(tmp_path):
    root = _tree(tmp_path)
    folder, package = _folder(tmp_path, ROWS)
    char = [x for x in plan_lots._characterization_lots(package, folder, _lots(), root)
            if x.get("lot_kind")][0]
    target = tmp_path / char["write_paths"][0]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("class Y {}\n")   # same path, names none of the routes
    with pytest.raises(plan_lots.PlanningBlocked, match="CARACTERIZACION_SUITE_EXISTENTE_NO_CUBRE"):
        plan_lots._characterization_lots(package, folder, _lots(), root)


def test_sources_spread_over_packages_block_typed(tmp_path):
    other = "apps/time-service/src/main/java/lf/sandbox/time/other/OtherService.java"
    root = _tree(tmp_path, tests={})
    (tmp_path / other).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / other).write_text("class X {}\n")
    folder, package = _folder(tmp_path, [_reuse("REQ-KEEP-1", CTRL, other)])
    package["non_atomized_fronts"].append({"obligation_mode": "MODIFY_SCOPE",
                                           "candidate_ref": "repo://" + other + "@" + _sha("class X {}\n")})
    (folder / "analysis.json").write_text(json.dumps(package))
    lots = _lots()
    lots[1]["write_paths"] = [CTRL, other]
    with pytest.raises(plan_lots.PlanningBlocked, match="CARACTERIZACION_PAQUETES_MULTIPLES"):
        plan_lots._characterization_lots(package, folder, lots, root)


# --- paths from the project configuration (T54) -------------------------------

def test_test_path_derives_from_the_project_configuration():
    assert bc.test_root() == "apps/time-service/src/test/java"
    assert bc.test_path("SOL-K0123456789ab", [CTRL, SERV]) == (
        "apps/time-service/src/test/java/lf/sandbox/time/demo/SolK0123456789abCharacterizationTest.java")
    assert bc.java_package([CTRL]) == "lf.sandbox.time.demo"
    for bad_id in ("SOL-001", "SOL-K0123", "sol-k0123456789ab"):
        with pytest.raises(bc.CharacterizationPathError):
            bc.class_name(bad_id)
    for bad in ([], ["frontend/src/a.ts"], ["apps/time-service/src/main/java/A.java"],
                ["backend/src/main/java/x/A.java"]):
        with pytest.raises(bc.CharacterizationPathError):
            bc.package_dir(bad)


# --- template generation -------------------------------------------------------

def _char_lot():
    return {"id": "SOL-K0123456789ab", "area": "BACKEND", "lot_kind": "CHARACTERIZATION",
            "write_paths": [bc.test_path("SOL-K0123456789ab", [CTRL])],
            "characterized_files": [CTRL], "characterized_endpoints": EPS,
            "characterized_requirement_ids": ["REQ-KEEP-1"]}


def test_scope_and_objective_of_a_backend_characterization():
    lot = _char_lot()
    assert generate_chain._characterization_scope_ok(lot, lot["write_paths"], None)
    for bad in ([CTRL], lot["write_paths"] + [CTRL],
                ["apps/time-service/src/test/java/lf/sandbox/time/demo/OtherTest.java"]):
        assert not generate_chain._characterization_scope_ok(lot, bad, None)
    assert not generate_chain._characterization_scope_ok(
        dict(lot, characterized_endpoints=[]), lot["write_paths"], None)
    text = generate_chain._characterization_objective(lot, {"REQ-KEEP-1": {"outcome": "Sigue igual."}})
    for part in ("no cambiar código", "SolK0123456789abCharacterizationTest", "lf.sandbox.time.demo",
                 "GET /api/demo/session", "@DisplayName", "REQ-KEEP-1: Sigue igual."):
        assert part in text
    assert "playwright" not in text


def test_the_frontend_objective_and_scope_are_unchanged():
    lot = {"id": "SOL-Kabcdefabcdef", "area": "FRONTEND", "lot_kind": "CHARACTERIZATION",
           "write_paths": ["frontend/visible-tests/sol-kabcdefabcdef.json"],
           "characterized_files": ["frontend/src/app/x/page.tsx"],
           "characterized_requirement_ids": ["REQ-A"]}
    text = generate_chain._characterization_objective(lot, {})
    assert text.startswith("Caracterizar el comportamiento EXISTENTE (no cambiar código) de "
                           "frontend/src/app/x/page.tsx creando solo "
                           "frontend/visible-tests/sol-kabcdefabcdef.json: casos JSON declarativos "
                           "para playwright_gate.py")
    assert generate_chain._characterization_scope_ok(lot, lot["write_paths"], "frontend/visible-tests")
    assert not generate_chain._characterization_scope_ok(lot, lot["write_paths"], None)
    assert not generate_chain._characterization_scope_ok(lot, ["frontend/x.json"], "frontend/visible-tests")


# --- coverage check of the JUnit file ------------------------------------------

def _java(tmp_path, ids, *, routes=("/api/demo/session", "/api/demo/login"), extra="",
          name="SolK0123456789abCharacterizationTest"):
    rel = "apps/time-service/src/test/java/lf/sandbox/time/demo/" + name + ".java"
    body = "package lf.sandbox.time.demo;\n\nclass " + name + " {\n"
    body += "".join('    static final String R%d = "%s";\n' % (i, r) for i, r in enumerate(routes))
    for i, rid in enumerate(ids):
        body += '\n    @Test\n    @DisplayName("%s conserva su respuesta")\n    void c%d() {}\n' % (rid, i)
    body += extra + "}\n"
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text(body)
    return rel


def test_java_coverage_pins_ids_routes_and_cases(tmp_path):
    rel = _java(tmp_path, ["REQ-A", "REQ-B"])
    assert cov.check_java(tmp_path, rel, ["REQ-A", "REQ-B"], EPS) == 2
    with pytest.raises(cov.CoverageBlocked, match="COBERTURA_INCOMPLETA:REQ-C"):
        cov.check_java(tmp_path, rel, ["REQ-A", "REQ-B", "REQ-C"], EPS)
    with pytest.raises(cov.CoverageBlocked, match="COBERTURA_INCOMPLETA:REQ-B"):
        cov.check_java(tmp_path, rel, ["REQ-A"], EPS)          # names an id it was not asked
    rel = _java(tmp_path, ["REQ-A-FRONTEND"])
    with pytest.raises(cov.CoverageBlocked, match="COBERTURA_INCOMPLETA:REQ-A"):
        cov.check_java(tmp_path, rel, ["REQ-A"], EPS)          # a longer id is not the id
    rel = _java(tmp_path, ["REQ-A"], routes=("/api/demo/session",))
    with pytest.raises(cov.CoverageBlocked, match="RUTA_AUSENTE:/api/demo/login"):
        cov.check_java(tmp_path, rel, ["REQ-A"], EPS)
    rel = _java(tmp_path, ["REQ-A"], extra="    @Disabled\n    void off() {}\n")
    with pytest.raises(cov.CoverageBlocked, match="CASO_DESACTIVADO"):
        cov.check_java(tmp_path, rel, ["REQ-A"], EPS)
    rel = _java(tmp_path, ["REQ-A"], name="SolK0123456789abCharacterizationTest")
    (tmp_path / rel).write_text((tmp_path / rel).read_text().replace("@Test\n", "", 1)
                                .replace('("REQ-A', '("REQ-A y REQ-B', 1))
    with pytest.raises(cov.CoverageBlocked):
        cov.check_java(tmp_path, rel, ["REQ-A", "REQ-B"], EPS)  # fewer @Test than requirements
    with pytest.raises(cov.CoverageBlocked, match="ARCHIVO_AUSENTE"):
        cov.check_java(tmp_path, rel.replace("SolK0", "SolK1"), ["REQ-A"], EPS)
    with pytest.raises(cov.CoverageBlocked, match="ENDPOINTS_INVALIDOS"):
        cov.check_java(tmp_path, _java(tmp_path, ["REQ-A"]), ["REQ-A"], ["/api/demo/login"])
    other = "apps/time-service/src/test/java/lf/sandbox/time/demo/OtherTest.java"
    (tmp_path / other).write_text("class OtherTest {}\n")
    with pytest.raises(cov.CoverageBlocked, match="ARCHIVO_INVALIDO"):
        cov.check_java(tmp_path, other, ["REQ-A"], EPS)


def test_cli_keeps_the_frontend_argv_and_adds_the_java_one(tmp_path, monkeypatch, capsys):
    rel = _java(tmp_path, ["REQ-A"])
    monkeypatch.setattr(sys, "argv", ["x", "--root", str(tmp_path), "--test-file", rel,
                                      "--requires", "REQ-A", "--endpoints", ",".join(EPS)])
    assert cov.main() == 0 and "CARACTERIZACION_COBERTURA_OK:1" in capsys.readouterr().out
    suite = tmp_path / "frontend/visible-tests/s.json"
    suite.parent.mkdir(parents=True)
    suite.write_text(json.dumps({"covers": ["REQ-A"], "cases": [
        {"id": "c1", "selector": "#a", "css": {"color": "rgb(0, 0, 0)"}}]}))
    monkeypatch.setattr(sys, "argv", ["x", "--root", str(tmp_path), "--suite-file",
                                      "frontend/visible-tests/s.json", "--requires", "REQ-A"])
    assert cov.main() == 0
    monkeypatch.setattr(sys, "argv", ["x", "--root", str(tmp_path), "--suite-file",
                                      "frontend/visible-tests/s.json", "--requires", "REQ-A",
                                      "--endpoints", "GET /x"])
    assert cov.main() == 1


# --- CP3.4 binding ---------------------------------------------------------------

def test_binding_accepts_only_the_derived_junit_file(tmp_path):
    root = _tree(tmp_path)
    (root / "apps/time-service/pom.xml").write_text("<project/>")
    lot = dict(_char_lot(), producer_route="T7_CHARACTERIZATION_NOT_PG04_PG05",
               production_authority=False, handoff_allowed=False)
    assert nlb.real_write_paths(root, "BACKEND", lot["write_paths"], lot=lot) == lot["write_paths"]
    wrong = ["apps/time-service/src/test/java/lf/sandbox/time/demo/OtherTest.java"]
    with pytest.raises(nlb.NativeLotBlocked, match="CP34_CHARACTERIZATION_SCOPE_INVALID"):
        nlb.real_write_paths(root, "BACKEND", wrong, lot=dict(lot, write_paths=wrong))
    # without the lot, a new test file is not a real BACKEND path (as before)
    with pytest.raises(nlb.NativeLotBlocked, match="CP34_FAKE_OR_UNSAFE_PATH"):
        nlb.real_write_paths(root, "BACKEND", lot["write_paths"])
    # a FRONTEND-declared lot cannot claim a JUnit file, nor a BACKEND one a JSON suite
    with pytest.raises(nlb.NativeLotBlocked):
        nlb.real_write_paths(root, "FRONTEND", lot["write_paths"], lot=dict(lot, area="FRONTEND"))
    suite = ["apps/time-service/src/test/java/lf/sandbox/time/demo/sol-k0123456789ab.json"]
    with pytest.raises(nlb.NativeLotBlocked):
        nlb.real_write_paths(root, "BACKEND", suite, lot=dict(lot, write_paths=suite))


# --- T26 (affected tests) ----------------------------------------------------------

def test_t26_never_hands_a_lot_its_own_characterization_nor_a_frontend_lot_java_tests(tmp_path):
    char_rel = bc.test_path("SOL-K0123456789ab", [CTRL])
    other_rel = "apps/time-service/src/test/java/lf/sandbox/time/demo/LegacyRouteTest.java"
    root = _tree(tmp_path, tests={char_rel: 'get("/api/demo/login")',
                                  other_rel: 'post("/api/demo/login")'})
    run = storage = root / pinned_repo.storage_roots()[0] / "req-1"
    storage.mkdir(parents=True)
    extend = {"requirement_id": "REQ-NEW", "decision": "EXTEND", "path": CTRL, "sha256": "a" * 64,
              "write_paths": [CTRL], "reused_endpoints": ["POST /api/demo/login"]}
    client = dict(extend, requirement_id="REQ-UI", path="frontend/src/lib/demo.ts",
                  write_paths=["frontend/src/lib/demo.ts"])
    (run / "reuse_assessment.json").write_text(json.dumps({"obligations": [extend, client]}))
    (run / "analysis.json").write_text(json.dumps({"requirements": [
        {"requirement_id": "REQ-NEW", "scope_id": "S"}, {"requirement_id": "REQ-UI", "scope_id": "U"}]}))
    lots = [dict(_char_lot(), characterizes_lot="SOL-002"),
            {"id": "SOL-002", "area": "BACKEND", "requirement_ids": ["REQ-NEW"], "write_paths": [CTRL]},
            {"id": "SOL-003", "area": "FRONTEND", "requirement_ids": ["REQ-UI"],
             "write_paths": ["frontend/src/lib/demo.ts"]}]
    out = {x["id"]: x for x in affected_tests.with_affected_tests(root, "req-1", copy.deepcopy(lots))}
    assert out["SOL-002"]["write_paths"] == sorted([CTRL, other_rel])   # ordinary T26, as before
    assert char_rel not in out["SOL-002"]["write_paths"]               # its own characterization stays protected
    assert out["SOL-003"] == lots[2]                                    # never a Java test for a FRONTEND lot


# --- real plans at main cf8af23 (rule 8) --------------------------------------------

def test_no_integrated_backend_lot_would_get_a_characterization(tmp_path):
    """Every BACKEND lot already planned on main keeps its plan: the new
    detection finds each of them protected (or not applicable)."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_CF8AF23,
                                paths=(*pinned_repo.REQUEST_PATHS, "apps/time-service/"))
    checked = 0
    for lots_file in sorted((root / REQUESTS).glob("*/lots.json")):
        folder = lots_file.parent
        if not (folder / "reuse_assessment.json").is_file():
            continue
        package = json.loads((folder / "analysis.json").read_text())
        rows = json.loads((folder / "reuse_assessment.json").read_text())["obligations"]
        for lot in json.loads(lots_file.read_text())["lots"]:
            if lot["area"] == "BACKEND" and not lot.get("lot_kind"):
                checked += 1
                assert plan_lots._backend_unprotected(
                    package, rows, plan_lots.modify_scope_paths(package), lot, root) == [], folder.name
    assert checked >= 17


def test_real_sources_saly_has_no_visible_test_b2b_has(tmp_path):
    """The two real backends at main cf8af23: Saly login was examined hidden
    and has no visible test (gap 1 of CHG-0978); B2B has them."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_CF8AF23, paths=("apps/time-service/",))
    saly = "apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java"
    with pytest.raises(ValueError, match="REUTILIZACION_INDETERMINADA"):
        generate_chain._existing_behavior_tests(root, saly, ["POST /api/saly/auth/login"])
    b2b = "apps/time-service/src/main/java/lf/sandbox/time/sbxb2blogin/SbxB2bLoginService.java"
    assert generate_chain._existing_behavior_tests(root, b2b, ["POST /api/auth/login"])
    assert bc.test_path("SOL-K0123456789ab", [saly]).startswith(
        "apps/time-service/src/test/java/lf/sandbox/time/sbxsalylogin/")
