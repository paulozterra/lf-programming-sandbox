"""CHG-1329: the file of a finding is looked up in the code it was measured on.

An audit of a request whose product lives in another repository points at that
product's files; T7 looked for them in the route and stopped. No network, no
token, no exam: the product is a local repository."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from pilot.config import project_config as pc
from pilot.orchestrator import composite_lot, composite_source, remote_chain as rc, reuse_assessment as ra, t7_entry
from pilot.orchestrator.test_chg1128_composite_source import git
from pilot.orchestrator.test_chg1148_remote_t7 import JAVA, REQUEST, on, only_backend, remote  # noqa: F401

FILE = JAVA + "orders/infrastructure/OrdersResource.java"
RULE = "SBX-SALY-LOGIN-R-X"
AUDITED, SANDBOX = "req-990042", "req-990041"


def audit(remote, name, product, file, rule=RULE, finding="F-A"):
    """An integrated audit with one open DEFECT; the route's new head."""
    folder = remote.route / "pilot/runs" / name
    (folder / "audit").mkdir(parents=True, exist_ok=True)
    (folder / "audit/report.json").write_text(json.dumps({"findings": [
        {"id": finding, "status": "CONFIRMED", "kind": "DEFECT", "code": "RULE:" + rule,
         "location": {"file": file}}]}))
    if product:
        (folder / "destination.json").write_bytes((remote.folder / "destination.json").read_bytes())
    git(remote.route, "add", "-A", "-f")
    git(remote.route, "commit", "-q", "-m", "auditoria " + name)
    return git(remote.route, "rev-parse", "HEAD")


def drop(remote, path):
    """Somebody deletes `path` in the product later."""
    git(remote.product, "rm", "-q", path)
    git(remote.product, "commit", "-q", "-m", "borrado")


def policy_at(remote, head, rules=(RULE,)):
    with rc.open_chain(remote.route, REQUEST, fetch=remote.fetch) as chain, composite_lot.active("saly"):
        found = ra.collect_findings(remote.route, head, REQUEST, **t7_entry._product_at(chain))
        return ra.finding_policy(found, set(rules))[0]


def test_the_file_is_looked_up_in_the_product(remote):
    head = audit(remote, AUDITED, "saly", FILE)
    with composite_lot.active("saly"):   # what T7 did: the route has no such file
        old = ra.collect_findings(remote.route, head, REQUEST)
    with pytest.raises(ra.ReuseBlocked, match="^HALLAZGO_ARCHIVO_INEXISTENTE:"):
        ra.finding_policy(old, {RULE})
    policy = policy_at(remote, head)
    assert policy["open_defects"] == [{"finding": AUDITED + ":F-A", "rule_code": RULE, "file": FILE, "area": "BACKEND"}]
    assert policy["cutoff_commit"] == head
    assert policy["product"] == {"destination": "saly", "commit": git(remote.product, "rev-parse", "HEAD")}


@pytest.mark.parametrize("file", [
    JAVA + "orders/infrastructure/Gone.java",
    "apps/time-service/pom.xml",               # only the route has it
    "pilot/orchestrator/t7_entry.py",
])
def test_a_file_the_product_does_not_have_still_stops(remote, file):
    with pytest.raises(ra.ReuseBlocked, match="^HALLAZGO_ARCHIVO_INEXISTENTE:"):
        policy_at(remote, audit(remote, AUDITED, "saly", file))


def test_without_a_finding_of_the_request_nothing_is_recorded(remote):
    policy = policy_at(remote, audit(remote, AUDITED, "saly", FILE), rules=("SBX-OTHER-R-X",))
    assert "product" not in policy and not policy["open_defects"]
    def never(*_):
        raise AssertionError("fetched a product no finding needs")
    assert ra.recollect_findings(remote.route, policy, REQUEST, fetch=never)["cutoff_commit"] == policy["cutoff_commit"]


def test_a_stored_policy_is_decided_again_at_the_commit_it_recorded(remote):
    policy = policy_at(remote, audit(remote, AUDITED, "saly", FILE))
    drop(remote, FILE)
    assert pc.ACTIVE_PROJECT_ENV not in os.environ
    # Outside T7: the admission of the plan and PG-06.
    again = ra.recollect_findings(remote.route, policy, REQUEST, fetch=remote.fetch)
    assert ra.finding_policy(again, {RULE})[0] == policy
    assert pc.ACTIVE_PROJECT_ENV not in os.environ
    # T7 over the stored receipt.
    with rc.open_chain(remote.route, REQUEST, fetch=remote.fetch) as chain, composite_lot.active("saly"):
        assert chain.tip != policy["product"]["commit"]
        again = ra.collect_findings(remote.route, policy["cutoff_commit"], REQUEST,
                                    **t7_entry._product_at(chain, policy))
    assert ra.finding_policy(again, {RULE})[0] == policy


