"""CHG-0893: the registration counts the lot's context like the Worker and
fits the advisory EKB into what is left of max_context_bytes.

Hermetic: a temporary git repository for the count, fake register() for the
fitting order. No network, no EKB, no exams.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT / "pilot/ekb", ROOT / "pilot/rehearsal",
              ROOT / "vendor/programming-agent/src"):
    sys.path.insert(0, str(extra))
import native_lot_registration as nlr  # noqa: E402
import route_ekb  # noqa: E402
import context_budget  # noqa: E402
from register_task_context import check_ekb_manifest  # noqa: E402
from programming_agent_runner import worker_workspace  # noqa: E402

TASK = "req9contrato2"
G = f".lf/worker-context/{TASK}/"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


# ------------------------------------------------------- the Worker's count

@pytest.fixture()
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    files = {"contracts/a.openapi.yaml": "openapi: 3.0.0\n" * 40,
             "apps/s/src/A.java": "class A {}\n" * 30,
             "apps/s/src/deep/B.java": "class B {}\n" * 10,
             "frontend/page.tsx": "export default 1;\n" * 5,
             "pilot/runs/r/reuse.json": json.dumps({"x": list(range(200))})}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, "utf-8")
    (tmp_path / "apps/s/src/untracked.java").write_text("class U {}\n", "utf-8")
    _git(tmp_path, "add", *files)
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _vendor(root: Path, patterns: tuple, limit: int):
    return worker_workspace.build_model_context(
        root, SimpleNamespace(context_path_patterns=patterns, max_context_bytes=limit))


def test_count_is_the_workers_own_count_at_export(repo):
    spec = {"context_path_patterns": ["apps/s/src/**", "contracts/a.openapi.yaml",
                                      "pilot/runs/r/reuse.json", G + "profile.md", G + "receipt.json"]}
    artifacts = {G + "profile.md": b"# perfil\n" * 50, G + "receipt.json": b'{"r": 1}\n'}
    total = nlr.worker_context_bytes(repo, spec, artifacts)
    # The registration commit: the same HEAD plus the generated files.
    for rel, raw in artifacts.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(raw)
    _git(repo, "add", *artifacts)
    _git(repo, "commit", "-q", "-m", "registration")
    patterns = tuple(spec["context_path_patterns"])
    context = _vendor(repo, patterns, total)          # exactly at the limit: accepted
    assert {f["path"] for f in context["files"]} == {
        "apps/s/src/A.java", "apps/s/src/deep/B.java", "contracts/a.openapi.yaml",
        "pilot/runs/r/reuse.json", G + "profile.md", G + "receipt.json"}
    with pytest.raises(worker_workspace.WorkspaceError, match="CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES"):
        _vendor(repo, patterns, total - 1)            # one byte less: the export failure
    assert nlr.worker_context_bytes(repo, spec, {}) == total   # after the commit, same count


def test_count_includes_paths_and_derived_sources_the_old_estimate_missed(repo):
    from register_task_context import expanded_context_size
    template = ["apps/s/src/A.java"]
    derived = ["contracts/a.openapi.yaml"]                     # added by derive_context
    artifacts = {G + "profile.md": b"p" * 100}
    old = expanded_context_size(repo, template, set(artifacts)) + 100
    new = nlr.worker_context_bytes(repo, {"context_path_patterns": template + derived + list(artifacts)},
                                   artifacts)
    yaml_bytes = (repo / "contracts/a.openapi.yaml").stat().st_size
    path_bytes = sum(len(p) for p in ["apps/s/src/A.java", "contracts/a.openapi.yaml", G + "profile.md"])
    assert new - old == yaml_bytes + path_bytes


# ------------------------------------------------------------ the fit order

def _found():
    return context_budget.standin_found({"ekb": route_ekb}, "CONTRATO", [])


class Fake:
    """register() and the count, with sizes chosen by each test."""

    def __init__(self, monkeypatch, *, base: int, fixed: int, existing: int | None = None,
                 memory: bytes | None = None):
        self.base, self.fixed, self.calls = base, fixed, []
        self.existing = fixed if existing is None else existing
        monkeypatch.setattr(nlr, "register", self.register)
        monkeypatch.setattr(nlr, "worker_context_bytes",
                            lambda root, spec, artifacts: self.fixed + sum(map(len, artifacts.values())))
        monkeypatch.setattr(nlr, "expanded_context_size", lambda root, patterns, excluded: self.existing)
        monkeypatch.setattr(nlr, "examinable_requirements", lambda lot: ["REQ-1"])
        monkeypatch.setattr(nlr, "_lot_request_memory",
                            lambda *a: (memory, "REQUEST_MEMORY_ADDED" if memory else "REQUEST_MEMORY_DISABLED"))

    def register(self, template, *, budget, request_memory=None, ekb_markdown=None,
                 ekb_manifest=None, **_):
        artifacts = {G + "receipt.json": b"{}", G + "base.md": b"b" * self.base}
        for name, raw in (("ekb.md", ekb_markdown), ("ekb_manifest.json", ekb_manifest),
                          ("memoria_pedido.md", request_memory)):
            if raw is not None:
                artifacts[G + name] = raw
        self.calls.append(sorted(k.rsplit("/", 1)[1] for k in artifacts))
        # register()'s own estimate: template files on disk + generated bytes.
        if self.existing + sum(map(len, artifacts.values())) > budget:
            raise nlr.ContextBlocked("CONTEXT_BUDGET_EXCEEDED")
        return {"task_spec": {"max_context_bytes": budget, "context_path_patterns": sorted(artifacts)}}, artifacts


def _run(monkeypatch, found=None):
    template = {"task_spec": {"max_context_bytes": 200000, "context_path_patterns": ["x"]}}
    return nlr.lot_context_registration(
        Path("."), Path("."), {"id": "SOL-1", "area": "CONTRATO"}, ["contracts/a.yaml"], TASK,
        template, "lf_java", ekb_lookup=lambda *a: _found() if found is None else found)


def _full():
    return route_ekb.render_lot_context(_found())


def test_a_lot_that_fits_keeps_its_full_ekb(monkeypatch):
    fake = Fake(monkeypatch, base=100000, fixed=20000)
    output, artifacts, statuses = _run(monkeypatch)
    md, manifest, _ = _full()
    assert artifacts[G + "ekb.md"] == md and artifacts[G + "ekb_manifest.json"] == manifest
    assert statuses["route_ekb"] == "EKB_CONTEXT_ADDED:24"
    assert len(fake.calls) == 2                       # without the EKB, then with it: as before


def test_over_budget_trims_the_lowest_ranked_entries_and_says_so(monkeypatch):
    Fake(monkeypatch, base=150000, fixed=22000)
    md, manifest, _ = _full()
    assert 22000 + 150000 + 2 + len(md) + len(manifest) > 200000
    output, artifacts, statuses = _run(monkeypatch)
    assert 22000 + sum(map(len, artifacts.values())) <= 200000
    assert statuses["route_ekb"].startswith("EKB_CONTEXT_TRIMMED:")
    trimmed_md, trimmed_manifest = artifacts[G + "ekb.md"], artifacts[G + "ekb_manifest.json"]
    check_ekb_manifest(trimmed_manifest, trimmed_md)  # the manifest describes this ekb.md
    doc = json.loads(trimmed_manifest)
    cut = {key: [o["codigo"] for o in section["omitted"] if o["reason"] == route_ekb.BUDGET_OMISSION]
           for key, section in doc["sections"].items()}
    # Text search without origin filter goes first, from its last entry; codes stay.
    assert cut["text_unfiltered"] and not cut["codes"]
    assert cut["text_unfiltered"][-1].endswith("-08")
    kept = trimmed_md.decode("utf-8")
    for code in cut["text_unfiltered"]:
        assert code not in kept
    assert "LF-ROUTE-ENSAYO-CODES-01" in kept


def test_memory_gives_way_before_the_ekb(monkeypatch):
    fake = Fake(monkeypatch, base=150000, fixed=10000, memory=b"m" * 9000)
    output, artifacts, statuses = _run(monkeypatch)
    assert G + "memoria_pedido.md" not in artifacts
    assert statuses == {"route_ekb": "EKB_CONTEXT_ADDED:24",
                        "request_memory": "REQUEST_MEMORY_OMITTED:CONTEXT_BUDGET"}
    assert artifacts[G + "ekb.md"] == _full()[0]
    assert "memoria_pedido.md" in fake.calls[1] and "memoria_pedido.md" not in fake.calls[-1]


def test_registers_own_refusal_is_fitted_too(monkeypatch):
    # Untracked files on disk make register()'s estimate the larger one.
    Fake(monkeypatch, base=150000, fixed=5000, existing=25000)
    output, artifacts, statuses = _run(monkeypatch)
    assert 25000 + sum(map(len, artifacts.values())) <= 200000
    assert statuses["route_ekb"].startswith("EKB_CONTEXT_TRIMMED:")


def test_no_room_at_all_leaves_only_the_manifest_with_the_reason(monkeypatch):
    skipped = route_ekb.render_lot_context(_found(), max_bytes=0)[1]
    Fake(monkeypatch, base=200000 - 30000 - 2 - len(skipped) - 10, fixed=30000)
    output, artifacts, statuses = _run(monkeypatch)
    assert artifacts[G + "ekb_manifest.json"] == skipped
    assert G + "ekb.md" not in artifacts
    doc = json.loads(artifacts[G + "ekb_manifest.json"])
    assert (doc["status"], doc["omission_reason"]) == ("SKIPPED", "CONTEXT_BUDGET")
    assert statuses["route_ekb"] == "EKB_CONTEXT_SKIPPED:CONTEXT_BUDGET"


def test_context_over_budget_without_the_ekb_stops_before_any_commit(monkeypatch):
    Fake(monkeypatch, base=190000, fixed=15000, existing=0)   # exact count only
    with pytest.raises(nlr.NativeLotBlocked, match="CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES"):
        _run(monkeypatch)


def test_without_the_ekb_client_the_first_registration_is_used(monkeypatch):
    fake = Fake(monkeypatch, base=1000, fixed=1000)
    template = {"task_spec": {"max_context_bytes": 200000, "context_path_patterns": ["x"]}}
    output, artifacts, statuses = nlr.lot_context_registration(
        Path("."), Path("."), {"id": "SOL-1", "area": "CONTRATO"}, ["contracts/a.yaml"], TASK,
        template, "lf_java", ekb_lookup=lambda *a: None)
    assert statuses["route_ekb"] == "EKB_CONTEXT_SKIPPED:CLIENT_MISSING"
    assert len(fake.calls) == 1 and G + "ekb.md" not in artifacts


def test_register_lot_goes_through_the_fit():
    import inspect
    source = inspect.getsource(nlr.register_lot)
    assert "lot_context_registration(" in source
    assert "validate_template_worker" in source
