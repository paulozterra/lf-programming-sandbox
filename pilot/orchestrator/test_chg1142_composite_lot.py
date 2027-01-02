"""CHG-1142 (E3 B3): the Worker's composed workspace of a remote lot.

A sandbox lot answers remote=false and changes nothing; a remote lot is
composed only from commits on both mains and only if its SHA is the registered
one. Local repositories only: no network, no token."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from pilot import pinned_repo  # noqa: E402
from pilot.config import destinations  # noqa: E402
from pilot.orchestrator import composite_lot as cl  # noqa: E402
from pilot.orchestrator import composite_source as cs  # noqa: E402
from pilot.orchestrator.test_chg1128_composite_source import PRODUCT, git, make, route_files  # noqa: E402
from pilot.worker_v08 import lot_preflight, native_run, register_task_context as rtc  # noqa: E402

PINNED = "aeea2158b0dcdf6161ac71aea22c08a13594e8c8"
TASK, REQUEST = "req990021backend1", "req-990021"
REPO = "paulozterra/saly-main"
REGISTRATION = f"pilot/worker_v08/native_tasks/{TASK}.json"


@pytest.fixture
def on(monkeypatch):
    """The destination enabled, only in memory."""
    value = json.loads((ROOT / "pilot/config/destinations.json").read_text("utf-8"))["destinations"]
    value["saly"]["enabled"] = True
    monkeypatch.setattr(destinations, "load", lambda **_: value)
    return value


@pytest.fixture
def lot(tmp_path, on):
    product, product_sha = make(tmp_path / "product", PRODUCT)
    git(product, "branch", "-M", "main")
    ask = {"schema_version": destinations.REQUEST_SCHEMA_VERSION, "destination": "saly"}
    ask.update({key: "x" for key in destinations.REQUEST_KEYS - set(ask)})
    control, route_sha = make(tmp_path / "control", {
        **route_files(), f"pilot/runs/{REQUEST}/destination.json": json.dumps(ask)})
    git(control, "branch", "-M", "main")
    record, base = cl.seal(control, TASK, destination="saly", product=product, product_sha=product_sha,
                           route_sha=route_sha, output=tmp_path / "sealed")
    item = SimpleNamespace(tmp=tmp_path, product=product, control=control, record=record, base=base)
    register(item)
    return item


def register(item, record="same", base=None):
    value = {"task_spec": {"base_head_sha": base or item.base}, "holdout_sha256": "0" * 64}
    if record is not None:
        value["composite"] = item.record if record == "same" else record
    target = item.control / REGISTRATION
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value))
    git(item.control, "add", "-A", "-f")
    git(item.control, "commit", "-q", "--allow-empty", "-m", "registro")


def local(item):
    def fetch(repo, sha, dest):
        assert repo == REPO
        cl.on_main(item.product, sha, "refs/heads/main", "COMPOSITE_PRODUCT_NOT_ON_MAIN")
        return item.product
    return fetch


def prepare(item, name="source"):
    return cl.prepare(item.control, TASK, item.tmp / name, fetch=local(item))


def test_the_worker_composes_the_registered_sha_after_main_advances(lot):
    (lot.product / "later.txt").write_text("x")
    git(lot.product, "add", "-A")
    git(lot.product, "commit", "-q", "-m", "later")
    found = prepare(lot)
    assert found["composite_sha"] == lot.base == git(lot.tmp / "source", "rev-parse", "HEAD")
    assert found["project"] == "saly" and not (lot.tmp / "source/later.txt").exists()


def test_a_sandbox_lot_answers_false_and_writes_nothing(tmp_path):
    control, _ = make(tmp_path / "control", {
        REGISTRATION: json.dumps({"task_spec": {"base_head_sha": "a" * 40}, "holdout_sha256": "0" * 64}),
        "pilot/config/destinations.json": (ROOT / "pilot/config/destinations.json").read_bytes()})
    out, env = tmp_path / "out", tmp_path / "env"
    args = ["prepare", "--control", str(control), "--task", TASK, "--output", str(tmp_path / "source"),
            "--github-output", str(out), "--github-env", str(env)]
    assert cl.main(args) == 0
    assert out.read_text() == "remote=false\n"
    assert not env.exists() and not (tmp_path / "source").exists()
    assert cl.cache(control, TASK, tmp_path) == []


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """main when this change was written (CHG-0972: never the live tree)."""
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", PINNED, paths=None)


def test_every_registration_of_the_repo_is_a_sandbox_lot(pinned):
    found = sorted((pinned / "pilot/worker_v08/native_tasks").glob("*.json"))
    assert len(found) > 20
    for path in found:
        assert cl.resolve(pinned, path.stem) is None, path.name


def test_destination_off_stops(lot, on):
    on["saly"]["enabled"] = False
    with pytest.raises(cl.CompositeLotBlocked, match="REGISTRO_DESTINO_INCOHERENTE"):
        prepare(lot)


@pytest.mark.parametrize("change,code", [
    ({"product_repo": "paulozterra/otro"}, "COMPOSITE_DESTINATION_MISMATCH"),
    ({"destination": "otro"}, "COMPOSITE_DESTINATION_MISMATCH"),
    ({"destination": "sandbox"}, "COMPOSITE_RECORD_INVALID"),
    ({"product_sha": "main"}, "COMPOSITE_RECORD_INVALID"),
    ({"extra": "x"}, "COMPOSITE_RECORD_INVALID"),
    ({"product_sha": "b" * 40}, "COMPOSITE_PRODUCT_NOT_ON_MAIN"),
    ({"route_sha": "b" * 40}, "COMPOSITE_ROUTE_NOT_ON_MAIN"),
])
def test_a_changed_record_stops(lot, change, code):
    register(lot, {**lot.record, **change})
    with pytest.raises(cl.CompositeLotBlocked, match=code):
        prepare(lot)
    assert not (lot.tmp / "source").exists()


def test_missing_record_and_another_base_stop(lot):
    register(lot, None)
    with pytest.raises(cl.CompositeLotBlocked, match="COMPOSITE_RECORD_MISSING"):
        prepare(lot)
    register(lot, base="c" * 40)
    with pytest.raises(cl.CompositeLotBlocked, match="COMPOSITE_BASE_DRIFT"):
        prepare(lot)
    assert not (lot.tmp / "source").exists()


def test_a_product_commit_off_main_stops(lot):
    git(lot.product, "checkout", "-q", "-b", "rama")
    git(lot.product, "commit", "-q", "--allow-empty", "-m", "fuera")
    register(lot, {**lot.record, "product_sha": git(lot.product, "rev-parse", "HEAD")})
    with pytest.raises(cl.CompositeLotBlocked, match="COMPOSITE_PRODUCT_NOT_ON_MAIN"):
        prepare(lot)


def test_a_record_on_a_sandbox_request_stops(lot):
    (lot.control / f"pilot/runs/{REQUEST}/destination.json").unlink()
    with pytest.raises(cl.CompositeLotBlocked, match="COMPOSITE_DESTINATION_MISMATCH"):
        prepare(lot)


def test_fetch_on_main_reads_only_main(lot, monkeypatch):
    monkeypatch.setattr(cs, "product_url", lambda repo: str(lot.product))
    try:
        found = cl.fetch_on_main(REPO, lot.record["product_sha"], lot.tmp / "p.git")
    except cs.CompositeError as exc:       # the git wrapper refuses local transports
        pytest.skip(str(exc))
    assert git(found, "for-each-ref", "--format=%(refname)") == "refs/heads/main"


# --------------------------------------------------------------- base_tree
def test_base_tree_accepts_only_the_marked_commit(lot):
    prepare(lot)
    source = lot.tmp / "source"
    assert "core/pom.xml" in lot_preflight.base_tree(source, lot.base)
    git(source, "commit", "-q", "--allow-empty", "-m", "otro")
    with pytest.raises(lot_preflight.LotBlocked, match="LOTE_BASE_INVALIDA"):
        lot_preflight.base_tree(source, git(source, "rev-parse", "HEAD"))
    git(source, "update-ref", cs.COMPOSITE_REF, "HEAD")       # a mark on a commit with a parent
    with pytest.raises(lot_preflight.LotBlocked, match="LOTE_BASE_INVALIDA"):
        lot_preflight.base_tree(source, git(source, "rev-parse", "HEAD"))
    git(source, "update-ref", "-d", cs.COMPOSITE_REF)         # no mark: today's rule
    with pytest.raises(lot_preflight.LotBlocked, match="LOTE_BASE_INVALIDA"):
        lot_preflight.base_tree(source, lot.base)


# ------------------------------------------------------------ registration
def test_the_registration_carries_the_record_only_when_given(lot):
    spec = {"max_attempts": 1, "base_head_sha": lot.base}
    plain = rtc.native_registration_bytes(spec, "0" * 64)
    assert set(json.loads(plain)) == {"task_spec", "holdout_sha256"}
    assert json.loads(rtc.native_registration_bytes(spec, "0" * 64, composite=lot.record))["composite"] == lot.record
    with pytest.raises(Exception, match="COMPOSITE_RECORD_INVALID"):
        rtc.native_registration_bytes(spec, "0" * 64, composite={**lot.record, "product_sha": "x"})


def test_load_registration_accepts_the_record_and_no_other_key(tmp_path, lot, pinned):
    source = next(p for p in sorted((pinned / "pilot/worker_v08/native_tasks").glob("*.json"))
                  if "template_path" not in json.loads(p.read_text()))
    value = json.loads(source.read_text("utf-8"))
    target = tmp_path / "c/pilot/worker_v08/native_tasks" / source.name
    target.parent.mkdir(parents=True)
    expected = native_run.load_registration(pinned, source.stem)
    target.write_text(json.dumps({**value, "composite": lot.record}))
    assert native_run.load_registration(tmp_path / "c", source.stem) == expected
    for bad in ({"composite": {}}, {"composite": lot.record, "otra": 1}):
        target.write_text(json.dumps({**value, **bad}))
        with pytest.raises(ValueError):
            native_run.load_registration(tmp_path / "c", source.stem)


# --------------------------------------------------------------- workflows
@pytest.mark.parametrize("name", ["worker-native.yml", "worker-native-precheck.yml"])
def test_the_workflow_keeps_the_sandbox_steps_and_guards_the_new_ones(name):
    import yaml
    steps = [s for job in yaml.safe_load((ROOT / ".github/workflows" / name).read_text("utf-8"))["jobs"].values()
             for s in job["steps"]]
    names = [s.get("name", "") for s in steps]
    where = {key: next(i for i, n in enumerate(names) if n.startswith(key)) for key in (
        "Compose the workspace", "Admit task and registered base", "Ensure task base",
        "Checkout task baseline", "Prepare the product's Maven cache")}
    main = [where[key] for key in where if not key.startswith("Prepare")]
    assert main == sorted(main) and where["Prepare the product's Maven cache"] > where["Ensure task base"]
    for key in ("Ensure task base", "Checkout task baseline"):
        assert steps[where[key]]["if"] == "${{ steps.workspace.outputs.remote != 'true' }}"
    cache = steps[where["Prepare the product's Maven cache"]]
    assert cache["if"] == "${{ steps.workspace.outputs.remote == 'true' }}"
    for key in ("Compose the workspace", "Prepare the product's Maven cache"):
        assert set(steps[where[key]]["env"]) == {"NATIVE_TASK"}        # no token


def test_the_cache_gets_the_visible_environment_and_the_disposable_database(lot, monkeypatch):
    from pilot.orchestrator import maven_cache_prepare as mc
    for key, value in (("DB_URL", "jdbc:postgresql://127.0.0.1:5432/pilot"), ("DB_USERNAME", "pilot"),
                       ("DB_PASSWORD", "pilot"), ("GH_TOKEN", "x")):
        monkeypatch.setenv(key, value)
    seen = {}
    monkeypatch.setattr(mc, "prepare", lambda source, goals, env: seen.update(goals=goals, env=env) or [])
    with cl.active("saly"):
        assert cl.fill_cache("saly", TASK, lot.tmp) == []
    assert seen["goals"] == mc.lot_prepare_commands("BACKEND", "saly") != []
    assert seen["env"]["FLYWAY_URL"] == seen["env"]["DB_URL"] and seen["env"]["FLYWAY_USER"] == "pilot"
    assert "GH_TOKEN" not in seen["env"]
    apart = []                                    # CHG-1248: the Worker runs it apart
    monkeypatch.setattr(cl, "isolated_cache", lambda *a: apart.append(a) or [])
    assert cl.cache(lot.control, TASK, lot.tmp) == [] and apart == [(lot.control, "saly", TASK, lot.tmp)]


def test_the_format_check_keeps_the_lot_s_project_and_the_cache_runs_before_the_attempt():
    text = (ROOT / ".github/workflows/worker-native.yml").read_text("utf-8")
    assert """${LF_ACTIVE_PROJECT:+"LF_ACTIVE_PROJECT=$LF_ACTIVE_PROJECT"} \\\n            "$python" control""" in text
    assert text.index("Prepare the product's Maven cache") < text.index("Determine and gate attempt")
