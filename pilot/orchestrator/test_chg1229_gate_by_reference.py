"""CHG-1229: a FRONTEND characterization lot that does not fit reads the browser
gate's source (playwright_gate.py) in the repository, by path and sha256; and
T7 measures that lot (its chain plan is in the measured tree).

The real lot (req1520frontend2) at the commit pinned by CHG-1046, with a
smaller budget; it fits with its own. No network, no EKB, no exams.
"""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess

import pytest

import test_chg1046_context_fit as base
from test_chg1046_context_fit import RUN, _git, _lot, cf, pinned  # noqa: F401 - fixture
import context_references as refs
import native_lot_registration as nlr
import register_task_context as rtc
from pilot.config.project_config import storage_path

GATE = "pilot/worker_v08/playwright_gate.py"
TASK = "req1520frontend2"
PREFIX = f".lf/worker-context/{TASK}/"
INDEX = PREFIX + refs.REPOSITORY_INDEX


def _register(tree, *, cut=0, task=TASK, change=None):
    lot, binding, template = _lot(tree, task)
    lot = {**lot, **(change or {})}
    spec = template["task_spec"]
    spec["base_head_sha"] = _git(tree, "rev-parse", "HEAD")
    spec["max_context_bytes"] -= cut
    out = nlr.lot_context_registration(
        tree, storage_path("requests_root", RUN, root=tree), lot, sorted(spec["write_path_patterns"]),
        task, template, "lf_java", ekb_lookup=lambda *a: None)
    return out, template


@pytest.fixture(scope="module")
def sizes(pinned):  # noqa: F811
    """(budget cut with which the lot needs the gate out, the gate's bytes)."""
    lot, binding, template = _lot(pinned, TASK)
    row = cf.measure(pinned, RUN, lot, TASK, template)
    assert row["verdict"] == cf.FITS and row["dropped"] == [], row
    return template["task_spec"]["max_context_bytes"] - row["bytes"] + 1, len((pinned / GATE).read_bytes())


def test_a_lot_that_fits_registers_as_before(pinned):  # noqa: F811
    (output, artifacts, statuses), _ = _register(pinned)
    assert GATE in output["task_spec"]["context_path_patterns"]
    assert INDEX not in artifacts and "repository_references" not in statuses
    assert "context_repository_references" not in json.loads(artifacts[PREFIX + "receipt.json"])


