"""CHG-1111 (owner decision 21/12/2026, PG-03 C4 "reutilización vinculante"):
T7 does not build again a service that another screen already implements.

Real case: the SBX-SALY-HOME ficha before its correction (#1553 at 485778dc)
declared ``POST /api/saly/auth/logout`` in R-LOGOUT, a service of the Saly
login (its contract, SbxSalyLoginController and the login requests in the
implemented registry); T7 marked it BUILD_NEW. With the policy a new request
reuses it read-only with the three sources as evidence, and stops if its
ficha declares it otherwise than that contract.

Every real input is read at a fixed commit (CHG-0972): main once #1553 was
integrated, plus the five ficha files of the Home before the owner's answers.
No exam, no oracle, no GitHub call.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.orchestrator.reuse_assessment import (FOREIGN_SERVICE_EVIDENCE, FOREIGN_SERVICE_POLICY,
                                                 ReuseBlocked, assess, declared_services,
                                                 foreign_service_input, index,
                                                 stored_foreign_service)

ROOT = Path(__file__).resolve().parents[2]
REQUESTS = pinned_repo.storage_roots()[0]
# main once #1553 (CHG-1151, the Home ficha v2 with the owner's answers) was integrated
MAIN_2B856F0 = "2b856f022e222c7df38cb311e77aef9805b66e3d"
# the Home ficha v2 on #1553 before the owner's answers of 21/12/2026
HOME_BEFORE = "485778dc6dd21cbe5f3b38635f2678a3a7d3a5e8"
HOME = "analysis/fixtures/sbx_saly_home"
LOGOUT = "POST /api/saly/auth/logout"
CONTROLLER = "apps/time-service/src/main/java/lf/sandbox/time/sbxsalylogin/SbxSalyLoginController.java"
CONTRACT = "contracts/sbx-saly-login.openapi.yaml"
R_LOGOUT = "SBX-SALY-HOME-R-LOGOUT"
SLUG = "req-990151"


def _registry() -> dict:
    return pinned_repo.read_json("pilot/registry/implemented.json", MAIN_2B856F0)


def _deps(root: Path) -> list:
    return json.loads((root / HOME / "inventory.json").read_text("utf-8"))["dependencies"]


def _analysis(root: Path) -> dict:
    from analysis.host.run_a1_a9_fixture import run_f4
    folder = root / REQUESTS / SLUG
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("implementa SBX-SALY-HOME\n", "utf-8")
    return run_f4(root, slug=SLUG, decision_gate=True)["package"]


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    """main at MAIN_2B856F0, whole tree (the code index reads its files)."""
    root = pinned_repo.checkout(tmp_path_factory.mktemp("main") / "repo", MAIN_2B856F0, paths=None)
    return root, index(root)


@pytest.fixture(scope="module")
def before(tree):
    """The Home's analysis with its ficha before the correction."""
    root, _ = tree
    changed = {name: pinned_repo.show(name, HOME_BEFORE)
               for name in pinned_repo.files(HOME, HOME_BEFORE)
               if pinned_repo.show(name, HOME_BEFORE) != pinned_repo.show(name, MAIN_2B856F0)}
    assert len(changed) == 5    # the five ficha files #1553 changed with the answers
    saved = {name: (root / name).read_bytes() for name in changed}
    for name, raw in changed.items():
        (root / name).write_bytes(raw)
    try:
        package = _analysis(root)
        deps = _deps(root)
    finally:
        for name, raw in saved.items():
            (root / name).write_bytes(raw)
    return package, deps


@pytest.fixture(scope="module")
def after(tree):
    """The Home's analysis with the corrected ficha (main)."""
    root, _ = tree
    return _analysis(root), _deps(root)


def _foreign(root, package):
    return foreign_service_input(root, package, dict(FOREIGN_SERVICE_POLICY))


def _run(tree, package, deps, *, policy=True, registry=None, code=None, foreign=None):
    root, index_obj = tree
    kwargs = {}
    if policy:
        kwargs["foreign_service"] = foreign if foreign is not None else _foreign(root, package)
    return assess(code or index_obj, package["requirements"], registry=registry or _registry(),
                  root=root, declared_dependencies=deps, **kwargs)


