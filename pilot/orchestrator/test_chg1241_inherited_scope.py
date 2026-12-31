"""CHG-1241: at planning, T7 says which inherited audit defect needs a file its
lot may not write. No network, no exams: GitHub is a list of recorded calls."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
from pilot import pinned_repo                                          # noqa: E402
from pilot.orchestrator import inherited_defects as ind                # noqa: E402
from pilot.orchestrator import inherited_scope_notice as notice        # noqa: E402
from pilot.orchestrator import reuse_assessment as ra                  # noqa: E402

SHA, REPO = "a" * 40, "owner/repo"
RULE, FILE, OTHER = "SBX-X-R-API", "frontend/src/x.ts", "frontend/src/y.ts"
REPORT = "pilot/runs/req-1/audit/report.json"
# main with the audit of req-1673 and CHG-1243: its data is read at this commit (CHG-0972).
MAIN_43F4151 = "43f41513caa611dd88edd047516608086bbec52a"


def _reuse(root, targets, area="FRONTEND", mode=ind.SHADOW, file=FILE):
    path = root / REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"findings": [{"id": "F-A", "correction": {"targets": targets}}]}), "utf-8")
    raw = path.read_bytes()
    blob = ind.hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()
    return {"finding_policy": {"reports": {REPORT: blob}, "open_defects": [
        {"finding": "req-1:F-A", "rule_code": RULE, "file": file, "area": area}]},
        ind.KEY: {"version": ind.VERSION, "mode": mode}}


def _lot(lot_id, writes, area="FRONTEND", rule=RULE, **more):
    return {"id": lot_id, "area": area, "requirement_ids": ["REQ-" + rule], "write_paths": writes, **more}


@pytest.mark.parametrize("area", ["BACKEND", "FRONTEND", "DATA", "CONTRATO", "INFRA"])
@pytest.mark.parametrize("mode", ind.MODES)
def test_a_file_no_lot_writes_is_reported_in_any_area_and_mode(tmp_path, area, mode):
    row, = ind.outside_scope(tmp_path, _reuse(tmp_path, [FILE, OTHER], area, mode), [_lot("SOL-1", [FILE], area)])
    assert row["lots"] == ["SOL-1"] and row["files"] == [{"path": OTHER, "other_lots": []}]


def test_a_file_of_another_lot_names_that_lot(tmp_path):
    lots = [_lot("SOL-1", [FILE]), _lot("SOL-2", [OTHER], rule="SBX-X-R-B")]
    row, = ind.outside_scope(tmp_path, _reuse(tmp_path, [FILE, OTHER]), lots)
    assert row["files"] == [{"path": OTHER, "other_lots": ["SOL-2"]}]
    assert notice.log_lines([row]) == ["T7_INHERITED_SCOPE:req-1:F-A:OTRO_LOTE:SOL-2:" + OTHER]


@pytest.mark.parametrize("targets,writes", [
    ([FILE], [FILE]), ([], [FILE]), ([FILE, OTHER], [FILE, OTHER]),
    ([FILE, "db/migration"], [FILE, "db/migration/V9__x.sql"])])
def test_a_correction_that_fits_its_lot_says_nothing(tmp_path, targets, writes):
    assert ind.outside_scope(tmp_path, _reuse(tmp_path, targets), [_lot("SOL-1", writes)]) == []


def test_two_lots_with_the_defect_cover_the_correction_together(tmp_path):
    lots = [_lot("SOL-1", [FILE]), _lot("SOL-2", [FILE, OTHER])]
    assert ind.outside_scope(tmp_path, _reuse(tmp_path, [FILE, OTHER]), lots) == []


def test_a_request_without_the_policy_and_a_characterization_lot_say_nothing(tmp_path):
    reuse = _reuse(tmp_path, [OTHER])
    assert ind.outside_scope(tmp_path, reuse, [_lot("SOL-1", [FILE], lot_kind="CHARACTERIZATION")]) == []
    del reuse[ind.KEY]
    assert ind.outside_scope(tmp_path, reuse, [_lot("SOL-1", [FILE])]) == []


def test_an_unreadable_report_is_said_in_the_log_and_not_on_the_issue(tmp_path, monkeypatch):
    reuse = _reuse(tmp_path, [OTHER])
    reuse["finding_policy"]["reports"] = {}
    rows = ind.outside_scope(tmp_path, reuse, [_lot("SOL-1", [FILE])])
    assert notice.log_lines(rows) == [
        "T7_INHERITED_SCOPE:req-1:F-A:INDETERMINADO:DEFECTOS_HEREDADOS_INFORME_AUSENTE"]
    monkeypatch.setenv(notice.REPORT_DIR_ENV, str(tmp_path / "out"))
    notice.write("req-77", SHA, rows, {})
    assert not (tmp_path / "out").exists()


class GitHub:
    def __init__(self, comments=()):
        self.comments, self.posted = list(comments), []

    def __call__(self, args, payload=None):
        if payload is not None:
            self.posted.append(payload["body"])
            return {}
        return [self.comments] if "comments" in args[-1] else {"state": "open", "labels": [{"name": "lf-request"}]}


@pytest.fixture
def t7(tmp_path, monkeypatch):
    """T7's last planning step on a request with issue 77; its report, or None."""
    import t7_entry
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=tmp_path) / "req-77"
    folder.mkdir(parents=True)
    (folder / "request_meta.json").write_text(json.dumps({"issue": 77}), "utf-8")
    out = tmp_path / "out"
    monkeypatch.setenv(notice.REPORT_DIR_ENV, str(out))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    chain = {"bindings": [{"lot_id": "SOL-1", "task_name": "req77frontend1"},
                          {"lot_id": "SOL-2", "task_name": "req77frontend2"}]}

    def run(reuse, lots):
        t7_entry._inherited_scope(tmp_path, "req-77", reuse, {"lots": lots}, chain, SHA)
        file = out / "req-77.json"
        return file if file.exists() else None
    return tmp_path, run


