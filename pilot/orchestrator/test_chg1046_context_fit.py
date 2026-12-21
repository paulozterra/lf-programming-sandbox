"""CHG-1046: one answer to "does this lot's context fit?", from the CP3.4
assembler itself, reported in SHADOW by T7 (new requests) and by CP3.6 (just
before opening a lot's exam request).

Hermetic parts use a temporary git repository. The real case (req-1520) is
read at the pinned commit 1baac1af (CHG-0972: never a live read of a request).
No network, no EKB, no exams, no claude_meta.
"""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
from pilot.orchestrator import context_fit as cf  # noqa: E402

PINNED = "1baac1af784b74bd5951dfbf9c8954e8a4d9c034"   # main with req-1520 planned (LOTS_PLANNED)
RUN = "req-1520"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          timeout=60).stdout.decode("utf-8").strip()


# ------------------------------------------------------------------ policy

def test_policy_fails_closed_on_anything_else(tmp_path):
    # CHG-1047: ENFORCED needs its cut (requests created after it).
    assert cf.policy()["mode"] in ("SHADOW", "ENFORCED")
    for doc in ({"schema_version": "X", "mode": "SHADOW"},
                {"schema_version": cf.SCHEMA, "mode": "ENFORCED"},
                {"schema_version": cf.SCHEMA, "mode": "OTHER"},
                {"schema_version": cf.SCHEMA}):
        path = tmp_path / "p.json"
        path.write_text(json.dumps(doc), "utf-8")
        with pytest.raises(ValueError, match="CONTEXT_FIT_POLICY_INVALID"):
            cf.policy(path)


def test_exactness_needs_every_dependency_on_the_measured_tree():
    assert cf.exactness({"depends_on": []}, set()) == cf.EXACT
    assert cf.exactness({}, set()) == cf.EXACT
    assert cf.exactness({"depends_on": ["A", "B"]}, {"A"}) == cf.LOWER_BOUND
    assert cf.exactness({"depends_on": ["A", "B"]}, {"A", "B"}) == cf.EXACT


def test_pending_writes_are_what_unintegrated_dependencies_will_write():
    lots = {"lots": [{"id": "D", "depends_on": [], "write_paths": ["db/V4.sql"]},
                     {"id": "C", "depends_on": [], "write_paths": ["api.yaml"]},
                     {"id": "B", "depends_on": ["D", "C"], "write_paths": ["S.java"]},
                     {"id": "F", "depends_on": ["B"], "write_paths": ["page.tsx"]}]}
    front = lots["lots"][3]
    assert cf.pending_writes(front, lots, set()) == ("S.java", "api.yaml", "db/V4.sql")
    assert cf.pending_writes(front, lots, {"B"}) == ()
    assert cf.pending_writes(lots["lots"][0], lots, set()) == ()


def test_a_placeholder_never_replaces_an_existing_file(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "kept.txt").write_text("k", "utf-8")
    _git(repo, "add", "kept.txt")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "k")
    with cf.snapshot(repo, ("kept.txt", "dep/new.sql")) as tree:
        assert (tree / "kept.txt").read_text("utf-8") == "k"
        assert (tree / "dep/new.sql").read_bytes() == b""
        assert "dep/new.sql" in _git(tree, "ls-files").splitlines()
    assert not (repo / "dep").exists()


def test_line_format():
    row = {"task": "req9frontend3", "lot_id": "SOL-1", "bytes": 171310,
           "max_context_bytes": 200000, "verdict": cf.FITS, "exactness": cf.LOWER_BOUND}
    assert cf.line("T7_CONTEXT_FIT", row) == \
        "T7_CONTEXT_FIT:req9frontend3:SOL-1:171310/200000:FITS:LOWER_BOUND"
    row.update(bytes=None, verdict=cf.UNMEASURED, reason="LOTE_BASE_INVALIDA")
    assert cf.line("CP36_CONTEXT_FIT", row).endswith(":?/200000:UNMEASURED:LOWER_BOUND:LOTE_BASE_INVALIDA")


# ---------------------------------------------------------------- snapshot