def _by_id(report: dict) -> dict:
    return {r["requirement_id"]: r for r in report["obligations"]}


def _logout_config(package: dict) -> dict:
    return next(r for r in package["applicable_rules"] if r["rule_code"] == R_LOGOUT)["valor_config"]


# --- the real case ---------------------------------------------------------------

def test_the_ficha_before_its_correction_declares_the_logins_logout(before):
    package, _ = before
    assert declared_services(package)[R_LOGOUT] == [LOGOUT]


def test_without_the_policy_the_logout_is_built_again(tree, before):
    package, deps = before
    rows = _by_id(_run(tree, package, deps, policy=False))
    assert rows["REQ-" + R_LOGOUT]["decision"] == "BUILD_NEW"


def test_with_the_policy_the_logout_is_reused_read_only_with_its_evidence(tree, before):
    package, deps = before
    report = _run(tree, package, deps)
    row = _by_id(report)["REQ-" + R_LOGOUT]
    assert row["decision"] == "REUSE_AS_IS" and row["write_paths"] == []
    assert row["path"] == CONTROLLER and row["reused_endpoints"] == [LOGOUT]
    assert [x["path"] for x in row["reuse_context"]] == [CONTROLLER]
    evidence = row["evidence"]
    assert evidence["kind"] == FOREIGN_SERVICE_EVIDENCE and evidence["key"] == R_LOGOUT
    assert evidence["operations"] == [LOGOUT]
    assert evidence["provider_screens"] == ["SBX-SALY-LOGIN"]
    assert [x["path"] for x in evidence["contracts"]] == [CONTRACT]
    registry = {(e["request"], e["area"], e["merge_sha"]) for e in _registry()["entries"]}
    assert {r["area"] for r in evidence["registry"]} == {"BACKEND", "CONTRATO"}
    assert all((r["request"], r["area"], r["merge_sha"]) in registry for r in evidence["registry"])
    assert report["foreign_service"] == FOREIGN_SERVICE_POLICY


def test_only_the_reused_service_changes(tree, before):
    """The Home's own services (context, home) are truly new and stay
    BUILD_NEW; the logout's FRONTEND obligation still consumes it; every
    other decision is the same with and without the policy."""
    package, deps = before
    old = _by_id(_run(tree, package, deps, policy=False))
    new = _by_id(_run(tree, package, deps))
    assert {k for k in old if old[k] != new[k]} == {"REQ-" + R_LOGOUT}
    for rid in ("REQ-SBX-SALY-HOME-R-INT-CONTEXT-API", "REQ-SBX-SALY-HOME-R-INT-HOME-API",
                "REQ-" + R_LOGOUT + "-FRONTEND"):
        assert new[rid]["decision"] == "BUILD_NEW", rid


def test_the_corrected_ficha_is_planned_exactly_as_before(tree, after):
    package, deps = after
    assert R_LOGOUT not in declared_services(package)
    old = _run(tree, package, deps, policy=False)
    new = _run(tree, package, deps)
    assert new.pop("foreign_service") == FOREIGN_SERVICE_POLICY
    assert new == old


@pytest.mark.parametrize("request_id", ["req-1364", "req-1426", "req-1520"])
def test_the_logins_own_requests_do_not_change(tree, request_id):
    """The login declares its logout: the service is of its own screen."""
    root, _ = tree
    package = pinned_repo.read_json(f"{REQUESTS}/{request_id}/analysis.json", MAIN_2B856F0)
    deps = json.loads((root / "analysis/fixtures/sbx_saly_login/inventory.json")
                      .read_text("utf-8"))["dependencies"]
    assert any(LOGOUT in ops for ops in declared_services(package).values())
    old = _run(tree, package, deps, policy=False)
    new = _run(tree, package, deps)
    assert new.pop("foreign_service") == FOREIGN_SERVICE_POLICY
    assert new == old


# --- it stops when it cannot prove it --------------------------------------------