def test_the_notice_names_the_task_and_the_file_and_is_posted_once(t7):
    root, run = t7
    file = run(_reuse(root, [FILE, OTHER, "z.ts"]),
               [_lot("SOL-1", [FILE]), _lot("SOL-2", ["z.ts"], rule="SBX-X-R-B")])
    hub = GitHub()
    assert notice.notify(root, file, REPO, hub) == "INHERITED_SCOPE_NOTICE_POSTED"
    text, = hub.posted
    assert "- `req-1:F-A`, lote `req77frontend1` (FRONTEND):" in text
    assert f"`{OTHER}`: ningún lote de este pedido puede escribirlo" in text
    assert "`z.ts`: lo escribe otro lote (`req77frontend2`)" in text and "No detiene el pedido" in text
    bot = {"login": notice.base.route_identity.ACTIONS_BOT}
    again = GitHub([{"body": text, "user": bot}])
    assert notice.notify(root, file, REPO, again) == "INHERITED_SCOPE_NOTICE_ALREADY_POSTED"
    assert again.posted == []


def test_the_normal_case_writes_nothing_and_makes_no_call(t7, monkeypatch, capsys):
    root, run = t7
    assert run(_reuse(root, [FILE]), [_lot("SOL-1", [FILE])]) is None
    assert capsys.readouterr().err == ""
    monkeypatch.setattr(notice, "notify", lambda *a: pytest.fail("no report, no call"))
    assert notice.main(["--reports", str(root / "out")]) == 0
    assert "INHERITED_SCOPE_NOTICE_NONE" in capsys.readouterr().out


def test_a_failure_of_the_check_or_of_the_report_never_stops_t7(t7, monkeypatch, capsys):
    root, run = t7
    (root / "out").write_text("x", "utf-8")
    run(_reuse(root, [OTHER]), [_lot("SOL-1", [FILE])])
    assert "REPORT_NOT_WRITTEN" in capsys.readouterr().err
    monkeypatch.setattr(ind, "outside_scope", lambda *a: 1 / 0)
    run({}, [])
    assert "T7_INHERITED_SCOPE:UNAVAILABLE:ZeroDivisionError" in capsys.readouterr().err


@pytest.mark.parametrize("path", ["pilot/holdouts/x.age", "a `b`", "<!-- x -->", "a\nb", "x" * 300])
def test_only_a_plain_path_is_repeated(path):
    assert notice._path(path) == notice.HIDDEN
    assert notice._path("frontend/src/app/(x)/[id]/page.tsx") == "frontend/src/app/(x)/[id]/page.tsx"