def test_an_altered_product_is_refused(remote):
    policy = policy_at(remote, audit(remote, AUDITED, "saly", FILE))
    main = policy["product"]["commit"]
    git(remote.product, "checkout", "-q", "-b", "aside")
    git(remote.product, "commit", "-q", "--allow-empty", "-m", "fuera de main")
    aside = git(remote.product, "rev-parse", "HEAD")
    git(remote.product, "checkout", "-q", "main")

    def again(product):
        return ra.recollect_findings(remote.route, {**policy, "product": product}, REQUEST, fetch=remote.fetch)
    with pytest.raises(composite_lot.CompositeLotBlocked, match="COMPOSITE_PRODUCT_NOT_ON_MAIN"):
        again({"destination": "saly", "commit": aside})
    with pytest.raises(ra.ReuseBlocked, match="REGISTRO_DESTINO_INCOHERENTE"):
        again({"destination": "other", "commit": main})
    for bad in ("main", {}, {"destination": "saly", "commit": "main"}):
        with pytest.raises(ra.ReuseBlocked, match="POLITICA_HALLAZGOS_DRIFT"):
            again(bad)
    chain = SimpleNamespace(product=remote.product, tip=main)
    with pytest.raises(composite_lot.CompositeLotBlocked, match="COMPOSITE_PRODUCT_NOT_ON_MAIN"):
        t7_entry._product_at(chain, {**policy, "product": {"destination": "saly", "commit": aside}})
    # A product whose clone fails stops with its code, never as "no findings".

    def broken(*_):
        raise composite_source.CompositeError("COMPOSITE_GIT_FAILED")
    with pytest.raises(ra.ReuseBlocked, match="CORTE_NO_DISPONIBLE"):
        ra.recollect_findings(remote.route, policy, REQUEST, fetch=broken)


def test_the_sandbox_is_read_as_before(remote):
    head = audit(remote, SANDBOX, None, "apps/time-service/pom.xml")
    found = ra.collect_findings(remote.route, head, "req-990043")
    assert "product" not in found
    row, = [d for d in found["defects"] if d["finding"] == SANDBOX + ":F-A"]
    assert row["problem"] != "HALLAZGO_ARCHIVO_INEXISTENTE"   # the route's own file is found
    assert t7_entry._product_at(None) == t7_entry._product_at(None, {"cutoff_commit": head}) == {}
    with pytest.raises(ra.ReuseBlocked, match="REGISTRO_DESTINO_INCOHERENTE"):
        ra.collect_findings(remote.route, head, "req-990043", product_at=(remote.product, "main"))


@pytest.mark.skipif(os.environ.get("SELECTOR_EXP_DISPOSABLE_DB") != "YES"
                    or not os.environ.get("SELECTOR_EXP_TEST_DSN"),
                    reason="the real selector needs the disposable database")
def test_t7_plans_a_request_that_inherits_a_defect_of_its_product(remote, monkeypatch):
    from pilot.orchestrator import pg06_baseline
    from pilot.config.route_identity import ROUTE_REPO
    for name, value in (("GITHUB_REPOSITORY", ROUTE_REPO), ("GH_TOKEN", "not-a-token"), ("GITHUB_RUN_ID", "1"),
                        ("GITHUB_RUN_ATTEMPT", "1"), ("ATOMIZE_T1_SELECTOR", "YES")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(pg06_baseline, "plan_capture", lambda *a, **k: pytest.fail("the route's CI evidence"))
    monkeypatch.setattr(composite_lot, "fetch_main", remote.fetch)
    only_backend(monkeypatch)
    # The service's rule, on the file an earlier request left in the product.
    rule, file = "SBX-SALY-LOGIN-R-INT-LOGIN-API", JAVA + "sbxsalylogin/application/SbxSalyLoginService.java"
    (remote.product / file).parent.mkdir(parents=True)
    (remote.product / file).write_text("package pe.saly.core.sbxsalylogin.application;\n\n"
                                       "public class SbxSalyLoginService {\n}\n")
    git(remote.product, "add", "-A")
    git(remote.product, "commit", "-q", "-m", "servicio")
    head = audit(remote, AUDITED, "saly", file, rule=rule)
    first = git(remote.product, "rev-parse", "HEAD")
    result = t7_entry.admit(remote.route, REQUEST, head, fetch=remote.fetch)
    assert result["status"] == "LOTS_PLANNED"
    stored = (remote.folder / "reuse_assessment.json").read_bytes()
    policy = json.loads(stored)["finding_policy"]
    assert [d["file"] for d in policy["open_defects"]] == [file] and policy["product"]["commit"] == first
    lots = json.loads((remote.folder / "lots.json").read_text())["lots"]
    assert any(file in lot["write_paths"] for lot in lots)
    # The product moves on: planned again from its stored analysis and receipt, it is the same plan.
    analysis = (remote.folder / "analysis.json").read_bytes()
    git(remote.route, "clean", "-fdq", "pilot")
    (remote.folder / "analysis.json").write_bytes(analysis)
    (remote.folder / "reuse_assessment.json").write_bytes(stored)
    (remote.product / "core/NOTES.md").write_text("x")
    git(remote.product, "add", "-A")
    git(remote.product, "commit", "-q", "-m", "otro cambio")
    assert t7_entry.admit(remote.route, REQUEST, head, fetch=remote.fetch) == result
    assert (remote.folder / "reuse_assessment.json").read_bytes() == stored
    assert json.loads((remote.folder / "lots.json").read_text())["lots"] == lots