def test_a_ficha_that_declares_it_otherwise_stops(tree, before):
    package, deps = copy.deepcopy(before)
    _logout_config(package)["response"] = {"http_status": 200, "body": {"closed": True}}
    with pytest.raises(ReuseBlocked, match="REUTILIZACION_SERVICIO_INCOMPATIBLE:POST "
                                           "/api/saly/auth/logout:contracts/sbx-saly-login"):
        _run(tree, package, deps)


def test_a_rule_with_a_new_and_an_existing_service_stops(tree, before):
    package, deps = copy.deepcopy(before)
    _logout_config(package)["logout_all"] = {"method": "POST", "route": "/api/saly/home/logout-all",
                                             "response": {"http_status": 204}}
    with pytest.raises(ReuseBlocked, match="REUTILIZACION_SERVICIO_PARCIAL:" + R_LOGOUT):
        _run(tree, package, deps)


def _without(registry: dict, area: str) -> dict:
    registry = copy.deepcopy(registry)
    for entry in registry["entries"]:
        if entry.get("area") == area:
            entry["endpoints"] = [e for e in entry.get("endpoints") or [] if e != LOGOUT]
    return registry


@pytest.mark.parametrize("area,code", [("BACKEND", "REGISTRO"), ("CONTRATO", "REGISTRO_CONTRATO")])
def test_a_registry_that_does_not_corroborate_it_stops(tree, before, area, code):
    package, deps = before
    with pytest.raises(ReuseBlocked, match=f"REUTILIZACION_SERVICIO_INDETERMINADA:{LOGOUT}:{code}"):
        _run(tree, package, deps, registry=_without(_registry(), area))


def test_without_the_controller_mapping_it_stops(tree, before):
    root, index_obj = tree
    package, deps = before
    code = {**index_obj, "entries": [x for x in index_obj["entries"]
                                     if not (x["kind"] == "endpoint" and x["key"] == LOGOUT)]}
    with pytest.raises(ReuseBlocked, match=f"REUTILIZACION_SERVICIO_INDETERMINADA:{LOGOUT}:CONTROLADOR"):
        _run(tree, package, deps, code=code)


def test_a_contract_with_no_known_owner_stops(tree, before):
    root, _ = tree
    package, deps = before
    foreign = _foreign(root, package)
    spec = foreign["specs"][CONTRACT]
    spec["paths"]["/api/saly/auth/logout"]["post"]["x-requirement-ids"] = ["REQ-SIN-PANTALLA"]
    foreign["specs"] = {CONTRACT: spec}
    registry = copy.deepcopy(_registry())
    for entry in registry["entries"]:
        if entry.get("area") == "BACKEND":
            entry["endpoints"] = [e for e in entry.get("endpoints") or [] if e != LOGOUT]
    with pytest.raises(ReuseBlocked, match=f"REUTILIZACION_SERVICIO_INDETERMINADA:{LOGOUT}:PANTALLA"):
        _run(tree, package, deps, registry=registry, foreign=foreign)


def test_an_invalid_policy_or_missing_registry_blocks(tree, before):
    root, index_obj = tree
    package, deps = before
    foreign = {**_foreign(root, package), "policy": {"version": "X"}}
    with pytest.raises(ReuseBlocked, match="SERVICIO_POLITICA"):
        _run(tree, package, deps, foreign=foreign)
    with pytest.raises(ReuseBlocked, match="SERVICIO_POLITICA"):
        assess(index_obj, package["requirements"], root=root, declared_dependencies=deps,
               foreign_service=_foreign(root, package))


# --- rule 8: what was planned is replayed as it was ------------------------------

def test_stored_policy_of_a_receipt(tmp_path):
    from pilot.config import project_config
    folder = project_config.storage_path("requests_root", root=tmp_path) / "req-1"
    folder.mkdir(parents=True)
    assert stored_foreign_service(tmp_path, "req-1") == (False, None)
    receipt = folder / "reuse_assessment.json"
    receipt.write_text(json.dumps({"schema_version": "T7_REUSE_ASSESSMENT_V1"}), "utf-8")
    assert stored_foreign_service(tmp_path, "req-1") == (True, None)
    receipt.write_text(json.dumps({"foreign_service": FOREIGN_SERVICE_POLICY}), "utf-8")
    assert stored_foreign_service(tmp_path, "req-1") == (True, FOREIGN_SERVICE_POLICY)
    receipt.write_text(json.dumps({"foreign_service": {"version": "X"}}), "utf-8")
    with pytest.raises(ReuseBlocked):
        stored_foreign_service(tmp_path, "req-1")