def test_real_home_only_the_session_defect_exceeds_its_lot(tmp_path):
    """What a new Home request would inherit from main, with the lots of
    req-1673: one of the five open defects needs a file no lot writes."""
    root = pinned_repo.checkout(tmp_path / "main", MAIN_43F4151)
    folder = root / pinned_repo.storage_roots()[0] / "req-1673"
    package = json.loads((folder / "analysis.json").read_text("utf-8"))
    policy, _ = ra.finding_policy(ra.collect_findings(root, MAIN_43F4151, "req-9999"),
                                  {r["rule_code"] for r in package["applicable_rules"]})
    assert len(policy["open_defects"]) == 5
    lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
    rows = ind.outside_scope(root, {"finding_policy": policy, ind.KEY: ind.new_policy(policy)}, lots)
    assert [(r["finding"], r["files"]) for r in rows] == [
        ("req-1673:F-FE-SESSION-401-TRACE-DROPPED",
         [{"path": "frontend/src/lib/sbx-saly-login.ts", "other_lots": []}])]


@pytest.mark.parametrize("planned_before", [False, True])
def test_t7_checks_the_final_plan_after_the_split_and_only_when_it_plans(tmp_path, monkeypatch, planned_before):
    """process() itself, with its stages replaced: the split moves the defect
    from SOL-1 (which writes the file) to SOL-1P1 (which does not), so only the
    call made with the lots and the chain after _context_fit gives this report."""
    import t7_entry
    folder = tmp_path / "pilot/runs/req-77"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("modifica SBX-COLAB-LIST\n", "utf-8")
    if planned_before:
        (folder / "lots.json").write_text("{}", "utf-8")
    out = tmp_path / "out"
    monkeypatch.setenv(notice.REPORT_DIR_ENV, str(out))
    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(name, raising=False)
    reuse = _reuse(tmp_path, [FILE, OTHER])

    def assessment(root, slug, package, **kwargs):
        return {**reuse, "obligations": [{"decision": "MODIFY"} for _ in package["requirements"]]}
    before = {"lots": [_lot("SOL-1", [FILE, OTHER])]}
    after = {"lots": [_lot("SOL-1P1", [FILE])]}
    final = {"bindings": [{"lot_id": "SOL-1P1", "task_name": "req77frontend1"}]}
    stages = {"resolve": lambda root, raw: ("SBX-COLAB-LIST", ROOT / "analysis/fixtures/sbx_colab_list"),
              "storage_path": lambda name, root=None: folder.parent,
              "stored_finding_policy": lambda root, slug: (True, None), "write_assessment": assessment,
              "_DECISION_GATED": set(), "_context_fit": lambda *a, **k: (after, final)}
    for name in ("_registry_notice", "_write_scope", "_visual_stage", "_visible_contract",
                 "write_analysis_report", "_shadow_rule_coverage"):
        stages[name] = lambda *a, **k: None
    for name, stage in stages.items():
        monkeypatch.setattr(t7_entry, name, stage)
    monkeypatch.setattr(t7_entry.atomize, "atomize", lambda *a, **k: {})
    monkeypatch.setattr(t7_entry.plan_lots, "plan", lambda *a, **k: before)
    monkeypatch.setattr(t7_entry.generate_chain, "generate", lambda *a: {"bindings": []})
    assert t7_entry.process(tmp_path, "req-77", SHA)["status"] == "LOTS_PLANNED"
    if planned_before:   # a stored plan is replayed without the notice
        assert not out.exists()
        return
    defect, = json.loads((out / "req-77.json").read_text("utf-8"))["defects"]
    assert defect["tasks"] == ["req77frontend1"]
    assert defect["files"] == [{"path": OTHER, "other_tasks": []}]


def test_the_workflow_publishes_it_without_changing_the_outcome():
    yaml = pytest.importorskip("yaml")
    job = yaml.safe_load((ROOT / ".github/workflows/t7-request.yml").read_text("utf-8"))["jobs"]["admit"]
    [step] = [s for s in job["steps"] if "inherited_scope_notice.py" in s.get("run", "")]
    assert step["if"] == "always()" and step["continue-on-error"] is True
    resolve = next(s for s in job["steps"] if s.get("id") == "resolve")
    # T7 writes the report in the very folder the step reads, before the step.
    written = resolve["env"][notice.REPORT_DIR_ENV].replace("${{ runner.temp }}", "$RUNNER_TEMP")
    assert written == "$RUNNER_TEMP/inherited-scope" and f'--reports "{written}"' in step["run"]
    assert "t7_entry.py" in resolve["run"] and job["steps"].index(resolve) < job["steps"].index(step)
