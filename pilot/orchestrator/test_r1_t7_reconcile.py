"""R1: a T7 pending run displaced by concurrency is recoverable from main."""
import json
from pilot.orchestrator import t7_pending_reconcile as r1

SHA = "a" * 40


def test_t7_request_without_delivered_run_is_selected(tmp_path, monkeypatch):
    root = tmp_path
    folder = root / "requests" / "req-901"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("Create request")
    (folder / "request_meta.json").write_text(json.dumps({"issue": 901}))
    monkeypatch.setattr(r1, "storage_path", lambda *_a, **_k: root / "requests")
    monkeypatch.setattr(r1, "request_state", lambda *a, **k: "OPEN")
    monkeypatch.setattr(r1, "original_request_merge", lambda *a: SHA)
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda *a: [])
    rows = []
    monkeypatch.setattr(r1.chain_lots, "api",
                        lambda *_a: {"total_count": len(rows), "workflow_runs": list(rows)})
    path = "requests/req-901/request.md"
    assert r1.select(root=root) == path
    rows.append({"id": 100, "display_title": "T7 req-901",
                 "status": "completed", "conclusion": "cancelled"})
    assert r1.select(root=root) == path
    rows[0].update(status="queued", conclusion=None)
    assert r1.select(root=root) is None
    rows[0].update(status="completed", conclusion="success")
    assert r1.select(root=root) is None


def test_t7_completed_analysis_is_not_regenerated(tmp_path, monkeypatch):
    folder = tmp_path / "requests" / "req-901"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("A")
    (folder / "analysis.json").write_text("{}")
    monkeypatch.setattr(r1, "storage_path", lambda *a, **k: tmp_path / "requests")
    monkeypatch.setattr(r1.chain_lots, "api", lambda *a: {
        "workflow_runs": [], "total_count": 0})
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda *a: [])
    assert r1.select(root=tmp_path) is None


def _setup_failed(tmp_path, monkeypatch, changed, failures=1):
    folder = tmp_path / "requests" / "req-901"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("Create request")
    (folder / "request_meta.json").write_text(json.dumps({"issue": 901}))
    monkeypatch.setattr(r1, "storage_path", lambda *_a, **_k: tmp_path / "requests")
    monkeypatch.setattr(r1, "request_state", lambda *a, **k: "OPEN")
    monkeypatch.setattr(r1, "original_request_merge", lambda *a: SHA)
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda *a: [])
    rows = [{"id": 100 + i, "display_title": "T7 req-901", "head_sha": "b" * 40,
             "created_at": f"2026-11-25T0{i}:00:00Z",
             "status": "completed", "conclusion": "failure"} for i in range(failures)]
    monkeypatch.setattr(r1.chain_lots, "api",
                        lambda *_a: {"total_count": len(rows), "workflow_runs": list(rows)})
    monkeypatch.setattr(r1, "route_changed_since", lambda root, run: changed)
    return rows


def test_failed_t7_is_retried_after_a_route_fix(tmp_path, monkeypatch):
    _setup_failed(tmp_path, monkeypatch, changed=True)
    assert r1.select(root=tmp_path) == "requests/req-901/request.md"


def test_failed_t7_stays_stopped_without_route_change(tmp_path, monkeypatch):
    _setup_failed(tmp_path, monkeypatch, changed=False)
    assert r1.select(root=tmp_path) is None


def test_failed_t7_is_not_retried_forever(tmp_path, monkeypatch):
    _setup_failed(tmp_path, monkeypatch, changed=True, failures=r1.MAX_T7_FAILURES)
    assert r1.select(root=tmp_path) is None


def test_running_retry_is_not_duplicated(tmp_path, monkeypatch):
    rows = _setup_failed(tmp_path, monkeypatch, changed=True)
    rows.append({"id": 200, "display_title": "T7 req-901", "status": "in_progress",
                 "conclusion": None})
    assert r1.select(root=tmp_path) is None