def test_receipts_on_main_carry_no_policy_and_replay_as_before():
    """Every request planned before (closed ones included) has no policy in
    its receipt: T7 and PG-06 replay it without the new rule."""
    seen = 0
    for path in pinned_repo.files(REQUESTS, MAIN_2B856F0):
        if path.endswith("/reuse_assessment.json"):
            seen += 1
            assert "foreign_service" not in pinned_repo.read_json(path, MAIN_2B856F0), path
    assert seen > 10


def test_t7_gives_the_policy_only_to_a_new_request():
    source = (Path(__file__).parent / "t7_entry.py").read_text("utf-8")
    assert "foreign_present, foreign = stored_foreign_service(root, slug)" in source
    assert "if not foreign_present and decision_gate:" in source
    assert "foreign_service=foreign)" in source


def test_pg06_replays_the_decision_on_its_historical_view(tree, before, tmp_path):
    """PG-06 replays a receipt with the policy on its partial source view:
    with the contracts of the source commit materialized, the decision is the
    one T7 took on the whole tree (the view alone has no unregistered contract)."""
    from pilot.orchestrator import pg06_baseline
    root, _ = tree
    package, deps = before
    view = tmp_path / "view"
    view.mkdir()
    registry = pg06_baseline._historical_source_view(ROOT, MAIN_2B856F0, view)
    assert registry == _registry()
    names = pg06_baseline._view_contracts(ROOT, MAIN_2B856F0, view)
    assert CONTRACT in names
    for name in names:
        assert (view / name).read_bytes() == pinned_repo.show(name, MAIN_2B856F0)
    replay = assess(index(view), package["requirements"], registry=registry, root=view,
                    declared_dependencies=deps,
                    foreign_service=foreign_service_input(view, package, dict(FOREIGN_SERVICE_POLICY)))
    assert replay == _run(tree, package, deps)


# --- the rule ledger (CHG-0944) counts the reuse as coverage ---------------------

def _ledger(package, report):
    from pilot.orchestrator import rule_ledger
    rows = _by_id(report)
    lots = {"lots": [{"id": "SOL-" + area, "area": area, "write_paths": [],
                      "requirement_ids": sorted(
                          r["requirement_id"] for r in package["requirements"]
                          if r["scope_id"].endswith("-" + area)
                          and rows[r["requirement_id"]]["decision"] != "REUSE_AS_IS")}
                     for area in ("BACKEND", "FRONTEND", "DATA")]}
    rules = rule_ledger.analysis_rules(package)
    return {r["rule_code"]: r for r in rule_ledger.plan(package, lots, report, rules)["rules"]}


def test_the_ledger_covers_the_rule_with_the_reuse_and_its_frontend_lot(tree, before):
    from pilot.orchestrator import rule_ledger
    package, deps = before
    row = _ledger(package, _run(tree, package, deps))[R_LOGOUT]
    assert row["state"] == rule_ledger.LOTE_Y_OTRA_PANTALLA and not row["pending"]
    backend = next(e for e in row["requirements"] if e["requirement_id"] == "REQ-" + R_LOGOUT)
    assert backend["covered_by"] == FOREIGN_SERVICE_EVIDENCE
    assert backend["service"] == {"operations": [LOGOUT], "provider_screens": ["SBX-SALY-LOGIN"]}


def test_the_ledger_without_the_policy_keeps_its_rule(tree, before):
    """A reuse row of this kind in a receipt without the policy is not
    coverage: the ledger stays as it was (reused without fingerprint)."""
    from pilot.orchestrator import rule_ledger
    package, deps = before
    report = _run(tree, package, deps)
    report.pop("foreign_service")
    row = _ledger(package, report)[R_LOGOUT]
    assert [p["state"] for p in row["pending"]] == [rule_ledger.SIN_HUELLA]
