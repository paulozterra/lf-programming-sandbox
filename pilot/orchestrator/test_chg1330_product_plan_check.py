"""CHG-1330: the check of a plan's PR repeats T7's analysis on the same code.

T7 analysed a request of another repository with that product's code and
registry; the check used the sandbox's. For a screen the sandbox already has,
T7 said CREATE and the check MODIFY, and the plan was refused. No network, no
token, no exam: the product is a local repository."""
from __future__ import annotations

import hashlib
import json
import os

import pytest

from pilot import auto_integrate
from pilot.config import destinations
from pilot.orchestrator import composite_lot, remote_chain as rc, reuse_assessment as ra, t7_entry
from pilot.orchestrator.test_chg1128_composite_source import git
from pilot.orchestrator.test_chg1148_remote_t7 import JAVA, REQUEST, on, only_backend, remote  # noqa: F401
from pilot.orchestrator.test_chg1329_product_findings import AUDITED, audit, drop

RUN = f"pilot/runs/{REQUEST}/"
LOGIN = "SBX-SALY-LOGIN"
SERVICE = JAVA + "sbxsalylogin/application/SbxSalyLoginService.java"
needs_db = pytest.mark.skipif(os.environ.get("SELECTOR_EXP_DISPOSABLE_DB") != "YES"
                              or not os.environ.get("SELECTOR_EXP_TEST_DSN"),
                              reason="the real selector needs the disposable database")


def check(remote, monkeypatch, files):
    """verify_generated_content on the PR that carries `files`."""
    monkeypatch.setattr(auto_integrate, "__file__", str(remote.route / "pilot/auto_integrate.py"))
    monkeypatch.setattr(auto_integrate, "_content", lambda _api, path, _head: files[path])
    monkeypatch.setattr(composite_lot, "fetch_main", remote.fetch)
    head = git(remote.route, "rev-parse", "HEAD")
    auto_integrate.verify_generated_content(
        None, {"head": {"sha": "c" * 40, "ref": "lf/generated-t7/" + head[:12]}}, sorted(files), "generated-t7")


def pull_request(remote):
    """What T7 wrote, as its PR carries it, with the route clean again."""
    files = {}
    for line in git(remote.route, "status", "--porcelain", "-uall").splitlines():
        if line[3:].startswith(RUN):
            files[line[3:]] = (remote.route / line[3:]).read_bytes()
    git(remote.route, "clean", "-fdq", "pilot")
    return files