def test_route_change_ignores_request_data(tmp_path):
    import subprocess
    def git(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True,
                              text=True).stdout.strip()
    git("init", "-q"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    (tmp_path / "pilot/runs/req-1").mkdir(parents=True)
    (tmp_path / "pilot/x.py").write_text("a")
    git("add", "."); git("commit", "-qm", "base"); base = git("rev-parse", "HEAD")
    (tmp_path / "pilot/runs/req-1/analysis.json").write_text("{}")
    git("add", "."); git("commit", "-qm", "data")
    assert not r1.route_changed_since(tmp_path, {"head_sha": base})
    (tmp_path / "pilot/x.py").write_text("b")
    git("add", "."); git("commit", "-qm", "fix")
    assert r1.route_changed_since(tmp_path, {"head_sha": base})


# ---------------------------------------------------------------------------
# CHG-0808 (H3): one "already admitted" check for every T7 entry
# ---------------------------------------------------------------------------
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def _repos(tmp_path):
    """A bare origin with main, the T7 checkout and a second clone that
    plays the other T7 run (its generated analysis merged to main)."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    seed = tmp_path / "seed"
    _git(tmp_path, "clone", "-q", str(origin), str(seed))
    for repo in (seed,):
        _git(repo, "config", "user.email", "t@t"); _git(repo, "config", "user.name", "t")
    (seed / "pilot/runs/req-7").mkdir(parents=True)
    (seed / "pilot/runs/req-7/request.md").write_text("A")
    (seed / "pilot/runs/req-8").mkdir(parents=True)
    (seed / "pilot/runs/req-8/request.md").write_text("B")
    _git(seed, "add", "."); _git(seed, "commit", "-qm", "requests"); _git(seed, "push", "-q", "origin", "HEAD:main")
    checkout = tmp_path / "checkout"
    _git(tmp_path, "clone", "-q", str(origin), str(checkout))
    return seed, checkout


def _merge_analysis(seed, request):
    (seed / f"pilot/runs/{request}/analysis.json").write_text("{}")
    _git(seed, "add", "."); _git(seed, "commit", "-qm", "T7"); _git(seed, "push", "-q", "origin", "HEAD:main")


def _listing(tmp_path, *requests):
    path = tmp_path / "t7-requests.txt"
    path.write_text("".join(f"pilot/runs/{r}/request.md\n" for r in requests))
    return path


def test_admitted_by_checked_out_main_latest_main_or_open_generated_pr(tmp_path, monkeypatch):
    seed, checkout = _repos(tmp_path)
    files = {}
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: files.get(path, []))
    assert r1.already_admitted("pilot/runs/req-7", root=checkout, prs=[]) is None
    # The other T7 run merged after this checkout: only the fetch sees it.
    _merge_analysis(seed, "req-7")
    assert r1.already_admitted("pilot/runs/req-7", root=checkout, prs=[]) == "LATEST_MAIN_ANALYSIS"
    _git(checkout, "pull", "-q", "origin", "main")
    assert r1.already_admitted("pilot/runs/req-7", root=checkout, prs=[]) == "MAIN_ANALYSIS"
    # An open generated PR that touches the request folder (not merged yet).
    prs = [{"number": 41, "head": {"ref": "lf/other"}},
           {"number": 42, "head": {"ref": "lf/generated-t7/" + "a" * 12}}]
    files["pulls/41/files"] = [{"filename": "pilot/runs/req-8/analysis.json"}]
    files["pulls/42/files"] = [{"filename": "pilot/runs/req-80/analysis.json"}]
    assert r1.already_admitted("pilot/runs/req-8", root=checkout, prs=prs) is None
    files["pulls/42/files"].append({"filename": "pilot/runs/req-8/analysis.json"})
    assert r1.already_admitted("pilot/runs/req-8", root=checkout, prs=prs) == "GENERATED_PR_OPEN:42"


def test_filter_drops_only_admitted_requests(tmp_path, monkeypatch):
    seed, checkout = _repos(tmp_path)
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: [])
    _merge_analysis(seed, "req-7")
    listing = _listing(tmp_path, "req-7", "req-8")
    assert r1.filter_admitted(listing, root=checkout) == ["T7_ALREADY_ADMITTED:req-7:LATEST_MAIN_ANALYSIS"]
    assert listing.read_text() == "pilot/runs/req-8/request.md\n"


def test_rejected_push_is_a_duplicate_only_when_the_remote_holds_every_request(tmp_path, monkeypatch):
    seed, checkout = _repos(tmp_path)
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: [])
    # This run generated its own files: they are never evidence of admission.
    (checkout / "pilot/runs/req-7/analysis.json").write_text("{}")
    (checkout / "pilot/runs/req-8/analysis.json").write_text("{}")
    assert r1.duplicate_push(_listing(tmp_path, "req-7"), root=checkout) is None
    _merge_analysis(seed, "req-7")
    assert r1.duplicate_push(_listing(tmp_path, "req-7"), root=checkout) == [
        "T7_DUPLICATE_BRANCH:req-7:LATEST_MAIN_ANALYSIS"]
    assert r1.duplicate_push(_listing(tmp_path, "req-7", "req-8"), root=checkout) is None
    assert r1.duplicate_push(_listing(tmp_path), root=checkout) is None


def test_listing_paths_are_validated(tmp_path):
    for bad in ("pilot/runs/../x/request.md", "pilot/other/req-1/request.md", "pilot/runs/req-1/a.md"):
        (tmp_path / "l.txt").write_text(bad + "\n")
        try:
            r1.filter_admitted(tmp_path / "l.txt", root=tmp_path)
        except ValueError as exc:
            assert str(exc) == "T7_ADMITTED_LISTING_INVALID"
        else:
            raise AssertionError(bad)


def test_filter_mode_never_blocks_and_duplicate_mode_fails_closed(tmp_path, monkeypatch, capsys):
    listing = _listing(tmp_path, "req-7")
    monkeypatch.setattr(r1, "already_admitted", lambda *a, **k: (_ for _ in ()).throw(ValueError("X")))
    monkeypatch.setattr("sys.argv", ["t7", "--filter-admitted", str(listing)])
    r1.main()
    assert "T7_ADMITTED_CHECK_SKIPPED:X" in capsys.readouterr().out
    assert listing.read_text() == "pilot/runs/req-7/request.md\n"   # untouched: T7 as before
    monkeypatch.setattr("sys.argv", ["t7", "--duplicate-push", str(listing)])
    try:
        r1.main()
    except SystemExit as exc:
        assert str(exc) == "T7_ADMITTED_CHECK_BLOCKED:X"
    else:
        raise AssertionError("duplicate check must fail closed")


def test_select_still_skips_a_request_with_an_open_generated_pr(tmp_path, monkeypatch):
    """Rule 8: the schedule path (R1) keeps its behaviour after the refactor."""
    rows = _setup_failed(tmp_path, monkeypatch, changed=True)
    rows.clear()
    prs = [{"number": 42, "head": {"ref": "lf/generated-t7/" + "a" * 12}}]
    files = {"pulls?state=open": prs,
             "pulls/42/files": [{"filename": "requests/req-901/analysis.json"}]}
    monkeypatch.setattr(r1.chain_lots, "api_list", lambda path: files.get(path, []))
    assert r1.select(root=tmp_path) is None
    files["pulls/42/files"] = [{"filename": "requests/req-9010/analysis.json"}]
    assert r1.select(root=tmp_path) == "requests/req-901/request.md"


def test_t7_workflow_filters_before_generation_and_tolerates_a_duplicate_push():
    text = (ROOT / ".github/workflows/t7-request.yml").read_text(encoding="utf-8")
    resolve = text[text.index("- name: Resolve exactly the requests"):text.index("- name: Stage generated evidence")]
    stage = text[text.index("- name: Stage generated evidence"):text.index("- name: Stop selector")]
    # Filter: after the listing, before t7_entry writes any file; never for
    # schedule (R1 filters) or T12 reruns (explicit regeneration).
    assert resolve.index("--filter-admitted") < resolve.index("t7_entry.py")
    gate = resolve[:resolve.index("--filter-admitted")].rsplit("if ", 1)[1]
    assert '"$GITHUB_EVENT_NAME" != "schedule"' in gate and "inputs.rerun" in gate
    # Push: a rejection is tolerated only through the remote-only duplicate check.
    assert 'if ! git push --set-upstream origin "$branch"; then' in stage
    block = stage[stage.index("if ! git push"):stage.index("gh pr create")]
    assert "--duplicate-push" in block and "exit 0" in block
    assert block.index("exit 0") < block.index("exit 1") < block.index("guard_requests")
    assert '"$GITHUB_EVENT_NAME" != "schedule"' in block and "inputs.rerun" in block
    # Both triggers are kept (owner decision 04/12, rule 8).
    head = text[:text.index("permissions:")]
    assert "workflow_dispatch:" in head and "push:" in head and "schedule:" in head
