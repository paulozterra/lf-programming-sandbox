"""CHG-1324: what a process remembers of one project never answers for another,
and nothing it loaded lives in a folder that is deleted."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chain_lots  # noqa: E402
import derive_context as dc  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from pilot.orchestrator import composite_lot as cl  # noqa: E402

REAL = {None: "apps/time-service/src/main/java/A.java", "saly": "core/src/main/java/A.java"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(pc.ACTIVE_PROJECT_ENV, raising=False)
    dc._product_scope_for.cache_clear()
    yield
    dc._product_scope_for.cache_clear()


@pytest.fixture
def both(monkeypatch):
    """`saly` may be named, only in memory: it stays off in the repository.
    Its real profile is read and the switch is the route's own."""
    monkeypatch.setattr(pc, "_override_project", lambda value, root: pc.load(value, root=root) and value)


@pytest.mark.parametrize("order", [(None, "saly", None), ("saly", None, "saly")])
def test_each_project_keeps_its_own_folders_in_one_process(both, order):
    for project in order:
        with cl.active(project):
            for owner, path in REAL.items():
                assert dc.denial(path) == (None if owner == project else "DENIED_OUTSIDE_APPS")


def test_the_same_project_is_still_read_once(monkeypatch):
    calls = []
    real = pc.components
    monkeypatch.setattr(pc, "components", lambda *a: calls.append(a) or real(*a))
    dc.denial(REAL[None])
    first = len(calls)
    assert first and not dc.denial(REAL[None]) and len(calls) == first


def test_the_generator_outlives_the_disposable_checkout(tmp_path, monkeypatch):
    """Two lots in one process, each on a tree that is deleted afterwards."""
    monkeypatch.delitem(sys.modules, "generate_chain", raising=False)
    # Only the running checkout and, if the code adds it, the disposable tree.
    monkeypatch.setattr(sys, "path", [p for p in sys.path if Path(p or ".").resolve() != ROOT / "pilot/orchestrator"])
    for turn in ("one", "two"):
        root = tmp_path / turn
        folder = pc.storage_path("requests_root", root=ROOT).relative_to(ROOT)
        shutil.copytree(ROOT / "pilot/orchestrator", root / "pilot/orchestrator",
                        ignore=shutil.ignore_patterns("__pycache__", "test_*", "fixtures"))
        shutil.copytree(ROOT / "pilot/config", root / "pilot/config", ignore=shutil.ignore_patterns("__pycache__"))
        (root / folder / "req-990024").mkdir(parents=True)
        (root / folder / "req-990024/lots.json").write_text(json.dumps({"lots": []}))
        with pytest.raises(Exception):  # no real request: only where the code comes from matters
            chain_lots.regenerate_template(root, "req-990024", {"template_path": "x"}, {}, {})
        shutil.rmtree(root)
        assert Path(sys.modules["generate_chain"].__file__) == ROOT / "pilot/orchestrator/generate_chain.py"