def t7(remote, monkeypatch, head):
    from pilot.orchestrator import pg06_baseline
    from pilot.config.route_identity import ROUTE_REPO
    for name, value in (("GITHUB_REPOSITORY", ROUTE_REPO), ("GH_TOKEN", "not-a-token"), ("GITHUB_RUN_ID", "1"),
                        ("GITHUB_RUN_ATTEMPT", "1"), ("ATOMIZE_T1_SELECTOR", "YES")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(pg06_baseline, "plan_capture", lambda *a, **k: pytest.fail("the route's CI evidence"))
    monkeypatch.setattr(composite_lot, "fetch_main", remote.fetch)
    only_backend(monkeypatch)
    assert t7_entry.admit(remote.route, REQUEST, head)["status"] == "LOTS_PLANNED"
    return pull_request(remote)


def advance(remote):
    (remote.product / "core/NOTES.md").write_text("x")
    git(remote.product, "add", "-A")
    git(remote.product, "commit", "-q", "-m", "otro cambio")


@needs_db
@pytest.mark.parametrize("screen", [LOGIN, "SBX-SALY-HOME"])
def test_the_plan_of_a_screen_the_sandbox_already_has_is_accepted(remote, monkeypatch, tmp_path, screen):
    registry = json.loads((remote.route / destinations.SANDBOX_REGISTRY).read_text())["entries"]
    assert any(screen in json.dumps(row) for row in registry)     # the case that failed
    if screen != LOGIN:
        (remote.folder / "request.md").write_text(f"implementa {screen}\n")
        git(remote.route, "commit", "-q", "-a", "-m", "otra pantalla")
    files = t7(remote, monkeypatch, git(remote.route, "rev-parse", "HEAD"))
    base = json.loads(files[RUN + "reuse_assessment.json"])["product_base"]
    assert base == {"destination": "saly", "commit": git(remote.product, "rev-parse", "HEAD")}
    # On the sandbox's registry, as the check did, the same request is another analysis.
    from analysis.host.run_a1_a9_fixture import run_f4
    folder = tmp_path / "sandbox" / RUN
    folder.mkdir(parents=True)
    (folder / "request.md").write_bytes((remote.folder / "request.md").read_bytes())
    with composite_lot.active("saly"):
        run_f4(tmp_path / "sandbox", slug=REQUEST)
    modes = [json.loads(raw)["classification"]["implementation_state"]
             for raw in ((folder / "analysis.json").read_bytes(), files[RUN + "analysis.json"])]
    assert modes == ["EXISTING", "NEW"]
    advance(remote)                                              # merged in between
    check(remote, monkeypatch, files)
    assert not git(remote.route, "status", "--porcelain")        # the check writes nothing

    def refused(path, change):
        value = json.loads(files[path])
        change(value)
        with pytest.raises(auto_integrate.PolicyBlocked, match="GENERATED_CONTENT_DRIFT"):
            check(remote, monkeypatch, {**files, path: ra_bytes(value)})
    reuse = RUN + "reuse_assessment.json"
    refused(reuse, lambda v: v.pop("product_base"))
    refused(reuse, lambda v: v["product_base"].update(commit="0" * 40))
    refused(reuse, lambda v: v["product_base"].update(destination="other"))
    refused(reuse, lambda v: v["product_base"].update(commit="main"))
    refused(RUN + "analysis.json", lambda v: v["request_context"].update(target_ref="OTHER"))


def ra_bytes(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()


@needs_db
def test_the_plan_that_inherits_a_defect_of_its_product_is_accepted(remote, monkeypatch):
    service(remote)
    head = audit(remote, AUDITED, "saly", SERVICE, rule=LOGIN + "-R-INT-LOGIN-API")
    files = t7(remote, monkeypatch, head)
    drop(remote, SERVICE)
    check(remote, monkeypatch, files)
    reuse = RUN + "reuse_assessment.json"
    for change in (lambda p: p.pop("product"), lambda p: p["open_defects"].clear()):
        value = json.loads(files[reuse])
        change(value["finding_policy"])
        with pytest.raises(auto_integrate.PolicyBlocked, match="GENERATED_CONTENT_DRIFT"):
            check(remote, monkeypatch, {**files, reuse: ra_bytes(value)})


def service(remote):
    """The product already has the screen's service file."""
    (remote.product / SERVICE).parent.mkdir(parents=True)
    (remote.product / SERVICE).write_text("package pe.saly.core.sbxsalylogin.application;\n\n"
                                          "public class SbxSalyLoginService {\n}\n")
    git(remote.product, "add", "-A")
    git(remote.product, "commit", "-q", "-m", "servicio")


@needs_db
def test_the_plan_that_modifies_a_screen_of_its_product_is_accepted(remote, monkeypatch):
    service(remote)
    row = {"area": "BACKEND", "endpoints": [], "lot": "SOL-001", "merge_sha": "a" * 40, "reasons": [],
           "request": "req-1306", "requirement_ids": [], "rule_codes": [], "rule_fingerprints": {},
           "status": "ATTESTED", "files": [{"path": SERVICE, "sha256": hashlib.sha256(
               (remote.product / SERVICE).read_bytes()).hexdigest()}]}
    item = destinations.load(root=remote.route)["saly"]
    registry = remote.route / item["registry_path"]
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_bytes(ra_bytes({"schema_version": "T7_IMPLEMENTED_REGISTRY_V1", "entries": [row]}))
    git(remote.route, "add", "-A", "-f")
    git(remote.route, "commit", "-q", "-m", "registro de saly")
    head = git(remote.route, "rev-parse", "HEAD")
    files = t7(remote, monkeypatch, head)
    analysis = files[RUN + "analysis.json"].decode()
    assert json.loads(analysis)["classification"]["implementation_state"] == "EXISTING"
    assert item["repo"] in analysis                              # not the folder T7 ran in
    advance(remote)
    check(remote, monkeypatch, files)
    # T7 again on the stored analysis and receipt: the recorded commit, the same plan.
    same = [RUN + name for name in ("analysis.json", "reuse_assessment.json", "lots.json")]
    for path in same[:2]:
        (remote.route / path).write_bytes(files[path])
    again = t7(remote, monkeypatch, head)
    assert [again[path] for path in same] == [files[path] for path in same]
    reuse = json.loads(files[same[1]])
    reuse["product_base"]["commit"] = git(remote.product, "rev-parse", "HEAD")
    with pytest.raises(auto_integrate.PolicyBlocked, match="GENERATED_CONTENT_DRIFT"):
        check(remote, monkeypatch, {**files, same[1]: ra_bytes(reuse)})


def test_the_tree_of_a_product_has_the_same_commit_every_time(remote):
    def head(at=None):
        with rc.open_chain(remote.route, REQUEST, fetch=remote.fetch, at=at) as chain:
            with rc.product_tree(remote.route, chain) as tree:
                assert git(tree, "rev-parse", "refs/remotes/origin/main") == git(tree, "rev-parse", "HEAD")
                return git(tree, "rev-parse", "HEAD"), git(tree, "status", "--porcelain")
    first, clean = head()
    assert clean == ""
    base = {"destination": "saly", "commit": git(remote.product, "rev-parse", "HEAD")}
    # Another request planned before in the same job, and not committed yet.
    other = remote.route / "pilot/runs/req-990032/analysis.json"
    other.parent.mkdir()
    other.write_text("{}")
    again, dirty = head()
    assert again == first and "req-990032" in dirty
    advance(remote)
    assert head()[0] != first and head(base)[0] == first


def test_the_chain_stands_on_a_recorded_commit_of_the_product_s_main(remote):
    for at, code in (({"destination": "other", "commit": "0" * 40}, "REMOTE_CHAIN_PRODUCT_MISMATCH"),
                     ({"destination": "saly", "commit": "0" * 40}, "COMPOSITE_PRODUCT_NOT_ON_MAIN")):
        with pytest.raises(ValueError, match=code):
            with rc.open_chain(remote.route, REQUEST, fetch=remote.fetch, at=at):
                pass


def test_a_receipt_s_product(remote):
    good = {"destination": "saly", "commit": "a" * 40}
    assert ra.product_base({"product_base": good}) == good and ra.product_base({}) is None
    for bad in ({"product_base": "x"}, {"product_base": {**good, "commit": "main"}},
                {"product_base": good, "finding_policy": {"product": {**good, "commit": "b" * 40}}}):
        with pytest.raises(ra.ReuseBlocked, match="PRODUCTO_BASE"):
            ra.product_base(bad)


def test_a_sandbox_receipt_that_names_a_product_is_refused(remote, monkeypatch):
    def never(*_):
        raise AssertionError("a sandbox request opened a product")
    monkeypatch.setattr(composite_lot, "fetch_main", never)
    git(remote.route, "rm", "-q", RUN + "destination.json")
    git(remote.route, "commit", "-q", "-m", "sandbox")
    remote.fetch = never
    files = {RUN + "analysis.json": b"{}", RUN + "reuse_assessment.json": ra_bytes(
        {"product_base": {"destination": "saly", "commit": "a" * 40}})}
    with pytest.raises(auto_integrate.PolicyBlocked, match="GENERATED_CONTENT_DRIFT"):
        check(remote, monkeypatch, files)