def test_only_when_it_does_not_fit_the_gate_is_read_in_the_repository(pinned, sizes):  # noqa: F811
    (output, artifacts, statuses), template = _register(pinned, cut=sizes[0])
    spec = output["task_spec"]
    assert statuses["repository_references"] == refs.REPOSITORY_STATUS
    # Only the gate leaves the context; its index, which orders reading it, enters.
    assert set(template["task_spec"]["context_path_patterns"]) - set(spec["context_path_patterns"]) == {GATE}
    assert INDEX in spec["context_path_patterns"]
    raw = (pinned / GATE).read_bytes()
    row = {"path": GATE, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    index = json.loads(artifacts[INDEX])
    assert index["references"] == [row]
    for text in ("obligatorio", "léelo tal cual y completo", "base_head_sha", "sha256", "ROUTE_DEFECT"):
        assert text in index["note"]
    receipt = json.loads(artifacts[PREFIX + "receipt.json"])
    assert receipt["context_repository_references"] == [row]
    assert receipt["context_sha256"][refs.REPOSITORY_INDEX] == hashlib.sha256(artifacts[INDEX]).hexdigest()
    # Not copied, still protected and still run by the visible commands.
    assert GATE not in artifacts and "pilot/**" in spec["protected_path_patterns"]
    assert spec["protected_path_patterns"][:len(template["task_spec"]["protected_path_patterns"])] == \
        template["task_spec"]["protected_path_patterns"]
    assert spec["acceptance_commands"] == _register(pinned)[0][0]["task_spec"]["acceptance_commands"]
    assert any(GATE in c["argv"] for c in spec["acceptance_commands"])
    assert nlr.worker_context_bytes(pinned, spec, artifacts) <= spec["max_context_bytes"]


def test_it_still_stops_when_it_does_not_fit_even_so(pinned, sizes):  # noqa: F811
    with pytest.raises((nlr.NativeLotBlocked, rtc.ContextBlocked)):
        _register(pinned, cut=sizes[0] + sizes[1])


def test_any_other_lot_keeps_the_gate_in_its_context(pinned, sizes):  # noqa: F811
    with pytest.raises((nlr.NativeLotBlocked, rtc.ContextBlocked)):
        _register(pinned, cut=sizes[0], change={"lot_kind": None})
    suite = "frontend/visible-tests/sol-k0123456789ab.json"
    assert refs.repository_files([GATE, "a.ts"], [suite]) == [GATE]
    assert refs.repository_files(["a.ts"], [suite]) == []
    assert refs.repository_files([GATE], ["frontend/src/app/x/page.tsx"]) == []
    assert refs.repository_files([GATE], [suite, "frontend/src/app/x/page.tsx"]) == []


def test_register_refuses_a_gate_it_cannot_bind(pinned):  # noqa: F811
    lot, _, template = _lot(pinned, TASK)
    spec = template["task_spec"]
    spec["base_head_sha"] = _git(pinned, "rev-parse", "HEAD")
    kwargs = dict(project="lf_java", area="FRONTEND", lot_paths=list(spec["write_path_patterns"]),
                  task_name=TASK, budget=200000, root=pinned, persist=False, reference_repository_files=True)
    unprotected = copy.deepcopy(template)
    unprotected["task_spec"]["protected_path_patterns"].remove("pilot/**")
    with pytest.raises(rtc.ContextBlocked, match="REFERENCIA_REPOSITORIO_NO_PROTEGIDA"):
        rtc.register(unprotected, **kwargs)
    absent = copy.deepcopy(template)
    absent["task_spec"]["context_path_patterns"].remove(GATE)
    with pytest.raises(rtc.ContextBlocked, match="REFERENCIA_REPOSITORIO_SIN_ARCHIVOS"):
        rtc.register(absent, **kwargs)


def test_t4_replays_the_registration(pinned, sizes, tmp_path):  # noqa: F811
    """The registration committed on main is recognized as the same pack, so
    no new exam is asked; a receipt without the reference is not."""
    import t4_admission
    (output, artifacts, _), template = _register(pinned, cut=sizes[0])
    _, binding, _ = _lot(pinned, TASK)
    work = tmp_path / "w"
    subprocess.run(["git", "clone", "--quiet", "--shared", str(pinned), str(work)], check=True, timeout=120)

    def commit(files):
        for name, raw in files.items():
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            (work / name).write_bytes(raw)
        _git(work, "add", "--all", "--force", ".lf")
        _git(work, "-c", "user.name=t", "-c", "user.email=t@invalid", "commit", "--quiet", "-m", "registro")
        head = _git(work, "rev-parse", "HEAD")
        for ref in ("refs/heads/main", "refs/remotes/origin/main"):
            _git(work, "update-ref", ref, head)
        return {**output["task_spec"], "base_head_sha": head}

    def matches(spec):
        return t4_admission._legacy_template_matches(
            work, TASK, binding["template_path"], template["task_spec"], spec)

    assert matches(commit(artifacts)) is True
    receipt = json.loads(artifacts[PREFIX + "receipt.json"])
    del receipt["context_repository_references"]
    assert matches(commit({PREFIX + "receipt.json": rtc.canonical(receipt)})) is False


# ------------------------------------------------------------ T7 measures it

def test_t7_measures_a_characterization_lot_before_its_plan_is_published(pinned, tmp_path):  # noqa: F811
    """T7 runs before t7-request.yml copies the chain plan to the request's
    folder; the measured tree has it, the repository is not changed."""
    work = tmp_path / "w"
    subprocess.run(["git", "clone", "--quiet", "--shared", str(pinned), str(work)], check=True, timeout=120)
    for ref in ("refs/heads/main", "refs/remotes/origin/main"):
        _git(work, "update-ref", ref, base.PINNED)
    folder = work / "pilot/runs" / RUN
    chain = json.loads((folder / "chain_plan.json").read_text("utf-8"))
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    lot_id = next(b["lot_id"] for b in chain["bindings"] if b["task_name"] == TASK)
    source = storage_path("chain_plans_root", root=work) / (RUN + ".json")
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes((folder / "chain_plan.json").read_bytes())
    (folder / "chain_plan.json").unlink()
    before = _git(work, "status", "--porcelain")
    row = cf.t7_rows(work, RUN, lots, chain, {lot_id})[lot_id]
    assert row["verdict"] == cf.FITS and row["exactness"] == cf.EXACT, row
    assert _git(work, "status", "--porcelain") == before
    source.unlink()                                  # what T7 used to say
    row = cf.t7_rows(work, RUN, lots, chain, {lot_id})[lot_id]
    assert row["verdict"] == cf.UNMEASURED and "LOTE_ESCRITURA_FUERA_DE_SCOPE" in row["reason"]


def test_the_extra_files_never_replace_an_existing_one(pinned):  # noqa: F811
    with cf.snapshot(pinned, (), {GATE: b"x", "nuevo/plan.json": b"{}"}) as tree:
        assert (tree / GATE).read_bytes() == (pinned / GATE).read_bytes()
        assert (tree / "nuevo/plan.json").read_bytes() == b"{}"
