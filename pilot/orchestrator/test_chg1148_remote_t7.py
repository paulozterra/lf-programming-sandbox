"""CHG-1148 (E3): T7 analyses and plans a request on its product's code; a
request of the sandbox is admitted exactly as before.

No network, no token, no model, no exam: the product is a local repository."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import reuse_guard  # noqa: E402
from pilot import auto_integrate  # noqa: E402
from pilot.config import destinations, project_config as pc  # noqa: E402
from pilot.orchestrator import (atomize, baseline_artifact, composite_lot, context_fit, infra_lot,  # noqa: E402
                                exam_reference_gate, publish_exam,
                                remote_chain as rc, reuse_assessment as ra, t7_entry)
from pilot.orchestrator.test_chg1128_composite_source import PRODUCT, git, make  # noqa: E402

REQUEST = "req-990031"
JAVA = "core/src/main/java/pe/saly/core/"
RESOURCE = '''package pe.saly.core.orders.infrastructure;
import jakarta.ws.rs.*;
/** GET no es una ruta: @GET @Path("/comment") */
@Path("/orders")
@Tag(name = "a", description = "x @POST (y)")
public class OrdersResource {
    @GET
    @Path("{id: [0-9]{1,9}}")
    @APIResponses(value = {@APIResponse(responseCode = "200", content = @Content(schema = @Schema(name = "O")))})
    public String one(@PathParam("id") String id) { return "http://x"; }
    @POST
    @Consumes({"application/json"})
    public String create() { return ""; }
    @DELETE @Path(NAME)
    public void gone() {}
}
'''
POM = '''<project xmlns="http://maven.apache.org/POM/4.0.0"><properties><q>3.20.1</q></properties>
<dependencyManagement><dependencies><dependency><groupId>io.quarkus.platform</groupId>
<artifactId>quarkus-bom</artifactId><version>${q}</version><type>pom</type><scope>import</scope></dependency>
</dependencies></dependencyManagement></project>
'''


@pytest.fixture
def on(monkeypatch):
    """The destination enabled, only in memory; the active project is what
    composite_lot.active sets, as in production."""
    value = json.loads((ROOT / "pilot/config/destinations.json").read_text("utf-8"))["destinations"]
    value["saly"]["enabled"] = True
    monkeypatch.setattr(destinations, "load", lambda **_: value)
    active = lambda *, root=None: os.environ.get(pc.ACTIVE_PROJECT_ENV, "sandbox")  # noqa: E731
    monkeypatch.setattr(pc, "active_project", active)
    monkeypatch.setattr(t7_entry, "active_project", active)   # imported by name
    monkeypatch.delenv(pc.ACTIVE_PROJECT_ENV, raising=False)
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@invalid.local")
    return value


@pytest.fixture
def remote(tmp_path, on):
    product, _ = make(tmp_path / "product", {
        **PRODUCT, "core/pom.xml": POM, JAVA + "orders/infrastructure/OrdersResource.java": RESOURCE,
        "core/src/main/resources/application.properties": "quarkus.http.root-path=/api\n"})
    git(product, "branch", "-M", "main")
    route = tmp_path / "route"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-tags", str(ROOT), str(route)], check=True)
    ask = {"schema_version": destinations.REQUEST_SCHEMA_VERSION, "destination": "saly"}
    ask.update({key: "x" for key in destinations.REQUEST_KEYS - set(ask)})
    folder = route / "pilot/runs" / REQUEST
    folder.mkdir(parents=True)
    (folder / "destination.json").write_text(json.dumps(ask))
    (folder / "request.md").write_text("implementa SBX-SALY-LOGIN\n")
    # CHG-1325: the full date of a real request, for which the UX stage is ENFORCED.
    (folder / "request_meta.json").write_text(json.dumps({"issue": 990031, "author": "x",
                                                          "date": "2027-01-02T00:00:00Z"}))
    git(route, "add", "-A", "-f")
    git(route, "commit", "-q", "-m", "pedido")
    return SimpleNamespace(route=route, product=product, folder=folder, head=git(route, "rev-parse", "HEAD"),
                           fetch=lambda *_: product)


# ---- what the product already serves

def test_the_routes_of_a_jakarta_class():
    assert ra.jax_endpoints(RESOURCE, "/api") == [("GET", "/api/orders/{id}"), ("POST", "/api/orders")]
    assert ra.jax_endpoints(RESOURCE.replace("jakarta.ws.rs", "x")) == []


def test_the_sandbox_index_has_no_new_route():
    assert ra.http_prefix(ROOT) == ""
    assert not [f for f in ra._code_files(ROOT) if ra.jax_endpoints(f.read_text("utf-8"))]


def test_a_second_class_with_the_same_route_is_refused(remote):
    body = RESOURCE.replace("OrdersResource", "OtherResource")
    path = JAVA + "other/infrastructure/OtherResource.java"

    def patch(text):
        lines = text.splitlines()
        return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
                f"@@ -0,0 +1,{len(lines)} @@\n" + "".join("+" + line + "\n" for line in lines))
    with rc.open_chain(remote.route, REQUEST, fetch=remote.fetch) as chain, rc.plan_tree(remote.route, chain) as tree:
        with pytest.raises(reuse_guard.DuplicateComponent, match="endpoint:GET /api/orders/{id}"):
            reuse_guard.check(tree, patch(body), [], writable=[path])
        reuse_guard.check(tree, patch(body.replace('"/orders"', '"/others"')), [], writable=[path])


# ---- the tree T7 works on

def test_the_plan_tree_is_a_checkout_with_the_route_s_history(remote):
    registry = destinations.SANDBOX_REGISTRY
    with rc.open_chain(remote.route, REQUEST, fetch=remote.fetch) as chain, rc.plan_tree(remote.route, chain) as tree:
        assert git(tree, "merge-base", "--is-ancestor", remote.head, "HEAD") == ""
        assert baseline_artifact.versioned(tree, "core/pom.xml") == ("OK", POM.encode())
        assert baseline_artifact.versioned(tree, "apps/time-service/pom.xml") == ("ABSENT", None)
        assert json.loads((tree / registry).read_text())["entries"] == []
        assert "GET /api/orders/{id}" in {e["key"] for e in ra.index(tree)["entries"]}
        assert infra_lot.base_root(tree) == tree
    assert infra_lot.base_root(remote.route) == infra_lot.ROOT
    assert not git(remote.route, "status", "--porcelain")
    own = remote.route / "pilot/registry/destinations/saly/implemented.json"
    own.parent.mkdir(parents=True)
    own.write_text('{"entries": ["own"]}')
    with rc.open_chain(remote.route, REQUEST, fetch=remote.fetch) as chain:
        with rc.plan_tree(remote.route, chain) as tree:
            assert json.loads((tree / registry).read_text()) == {"entries": ["own"]}
        with pytest.raises(rc.RemoteChainBlocked, match="WROTE_PRODUCT"):
            with rc.plan_tree(remote.route, chain) as tree:
                (tree / registry).write_text("{}")


def test_an_audit_counts_only_for_its_own_product(remote):
    report = {"findings": [{"id": "F-A", "status": "CONFIRMED", "kind": "DEFECT", "code": "RULE:SBX-X-R-A",
                            "location": {"file": "x"}}]}
    for name, product in (("req-990041", None), ("req-990042", "saly")):
        folder = remote.route / "pilot/runs" / name
        (folder / "audit").mkdir(parents=True)
        (folder / "audit/report.json").write_text(json.dumps(report))
        if product:
            (folder / "destination.json").write_bytes((remote.folder / "destination.json").read_bytes())
    git(remote.route, "add", "-A", "-f")
    git(remote.route, "commit", "-q", "-m", "auditorias")
    head = git(remote.route, "rev-parse", "HEAD")

    def seen(slug):
        found = ra.collect_findings(remote.route, head, slug)
        rows = [row for value in found.values() if isinstance(value, list) for row in value if isinstance(row, dict)]
        return {str(row.get("finding") or row.get("report")) for row in rows}
    own, sandbox = seen(REQUEST), seen("req-990043")
    assert own and all("req-990042" in row for row in own)
    assert any("req-990041" in row for row in sandbox) and not any("req-990042" in row for row in sandbox)


def test_a_ux_review_counts_only_for_its_own_product(remote):
    # The same screen, reviewed first in the sandbox and later in a product.
    runs, reviews = remote.route / "pilot/runs", remote.route / "pilot/ux/reviews"
    for name, product in (("req-990051", None), ("req-990052", "saly")):
        (runs / name).mkdir(parents=True)
        (runs / name / "request.md").write_text("x")
        if product:
            (runs / name / "destination.json").write_bytes((remote.folder / "destination.json").read_bytes())
        reviews.mkdir(parents=True, exist_ok=True)
        (reviews / f"{name}.json").write_text(json.dumps({"fixture": "sbx_x", "findings": [
            {"id": "F-UXREV-A", "status": "CONFIRMED", "kind": "DEFECT", "code": "RULE:SBX-X-R-A",
             "location": {"file": "x"}}]}))
    git(remote.route, "add", "-A", "-f")
    git(remote.route, "commit", "-q", "-m", "revisiones")
    head = git(remote.route, "rev-parse", "HEAD")

    def seen(slug, key):
        return {row["finding"] for row in ra.collect_findings(remote.route, head, slug)[key]}
    mine = {"req-990051:F-UXREV-A", "req-990052:F-UXREV-A"}
    assert seen(REQUEST, "defects") == {"req-990052:F-UXREV-A"} and not seen(REQUEST, "closed")
    assert seen("req-990053", "defects") & mine == {"req-990051:F-UXREV-A"}
    assert not seen("req-990053", "closed") & mine


# ---- admission

def test_a_sandbox_request_is_admitted_on_the_same_root(tmp_path, monkeypatch):
    def never(*_, **__):
        raise AssertionError("a sandbox request opened a product")
    seen = []
    monkeypatch.setattr(t7_entry, "process", lambda *a: seen.append(a) or {"ok": 1})
    assert t7_entry.admit(tmp_path, "req-7", "b" * 40, fetch=never) == {"ok": 1}
    assert seen == [(tmp_path, "req-7", "b" * 40)]


def only_backend(monkeypatch):
    """No product has a web component yet: the ficha's analysis, with only its
    server front (the rule ledger rightly refuses to drop the others)."""
    from analysis.host import run_a1_a9_fixture as host
    build = host.build

    def backend(source, raw):
        package = build(source, raw)
        fronts = [f for f in package["material_fronts"] if f["execution_area"] == "BACKEND"]
        keep = {r for f in fronts for r in f["requirement_ids"]}
        scopes = {s for f in fronts for s in f["scope_ids"]}
        package["material_fronts"] = fronts
        package["requirements"] = [r for r in package["requirements"] if r["requirement_id"] in keep]
        package["scope_proposals"] = [s for s in package["scope_proposals"] if s["scope_id"] in scopes]
        package["applicable_rules"] = [r for r in package["applicable_rules"] if r["requirement_id"] in keep]
        for rule in package["applicable_rules"]:
            if "obligation_areas" in (rule.get("valor_config") or {}):
                rule["valor_config"]["obligation_areas"] = ["BACKEND"]
        return package
    monkeypatch.setattr(host, "build", backend)
    monkeypatch.setattr(host, "validate", lambda *a, **k: None)
    monkeypatch.setattr(t7_entry, "_ledger_decisions", lambda *a, **k: [])


@pytest.mark.skipif(os.environ.get("SELECTOR_EXP_DISPOSABLE_DB") != "YES"
                    or not os.environ.get("SELECTOR_EXP_TEST_DSN"),
                    reason="the real selector needs the disposable database")
def test_t7_plans_a_product_request_on_its_code(remote, monkeypatch):
    # As in the route's own job: this repository's CI evidence is not taken for a product.
    from pilot.orchestrator import pg06_baseline
    from pilot.config.route_identity import ROUTE_REPO
    monkeypatch.setenv("GITHUB_REPOSITORY", ROUTE_REPO)
    monkeypatch.setenv("GH_TOKEN", "not-a-token")
    monkeypatch.setenv("GITHUB_RUN_ID", "1")        # read before plan_capture is called
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setattr(pg06_baseline, "plan_capture", lambda *a, **k: pytest.fail("the route's CI evidence"))
    monkeypatch.setenv("ATOMIZE_T1_SELECTOR", "YES")
    monkeypatch.setattr(composite_lot, "fetch_main", remote.fetch)
    only_backend(monkeypatch)
    result = t7_entry.admit(remote.route, REQUEST, remote.head, fetch=remote.fetch)
    assert result["status"] == "LOTS_PLANNED" and result["lots"] == 1
    lot, = json.loads((remote.folder / "lots.json").read_text())["lots"]
    assert lot["area"] == "BACKEND" and all(p.startswith(JAVA) for p in lot["write_paths"])
    task = json.loads(next((remote.folder / "templates").glob("*.json")).read_text())["task_spec"]
    assert task["acceptance_commands"][0]["argv"] == pc.component("core", "saly")["commands"]["build"]
    atoms = json.loads((remote.folder / "atomized_inputs.json").read_text())
    assert atoms["project_ref"] == "saly" and atoms["target_binding"]["base_head_sha"] == remote.head
    assert {row["paths"]["source"] for row in atoms["provenance"].values()} == {
        "pilot/orchestrator/atomize_routes/saly.json"}
    # No rule of the sandbox is reused, and only the request's own files came back.
    reuse = json.loads((remote.folder / "reuse_assessment.json").read_text())
    assert {row["decision"] for row in reuse["obligations"]} == {"BUILD_NEW"}
    changed = {line[3:] for line in git(remote.route, "status", "--porcelain", "-uall").splitlines()}
    assert changed and all(p.startswith((f"pilot/runs/{REQUEST}/", "pilot/orchestrator/chain_plans/" + REQUEST))
                           for p in changed)
    assert pc.ACTIVE_PROJECT_ENV not in os.environ


def test_the_admission_check_analyses_under_the_product_s_configuration(remote, monkeypatch):
    from analysis.host import run_a1_a9_fixture as host
    seen = []

    def f4(*_, **__):
        seen.append(pc.active_project())
        raise ValueError("enough")
    monkeypatch.setattr(host, "run_f4", f4)
    monkeypatch.setattr(auto_integrate, "__file__", str(remote.route / "pilot/auto_integrate.py"))
    # CHG-1330: at the product's commit its receipt records.
    receipt = {"product_base": {"destination": "saly", "commit": git(remote.product, "rev-parse", "HEAD")}}
    monkeypatch.setattr(auto_integrate, "_content", lambda *a: json.dumps(receipt).encode())
    monkeypatch.setattr(composite_lot, "fetch_main", remote.fetch)
    pr = {"head": {"sha": "c" * 40, "ref": "lf/generated-t7/" + remote.head[:12]}}
    for slug, expected in ((REQUEST, "saly"), (None, "sandbox")):
        if slug is None:
            git(remote.route, "rm", "-q", f"pilot/runs/{REQUEST}/destination.json")
            receipt.clear()
        with pytest.raises(auto_integrate.PolicyBlocked):
            auto_integrate.verify_generated_content(None, pr, [
                f"pilot/runs/{REQUEST}/{name}.json" for name in ("analysis", "reuse_assessment")], "generated-t7")
        assert seen.pop() == expected and not seen


# ---- names

def test_no_default_names_the_sandbox_for_a_product(on, monkeypatch, tmp_path):
    import exam_rehearsal
    import native_lot_registration as nlr
    for name, module in (("publish_exam", publish_exam), ("native_lot_registration", nlr),
                         ("exam_rehearsal", exam_rehearsal), ("exam_reference_gate", exam_reference_gate)):
        assert "route_identity.PROJECT_REF" not in Path(module.__file__).read_text("utf-8"), name
    seen = {}

    def parse(self, *_a, **_k):
        seen["exam"] = self.get_default("project_ref")
        raise SystemExit(99)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse)

    def registered(tree, folder, lot, paths, task, template, project, **_):
        seen["fit"] = project
        raise RuntimeError("enough")
    monkeypatch.setattr(context_fit, "_modules", lambda: (SimpleNamespace(lot_context_registration=registered), None))
    monkeypatch.setattr(context_fit, "_git", lambda *a, **k: "a" * 40)
    for project, expected in ((None, "lf_java"), ("saly", "saly")):
        with composite_lot.active(project):
            with pytest.raises(SystemExit):
                publish_exam.main()
            try:
                context_fit.measure(tmp_path, REQUEST, {"id": "SOL-001"}, "t", {"task_spec": {}})
            except Exception:  # noqa: BLE001 - only the name it asked for matters here
                pass
            assert atomize._routes_ref().endswith("saly.json" if project else "atomize_rules_v1.json")
        assert seen == {"exam": expected, "fit": expected}
        seen.clear()
