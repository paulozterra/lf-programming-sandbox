"""CHG-1145 (E3): CP3.4/CP3.5 register, seal and export a remote lot from its
product's code; a lot of the sandbox is prepared exactly as before.

The real prepare_native_lot runs in a disposable clone with the product in a
local repository: no network, no token, no model, no exam."""
from __future__ import annotations

import hashlib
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

import native_lot_registration as registration  # noqa: E402
import prepare_native_lot  # noqa: E402
from pilot.config import destinations, project_config as pc  # noqa: E402
from pilot.orchestrator import composite_lot as cl, generate_chain  # noqa: E402
from pilot.orchestrator.test_chg1128_composite_source import PRODUCT, git, make  # noqa: E402
from programming_agent_runner.hashutil import source_snapshot_sha256  # noqa: E402

REQUEST, REPO = "req-990021", "paulozterra/saly-main"
DB = "core/src/main/resources/db/"
JAVA = "core/src/main/java/pe/saly/core/orders/"
LOTS = {
    "DATA": ("PERFIL-PROG-DATA-EXP", [DB + "migration/V2__orders.sql", DB + "rollback/U2__orders.sql"]),
    "BACKEND": ("PERFIL-PROG-BACKEND-EXP", [JAVA + "application/OrdersService.java", JAVA + "domain/Orders.java"]),
}