def test_snapshot_commits_the_uncommitted_change_in_a_clone_and_never_touches_the_repository(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    ident = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    _git(repo, *ident, "commit", "-q", "--allow-empty", "-m", "base")
    (repo / "kept.txt").write_text("k", "utf-8")
    (repo / "gone.txt").write_text("g", "utf-8")
    _git(repo, "add", "kept.txt", "gone.txt")
    _git(repo, *ident, "commit", "-q", "-m", "k")
    (repo / "kept.txt").write_text("changed", "utf-8")
    (repo / "gone.txt").unlink()
    (repo / "new").mkdir()
    (repo / "new/plan.json").write_text("{}", "utf-8")

    def state():
        return (_git(repo, "status", "--porcelain"), _git(repo, "rev-parse", "HEAD"),
                (repo / ".git/index").read_bytes(), (repo / ".git/config").read_bytes(),
                _git(repo, "for-each-ref"))
    before = state()
    with cf.snapshot(repo) as tree:
        assert (tree / "kept.txt").read_text("utf-8") == "changed"
        assert not (tree / "gone.txt").exists()
        assert _git(tree, "status", "--porcelain") == ""
        assert set(_git(tree, "ls-files").splitlines()) == {"kept.txt", "new/plan.json"}
        head = _git(tree, "rev-parse", "HEAD")
        assert _git(tree, "rev-parse", "HEAD^") == before[1]
        for ref in ("refs/heads/main", "refs/remotes/origin/main"):
            assert _git(tree, "rev-parse", ref) == head
    assert not tree.exists()
    assert state() == before


def test_snapshot_of_a_clean_tree_is_its_head(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
         "--allow-empty", "-m", "base")
    with cf.snapshot(repo) as tree:
        assert _git(tree, "rev-parse", "HEAD") == _git(repo, "rev-parse", "HEAD")


# ------------------------------------------------------ shadow: never a gate

def test_t7_measures_only_a_new_request_and_never_fails(monkeypatch, capsys):
    import t7_entry
    source = inspect.getsource(t7_entry)
    assert "if not planned_before:\n        lots, chain = _context_fit(root, slug, lots, chain, halt=" in source
    monkeypatch.setattr(cf, "t7_rows", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    summary = []
    monkeypatch.setattr(t7_entry, "_summary", lambda lines: summary.extend(lines))
    # req-1520 was created before CHG-1047's cut: SHADOW, never a gate.
    assert cf.effective_mode(ROOT, RUN) == cf.SHADOW
    assert t7_entry._context_fit(ROOT, RUN, {"lots": []}, {"bindings": []}) == ({"lots": []}, {"bindings": []})
    err = capsys.readouterr().err.splitlines()
    assert err == ["T7_CONTEXT_FIT:UNAVAILABLE:OSError", "API_CALLS:T7_CONTEXT_FIT:0"]
    assert summary == ["T7_CONTEXT_FIT:UNAVAILABLE:OSError"]


def test_cp36_notice_comes_before_the_issue_and_never_changes_it(monkeypatch, capsys):
    import chain_lots
    source = inspect.getsource(chain_lots.request_missing_exam)
    # CHG-1048: the gate (which, in SHADOW, is this notice) comes before the issue.
    assert source.index("gate = _context_fit_gate(request, binding, lot,") < source.index('"issue", "create"')
    assert "_context_fit_notice(request, binding, lot)" in inspect.getsource(chain_lots._context_fit_gate)
    seen = {}

    def fake(root, run, lot, binding, integrated):
        seen.update(run=run, integrated=integrated)
        raise RuntimeError("boom")
    monkeypatch.setattr(cf, "cp36_line", fake)
    assert chain_lots._context_fit_notice(RUN, {"task_name": "t"},
                                          {"id": "SOL-001", "depends_on": ["SOL-002"]}) is None
    assert seen == {"run": RUN, "integrated": {"SOL-002"}}
    assert capsys.readouterr().err.splitlines() == ["CP36_CONTEXT_FIT:UNAVAILABLE:RuntimeError",
                                                    "API_CALLS:CP36_CONTEXT_FIT:0"]


def test_the_registration_assembler_is_the_one_measured():
    """One source of truth: measure calls CP3.4's own function; CP3.4 is not
    changed by CHG-1046 (its stop stays where it was)."""
    source = inspect.getsource(cf.measure)
    assert "nlr.lot_context_registration(" in source
    import native_lot_registration as nlr
    assert "CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES" in inspect.getsource(nlr.lot_context_registration)


# ----------------------------------------------------- the real case (pinned)

@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    from pilot import pinned_repo
    tree = pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", PINNED, paths=None)
    for ref in ("refs/heads/main", "refs/remotes/origin/main"):
        subprocess.run(["git", "-C", str(tree), "update-ref", ref, PINNED],
                       check=True, capture_output=True, timeout=60)
    return tree


def _lot(tree: Path, task: str):
    folder = tree / "pilot/runs" / RUN
    chain = json.loads((folder / "chain_plan.json").read_text("utf-8"))
    binding = next(b for b in chain["bindings"] if b["task_name"] == task)
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    lot = next(item for item in lots["lots"] if item["id"] == binding["lot_id"])
    template = json.loads((tree / binding["template_path"]).read_text("utf-8"))
    return lot, binding, template


@pytest.mark.parametrize("task,exactness", [("req1520backend1", cf.EXACT),
                                            ("req1520frontend2", cf.EXACT),
                                            ("req1520frontend3", cf.LOWER_BOUND)])
def test_req1520_lots_fit_as_they_registered(pinned, task, exactness):
    lot, binding, template = _lot(pinned, task)
    row = cf.measure(pinned, RUN, lot, task, template)
    assert row["verdict"] == cf.FITS, row
    assert row["exactness"] == exactness
    assert 100_000 < row["bytes"] <= row["max_context_bytes"] == 200_000


@pytest.mark.parametrize("budget,counted", [(150_000, True), (120_000, False)])
def test_a_lot_over_budget_is_reported_with_the_stop_cp34_would_give(pinned, budget, counted):
    """Synthetic: req1520frontend3 (171 310 bytes without EKB) with a budget it
    cannot meet even dropping the view and the foreign sources. measure says
    EXCEEDS, and CP3.4's own function stops on the same tree for the context:
    CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES after the Worker count (150 000), or
    register()'s own earlier refusal (120 000, as in #1431)."""
    import native_lot_registration as nlr
    import register_task_context as rtc
    from pilot.config.project_config import storage_path
    lot, binding, template = _lot(pinned, "req1520frontend3")
    template["task_spec"]["max_context_bytes"] = budget
    row = cf.measure(pinned, RUN, lot, binding["task_name"], template)
    assert row["verdict"] == cf.EXCEEDS, row
    assert (row["bytes"] is not None and row["bytes"] > budget) if counted else row["bytes"] is None
    template["task_spec"]["base_head_sha"] = PINNED
    with pytest.raises((nlr.NativeLotBlocked, rtc.ContextBlocked)) as stop:
        nlr.lot_context_registration(pinned, storage_path("requests_root", RUN, root=pinned), lot,
                                     sorted(template["task_spec"]["write_path_patterns"]),
                                     binding["task_name"], template, "lf_java",
                                     ekb_lookup=lambda *a: None)
    code = str(stop.value)
    assert (code.startswith("CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES") if counted
            else "CONTEXT_BUDGET_EXCEEDED" in code), code


def test_t7_report_on_the_real_plan_reads_nothing_and_writes_nothing(pinned):
    folder = pinned / "pilot/runs" / RUN
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    chain = json.loads((folder / "chain_plan.json").read_text("utf-8"))
    before = _git(pinned, "status", "--porcelain")
    lines = cf.t7_report(pinned, RUN, lots, chain)
    assert lines[-1] == "API_CALLS:T7_CONTEXT_FIT:0"
    assert [text.split(":")[1] for text in lines[:-1]] == \
        ["req1520backend1", "req1520frontend2", "req1520frontend3"]
    assert all(":FITS:" in text for text in lines[:-1])
    assert _git(pinned, "status", "--porcelain") == before