def canonical(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


@pytest.fixture
def on(monkeypatch):
    """The destination and its project enabled, only in memory."""
    value = json.loads((ROOT / "pilot/config/destinations.json").read_text("utf-8"))["destinations"]
    value["saly"]["enabled"] = True
    monkeypatch.setattr(destinations, "load", lambda **_: value)
    monkeypatch.setattr(pc, "active_project", lambda *, root=None: "saly")
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@invalid.local")
    return value


@pytest.fixture(params=["DATA"])
def lot(request, tmp_path, on, monkeypatch):
    area = request.param
    profile, writes = LOTS[area]
    product, product_sha = make(tmp_path / "product", {
        **PRODUCT, DB + "migration/V1__base.sql": "select 1;\n", "contracts/README.md": "x\n",
        "core/src/main/resources/application.properties": "x=1\n",
        JAVA + "domain/Customer.java": "package pe.saly.core.orders.domain;\npublic class Customer {}\n"})
    git(product, "branch", "-M", "main")
    route = tmp_path / "route"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-tags", str(ROOT), str(route)], check=True)
    git(route, "checkout", "-q", "-B", "lote")
    # The working copy's code, also before it is committed.
    for name in subprocess.run(["git", "-C", str(ROOT), "diff", "--name-only", "HEAD"], check=True,
                               capture_output=True, text=True).stdout.split():
        (route / name).write_bytes((ROOT / name).read_bytes())
    lots = {"schema_version": "CP33_LOTS_CANDIDATE_V1", "production_authority": False,
            "handoff_allowed": False, "worker_invoked": False,
            "lots": [{"id": "SOL-001", "area": area, "profile_code": profile, "write_paths": sorted(writes),
                      "depends_on": [], "requirement_ids": ["REQ-ONE"]}]}
    ask = {"schema_version": destinations.REQUEST_SCHEMA_VERSION, "destination": "saly"}
    ask.update({key: "x" for key in destinations.REQUEST_KEYS - set(ask)})
    folder = route / "pilot/runs" / REQUEST
    folder.mkdir(parents=True)
    for name, body in {"request.md": b"pedido\n", "destination.json": canonical(ask), "lots.json": canonical(lots),
                       "analysis.json": canonical({"requirements": [{"requirement_id": "REQ-ONE", "scope_id": "SCOPE-ONE",
                                                                     "outcome": "muestra"}]}),
                       "reuse_assessment.json": canonical({"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": [
                           {"requirement_id": "REQ-ONE", "decision": "BUILD_NEW", "reuse_context": []}]}),
                       "state.json": canonical({"stage": "LOTS_PLANNED", "lots_sha256":
                                                hashlib.sha256(canonical(lots)).hexdigest()})}.items():
        (folder / name).write_bytes(body)
    binding = generate_chain.generate(route, REQUEST, lots)["bindings"][0]
    task = binding["task_name"]
    ref = f"pilot/holdouts/{task}.oracle.json.age"
    (route / ref).parent.mkdir(parents=True, exist_ok=True)
    (route / ref).write_bytes(b"opaque-offline-fixture")
    git(route, "add", "-A", "-f")
    git(route, "commit", "-q", "-m", "plan")
    head = git(route, "rev-parse", "HEAD")
    git(route, "update-ref", "refs/remotes/origin/main", head)
    template = json.loads((route / binding["template_path"]).read_text("utf-8"))
    template["task_spec"].update(base_head_sha=head, source_snapshot_sha256="0" * 64)
    monkeypatch.setattr(prepare_native_lot, "ROOT", route)
    monkeypatch.setattr(registration, "ROOT", route)
    monkeypatch.setattr(registration, "WORKER", route / "pilot/worker_v08")
    return SimpleNamespace(tmp=tmp_path, area=area, product=product, product_sha=product_sha, route=route,
                           head=head, task=task, template=template, writes=sorted(writes),
                           holdout={"holdout_sha256": "c" * 64, "holdout_ref": ref, "project_ref": "saly"})


def prepare(lot, *, fetch=None, **over):
    asked = []

    def local(repo, *rest):
        assert repo == REPO
        asked.append(rest)
        return lot.product
    values = {"holdout": lot.holdout, "proofs": [], **over}
    result = prepare_native_lot.run(lot.route, REQUEST, "SOL-001", lot.task, lot.template,
                                    values["holdout"], values["proofs"], fetch=fetch or local)
    return result, asked


@pytest.mark.parametrize("lot", sorted(LOTS), indirect=True)
def test_a_remote_lot_is_registered_sealed_and_exported_from_its_product(lot):
    result, _ = prepare(lot)
    record = json.loads((lot.route / f"pilot/worker_v08/native_tasks/{lot.task}.json").read_text("utf-8"))
    spec = record["task_spec"]
    assert record["composite"] == {"destination": "saly", "product_repo": REPO,
                                   "product_sha": lot.product_sha,
                                   "route_sha": result["registration_commit_sha"]}
    # What the Worker composes later is what was sealed and exported.
    found = cl.prepare(lot.route, lot.task, lot.tmp / "worker", fetch=lambda *_: lot.product)
    assert found["composite_sha"] == spec["base_head_sha"] == result["base_head_sha"]
    assert source_snapshot_sha256(lot.tmp / "worker") == spec["source_snapshot_sha256"]
    assert (lot.tmp / f"worker/.lf/worker-context/{lot.task}/skills.md").is_file()
    assert not (lot.tmp / "worker/apps").exists()
    # The context names the product's project, profile and code; never the sandbox's.
    receipt = json.loads((lot.route / f".lf/worker-context/{lot.task}/receipt.json").read_text("utf-8"))
    assert receipt["project_ref"] == "saly"
    assert not [p for p in spec["context_path_patterns"] if p.startswith(("apps/", "frontend/"))]
    assert (lot.route / result["task_pack_path"]).is_file()
    assert not git(lot.route, "status", "--porcelain", "--untracked-files=no")


def test_the_seal_keeps_the_product_commit_the_registration_read(lot):
    calls = []

    def moving(repo, *rest):
        if calls:                       # the product's main advances meanwhile
            (lot.product / f"later{len(calls)}.txt").write_text("x")
            git(lot.product, "add", "-A")
            git(lot.product, "commit", "-q", "-m", "later")
        calls.append(rest)
        return lot.product
    result, _ = prepare(lot, fetch=moving)
    assert len(calls) == 3 and git(lot.product, "rev-parse", "main") != lot.product_sha
    record = json.loads((lot.route / f"pilot/worker_v08/native_tasks/{lot.task}.json").read_text("utf-8"))
    assert record["composite"]["product_sha"] == lot.product_sha
    assert record["task_spec"]["base_head_sha"] == result["base_head_sha"]


def test_an_exam_of_another_project_stops_before_any_commit(lot):
    with pytest.raises(ValueError, match="CP34_PROJECT_REF_MISMATCH"):
        prepare(lot, holdout={**lot.holdout, "project_ref": "lf_java"})
    assert git(lot.route, "rev-parse", "HEAD") == lot.head
    assert not git(lot.route, "status", "--porcelain")


def test_a_predecessor_is_proved_on_the_product_not_on_the_route(lot):
    lots = {"lots": [{"id": "SOL-000", "write_paths": ["core/pom.xml"]}]}
    proof = {"lot_id": "SOL-000", "merge_sha": lot.product_sha, "expected_files": ["core/pom.xml"]}
    assert registration.verify_handoffs(lot.product, lots, [proof], lot.product_sha) == {"SOL-000"}
    with pytest.raises(ValueError, match="CP34_GIT_UNAVAILABLE"):
        registration.verify_handoffs(lot.route, lots, [proof])
    with pytest.raises(ValueError, match="CP34_GIT_UNAVAILABLE"):
        prepare(lot, proofs=[{**proof, "lot_id": "SOL-001", "merge_sha": lot.head,
                              "expected_files": lot.writes[:1]}])


def test_a_destination_turned_off_stops(lot, on):
    on["saly"]["enabled"] = False
    with pytest.raises(ValueError, match="CP34_"):
        prepare(lot)
    assert git(lot.route, "rev-parse", "HEAD") == lot.head


def test_a_sandbox_lot_reads_no_other_repository(monkeypatch):
    def never(*_):
        raise AssertionError("a lot of the sandbox fetched a product")
    monkeypatch.setattr(cl, "fetch_main", never)
    for request in ("req-1729", "req-990021", "f5-login"):
        with registration.lot_source(ROOT, request, "req1729backend1") as remote:
            assert remote is None and pc.ACTIVE_PROJECT_ENV not in os.environ


def test_the_products_configuration_is_active_only_meanwhile(monkeypatch):
    monkeypatch.delenv(pc.ACTIVE_PROJECT_ENV, raising=False)
    with pytest.raises(RuntimeError), cl.active("saly"):
        assert os.environ[pc.ACTIVE_PROJECT_ENV] == "saly"
        raise RuntimeError
    assert pc.ACTIVE_PROJECT_ENV not in os.environ
    with cl.active(None):
        assert pc.ACTIVE_PROJECT_ENV not in os.environ
